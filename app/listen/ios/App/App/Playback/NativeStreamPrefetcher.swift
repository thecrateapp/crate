import Foundation

protocol NativeStreamPrefetching: AnyObject {
    /// `revision` is the queue's: a new one forgets which tracks were refused.
    func prefetch(_ sources: [NativeStreamSource], revision: String)
    func cancel()
    /// Cancels everything and ends the session; later plans are ignored.
    func invalidate()
}

/// Whether a response's bytes will be the same next time, as Android's
/// `StableStreamResponseDataSource`: while a transcoded variant is still being prepared the
/// server answers the same URL with the original (or another variant), and caching both under
/// one key would splice two encodings into one corrupt file.
enum NativeStableStreamResponse {
    static let variantStatusHeader = "X-Crate-Variant-Status"

    static func isStable(_ response: HTTPURLResponse) -> Bool {
        isStable(variantStatus: response.value(forHTTPHeaderField: variantStatusHeader))
    }

    static func isStable(variantStatus: String?) -> Bool {
        let status = variantStatus?.trimmingCharacters(in: .whitespaces).lowercased() ?? ""
        return status.isEmpty || status == "ready"
    }
}

/// Downloads the planned tracks into the stream cache one at a time, as Android's
/// `NativeStreamCache.Prefetcher`. A new plan cancels the download in progress unless it is the
/// same plan, so the coordinator can ask on every queue or cursor change. A failure (no network,
/// a variant still preparing, a track over 250 MiB, a 401/403) skips to the next track. Tracks
/// already cached are skipped: the loader checks those with the server before playing them.
///
/// The coordinator re-plans on every checkpoint (at least every 30 s while playing), so what a
/// retry cannot fix is remembered until the queue revision changes: a 401/403, a track over the
/// size cap and a response without a known total length (it could not be told apart from a
/// truncated one). A variant still preparing is retried with a backoff (60 s, doubling, up to
/// 15 min). Any other download that does not end in the cache (a lost network, a server error,
/// a body shorter than announced, a store that failed) waits 30 s, doubling up to 15 min, so
/// the plans that follow every checkpoint do not download the same track again and again.
///
/// Requests carry the source's authorization only to trusted origins, through an ephemeral
/// session with no URL cache, cookies or credential storage. All state is confined to `queue`.
final class NativeStreamPrefetcher: NSObject, NativeStreamPrefetching, URLSessionDataDelegate, @unchecked Sendable {
    private let cache: NativeStreamCache
    private let maxBytes: Int64
    private let queue = DispatchQueue(label: "app.cratemusic.crate.stream-prefetch", qos: .utility)
    private lazy var session: URLSession = {
        let delegateQueue = OperationQueue()
        delegateQueue.underlyingQueue = queue
        delegateQueue.maxConcurrentOperationCount = 1
        return URLSession(configuration: NativeStreamLoader.sessionConfiguration(), delegate: self, delegateQueue: delegateQueue)
    }()

    private var generation = 0
    private var runningPlan: [String] = []
    private var pending: [NativeStreamSource] = []
    private var active: Download?
    private var revision = ""
    private var refused: Set<String> = []
    private var unstable: [String: (attempts: Int, retryAt: TimeInterval)] = [:]
    private var failed: [String: (attempts: Int, retryAt: TimeInterval)] = [:]
    private var invalidated = false
    private let now: @Sendable () -> TimeInterval

    static let unstableBackoffSeconds: TimeInterval = 60
    static let maxUnstableBackoffSeconds: TimeInterval = 15 * 60
    static let failureBackoffSeconds: TimeInterval = 30

    /// Called on the prefetcher's queue when a plan finishes, for tests.
    var onIdle: (@Sendable () -> Void)?

    private final class Download {
        let key: String
        let task: URLSessionDataTask
        let file: URL
        var handle: FileHandle?
        var expected: Int64 = -1
        var written: Int64 = 0
        var contentType = ""
        var accepted = false
        /// Refused or deferred as a still-preparing variant: already accounted for.
        var settled = false

        init(key: String, task: URLSessionDataTask, file: URL) {
            self.key = key
            self.task = task
            self.file = file
        }
    }

    init(
        cache: NativeStreamCache,
        maxBytes: Int64 = NativeStreamCache.maxPrefetchBytes,
        now: @escaping @Sendable () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }
    ) {
        self.cache = cache
        self.maxBytes = maxBytes
        self.now = now
        super.init()
    }

    nonisolated func prefetch(_ sources: [NativeStreamSource], revision: String) {
        let plan = sources.filter { NativeStreamCacheKeys.isNetworkStream($0.url.absoluteString) }
        queue.async {
            guard !self.invalidated else { return }
            if revision != self.revision {
                self.revision = revision
                self.refused = []
                self.unstable = [:]
                self.failed = [:]
            }
            let keys = plan.map { NativeStreamCacheKeys.key(for: $0.url) }
            if !self.runningPlan.isEmpty, keys == self.runningPlan { return }
            self.generation += 1
            self.cancelActive()
            self.runningPlan = keys
            self.pending = plan
            self.next()
        }
    }

    nonisolated func cancel() {
        queue.async {
            self.generation += 1
            self.cancelActive()
            self.runningPlan = []
            self.pending = []
        }
    }

    nonisolated func invalidate() {
        cancel()
        queue.async {
            guard !self.invalidated else { return }
            self.invalidated = true
            self.session.invalidateAndCancel()
        }
    }

    // MARK: - Queue

    private func next() {
        guard active == nil else { return }
        while let source = pending.first {
            pending.removeFirst()
            let key = NativeStreamCacheKeys.key(for: source.url)
            guard cache.entry(forKey: key) == nil, !refused.contains(key) else { continue }
            if let retry = unstable[key], now() < retry.retryAt { continue }
            if let retry = failed[key], now() < retry.retryAt { continue }
            var request = URLRequest(url: source.url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: 30)
            for (field, value) in source.headers {
                request.setValue(value, forHTTPHeaderField: field)
            }
            let task = session.dataTask(with: request)
            active = Download(key: key, task: task, file: cache.temporaryFile())
            task.resume()
            return
        }
        runningPlan = []
        onIdle?()
    }

    private func cancelActive() {
        guard let download = active else { return }
        active = nil
        download.task.cancel()
        discard(download)
    }

    private func discard(_ download: Download) {
        try? download.handle?.close()
        download.handle = nil
        try? FileManager.default.removeItem(at: download.file)
    }

    private func download(for task: URLSessionTask) -> Download? {
        guard let active, active.task === task else { return nil }
        return active
    }

    /// Ends the active download, storing it when it is complete, and moves to the next track.
    private func complete(_ download: Download, store: Bool) {
        active = nil
        try? download.handle?.close()
        download.handle = nil
        var stored = false
        if store, download.accepted, download.written == download.expected {
            stored = cache.store(key: download.key, file: download.file, contentType: download.contentType)
        } else {
            try? FileManager.default.removeItem(at: download.file)
        }
        if stored {
            failed[download.key] = nil
        } else if !download.settled {
            let attempts = (failed[download.key]?.attempts ?? 0) + 1
            let delay = min(Self.maxUnstableBackoffSeconds, Self.failureBackoffSeconds * pow(2, Double(attempts - 1)))
            failed[download.key] = (attempts, now() + delay)
        }
        next()
    }

    // MARK: - URLSessionDataDelegate

    func urlSession(
        _ session: URLSession,
        dataTask: URLSessionDataTask,
        didReceive response: URLResponse,
        completionHandler: @escaping (URLSession.ResponseDisposition) -> Void
    ) {
        guard let download = download(for: dataTask) else {
            completionHandler(.cancel)
            return
        }
        guard let http = response as? HTTPURLResponse else {
            completionHandler(.cancel)
            return
        }
        let length = NativeStreamLoader.totalLength(http) ?? http.expectedContentLength
        if http.statusCode == 401 || http.statusCode == 403 || (http.statusCode == 200 && (length < 0 || length > maxBytes)) {
            refused.insert(download.key)
            download.settled = true
            completionHandler(.cancel)
            return
        }
        if http.statusCode == 200, !NativeStableStreamResponse.isStable(http) {
            let attempts = (unstable[download.key]?.attempts ?? 0) + 1
            let delay = min(Self.maxUnstableBackoffSeconds, Self.unstableBackoffSeconds * pow(2, Double(attempts - 1)))
            unstable[download.key] = (attempts, now() + delay)
            download.settled = true
            completionHandler(.cancel)
            return
        }
        guard
            http.statusCode == 200,
            FileManager.default.createFile(atPath: download.file.path, contents: nil),
            let handle = try? FileHandle(forWritingTo: download.file)
        else {
            completionHandler(.cancel)
            return
        }
        download.handle = handle
        download.expected = length
        download.contentType = NativeStreamLoader.contentType(mimeType: http.mimeType, url: http.url ?? dataTask.originalRequest?.url ?? download.file)
        download.accepted = true
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard let download = download(for: dataTask), let handle = download.handle else { return }
        download.written += Int64(data.count)
        guard download.written <= maxBytes, (try? handle.write(contentsOf: data)) != nil else {
            if download.written > maxBytes {
                refused.insert(download.key)
                download.settled = true
            }
            download.accepted = false
            dataTask.cancel()
            return
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let download = download(for: task) else { return }
        complete(download, store: error == nil)
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        guard let original = task.originalRequest else {
            completionHandler(nil)
            return
        }
        completionHandler(NativeTrustedOrigin.redirect(request, from: original))
    }
}
