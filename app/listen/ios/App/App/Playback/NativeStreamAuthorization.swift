import Foundation

/// Which bearer a stream carries, as Android's `NativeStreamAuthorization.choose`: the session
/// bearer JS sent for the origin while it is valid, and the continuation token once the session
/// is within a minute of expiring or is not a JWT.
enum NativeStreamAuthorization {
    static let sessionExpiryMarginMs: Int64 = 60_000
    private static let bearerPrefix = "Bearer "

    static func choose(session: String?, continuationToken: String?, nowWallMs: Int64) -> String? {
        guard let continuationToken, !continuationToken.isEmpty else { return session }
        if let session, !session.isEmpty, bearerExpiryMs(session) - sessionExpiryMarginMs > nowWallMs {
            return session
        }
        return bearerPrefix + continuationToken
    }

    /// The `exp` of a bearer JWT in milliseconds, or 0 when it is not one.
    static func bearerExpiryMs(_ authorization: String) -> Int64 {
        guard authorization.hasPrefix(bearerPrefix) else { return 0 }
        let parts = authorization.dropFirst(bearerPrefix.count).split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 3, let payload = decodeBase64URL(String(parts[1])) else { return 0 }
        guard let json = try? JSONSerialization.jsonObject(with: payload) as? [String: Any] else { return 0 }
        return NativePayload.int64(json["exp"]) * 1000
    }

    private static func decodeBase64URL(_ value: String) -> Data? {
        var base64 = value.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        while let last = base64.last, last == "=" { base64.removeLast() }
        base64 += String(repeating: "=", count: (4 - base64.count % 4) % 4)
        return Data(base64Encoded: base64)
    }
}
