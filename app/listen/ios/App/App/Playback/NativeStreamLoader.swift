import AVFoundation
import Foundation
import UniformTypeIdentifiers

/// Where a deck reads a stream from. Its headers are resolved for each request: with
/// `credentials`, from what the coordinator knows now for the URL's origin; otherwise from the
/// track. The authorization goes only to a trusted origin (`NativeTrustedOrigin`). It lives only in
/// memory, inside one loader, and never prints its URL or headers.
struct NativeStreamSource: Sendable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    let url: URL
    private let trusted: Bool
    private let trackAuthorization: String
    private let credentials: NativeStreamCredentials?
    private let allowLoopbackHttp: Bool

    init?(
        track: NativeTrack,
        credentials: NativeStreamCredentials? = nil,
        allowLoopbackHttp: Bool = NativeTrustedOrigin.allowsLoopbackHttp
    ) {
        guard
            let url = URL(string: track.url),
            let scheme = url.scheme?.lowercased(),
            scheme == "http" || scheme == "https",
            url.host != nil
        else { return nil }
        self.url = url
        trusted = NativeTrustedOrigin.isTrusted(url, allowLoopbackHttp: allowLoopbackHttp)
        trackAuthorization = track.authorization
        self.credentials = credentials
        self.allowLoopbackHttp = allowLoopbackHttp
    }

    var headers: [String: String] {
        guard trusted else { return [:] }
        let authorization = credentials?.authorization(for: url, fallback: trackAuthorization, allowLoopbackHttp: allowLoopbackHttp)
            ?? trackAuthorization
        return authorization.isEmpty ? [:] : ["Authorization": authorization]
    }

    var description: String { "NativeStreamSource(<redacted>)" }
    var debugDescription: String { description }
    var customMirror: Mirror { Mirror(self, children: []) }
}

/// Serves one asset to AVFoundation through a custom scheme: forwards the byte ranges it asks
/// for, adds the track's headers, and streams the body back as it arrives.
///
/// The session is ephemeral, without URL cache, cookies or credential storage, so a 401/403 is
/// never replayed and credentials end with the loader. HTTP statuses fail the request at once;
/// connectivity failures retry under `NativeLoadRetryPolicy` from the last byte delivered. All
/// state is confined to `queue`, which is both the resource loader's and the URL session's
/// delegate queue.
///
/// With a `NativeStreamCache` that holds the whole track (the prefetcher wrote it), the bytes come
/// from disk, but only after the server authorizes this loader: a 2-byte request with the
/// track's credentials. A 401/403 fails the load and drops the cached copy, so a revoked track
/// never plays from cache; a server that cannot be reached (or answers anything else) lets the
/// cached copy play, so what is downloaded keeps playing without network. A different or unknown
/// length means other bytes: the copy is dropped and the track streams. The loader never writes the
/// cache.
final class NativeStreamLoader: NSObject, AVAssetResourceLoaderDelegate, URLSessionDataDelegate, @unchecked Sendable {
    static let scheme = "crate-stream"

    let queue = DispatchQueue(label: "app.cratemusic.crate.stream-loader")
    let assetURL: URL

    private let source: NativeStreamSource
    private let retryPolicy: NativeLoadRetryPolicy
    private let onFailure: @Sendable (NativeStreamError) -> Void
    private var session: URLSession?
    private var entries: [ObjectIdentifier: Entry] = [:]
    private var failure: NativeStreamError?
    private var isInvalidated = false
    private let cache: NativeStreamCache?
    private let cacheKey: String
    private var cacheState = CacheState.unchecked
    private var authorizationCheck: URLSessionDataTask?
    private var waitingForCheck: [Entry] = []

    static let defaultAuthorizationCheckTimeout: TimeInterval = 5
    private let authorizationCheckTimeout: TimeInterval
    /// The cached file, opened once when the check passes, so every chunk comes from the same
    /// file even if the entry is replaced meanwhile.
    private var cachedFile: FileHandle?
    static let cacheChunkBytes = 256 * 1024

    private enum CacheState {
        /// The cache has not been looked at yet.
        case unchecked
        /// A cached copy exists and the server is being asked whether this loader may use it.
        case checking(NativeStreamCache.Entry)
        case cached(NativeStreamCache.Entry)
        /// Everything streams from the network.
        case network
    }

    private final class Entry {
        let request: AVAssetResourceLoadingRequest
        var task: URLSessionDataTask?
        var retry: DispatchWorkItem?
        var errorCount = 0
        var skipBytes: Int64 = 0

        init(request: AVAssetResourceLoadingRequest) {
            self.request = request
        }
    }

    init(
        source: NativeStreamSource,
        retryPolicy: NativeLoadRetryPolicy = .standard,
        cache: NativeStreamCache? = nil,
        authorizationCheckTimeout: TimeInterval = NativeStreamLoader.defaultAuthorizationCheckTimeout,
        onFailure: @escaping @Sendable (NativeStreamError) -> Void = { _ in }
    ) {
        self.authorizationCheckTimeout = authorizationCheckTimeout
        self.source = source
        self.retryPolicy = retryPolicy
        self.cache = cache
        cacheKey = NativeStreamCacheKeys.key(for: source.url)
        self.onFailure = onFailure
        assetURL = URL(string: "\(Self.scheme)://stream/\(UUID().uuidString)")!
        super.init()
    }

    /// The last failure that ended a request, read by the deck when its item fails.
    var lastFailure: NativeStreamError? {
        queue.sync { failure }
    }

    func invalidate() {
        queue.async {
            self.isInvalidated = true
            for entry in self.entries.values {
                entry.retry?.cancel()
                entry.task?.cancel()
            }
            self.entries.removeAll()
            self.waitingForCheck.removeAll()
            self.authorizationCheck?.cancel()
            self.authorizationCheck = nil
            try? self.cachedFile?.close()
            self.cachedFile = nil
            self.session?.invalidateAndCancel()
            self.session = nil
        }
    }

    // MARK: - AVAssetResourceLoaderDelegate

    func resourceLoader(
        _ resourceLoader: AVAssetResourceLoader,
        shouldWaitForLoadingOfRequestedResource loadingRequest: AVAssetResourceLoadingRequest
    ) -> Bool {
        guard !isInvalidated, loadingRequest.request.url == assetURL else { return false }
        let entry = Entry(request: loadingRequest)
        entries[ObjectIdentifier(loadingRequest)] = entry
        route(entry)
        return true
    }

    func resourceLoader(_ resourceLoader: AVAssetResourceLoader, didCancel loadingRequest: AVAssetResourceLoadingRequest) {
        guard let entry = entries.removeValue(forKey: ObjectIdentifier(loadingRequest)) else { return }
        entry.retry?.cancel()
        entry.task?.cancel()
    }

    // MARK: - URLSessionDataDelegate

    func urlSession(
        _ session: URLSession,
        dataTask: URLSessionDataTask,
        didReceive response: URLResponse,
        completionHandler: @escaping (URLSession.ResponseDisposition) -> Void
    ) {
        if dataTask === authorizationCheck {
            authorizationChecked(response as? HTTPURLResponse)
            completionHandler(.cancel)
            return
        }
        guard let entry = entry(for: dataTask) else {
            completionHandler(.cancel)
            return
        }
        guard let http = response as? HTTPURLResponse else {
            fail(entry, .transport(URLError.badServerResponse.rawValue))
            completionHandler(.cancel)
            return
        }
        guard http.statusCode == 200 || http.statusCode == 206 else {
            fail(entry, .httpStatus(http.statusCode))
            completionHandler(.cancel)
            return
        }
        if let info = entry.request.contentInformationRequest {
            info.contentType = Self.contentType(mimeType: http.mimeType, url: http.url ?? source.url)
            info.contentLength = Self.totalLength(http) ?? max(0, http.expectedContentLength)
            info.isByteRangeAccessSupported = http.statusCode == 206
                || (http.value(forHTTPHeaderField: "Accept-Ranges")?.lowercased().contains("bytes") ?? false)
        }
        guard let data = entry.request.dataRequest else {
            finish(entry)
            completionHandler(.cancel)
            return
        }
        entry.skipBytes = http.statusCode == 200 ? data.currentOffset : 0
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard let entry = entry(for: dataTask), let dataRequest = entry.request.dataRequest else { return }
        var chunk = data
        if entry.skipBytes > 0 {
            let skipped = min(Int64(chunk.count), entry.skipBytes)
            entry.skipBytes -= skipped
            chunk = chunk.dropFirst(Int(skipped))
            guard !chunk.isEmpty else { return }
        }
        if !dataRequest.requestsAllDataToEndOfResource {
            let end = dataRequest.requestedOffset + Int64(dataRequest.requestedLength)
            let remaining = end - dataRequest.currentOffset
            guard remaining > 0 else { return }
            if Int64(chunk.count) >= remaining {
                dataRequest.respond(with: chunk.prefix(Int(remaining)))
                finish(entry)
                dataTask.cancel()
                return
            }
        }
        dataRequest.respond(with: chunk)
        entry.errorCount = 0
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if task === authorizationCheck {
            authorizationChecked(nil)
            return
        }
        guard let entry = entry(for: task) else { return }
        entry.task = nil
        guard let error else {
            finish(entry)
            return
        }
        let streamError = NativeNetworkErrors.streamError(for: error)
        entry.errorCount += 1
        guard let delay = retryPolicy.retryDelay(errorCount: entry.errorCount, error: streamError) else {
            fail(entry, streamError)
            return
        }
        let retry = DispatchWorkItem { [weak self, weak entry] in
            guard let self, let entry, !self.isInvalidated, self.entries[ObjectIdentifier(entry.request)] === entry else { return }
            entry.retry = nil
            self.start(entry)
        }
        entry.retry = retry
        queue.asyncAfter(deadline: .now() + delay, execute: retry)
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

    // MARK: - Cache

    /// Sends a loading request to the cache or the network, checking the cached copy with the
    /// server first.
    private func route(_ entry: Entry) {
        switch cacheState {
        case .unchecked:
            guard let cached = cache?.entry(forKey: cacheKey) else {
                cacheState = .network
                start(entry)
                return
            }
            cacheState = .checking(cached)
            waitingForCheck.append(entry)
            checkAuthorization()
        case .checking:
            waitingForCheck.append(entry)
        case .cached(let cached):
            serve(entry, from: cached, offset: nil)
        case .network:
            start(entry)
        }
    }

    private func checkAuthorization() {
        var request = URLRequest(url: source.url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: authorizationCheckTimeout)
        for (field, value) in source.headers {
            request.setValue(value, forHTTPHeaderField: field)
        }
        request.setValue("bytes=0-1", forHTTPHeaderField: "Range")
        let task = urlSession().dataTask(with: request)
        authorizationCheck = task
        task.resume()
    }

    /// The server's answer to the check, or nil when it could not be reached.
    private func authorizationChecked(_ response: HTTPURLResponse?) {
        guard case .checking(let cached) = cacheState else { return }
        authorizationCheck?.cancel()
        authorizationCheck = nil
        let waiting = waitingForCheck
        waitingForCheck = []
        let status = response?.statusCode ?? 0
        if status == 401 || status == 403 {
            cache?.remove(cacheKey)
            cacheState = .network
            waiting.forEach { fail($0, .httpStatus(status)) }
            return
        }
        var matches = true
        if let response, (200...299).contains(status) {
            let length = Self.totalLength(response) ?? (status == 200 ? response.expectedContentLength : -1)
            matches = length == cached.length
        }
        guard matches, let file = try? FileHandle(forReadingFrom: cached.fileURL) else {
            cache?.remove(cacheKey)
            cacheState = .network
            waiting.forEach(start)
            return
        }
        cachedFile = file
        cache?.touch(cacheKey)
        cacheState = .cached(cached)
        waiting.forEach { serve($0, from: cached, offset: nil) }
    }

    /// Answers a loading request from the cached file, a chunk per turn of the queue.
    private func serve(_ entry: Entry, from cached: NativeStreamCache.Entry, offset: Int64?) {
        guard !isInvalidated, entries[ObjectIdentifier(entry.request)] === entry, !entry.request.isCancelled, !entry.request.isFinished else {
            entries[ObjectIdentifier(entry.request)] = nil
            return
        }
        if offset == nil, let info = entry.request.contentInformationRequest {
            info.contentType = cached.contentType
            info.contentLength = cached.length
            info.isByteRangeAccessSupported = true
        }
        guard let data = entry.request.dataRequest else {
            finish(entry)
            return
        }
        let position = offset ?? max(data.currentOffset, data.requestedOffset)
        let end = data.requestsAllDataToEndOfResource
            ? cached.length
            : min(cached.length, data.requestedOffset + Int64(data.requestedLength))
        guard position < end else {
            finish(entry)
            return
        }
        let count = Int(min(Int64(Self.cacheChunkBytes), end - position))
        guard let chunk = cachedFile.flatMap({ Self.read($0, offset: position, count: count) }), chunk.count == count else {
            cache?.remove(cacheKey)
            try? cachedFile?.close()
            cachedFile = nil
            cacheState = .network
            start(entry)
            return
        }
        data.respond(with: chunk)
        let next = position + Int64(count)
        guard next < end else {
            finish(entry)
            return
        }
        queue.async { [weak self] in self?.serve(entry, from: cached, offset: next) }
    }

    private static func read(_ handle: FileHandle, offset: Int64, count: Int) -> Data? {
        do {
            try handle.seek(toOffset: UInt64(offset))
            return try handle.read(upToCount: count)
        } catch {
            return nil
        }
    }

    // MARK: - Requests

    private func start(_ entry: Entry) {
        guard !entry.request.isCancelled, !entry.request.isFinished else {
            entries[ObjectIdentifier(entry.request)] = nil
            return
        }
        var request = URLRequest(url: source.url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: 20)
        for (field, value) in source.headers {
            request.setValue(value, forHTTPHeaderField: field)
        }
        request.setValue(Self.range(for: entry.request.dataRequest), forHTTPHeaderField: "Range")
        let task = urlSession().dataTask(with: request)
        entry.task = task
        task.resume()
    }

    private func urlSession() -> URLSession {
        if let session { return session }
        let configuration = Self.sessionConfiguration()
        let delegateQueue = OperationQueue()
        delegateQueue.underlyingQueue = queue
        delegateQueue.maxConcurrentOperationCount = 1
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: delegateQueue)
        self.session = session
        return session
    }

    private func entry(for task: URLSessionTask) -> Entry? {
        entries.values.first { $0.task === task }
    }

    private func finish(_ entry: Entry) {
        entries[ObjectIdentifier(entry.request)] = nil
        entry.task = nil
        guard !entry.request.isCancelled, !entry.request.isFinished else { return }
        entry.request.finishLoading()
    }

    private func fail(_ entry: Entry, _ error: NativeStreamError) {
        entries[ObjectIdentifier(entry.request)] = nil
        entry.task?.cancel()
        entry.task = nil
        guard !entry.request.isCancelled, !entry.request.isFinished else { return }
        failure = error
        entry.request.finishLoading(with: error.nsError)
        onFailure(error)
    }

    // MARK: - Pure helpers

    static func sessionConfiguration() -> URLSessionConfiguration {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.urlCredentialStorage = nil
        return configuration
    }

    static func range(for dataRequest: AVAssetResourceLoadingDataRequest?) -> String {
        guard let dataRequest else { return "bytes=0-1" }
        return range(
            offset: dataRequest.currentOffset,
            requestedOffset: dataRequest.requestedOffset,
            requestedLength: dataRequest.requestedLength,
            toEnd: dataRequest.requestsAllDataToEndOfResource
        )
    }

    static func range(offset: Int64, requestedOffset: Int64, requestedLength: Int, toEnd: Bool) -> String {
        let start = max(offset, requestedOffset)
        guard !toEnd else { return "bytes=\(start)-" }
        return "bytes=\(start)-\(max(start, requestedOffset + Int64(requestedLength) - 1))"
    }

    static func totalLength(_ response: HTTPURLResponse) -> Int64? {
        guard
            let range = response.value(forHTTPHeaderField: "Content-Range"),
            let total = range.split(separator: "/").last
        else { return nil }
        return Int64(total.trimmingCharacters(in: .whitespaces))
    }

    static func contentType(mimeType: String?, url: URL) -> String {
        switch mimeType?.lowercased() {
        case "audio/flac", "audio/x-flac":
            return "org.xiph.flac"
        case "audio/mpeg", "audio/mp3":
            return UTType.mp3.identifier
        case "audio/mp4", "audio/m4a", "audio/x-m4a", "audio/aac", "audio/aacp":
            return UTType.mpeg4Audio.identifier
        case "audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave":
            return UTType.wav.identifier
        case "audio/aiff", "audio/x-aiff":
            return UTType.aiff.identifier
        case let mimeType?:
            if let type = UTType(mimeType: mimeType), type.conforms(to: .audio) {
                return type.identifier
            }
        case nil:
            break
        }
        if let type = UTType(filenameExtension: url.pathExtension), type.conforms(to: .audio) {
            return type.identifier
        }
        return UTType.audio.identifier
    }
}
