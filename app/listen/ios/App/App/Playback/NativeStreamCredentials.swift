import Foundation

/// The credentials a stream request may carry, resolved for each request as Android's
/// `ResolvingDataSource` does: the session bearer JS last sent for the request's origin, or the
/// continuation token of that server once the bearer is about to expire
/// (`NativeStreamAuthorization.choose`). The coordinator publishes it on main; stream loaders read
/// it on their own queues. Memory only, never described.
final class NativeStreamCredentials: @unchecked Sendable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    struct Continuation: Equatable, Sendable {
        let origin: String
        let token: String
        let expiresAtMs: Int64
    }

    private let lock = NSLock()
    private let nowWallMs: @Sendable () -> Int64
    private var sessionByOrigin: [String: String] = [:]
    private var continuation: Continuation?

    init(nowWallMs: @escaping @Sendable () -> Int64 = { Int64((Date().timeIntervalSince1970 * 1000).rounded()) }) {
        self.nowWallMs = nowWallMs
    }

    func update(tracks: [NativeTrack], continuation config: NativeContinuationConfig?) {
        var sessions: [String: String] = [:]
        for track in tracks where !track.authorization.isEmpty {
            let origin = NativeTrustedOrigin.of(URL(string: track.url))
            if !origin.isEmpty { sessions[origin] = track.authorization }
        }
        let continuation = config.flatMap { config -> Continuation? in
            let origin = NativeTrustedOrigin.of(URL(string: config.apiBase))
            return origin.isEmpty ? nil : Continuation(origin: origin, token: config.token, expiresAtMs: config.expiresAtMs)
        }
        lock.lock()
        sessionByOrigin = sessions
        self.continuation = continuation
        lock.unlock()
    }

    /// The Authorization for a request to `url` right now, or `fallback` (the track's own) when
    /// nothing is known for its origin. The caller sends it only to a trusted origin.
    func authorization(for url: URL, fallback: String, allowLoopbackHttp: Bool = NativeTrustedOrigin.allowsLoopbackHttp) -> String {
        let origin = NativeTrustedOrigin.of(url, allowLoopbackHttp: allowLoopbackHttp)
        guard !origin.isEmpty else { return "" }
        let now = nowWallMs()
        lock.lock()
        let session = sessionByOrigin[origin]
        let continuation = continuation
        lock.unlock()
        let token = continuation.flatMap { $0.origin == origin && now < $0.expiresAtMs ? $0.token : nil }
        return NativeStreamAuthorization.choose(
            session: session ?? (fallback.isEmpty ? nil : fallback),
            continuationToken: token,
            nowWallMs: now
        ) ?? ""
    }

    var description: String { "NativeStreamCredentials(<redacted>)" }
    var debugDescription: String { description }
    var customMirror: Mirror { Mirror(self, children: []) }
}
