import Foundation

protocol NativeStreamPrefetching: AnyObject {
    func prefetch(_ sources: [NativeStreamSource])
    func cancel()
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
/// a variant still preparing, a track over 250 MiB, a 401/403) skips to the next track; the next
/// plan retries. Tracks already cached are skipped: the loader checks those with the server
/// before playing them.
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

        init(key: String, task: URLSessionDataTask, file: URL) {
            self.key = key
            self.task = task
            self.file = file
        }
    }

    init(cache: NativeStreamCache, maxBytes: Int64 = NativeStreamCache.maxPrefetchBytes) {
        self.cache = cache
        self.maxBytes = maxBytes
        super.init()
    }

    nonisolated func prefetch(_ sources: [NativeStreamSource]) {
        let plan = sources.filter { NativeStreamCacheKeys.isNetworkStream($0.url.absoluteString) }
        queue.async {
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

    func invalidate() {
        cancel()
        queue.async { self.session.invalidateAndCancel() }
    }

    // MARK: - Queue

    private func next() {
        guard active == nil else { return }
        while let source = pending.first {
            pending.removeFirst()
            let key = NativeStreamCacheKeys.key(for: source.url)
            guard cache.entry(forKey: key) == nil else { continue }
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
        if store, download.accepted, download.expected < 0 || download.written == download.expected {
            cache.store(key: download.key, file: download.file, contentType: download.contentType)
        } else {
            try? FileManager.default.removeItem(at: download.file)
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
        guard
            http.statusCode == 200,
            NativeStableStreamResponse.isStable(http),
            length <= maxBytes,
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
