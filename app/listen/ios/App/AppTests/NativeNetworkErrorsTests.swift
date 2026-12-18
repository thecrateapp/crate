import XCTest
@testable import App

final class NativeNetworkErrorsTests: XCTestCase {
    func testLostNetworkFailuresAreConnectivity() {
        for code in [URLError.notConnectedToInternet, .networkConnectionLost, .timedOut, .cannotFindHost, .dnsLookupFailed] {
            XCTAssertTrue(NativeNetworkErrors.isConnectivityFailure(URLError(code)), "\(code)")
        }
        XCTAssertTrue(NativeNetworkErrors.isConnectivityFailure(NSError(domain: NSPOSIXErrorDomain, code: Int(ECONNRESET))))
    }

    func testServerAnswersAndOtherFailuresAreNot() {
        XCTAssertFalse(NativeNetworkErrors.isConnectivityFailure(nil))
        XCTAssertFalse(NativeNetworkErrors.isConnectivityFailure(URLError(.badServerResponse)))
        XCTAssertFalse(NativeNetworkErrors.isConnectivityFailure(NativeStreamError.httpStatus(503).nsError))
        XCTAssertFalse(NativeNetworkErrors.isConnectivityFailure(NSError(domain: "AVFoundationErrorDomain", code: -11828)))
    }

    func testFindsConnectivityInsideWrappedErrors() {
        let wrapped = NSError(
            domain: "AVFoundationErrorDomain",
            code: -11800,
            userInfo: [NSUnderlyingErrorKey: NSError(domain: "CoreMediaErrorDomain", code: -12938, userInfo: [
                NSUnderlyingErrorKey: URLError(.notConnectedToInternet) as NSError,
            ])]
        )
        XCTAssertTrue(NativeNetworkErrors.isConnectivityFailure(wrapped))

        let status = NSError(domain: "AVFoundationErrorDomain", code: -11800, userInfo: [
            NSUnderlyingErrorKey: NativeStreamError.httpStatus(401).nsError,
        ])
        XCTAssertFalse(NativeNetworkErrors.isConnectivityFailure(status))
    }

    func testStreamErrorsReportAuthorizationFailures() {
        XCTAssertTrue(NativeStreamError.httpStatus(401).isAuthorizationFailure)
        XCTAssertTrue(NativeStreamError.httpStatus(403).isAuthorizationFailure)
        XCTAssertFalse(NativeStreamError.httpStatus(404).isAuthorizationFailure)
        XCTAssertEqual(NativeNetworkErrors.streamError(for: URLError(.timedOut)), .connectivity(URLError.timedOut.rawValue))
        XCTAssertEqual(NativeNetworkErrors.streamError(for: URLError(.badURL)), .transport(URLError.badURL.rawValue))
    }

    func testLoadRetriesOnlyConnectivityWithAGrowingCappedDelay() {
        let policy = NativeLoadRetryPolicy.standard
        XCTAssertEqual(policy.retryDelay(errorCount: 1, error: .connectivity(-1009)), 1)
        XCTAssertEqual(policy.retryDelay(errorCount: 3, error: .connectivity(-1009)), 3)
        XCTAssertEqual(policy.retryDelay(errorCount: 9, error: .connectivity(-1009)), 5)
        XCTAssertNil(policy.retryDelay(errorCount: 41, error: .connectivity(-1009)))
        XCTAssertNil(policy.retryDelay(errorCount: 1, error: .httpStatus(401)))
        XCTAssertNil(policy.retryDelay(errorCount: 1, error: .transport(-1)))
    }

    // MARK: - NativeNetworkRecoveryPolicyTest

    private func policy() -> NativeNetworkRecoveryPolicy {
        NativeNetworkRecoveryPolicy(windowMs: 60_000, minIntervalMs: 5000)
    }

    func testIsIdleUntilANetworkFailureArmsIt() {
        let policy = policy()
        XCTAssertFalse(policy.isArmed)
        XCTAssertFalse(policy.shouldAttempt(nowMs: 0))
    }

    func testAttemptsAtMostOncePerInterval() {
        var policy = policy()
        policy.arm(nowMs: 1000)

        XCTAssertTrue(policy.shouldAttempt(nowMs: 1000))
        policy.markAttempt(nowMs: 1000)
        XCTAssertFalse(policy.shouldAttempt(nowMs: 3000))
        XCTAssertEqual(policy.delayUntilNextAttemptMs(nowMs: 3000), 3000)
        XCTAssertTrue(policy.shouldAttempt(nowMs: 6000))
    }

    func testTheWindowRunsFromTheFirstFailure() {
        var policy = policy()
        policy.arm(nowMs: 0)
        policy.markAttempt(nowMs: 0)
        policy.arm(nowMs: 50_000)

        XCTAssertTrue(policy.shouldAttempt(nowMs: 60_000))
        XCTAssertTrue(policy.isExpired(nowMs: 60_001))
        XCTAssertFalse(policy.shouldAttempt(nowMs: 60_001))
    }

    func testDisarmingForgetsEverything() {
        var policy = policy()
        policy.arm(nowMs: 0)
        policy.markAttempt(nowMs: 0)

        policy.disarm()

        XCTAssertFalse(policy.isArmed)
        policy.arm(nowMs: 100_000)
        XCTAssertTrue(policy.shouldAttempt(nowMs: 100_000))
        XCTAssertFalse(policy.isExpired(nowMs: 150_000))
    }
}
