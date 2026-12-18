import Foundation

/// Failures of the stream loader. HTTP statuses are the server's final word; connectivity
/// failures (no route, no DNS answer, a dropped or timed-out socket) are worth waiting out.
enum NativeStreamError: Error, Equatable, Sendable {
    case httpStatus(Int)
    case connectivity(Int)
    case transport(Int)
    case missingSource

    static let domain = "app.cratemusic.crate.stream"

    var httpStatus: Int? {
        if case .httpStatus(let status) = self { return status }
        return nil
    }

    var isAuthorizationFailure: Bool {
        httpStatus == 401 || httpStatus == 403
    }

    var nsError: NSError {
        switch self {
        case .httpStatus(let status):
            return NSError(domain: Self.domain, code: status)
        case .connectivity(let code):
            return NSError(domain: NSURLErrorDomain, code: code)
        case .transport(let code):
            return NSError(domain: NSURLErrorDomain, code: code)
        case .missingSource:
            return NSError(domain: Self.domain, code: -1)
        }
    }
}

enum NativeNetworkErrors {
    private static let maxCauseDepth = 16

    private static let connectivityURLCodes: Set<Int> = [
        URLError.notConnectedToInternet.rawValue,
        URLError.networkConnectionLost.rawValue,
        URLError.timedOut.rawValue,
        URLError.cannotFindHost.rawValue,
        URLError.cannotConnectToHost.rawValue,
        URLError.dnsLookupFailed.rawValue,
        URLError.dataNotAllowed.rawValue,
        URLError.internationalRoamingOff.rawValue,
        URLError.callIsActive.rawValue,
    ]

    private static let connectivityPOSIXCodes: Set<Int> = [
        Int(ENETDOWN), Int(ENETUNREACH), Int(ENETRESET), Int(ECONNABORTED), Int(ECONNRESET),
        Int(ENOTCONN), Int(ETIMEDOUT), Int(ECONNREFUSED), Int(EHOSTDOWN), Int(EHOSTUNREACH), Int(EPIPE),
    ]

    static func isConnectivityFailure(_ error: Error?) -> Bool {
        var current = error.map { $0 as NSError }
        var depth = 0
        while let error = current, depth < maxCauseDepth {
            if error.domain == NativeStreamError.domain { return false }
            if isURLDomain(error.domain) {
                if connectivityURLCodes.contains(error.code) { return true }
            } else if error.domain == NSPOSIXErrorDomain, connectivityPOSIXCodes.contains(error.code) {
                return true
            }
            current = error.userInfo[NSUnderlyingErrorKey] as? NSError
            depth += 1
        }
        return false
    }

    static func streamError(for error: Error) -> NativeStreamError {
        let nsError = error as NSError
        if isConnectivityFailure(nsError) { return .connectivity(nsError.code) }
        return .transport(nsError.code)
    }

    private static func isURLDomain(_ domain: String) -> Bool {
        domain == NSURLErrorDomain || domain == (kCFErrorDomainCFNetwork as String)
    }
}

/// When to re-prepare the active deck after it failed because the network was gone.
/// Armed by a connectivity error, it allows one attempt per interval for a window that runs
/// from the first failure; a failed attempt re-arms it without extending the window.
struct NativeNetworkRecoveryPolicy {
    private let windowMs: Int64
    private let minIntervalMs: Int64
    private var armedAtMs: Int64 = -1
    private var lastAttemptMs: Int64 = -1

    init(windowMs: Int64, minIntervalMs: Int64) {
        self.windowMs = max(0, windowMs)
        self.minIntervalMs = max(0, minIntervalMs)
    }

    var isArmed: Bool { armedAtMs >= 0 }

    mutating func arm(nowMs: Int64) {
        if armedAtMs < 0 { armedAtMs = nowMs }
    }

    func isExpired(nowMs: Int64) -> Bool {
        isArmed && nowMs - armedAtMs > windowMs
    }

    func shouldAttempt(nowMs: Int64) -> Bool {
        isArmed && !isExpired(nowMs: nowMs) && delayUntilNextAttemptMs(nowMs: nowMs) == 0
    }

    func delayUntilNextAttemptMs(nowMs: Int64) -> Int64 {
        guard lastAttemptMs >= 0 else { return 0 }
        return max(0, lastAttemptMs + minIntervalMs - nowMs)
    }

    mutating func markAttempt(nowMs: Int64) {
        lastAttemptMs = nowMs
    }

    mutating func disarm() {
        armedAtMs = -1
        lastAttemptMs = -1
    }
}

/// Keeps a stream request alive through a short outage: connectivity failures retry with a
/// growing delay capped at 5 s (about 190 s in all) while the deck shows buffering. Any other
/// failure, including every HTTP status, surfaces at once.
struct NativeLoadRetryPolicy: Sendable {
    static let standard = NativeLoadRetryPolicy(maxConnectivityRetries: 40, stepSeconds: 1, maxDelaySeconds: 5)
    static let none = NativeLoadRetryPolicy(maxConnectivityRetries: 0, stepSeconds: 0, maxDelaySeconds: 0)

    let maxConnectivityRetries: Int
    let stepSeconds: TimeInterval
    let maxDelaySeconds: TimeInterval

    func retryDelay(errorCount: Int, error: NativeStreamError) -> TimeInterval? {
        guard case .connectivity = error, errorCount <= maxConnectivityRetries else { return nil }
        return min(Double(errorCount) * stepSeconds, maxDelaySeconds)
    }
}
