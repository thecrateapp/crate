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

    /// A redirect to another origin drops the Authorization header.
    static func redirect(_ request: URLRequest, from original: URL) -> URLRequest {
        guard let target = request.url, !isSameOrigin(target, original) else { return request }
        var stripped = request
        stripped.setValue(nil, forHTTPHeaderField: "Authorization")
        return stripped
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
