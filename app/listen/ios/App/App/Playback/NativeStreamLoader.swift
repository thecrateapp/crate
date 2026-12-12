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
/// Nothing is cached or persisted: an ephemeral session without URL cache, cookies or credential
/// storage, so a 401/403 is never replayed and credentials end with the loader. HTTP statuses
/// fail the request at once; connectivity failures retry under `NativeLoadRetryPolicy` from the
/// last byte delivered. All state is confined to `queue`, which is both the resource loader's
/// and the URL session's delegate queue.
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
        onFailure: @escaping @Sendable (NativeStreamError) -> Void = { _ in }
    ) {
        self.source = source
        self.retryPolicy = retryPolicy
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
        start(entry)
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
