import Foundation
import Network

/// Serves the spike fixtures over loopback HTTP the way Crate serves streams: a bearer token is
/// mandatory and byte ranges answer with 206. Tests can revoke the token and add redirects.
final class SpikeHTTPServer: @unchecked Sendable {
    static let authorization = "Bearer spike-token"

    struct Request {
        let method: String
        let path: String
        let range: String?
        let authorized: Bool
    }

    private let root: URL
    private let listener: NWListener
    private let queue = DispatchQueue(label: "app.cratemusic.spike.http")
    private var log: [Request] = []
    private var isRevoked = false
    private var redirects: [String: (status: String, location: String)] = [:]
    private var extraHeaders: [String: [String: String]] = [:]
    private var behaviors: [String: Behavior] = [:]
    private var hungConnections: [NWConnection] = []
    private var truncated: Set<String> = []

    /// How the server answers one file, for the stream cache tests.
    enum Behavior: Equatable {
        /// Accepts the request and never answers.
        case hang
        /// A full response without `Content-Length`, ended by closing the connection.
        case closeDelimited
        /// Ranges answer `Content-Range: bytes a-b/*`.
        case unknownTotal
        /// The first full response announces the whole length, sends only `bytes` of the body
        /// and closes, as a dropped connection does. Later requests answer normally.
        case truncateOnce(bytes: Int)
        /// Answers normally after `seconds`.
        case delay(seconds: Double)
    }

    init(root: URL) throws {
        self.root = root
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
        listener = try NWListener(using: parameters)
    }

    var port: UInt16 { listener.port?.rawValue ?? 0 }

    var requests: [Request] { queue.sync { log } }

    /// From now on every request answers 401, as after a revoked session.
    func revoke() {
        queue.sync { isRevoked = true }
    }

    func setBehavior(_ name: String, _ behavior: Behavior?) {
        queue.sync { behaviors[name] = behavior }
    }

    /// Adds headers to every successful response for `name`.
    func setHeaders(_ name: String, _ headers: [String: String]) {
        queue.sync { extraHeaders[name] = headers }
    }

    /// Answers `name` with a redirect (302 unless `status` says otherwise) to `location`, before
    /// checking the token.
    func redirect(_ name: String, to location: String, status: String = "302 Found") {
        queue.sync { redirects[name] = (status, location) }
    }

    func start() async throws {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            var resumed = false
            listener.stateUpdateHandler = { state in
                guard !resumed else { return }
                switch state {
                case .ready:
                    resumed = true
                    continuation.resume()
                case .failed(let error):
                    resumed = true
                    continuation.resume(throwing: error)
                default:
                    break
                }
            }
            listener.newConnectionHandler = { [weak self] connection in
                guard let self else { return }
                connection.start(queue: self.queue)
                self.receive(connection, buffer: Data())
            }
            listener.start(queue: queue)
        }
    }

    func stop() {
        listener.cancel()
        queue.sync {
            hungConnections.forEach { $0.cancel() }
            hungConnections.removeAll()
        }
    }

    private func receive(_ connection: NWConnection, buffer: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65_536) { [weak self] data, _, done, error in
            guard let self else { return }
            var buffer = buffer
            if let data { buffer.append(data) }
            if let end = buffer.range(of: Data("\r\n\r\n".utf8)) {
                self.respond(connection, head: String(decoding: buffer[..<end.lowerBound], as: UTF8.self))
            } else if done || error != nil {
                connection.cancel()
            } else {
                self.receive(connection, buffer: buffer)
            }
        }
    }

    private func respond(_ connection: NWConnection, head: String, delayed: Bool = false) {
        let lines = head.components(separatedBy: "\r\n")
        let requestLine = lines.first?.split(separator: " ").map(String.init) ?? []
        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            guard let colon = line.firstIndex(of: ":") else { continue }
            headers[line[..<colon].lowercased()] = line[line.index(after: colon)...]
                .trimmingCharacters(in: .whitespaces)
        }
        guard requestLine.count >= 2 else {
            return send(connection, status: "400 Bad Request")
        }
        let method = requestLine[0]
        let name = String(requestLine[1].dropFirst())
        let authorized = headers["authorization"] == Self.authorization
        if !delayed, case .delay(let seconds)? = behaviors[String(name.split(separator: "?").first ?? "")] {
            queue.asyncAfter(deadline: .now() + seconds) { [weak self] in
                self?.respond(connection, head: head, delayed: true)
            }
            return
        }
        log.append(Request(method: method, path: name, range: headers["range"], authorized: authorized))
        if let redirect = redirects[name] {
            return send(connection, status: redirect.status, headers: ["Location": redirect.location])
        }
        guard authorized, !isRevoked else {
            return send(connection, status: "401 Unauthorized")
        }
        let file = String(name.split(separator: "?").first ?? "")
        guard !file.contains("/"), let data = try? Data(contentsOf: root.appendingPathComponent(file)) else {
            return send(connection, status: "404 Not Found")
        }
        let type = Self.contentType(URL(fileURLWithPath: file).pathExtension)
        let extra = extraHeaders[file] ?? [:]
        let behavior = behaviors[file]
        if behavior == .hang {
            hungConnections.append(connection)
            return
        }
        let body = method == "HEAD"
        if let header = headers["range"], let range = Self.parse(range: header, count: data.count) {
            send(
                connection,
                status: "206 Partial Content",
                headers: extra.merging([
                    "Content-Type": type,
                    "Content-Range": "bytes \(range.lowerBound)-\(range.upperBound)/\(behavior == .unknownTotal ? "*" : String(data.count))",
                ]) { $1 },
                body: body ? Data() : data.subdata(in: range.lowerBound..<(range.upperBound + 1)),
                length: range.count
            )
        } else if case .truncateOnce(let bytes)? = behavior, !body, truncated.insert(file).inserted {
            send(
                connection,
                status: "200 OK",
                headers: extra.merging(["Content-Type": type]) { $1 },
                body: data.prefix(bytes),
                length: data.count
            )
        } else {
            send(
                connection,
                status: "200 OK",
                headers: extra.merging(["Content-Type": type]) { $1 },
                body: body ? Data() : data,
                length: behavior == .closeDelimited ? nil : data.count
            )
        }
    }

    private func send(
        _ connection: NWConnection,
        status: String,
        headers: [String: String] = [:],
        body: Data = Data(),
        length: Int? = 0
    ) {
        var head = "HTTP/1.1 \(status)\r\n" + (length.map { "Content-Length: \($0)\r\n" } ?? "") + "Accept-Ranges: bytes\r\nConnection: close\r\n"
        for (name, value) in headers {
            head += "\(name): \(value)\r\n"
        }
        var payload = Data((head + "\r\n").utf8)
        payload.append(body)
        connection.send(content: payload, completion: .contentProcessed { _ in connection.cancel() })
    }

    static func parse(range header: String, count: Int) -> ClosedRange<Int>? {
        guard header.hasPrefix("bytes="), count > 0 else { return nil }
        let bounds = header.dropFirst(6).split(separator: "-", omittingEmptySubsequences: false)
        guard bounds.count == 2, let lower = Int(bounds[0]), lower < count else { return nil }
        let upper = Int(bounds[1]).map { min($0, count - 1) } ?? count - 1
        return lower <= upper ? lower...upper : nil
    }

    static func contentType(_ fileExtension: String) -> String {
        switch fileExtension {
        case "flac": return "audio/flac"
        case "mp3": return "audio/mpeg"
        case "m4a": return "audio/mp4"
        default: return "application/octet-stream"
        }
    }
}
