import AVFoundation
import Foundation

/// Resolves `crate-spike://` assets over HTTP, adding the bearer token and forwarding the byte
/// ranges AVFoundation asks for.
final class SpikeResourceLoader: NSObject, AVAssetResourceLoaderDelegate, @unchecked Sendable {
    static let scheme = "crate-spike"

    let queue = DispatchQueue(label: "app.cratemusic.spike.loader")
    private let session = URLSession(configuration: .ephemeral)
    private var tasks: [ObjectIdentifier: URLSessionDataTask] = [:]
    private(set) var failures: [String] = []

    func assetURL(port: UInt16, name: String) -> URL {
        URL(string: "\(Self.scheme)://127.0.0.1:\(port)/\(name)")!
    }

    func resourceLoader(
        _ resourceLoader: AVAssetResourceLoader,
        shouldWaitForLoadingOfRequestedResource loadingRequest: AVAssetResourceLoadingRequest
    ) -> Bool {
        guard let url = loadingRequest.request.url, url.scheme == Self.scheme,
              var components = URLComponents(url: url, resolvingAgainstBaseURL: false)
        else { return false }
        components.scheme = "http"
        var request = URLRequest(url: components.url!)
        request.setValue(SpikeHTTPServer.authorization, forHTTPHeaderField: "Authorization")
        if let data = loadingRequest.dataRequest {
            let start = data.requestedOffset
            let range = data.requestsAllDataToEndOfResource
                ? "bytes=\(start)-"
                : "bytes=\(start)-\(start + Int64(data.requestedLength) - 1)"
            request.setValue(range, forHTTPHeaderField: "Range")
        } else {
            request.setValue("bytes=0-1", forHTTPHeaderField: "Range")
        }
        let key = ObjectIdentifier(loadingRequest)
        let task = session.dataTask(with: request) { [weak self] body, response, error in
            self?.queue.async {
                self?.tasks[key] = nil
                self?.complete(loadingRequest, body: body, response: response, error: error)
            }
        }
        tasks[key] = task
        task.resume()
        return true
    }

    func resourceLoader(_ resourceLoader: AVAssetResourceLoader, didCancel loadingRequest: AVAssetResourceLoadingRequest) {
        tasks.removeValue(forKey: ObjectIdentifier(loadingRequest))?.cancel()
    }

    private func complete(_ request: AVAssetResourceLoadingRequest, body: Data?, response: URLResponse?, error: Error?) {
        guard !request.isCancelled, !request.isFinished else { return }
        if let error {
            failures.append(error.localizedDescription)
            request.finishLoading(with: error)
            return
        }
        guard let http = response as? HTTPURLResponse, [200, 206].contains(http.statusCode) else {
            let status = (response as? HTTPURLResponse)?.statusCode ?? -1
            failures.append("HTTP \(status)")
            request.finishLoading(with: URLError(.userAuthenticationRequired))
            return
        }
        if let info = request.contentInformationRequest {
            info.contentType = Self.uniformType(http.url?.pathExtension ?? "")
            info.isByteRangeAccessSupported = true
            info.contentLength = Self.totalLength(http) ?? http.expectedContentLength
        }
        if let body, let data = request.dataRequest {
            data.respond(with: body)
        }
        request.finishLoading()
    }

    static func totalLength(_ response: HTTPURLResponse) -> Int64? {
        guard let range = response.value(forHTTPHeaderField: "Content-Range"),
              let total = range.split(separator: "/").last
        else { return nil }
        return Int64(total)
    }

    static func uniformType(_ fileExtension: String) -> String {
        switch fileExtension {
        case "flac": return "org.xiph.flac"
        case "mp3": return "public.mp3"
        case "m4a": return "com.apple.m4a-audio"
        default: return "public.audio"
        }
    }
}
