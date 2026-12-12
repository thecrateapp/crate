import Foundation

/// The origin rule for every credential the native player sends, as Android's
/// `NativeTrustedOrigin`: https, or http to a loopback host in debug builds. A URL with user info
/// has no origin.
enum NativeTrustedOrigin {
    static var allowsLoopbackHttp: Bool {
        #if DEBUG
        true
        #else
        false
        #endif
    }

    /// `scheme://host[:port]`, or "" when credentials must not be sent to `url`.
    static func of(_ url: URL?, allowLoopbackHttp: Bool = allowsLoopbackHttp) -> String {
        guard
            let url,
            let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
            let host = components.host, !host.isEmpty,
            components.user == nil, components.password == nil
        else { return "" }
        let authority = components.port.map { "\(host):\($0)" } ?? host
        switch components.scheme?.lowercased() {
        case "https":
            return "https://\(authority)"
        case "http" where allowLoopbackHttp && isLoopbackHost(host):
            return "http://\(authority)"
        default:
            return ""
        }
    }

    static func isTrusted(_ url: URL?, allowLoopbackHttp: Bool = allowsLoopbackHttp) -> Bool {
        !of(url, allowLoopbackHttp: allowLoopbackHttp).isEmpty
    }

    /// The Authorization of `original` follows a redirect only to the same trusted origin, and
    /// is dropped for any other. URLSession strips it on every redirect, the same-origin 307 of
    /// `/api/catalog/tracks/{id}/stream` included, so it is restored here.
    static func redirect(
        _ request: URLRequest,
        from original: URLRequest,
        allowLoopbackHttp: Bool = allowsLoopbackHttp
    ) -> URLRequest {
        var next = request
        guard
            let target = request.url,
            let source = original.url,
            isSameOrigin(target, source),
            isTrusted(target, allowLoopbackHttp: allowLoopbackHttp),
            let authorization = original.value(forHTTPHeaderField: "Authorization")
        else {
            next.setValue(nil, forHTTPHeaderField: "Authorization")
            return next
        }
        next.setValue(authorization, forHTTPHeaderField: "Authorization")
        return next
    }

    private static func isSameOrigin(_ lhs: URL, _ rhs: URL) -> Bool {
        lhs.scheme?.lowercased() == rhs.scheme?.lowercased()
            && lhs.host?.lowercased() == rhs.host?.lowercased()
            && lhs.port == rhs.port
    }

    private static func isLoopbackHost(_ host: String) -> Bool {
        host.caseInsensitiveCompare("localhost") == .orderedSame || host == "127.0.0.1"
    }
}
