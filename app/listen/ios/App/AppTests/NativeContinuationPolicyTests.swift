@testable import App
import XCTest

/// Port of Android's `NativeContinuationPolicyTest`, one test per JUnit case.
final class NativeContinuationPolicyTests: XCTestCase {
    private var policy = NativeContinuationPolicy()

    private func background(_ currentIndex: Int, _ queueSize: Int, _ plannedAhead: Int, _ nowMs: Int64) -> NativeContinuationPolicy.Window? {
        policy.nextRequest(
            foreground: false, configured: true, mixEnabled: true,
            currentIndex: currentIndex, queueSize: queueSize, plannedEdgesAhead: plannedAhead, nowMs: nowMs
        )
    }

    private func refill(_ currentIndex: Int, _ queueSize: Int, _ nowMs: Int64, foreground: Bool = false) -> Bool {
        policy.nextRefill(foreground: foreground, configured: true, currentIndex: currentIndex, queueSize: queueSize, nowMs: nowMs)
    }

    func testNeverRequestsWhileTheAppIsInTheForeground() {
        XCTAssertNil(policy.nextRequest(
            foreground: true, configured: true, mixEnabled: true,
            currentIndex: 10, queueSize: 50, plannedEdgesAhead: 0, nowMs: 0
        ))
    }

    func testNeedsAUsableTokenAndSmartMixEnabled() {
        XCTAssertNil(policy.nextRequest(
            foreground: false, configured: false, mixEnabled: true,
            currentIndex: 10, queueSize: 50, plannedEdgesAhead: 0, nowMs: 0
        ))
        XCTAssertNil(policy.nextRequest(
            foreground: false, configured: true, mixEnabled: false,
            currentIndex: 10, queueSize: 50, plannedEdgesAhead: 0, nowMs: 0
        ))
    }

    func testRequestsUpToThirtyTwoEdgesWhenServerPlansRunOut() {
        let window = background(10, 50, 2, 0)
        XCTAssertEqual(window, .init(fromIndex: 10, edgeCount: NativeContinuationPolicy.maxEdges))
    }

    func testStaysQuietWhileEnoughServerPlansAreAhead() {
        XCTAssertNil(background(10, 50, NativeContinuationPolicy.minPlannedEdges, 0))
    }

    func testCoversTheShortTailOfTheQueueWithoutRepeating() {
        XCTAssertEqual(background(47, 50, 1, 0)?.edgeCount, 2)
        policy.onSuccess()
        XCTAssertNil(background(48, 50, 1, 0))
        XCTAssertNil(background(49, 50, 0, 0))
    }

    func testKeepsASingleRequestInFlight() {
        XCTAssertNotNil(background(10, 50, 0, 0))
        XCTAssertNil(background(11, 50, 0, 0))
        policy.onSuccess()
        XCTAssertNotNil(background(11, 50, 0, 0))
    }

    func testBacksOffAfterFailures() {
        _ = background(10, 50, 0, 1000)
        policy.onFailure(nowMs: 1000)
        XCTAssertNil(background(10, 50, 0, 10_999))
        XCTAssertNotNil(background(10, 50, 0, 11_000))

        policy.onFailure(nowMs: 11_000)
        XCTAssertNil(background(10, 50, 0, 40_999))
        XCTAssertNotNil(background(10, 50, 0, 41_000))
    }

    func testAnUnauthorizedAnswerStopsUntilANewTokenArrives() {
        _ = background(10, 50, 0, 0)
        policy.onUnauthorized()
        XCTAssertNil(background(11, 50, 0, 600_000))
        policy.reset()
        XCTAssertNotNil(background(11, 50, 0, 600_000))
    }

    func testRefillsInTheBackgroundWhenThreeOrFewerTracksRemain() {
        XCTAssertFalse(refill(47, 50, 0, foreground: true))
        XCTAssertFalse(refill(45, 50, 0))
        XCTAssertTrue(refill(46, 50, 0))
        XCTAssertFalse(refill(46, 50, 0))
    }

    func testStopsRefillingOnceTheSourceIsExhausted() {
        XCTAssertTrue(refill(48, 50, 0))
        policy.onExhausted()
        XCTAssertFalse(refill(49, 50, 600_000))
        policy.reset()
        XCTAssertTrue(refill(49, 50, 600_000))
    }

    func testExposesTheRetryDeadlineWithoutAnotherTrackEvent() {
        XCTAssertTrue(refill(49, 50, 1000))
        policy.onFailure(nowMs: 1000)
        XCTAssertEqual(policy.retryDelayMs(nowMs: 1000), 10_000)
        XCTAssertEqual(policy.retryDelayMs(nowMs: 10_999), 1)
        XCTAssertEqual(policy.retryDelayMs(nowMs: 11_000), 0)
        XCTAssertTrue(refill(49, 50, 11_000))
        policy.onSuccess()
        XCTAssertEqual(policy.retryDelayMs(nowMs: 11_000), -1)
    }

    func testResettingTheConfigurationRejectsResultsFromThePreviousGeneration() {
        XCTAssertTrue(refill(49, 50, 0))
        let generation = policy.generation
        XCTAssertTrue(policy.acceptsResult(generation))
        policy.reset()
        XCTAssertFalse(policy.acceptsResult(generation))
        XCTAssertTrue(refill(49, 50, 0))
        XCTAssertTrue(policy.acceptsResult(policy.generation))
    }

    func testExhaustedRefillStaysTerminalAcrossForegroundUntilAConfigurationReset() {
        XCTAssertTrue(refill(49, 50, 0))
        policy.onExhausted()
        XCTAssertTrue(policy.isTerminal)
        policy.invalidateInFlight()
        XCTAssertTrue(policy.isTerminal)
        XCTAssertFalse(refill(49, 50, 600_000))
        policy.reset()
        XCTAssertFalse(policy.isTerminal)
        XCTAssertTrue(refill(49, 50, 600_000))
    }

    func testUnauthorizedRefillStaysTerminalAcrossForegroundUntilNewAuthorization() {
        XCTAssertTrue(refill(49, 50, 0))
        policy.onUnauthorized()
        XCTAssertTrue(policy.isTerminal)
        policy.invalidateInFlight()
        XCTAssertTrue(policy.isTerminal)
        XCTAssertFalse(refill(49, 50, 600_000))
        policy.reset()
        XCTAssertFalse(policy.isTerminal)
        XCTAssertTrue(refill(49, 50, 600_000))
    }

    func testForegroundInvalidationRejectsOldResultsButAllowsTheNewGeneration() {
        XCTAssertTrue(refill(49, 50, 1000))
        let previous = policy.generation
        XCTAssertTrue(policy.acceptsResult(previous))
        policy.invalidateInFlight()
        XCTAssertEqual(policy.generation, previous + 1)
        XCTAssertFalse(policy.acceptsResult(previous))
        XCTAssertTrue(refill(49, 50, 1000))
        XCTAssertTrue(policy.acceptsResult(policy.generation))
    }

    func testForegroundPreservesBothRetryDeadlineAndConsecutiveFailureCount() {
        XCTAssertTrue(refill(49, 50, 1000))
        policy.onFailure(nowMs: 1000)
        policy.invalidateInFlight()
        policy.invalidateInFlight()
        XCTAssertEqual(policy.retryDelayMs(nowMs: 1000), 10_000)
        XCTAssertFalse(refill(49, 50, 10_999))
        XCTAssertTrue(refill(49, 50, 11_000))
        policy.onFailure(nowMs: 11_000)
        policy.invalidateInFlight()
        XCTAssertEqual(policy.retryDelayMs(nowMs: 11_000), 30_000)
        XCTAssertFalse(refill(49, 50, 40_999))
        XCTAssertTrue(refill(49, 50, 41_000))
    }

    func testEndedDeadlineIsInactiveUntilPlaybackActuallyEnds() {
        XCTAssertFalse(policy.endedDeadlineExpired(nowMs: 0))
        XCTAssertFalse(policy.endedDeadlineExpired(nowMs: 600_000))
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 0), -1)
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 600_000), -1)
    }

    func testEndedPlaybackExpiresAtSixtySecondsEvenWhenMonotonicClockStartsAtZero() {
        policy.onPlaybackEnded(nowMs: 0)
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 0), 60_000)
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 59_999), 1)
        XCTAssertFalse(policy.endedDeadlineExpired(nowMs: 59_999))
        XCTAssertTrue(policy.endedDeadlineExpired(nowMs: 60_000))
        XCTAssertTrue(policy.endedDeadlineExpired(nowMs: 600_000))
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 60_000), 0)
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 600_000), 0)
    }

    func testRepeatedEndedNotificationsAndForegroundDoNotRenewTheFocusDeadline() {
        policy.onPlaybackEnded(nowMs: 1000)
        policy.onPlaybackEnded(nowMs: 20_000)
        policy.invalidateInFlight()
        policy.onPlaybackEnded(nowMs: 50_000)
        policy.invalidateInFlight()
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 50_000), 11_000)
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 60_999), 1)
        XCTAssertFalse(policy.endedDeadlineExpired(nowMs: 60_999))
        XCTAssertTrue(policy.endedDeadlineExpired(nowMs: 61_000))
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 61_000), 0)
    }

    func testInvalidatingAnExpiredEndedWaitRejectsTheOldRefillAndKeepsItsDeadlineExpired() {
        XCTAssertTrue(refill(49, 50, 1000))
        let generation = policy.generation
        policy.onPlaybackEnded(nowMs: 1000)
        XCTAssertTrue(policy.acceptsResult(generation))
        XCTAssertTrue(policy.endedDeadlineExpired(nowMs: 61_000))
        policy.invalidateInFlight()
        XCTAssertFalse(policy.acceptsResult(generation))
        XCTAssertEqual(policy.generation, generation + 1)
        XCTAssertTrue(policy.endedDeadlineExpired(nowMs: 61_000))
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 61_000), 0)
    }

    func testClearingTheDeadlineAllowsANewEndedWaitAfterPlaybackResumes() {
        policy.onPlaybackEnded(nowMs: 1000)
        policy.clearEndedDeadline()
        XCTAssertFalse(policy.endedDeadlineExpired(nowMs: 100_000))
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 100_000), -1)
        policy.onPlaybackEnded(nowMs: 100_000)
        XCTAssertFalse(policy.endedDeadlineExpired(nowMs: 159_999))
        XCTAssertTrue(policy.endedDeadlineExpired(nowMs: 160_000))
    }

    func testResettingQueueOrAuthorizationClearsTerminalBackoffAndEndedDeadline() {
        XCTAssertTrue(refill(49, 50, 1000))
        policy.onFailure(nowMs: 1000)
        policy.onPlaybackEnded(nowMs: 1000)
        policy.onUnauthorized()
        policy.reset()
        XCTAssertFalse(policy.isTerminal)
        XCTAssertEqual(policy.retryDelayMs(nowMs: 1000), -1)
        XCTAssertFalse(policy.endedDeadlineExpired(nowMs: 600_000))
        XCTAssertEqual(policy.remainingEndedWaitMs(nowMs: 600_000), -1)
        XCTAssertTrue(refill(49, 50, 1000))
    }
}
