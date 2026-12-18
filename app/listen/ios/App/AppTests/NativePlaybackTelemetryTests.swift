import XCTest
@testable import App

@MainActor
final class NativePlaybackTelemetryTests: XCTestCase {
    func testTelemetryBufferIsBoundedAndCoalescesPositionEvents() {
        let telemetry = NativePlaybackTelemetry(maxBufferedEvents: 3)

        telemetry.emit("positionChanged", payload: [:])
        telemetry.emit("positionChanged", payload: [:])
        telemetry.emit("stateChanged", payload: [:])
        telemetry.emit("bufferingChanged", payload: [:])
        telemetry.emit("trackChanged", payload: [:])

        XCTAssertEqual(telemetry.bufferedEventCount, 3)
        XCTAssertEqual(telemetry.bufferedEventNames[2], "trackChanged")
    }

    func testTelemetryBufferDropsOldCheckpointsBeforeTrackChanges() {
        let telemetry = NativePlaybackTelemetry(maxBufferedEvents: 3)

        telemetry.emit("trackChanged", payload: [:])
        telemetry.emit("playEventCheckpoint", payload: [:])
        telemetry.emit("playEventCheckpoint", payload: [:])
        telemetry.emit("trackChanged", payload: [:])

        XCTAssertEqual(telemetry.bufferedEventNames, ["trackChanged", "playEventCheckpoint", "trackChanged"])
    }

    func testASinkReceivesEventsInsteadOfTheBufferAndDrainEmptiesIt() {
        let telemetry = NativePlaybackTelemetry(maxBufferedEvents: 3)
        telemetry.emit("stateChanged", payload: ["index": 1])

        let drained = telemetry.drain()
        XCTAssertEqual(drained.count, 1)
        XCTAssertEqual(drained[0]["event"] as? String, "stateChanged")
        XCTAssertEqual((drained[0]["payload"] as? [String: Any])?["index"] as? Int, 1)
        XCTAssertEqual(telemetry.bufferedEventCount, 0)

        var received: [String] = []
        telemetry.setEventSink { name, _ in
            received.append(name)
            return true
        }
        telemetry.emit("positionChanged", payload: [:])
        XCTAssertEqual(received, ["positionChanged"])
        XCTAssertEqual(telemetry.bufferedEventCount, 0)
    }

    func testEventsTheSinkDeclinesWaitInTheBuffer() {
        let telemetry = NativePlaybackTelemetry(maxBufferedEvents: 3)
        telemetry.setEventSink { name, _ in name == "stateChanged" }

        telemetry.emit("stateChanged", payload: [:])
        telemetry.emit("trackChanged", payload: [:])

        XCTAssertEqual(telemetry.bufferedEventNames, ["trackChanged"])
    }

    func testEventSequenceStaysAboveReplayedDurableEvents() {
        let sequence = NativeEventSequence()
        let first = sequence.next()
        NativeEventSequence.advanceTo(first + 100)
        XCTAssertEqual(sequence.next(), first + 101)
        NativeEventSequence.advanceTo(1)
        XCTAssertEqual(sequence.next(), first + 102)
    }

    func testPlayEventCheckpointsFireOnTrackChangeIntervalAndBackwardsMove() {
        var checkpoints = NativePlayEventCheckpoints(intervalMs: 5000)

        XCTAssertNil(checkpoints.observe(index: 0, trackId: "a", positionMs: 0, playing: false))
        XCTAssertEqual(checkpoints.observe(index: 0, trackId: "a", positionMs: 100, playing: true)?.firstForTrack, true)
        XCTAssertNil(checkpoints.observe(index: 0, trackId: "a", positionMs: 4000, playing: true))
        XCTAssertEqual(checkpoints.observe(index: 0, trackId: "a", positionMs: 5100, playing: true)?.firstForTrack, false)
        XCTAssertNotNil(checkpoints.observe(index: 0, trackId: "a", positionMs: 1000, playing: true))
        XCTAssertEqual(checkpoints.observe(index: 1, trackId: "b", positionMs: 1000, playing: true)?.firstForTrack, true)
        checkpoints.reset()
        XCTAssertEqual(checkpoints.observe(index: 1, trackId: "b", positionMs: 1000, playing: true)?.firstForTrack, true)
    }

    // MARK: - ResumeAuthorizationIntentTest

    func testCarriesDeferredSeekAcrossAuthorizationRecovery() {
        let updated = ResumeAuthorizationIntent(index: 1, positionMs: 5000, playWhenReady: true, queueSize: 4).seekTo(42_000)

        XCTAssertEqual(updated.index, 1)
        XCTAssertEqual(updated.positionMs, 42_000)
        XCTAssertTrue(updated.playWhenReady)
    }

    func testCarriesDeferredNavigationAcrossAuthorizationRecovery() {
        let next = ResumeAuthorizationIntent(index: 1, positionMs: 5000, playWhenReady: false, queueSize: 3).next()
        let previous = next.previous()

        XCTAssertEqual(next.index, 2)
        XCTAssertEqual(next.positionMs, 0)
        XCTAssertEqual(previous.index, 1)
        XCTAssertEqual(previous.positionMs, 0)
        XCTAssertFalse(previous.playWhenReady)
    }

    func testClampsDeferredNavigationToTheRestoredQueue() {
        let first = ResumeAuthorizationIntent(index: 0, positionMs: 0, playWhenReady: false, queueSize: 2)
        let last = ResumeAuthorizationIntent(index: 1, positionMs: 0, playWhenReady: false, queueSize: 2)

        XCTAssertEqual(first.previous().index, 0)
        XCTAssertEqual(last.next().index, 1)
        XCTAssertEqual(first.jumpTo(99, autoplay: true).index, 1)
        XCTAssertTrue(first.jumpTo(99, autoplay: true).playWhenReady)
    }
}
