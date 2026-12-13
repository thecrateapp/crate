import AVFoundation
import XCTest
@testable import App

/// Port of Android's `NativeMixControllerTest` and the no-tempo cases of `NativeMixLifecycleTest`
/// that belong to the execution. The queue and standby cases live in
/// `NativeMixCoordinatorTests`, because on iOS the coordinator owns the standby deck.
@MainActor
final class NativeMixControllerTests: XCTestCase {
    private var deckA: FakeDeck!
    private var deckB: FakeDeck!
    private var listener: RecordingListener!
    private var controller: NativeMixController!

    override func setUp() async throws {
        deckA = FakeDeck()
        deckB = FakeDeck()
        listener = RecordingListener()
        controller = NativeMixController()
        controller.listener = listener
        deckA.load(NativeTrack(id: "one", url: "https://example.test/one"), startPositionMs: 0)
        deckA.becomeReady()
        deckA.play()
        deckB.load(NativeTrack(id: "two", url: "https://example.test/two"), startPositionMs: 0)
        deckB.becomeReady()
    }

    // MARK: - NativeMixControllerTest

    func testEqualPowerMixHandsOffAndAdvancesExactlyOnce() {
        XCTAssertTrue(begin(plan(4000)))
        XCTAssertTrue(deckA.calls.contains("envelope:outgoing:170000:4000:0.0"))
        XCTAssertTrue(deckB.calls.contains("envelope:incoming:0:4000:0.0"))
        XCTAssertTrue(deckB.isPlaying)

        deckB.envelopeProgress = 0.5
        XCTAssertEqual(controller.transitionProgress, 0.5)
        controller.applyProgress(executionId: controller.executionId, progress: controller.transitionProgress)
        XCTAssertEqual(listener.handoffs.count, 1)

        controller.applyProgress(executionId: controller.executionId, progress: 1)
        controller.applyProgress(executionId: controller.executionId, progress: 1)

        XCTAssertEqual(listener.handoffs.count, 1)
        XCTAssertEqual(listener.completions.count, 1)
        XCTAssertNil(deckA.track, "the outgoing deck is released")
        XCTAssertNil(deckB.envelopeRole)
    }

    func testMixEnvelopePreservesTheUserVolume() {
        controller.setOutputVolume(0.5)
        XCTAssertTrue(begin(plan(4000)))
        controller.setOutputVolume(0.5)
        controller.applyProgress(executionId: controller.executionId, progress: 0.5)

        XCTAssertEqual(deckA.gain, 0.5)
        XCTAssertEqual(deckB.gain, 0.5)

        controller.applyProgress(executionId: controller.executionId, progress: 1)
        XCTAssertEqual(deckB.gain, 0.5)
        XCTAssertEqual(deckB.calls.last, "clear-envelope")
    }

    func testCancellationBeforeHandoffKeepsOutgoingDeck() {
        XCTAssertTrue(begin(plan(3000)))
        controller.applyProgress(executionId: controller.executionId, progress: 0.25)

        controller.cancel("seek")

        XCTAssertEqual(deckA.gain, 1)
        XCTAssertLessThan(
            try XCTUnwrap(deckA.calls.firstIndex(of: "clear-envelope")),
            try XCTUnwrap(deckA.calls.lastIndex(of: "gain:1.0"))
        )
        XCTAssertFalse(deckB.isPlaying)
        XCTAssertEqual(listener.cancellations.count, 1)
        XCTAssertEqual(listener.handoffs.count, 0)
    }

    func testReportsWhetherADeckTransitionIsActive() {
        XCTAssertFalse(controller.isTransitionActive)
        XCTAssertTrue(begin(plan(3000)))
        XCTAssertTrue(controller.isTransitionActive)

        controller.applyProgress(executionId: controller.executionId, progress: 1)

        XCTAssertFalse(controller.isTransitionActive)
    }

    func testGaplessEmptyOrForeignPlansNeverStartAndLeaveTheDecksAlone() {
        XCTAssertFalse(begin(NativeTransitionPlan.safeFallback(outgoingTrackId: "one", incomingTrackId: "two", durationMs: 0, reason: nil)))
        XCTAssertFalse(begin(NativeTransitionPlan.safeFallback(outgoingTrackId: "one", incomingTrackId: "three", durationMs: 4000, reason: nil)))
        XCTAssertFalse(begin(NativeTransitionPlan.safeFallback(outgoingTrackId: "zero", incomingTrackId: "two", durationMs: 4000, reason: nil)))

        XCTAssertFalse(controller.isTransitionActive)
        XCTAssertFalse(deckB.isPlaying)
        XCTAssertTrue(deckA.calls.isEmpty && deckB.calls.isEmpty, "\(deckA.calls) \(deckB.calls)")
    }

    func testAnIncomingDeckThatIsNotReadyNeverStarts() {
        deckB.load(NativeTrack(id: "two"), startPositionMs: 8000)

        XCTAssertFalse(begin(plan(4000)))
        XCTAssertFalse(deckB.isPlaying)
        XCTAssertNil(deckA.envelopeRole)
    }

    func testAScheduledStartWaitsForItsHostTimeAndAFailedScheduleLeavesNoEnvelope() {
        let hostTime = CMTime(value: 1_000_500, timescale: 1000)
        XCTAssertTrue(controller.beginTransition(plan(4000), outgoing: deckA, incoming: deckB, outgoingStartItemMs: 170_000, startHostTime: hostTime))
        XCTAssertEqual(deckB.scheduledHostTime, hostTime)
        XCTAssertFalse(deckB.isPlaying)
        controller.cancel("test")

        let refusing = FakeDeck()
        refusing.load(NativeTrack(id: "two"), startPositionMs: 0)
        refusing.becomeReady()
        refusing.refuseSchedule = true
        XCTAssertFalse(controller.beginTransition(plan(4000), outgoing: deckA, incoming: refusing, outgoingStartItemMs: 0, startHostTime: hostTime))
        XCTAssertNil(deckA.envelopeRole)
        XCTAssertNil(refusing.envelopeRole)
        XCTAssertFalse(controller.isTransitionActive)
    }

    // MARK: - NativeMixLifecycleTest (no tempo)

    func testProgressFromACancelledExecutionNeverAdvancesTheQueue() {
        let first = beginExecution()
        controller.cancel("media_session_seek")
        reloadIncoming()
        let second = beginExecution()

        controller.applyProgress(executionId: first, progress: 1)

        XCTAssertNotEqual(first, second)
        XCTAssertEqual(listener.handoffs, [])
        XCTAssertTrue(controller.isTransitionActive)

        controller.applyProgress(executionId: second, progress: 1)

        XCTAssertEqual(listener.handoffs, [second])
        XCTAssertEqual(listener.completions, [second])
    }

    func testEachExecutionHandsOffAndCompletesExactlyOnce() {
        let execution = beginExecution()

        controller.applyProgress(executionId: execution, progress: 0.5)
        controller.applyProgress(executionId: execution, progress: 0.6)
        controller.applyProgress(executionId: execution, progress: 1)
        controller.applyProgress(executionId: execution, progress: 1)

        XCTAssertEqual(listener.handoffs, [execution])
        XCTAssertEqual(listener.completions, [execution])
    }

    func testEveryInterruptionBeforeHandoffKeepsOneAudibleOutgoingDeck() async throws {
        for reason in Self.interruptions {
            try await setUp()
            let execution = beginExecution()
            controller.applyProgress(executionId: execution, progress: 0.25)

            controller.cancel(reason)

            XCTAssertFalse(controller.isTransitionActive, reason)
            XCTAssertEqual(listener.handoffs.count, 0, reason)
            XCTAssertEqual(listener.cancellations.first?.afterHandoff, false, reason)
            assertSingleAudibleDeck(reason, audible: deckA, silent: deckB)
        }
    }

    func testEveryInterruptionAfterHandoffKeepsOneAudibleIncomingDeck() async throws {
        for reason in Self.interruptions {
            try await setUp()
            let execution = beginExecution()
            controller.applyProgress(executionId: execution, progress: 0.75)

            controller.cancel(reason)

            XCTAssertFalse(controller.isTransitionActive, reason)
            XCTAssertEqual(listener.handoffs.count, 1, reason)
            XCTAssertEqual(listener.cancellations.first?.afterHandoff, true, reason)
            assertSingleAudibleDeck(reason, audible: deckB, silent: deckA)
        }
    }

    func testIncomingDeckErrorBeforeHandoffRestoresTheOutgoingDeck() {
        let execution = beginExecution()
        controller.applyProgress(executionId: execution, progress: 0.25)

        XCTAssertFalse(controller.onDeckError(deckB))

        XCTAssertFalse(controller.isTransitionActive)
        XCTAssertEqual(listener.cancellations.map(\.id), [execution])
        XCTAssertEqual(listener.cancellations.first?.reason, "incoming_deck_error")
        assertSingleAudibleDeck("incoming_error", audible: deckA, silent: deckB)
    }

    func testAStarvedIncomingDeckCancelsTheMixAndKeepsTheOutgoingDeck() {
        let execution = beginExecution()
        controller.observeProgress(executionId: execution, progress: 0.25, nowMs: 1000)

        controller.onDeckStarved(deckB)

        XCTAssertFalse(controller.isTransitionActive)
        XCTAssertEqual(listener.cancellations.first?.reason, "incoming_deck_starved")
        assertSingleAudibleDeck("incoming_starved", audible: deckA, silent: deckB)
    }

    func testAStarvedOutgoingDeckHandsOffToTheIncomingDeck() {
        let execution = beginExecution()
        controller.observeProgress(executionId: execution, progress: 0.25, nowMs: 1000)

        XCTAssertTrue(controller.onDeckStarved(deckA))

        XCTAssertFalse(controller.isTransitionActive)
        XCTAssertEqual(listener.completions, [execution])
        assertSingleAudibleDeck("outgoing_starved", audible: deckB, silent: deckA)
    }

    func testOutgoingDeckErrorBeforeHandoffHandsOffToTheIncomingDeck() {
        let execution = beginExecution()
        controller.applyProgress(executionId: execution, progress: 0.25)

        XCTAssertTrue(controller.onDeckError(deckA))

        XCTAssertEqual(listener.handoffs, [execution])
        XCTAssertEqual(listener.completions, [execution])
        assertSingleAudibleDeck("outgoing_error", audible: deckB, silent: deckA)
    }

    func testOutgoingDeckErrorAfterHandoffCompletesTheTransition() {
        let execution = beginExecution()
        controller.applyProgress(executionId: execution, progress: 0.75)

        controller.onDeckError(deckA)

        XCTAssertEqual(listener.handoffs, [execution])
        XCTAssertEqual(listener.completions, [execution])
        assertSingleAudibleDeck("outgoing_error_after_handoff", audible: deckB, silent: deckA)
    }

    func testIncomingDeckErrorAfterHandoffIsLeftToTheActiveDeckHandling() {
        let execution = beginExecution()
        controller.applyProgress(executionId: execution, progress: 0.75)

        XCTAssertFalse(controller.onDeckError(deckB))

        XCTAssertEqual(listener.cancellations.first?.reason, "active_deck_error")
        XCTAssertEqual(listener.cancellations.first?.afterHandoff, true)
        XCTAssertNil(deckA.track)
    }

    func testTheOutgoingItemEndingCompletesTheTransition() {
        let execution = beginExecution()

        controller.onDeckEnded(deckB)
        XCTAssertTrue(controller.isTransitionActive, "only the outgoing end completes it")
        controller.onDeckEnded(deckA)

        XCTAssertEqual(listener.completions, [execution])
        assertSingleAudibleDeck("outgoing_ended", audible: deckB, silent: deckA)
    }

    func testActiveDeckErrorWithoutATransitionIsLeftToThePlayer() {
        XCTAssertFalse(controller.onDeckError(deckA))
        XCTAssertFalse(controller.onDeckStarved(deckA))

        XCTAssertEqual(listener.cancellations.count, 0)
        XCTAssertTrue(deckA.isPlaying)
        XCTAssertEqual(deckB.track?.id, "two")
    }

    func testStalledTransitionBeforeHandoffCancelsAfterTheTimeout() {
        let execution = beginExecution()
        controller.observeProgress(executionId: execution, progress: 0.2, nowMs: 1000)

        controller.observeProgress(executionId: execution, progress: 0.2, nowMs: 1000 + NativeMixController.stallTimeoutMs - 1)
        XCTAssertTrue(controller.isTransitionActive)

        controller.observeProgress(executionId: execution, progress: 0.2, nowMs: 1000 + NativeMixController.stallTimeoutMs)

        XCTAssertFalse(controller.isTransitionActive)
        XCTAssertEqual(listener.cancellations.first?.reason, "transition_stalled")
        assertSingleAudibleDeck("stalled_before_handoff", audible: deckA, silent: deckB)
    }

    func testStalledTransitionAfterHandoffCompletesOnTheIncomingDeck() {
        let execution = beginExecution()
        controller.observeProgress(executionId: execution, progress: 0.8, nowMs: 1000)

        controller.observeProgress(executionId: execution, progress: 0.8, nowMs: 1000 + NativeMixController.stallTimeoutMs)

        XCTAssertFalse(controller.isTransitionActive)
        XCTAssertEqual(listener.completions, [execution])
        assertSingleAudibleDeck("stalled_after_handoff", audible: deckB, silent: deckA)
    }

    func testAdvancingProgressNeverCountsAsAStall() {
        let execution = beginExecution()
        controller.observeProgress(executionId: execution, progress: 0.1, nowMs: 1000)
        controller.observeProgress(executionId: execution, progress: 0.2, nowMs: 3000)

        controller.observeProgress(executionId: execution, progress: 0.3, nowMs: 3000 + NativeMixController.stallTimeoutMs - 1)

        XCTAssertTrue(controller.isTransitionActive)
        XCTAssertEqual(listener.cancellations.count, 0)
    }

    func testAnAdaptiveMixReportsACrossfadeWithoutBassHandoffAndClearsItsState() throws {
        _ = beginExecution()

        let state = try XCTUnwrap(controller.activeMixState(revision: "revision-one"))
        XCTAssertEqual(state.mode, "crossfade")
        XCTAssertEqual(state.phase, "mixing")
        XCTAssertFalse(state.bassHandoff)
        XCTAssertEqual(state.durationMs, 4000)
        controller.cancel("seek")
        XCTAssertNil(controller.activeMixState(revision: "revision-one"))
    }

    func testABeatmatchPlanMixesAsAnEqualPowerCrossfadeAtTheIncomingTempo() throws {
        let beatmatch = try NativeTransitionPlan.parse(
            [
                "plannerVersion": 2, "outgoingTrackId": "one", "incomingTrackId": "two", "mode": "beatmatch",
                "durationMs": 4000, "outgoingCueMs": 170_000, "incomingCueMs": 0, "incomingTempoRatio": 1.04,
                "beatPhaseOffsetMs": 100, "curve": "dj-blend", "bassHandoff": "balanced",
            ],
            expectedOutgoing: "one",
            expectedIncoming: "two",
            fallbackDurationMs: 4000
        )

        XCTAssertTrue(begin(beatmatch), "without a preroll it mixes as a crossfade")

        XCTAssertTrue(deckB.calls.contains("envelope:incoming:0:4000:0.0"))
        XCTAssertFalse(deckA.envelopeDjBlend)
        XCTAssertFalse(deckB.envelopeDjBlend)
        XCTAssertEqual(controller.activeMixState(revision: "r")?.mode, "crossfade")
    }

    func testAQueueKeepsTheMixOnlyWhileItsEdgeIsAdjacent() {
        _ = beginExecution()
        let one = NativeTrack(id: "one"), two = NativeTrack(id: "two"), three = NativeTrack(id: "three")

        XCTAssertTrue(controller.keepsMixedEdge([one, two, three, NativeTrack(id: "four")]))
        XCTAssertTrue(controller.keepsMixedEdge([NativeTrack(id: "zero"), one, two]))
        XCTAssertFalse(controller.keepsMixedEdge([one, three, two]))
        XCTAssertFalse(controller.keepsMixedEdge([two, one]))
    }

    // MARK: - Helpers

    private static let interruptions = [
        "pause", "seek", "stop", "skip", "interruption", "route_change", "service_destroyed",
        "repeat_one", "disabled", "queue_replaced",
    ]

    private func plan(_ durationMs: Int64) -> NativeTransitionPlan {
        NativeTransitionPlan.safeFallback(outgoingTrackId: "one", incomingTrackId: "two", durationMs: durationMs, reason: "test")
    }

    private func begin(_ plan: NativeTransitionPlan) -> Bool {
        controller.beginTransition(plan, outgoing: deckA, incoming: deckB, outgoingStartItemMs: 170_000)
    }

    private func beginExecution() -> Int64 {
        XCTAssertTrue(begin(plan(4000)))
        return controller.executionId
    }

    private func reloadIncoming() {
        deckB.load(NativeTrack(id: "two", url: "https://example.test/two"), startPositionMs: 0)
        deckB.becomeReady()
    }

    private func assertSingleAudibleDeck(_ context: String, audible: FakeDeck, silent: FakeDeck, line: UInt = #line) {
        XCTAssertTrue(audible.isPlaying, context, line: line)
        XCTAssertNil(audible.envelopeRole, context, line: line)
        XCTAssertFalse(silent.isPlaying, context, line: line)
        XCTAssertNil(silent.envelopeRole, context, line: line)
    }

    private final class RecordingListener: NativeMixControllerListener {
        var handoffs: [Int64] = []
        var completions: [Int64] = []
        var cancellations: [(id: Int64, reason: String, afterHandoff: Bool)] = []

        func mixHandedOff(executionId: Int64) { handoffs.append(executionId) }
        func mixCompleted(executionId: Int64) { completions.append(executionId) }
        func mixCancelled(executionId: Int64, reason: String, afterHandoff: Bool) {
            cancellations.append((executionId, reason, afterHandoff))
        }
    }
}
