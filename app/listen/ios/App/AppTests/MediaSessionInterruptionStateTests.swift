import XCTest
@testable import App

final class MediaSessionInterruptionStateTests: XCTestCase {
    func testPlaybackInterruptedWhileActiveResumesOnce() {
        var state = MediaSessionInterruptionState()
        state.begin(wasPlaying: true)

        XCTAssertTrue(state.end(systemAllowsResume: true))
        XCTAssertFalse(state.end(systemAllowsResume: true))
    }

    func testAnExplicitStopDuringTheInterruptionCancelsTheResume() {
        var state = MediaSessionInterruptionState()
        state.begin(wasPlaying: true)
        state.stop()

        XCTAssertFalse(state.end(systemAllowsResume: true))
    }

    func testPlaybackPausedBeforeTheInterruptionStaysPaused() {
        var state = MediaSessionInterruptionState()
        state.begin(wasPlaying: false)

        XCTAssertFalse(state.end(systemAllowsResume: true))
    }

    func testTheSystemResumePolicyIsAuthoritative() {
        var state = MediaSessionInterruptionState()
        state.begin(wasPlaying: true)

        XCTAssertFalse(state.end(systemAllowsResume: false))
    }

    func testAnExplicitPauseDuringTheInterruptionCancelsTheResume() {
        var state = MediaSessionInterruptionState()
        state.begin(wasPlaying: true)
        state.pause()

        XCTAssertFalse(state.end(systemAllowsResume: true))
    }
}

final class MediaSessionActivationStateTests: XCTestCase {
    func testPlayingActivatesOnce() {
        var activation = AudioSessionActivationState()

        XCTAssertTrue(activation.activate(forPlayback: true))
        XCTAssertFalse(activation.activate(forPlayback: true))
    }

    func testAPausedUpdateNeverActivates() {
        var activation = AudioSessionActivationState()

        XCTAssertFalse(activation.activate(forPlayback: false))
        XCTAssertFalse(activation.isActive)
    }

    func testUpdatesDuringAnInterruptionDoNotActivate() {
        var activation = AudioSessionActivationState()
        _ = activation.activate(forPlayback: true)
        activation.interrupted(wasPlaying: true)

        XCTAssertFalse(activation.activate(forPlayback: true), "a late playing update")
        XCTAssertFalse(activation.activate(forPlayback: false), "JS handled the pause")
        XCTAssertFalse(activation.activate(forPlayback: false))
        XCTAssertFalse(activation.isActive)
        XCTAssertTrue(activation.isInterrupted)
    }

    func testAUserResumeAfterJsPausedActivatesWithoutEnded() {
        var activation = AudioSessionActivationState()
        _ = activation.activate(forPlayback: true)
        activation.interrupted(wasPlaying: true)
        _ = activation.activate(forPlayback: false)

        XCTAssertTrue(activation.activate(forPlayback: true))
        XCTAssertFalse(activation.isInterrupted)
    }

    func testTheSystemResumeActivatesAndClearsTheInterruption() {
        var activation = AudioSessionActivationState()
        _ = activation.activate(forPlayback: true)
        activation.interrupted(wasPlaying: true)

        XCTAssertTrue(activation.resumeAfterInterruption())
        XCTAssertFalse(activation.isInterrupted)
        XCTAssertFalse(activation.activate(forPlayback: true))
    }

    func testAnEndWithoutResumeWaitsForTheUser() {
        var activation = AudioSessionActivationState()
        _ = activation.activate(forPlayback: true)
        activation.interrupted(wasPlaying: true)
        activation.interruptionEnded()

        XCTAssertTrue(activation.activate(forPlayback: true))
    }

    func testInterruptedWhilePausedLetsTheUserResumeWithoutEnded() {
        var activation = AudioSessionActivationState()
        activation.interrupted(wasPlaying: false)

        XCTAssertTrue(activation.activate(forPlayback: true))
        XCTAssertFalse(activation.isInterrupted)
    }

    func testAnExplicitPauseDuringTheInterruptionLetsTheUserResume() {
        var activation = AudioSessionActivationState()
        _ = activation.activate(forPlayback: true)
        activation.interrupted(wasPlaying: true)
        activation.pausedByApp()

        XCTAssertTrue(activation.activate(forPlayback: true))
    }

    func testDeactivationIsIdempotent() {
        var activation = AudioSessionActivationState()
        _ = activation.activate(forPlayback: true)

        XCTAssertTrue(activation.deactivate())
        XCTAssertFalse(activation.deactivate())
    }

    func testAFailedActivationCanBeRetried() {
        var activation = AudioSessionActivationState()
        _ = activation.activate(forPlayback: true)
        activation.activationFailed()

        XCTAssertTrue(activation.activate(forPlayback: true))
    }
}
