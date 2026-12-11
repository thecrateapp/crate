import XCTest
@testable import App

final class MediaSessionInterruptionStateTests: XCTestCase {
    func testPlaybackInterruptedWhileActiveResumesOnce() {
        var state = CrateMediaSessionInterruptionState()
        state.begin(wasPlaying: true)

        XCTAssertTrue(state.end(systemAllowsResume: true))
        XCTAssertFalse(state.end(systemAllowsResume: true))
    }

    func testAnExplicitStopDuringTheInterruptionCancelsTheResume() {
        var state = CrateMediaSessionInterruptionState()
        state.begin(wasPlaying: true)
        state.stop()

        XCTAssertFalse(state.end(systemAllowsResume: true))
    }

    func testPlaybackPausedBeforeTheInterruptionStaysPaused() {
        var state = CrateMediaSessionInterruptionState()
        state.begin(wasPlaying: false)

        XCTAssertFalse(state.end(systemAllowsResume: true))
    }

    func testTheSystemResumePolicyIsAuthoritative() {
        var state = CrateMediaSessionInterruptionState()
        state.begin(wasPlaying: true)

        XCTAssertFalse(state.end(systemAllowsResume: false))
    }

    func testAnExplicitPauseDuringTheInterruptionCancelsTheResume() {
        var state = CrateMediaSessionInterruptionState()
        state.begin(wasPlaying: true)
        state.pause()

        XCTAssertFalse(state.end(systemAllowsResume: true))
    }

    func testActivationIsIdempotent() {
        var activation = CrateMediaSessionActivationState()

        XCTAssertTrue(activation.activate())
        XCTAssertFalse(activation.activate())
    }

    func testAnInterruptedSessionCanBeActivatedAgain() {
        var activation = CrateMediaSessionActivationState()
        _ = activation.activate()
        activation.interrupted()

        XCTAssertTrue(activation.activate())
    }

    func testDeactivationIsIdempotent() {
        var activation = CrateMediaSessionActivationState()
        _ = activation.activate()

        XCTAssertTrue(activation.deactivate())
        XCTAssertFalse(activation.deactivate())
    }
}
