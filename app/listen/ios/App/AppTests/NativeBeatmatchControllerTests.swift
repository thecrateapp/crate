import AVFoundation
import XCTest
@testable import App

/// Port of the beatmatch cases of Android's `NativeMixLifecycleTest` (its `NativeMixControllerTest`
/// has none). The fake decks place item time on a host clock fixed at `now`: a playing deck is at
/// `positionMs` now, so the phase is set through positions as Android's tests do.
///
/// Android cases without an iOS equivalent:
/// - `theHeldStartUsesTheMedianOfItsEstimates`: iOS schedules the held start once, from the
///   outgoing timebase, instead of re-estimating a bus frame on every tick.
/// - `aPrerollRebuffersTheHeldDeckAtItsTempoRatio`: ExoPlayer's rebuffer ticks; iOS covers the
///   order of mute, tempo and start instead.
/// - `aDeckThatCannotChangeSpeedDoesNotPreroll`: AVPlayer's rate cannot fail; a deck that cannot
///   schedule its start is the iOS refusal.
@MainActor
final class NativeBeatmatchControllerTests: XCTestCase {
    private static let now = CMTime(seconds: 1000, preferredTimescale: 1_000_000_000)

    private var deckA: FakeDeck!
    private var deckB: FakeDeck!
    private var listener: Listener!
    private var controller: NativeMixController!

    override func setUp() async throws {
        deckA = FakeDeck()
        deckB = FakeDeck()
        listener = Listener()
        controller = NativeMixController()
        controller.listener = listener
        deckA.load(NativeTrack(id: "one", url: "https://example.test/one"), startPositionMs: 0)
        deckA.becomeReady()
        deckA.play()
        deckB.load(NativeTrack(id: "two", url: "https://example.test/two"), startPositionMs: 0)
        deckB.becomeReady()
    }

    // MARK: - Preroll

    func testPrerollHoldsTheIncomingDeckMutedAtTheTempoRatio() {
        preroll()

        XCTAssertTrue(controller.isPrerolling)
        XCTAssertTrue(controller.isBeatmatching)
        XCTAssertNil(controller.activeMixState(revision: "revision-one"))
        XCTAssertTrue(deckB.hasScheduledStart)
        XCTAssertEqual(deckB.gain, 0)
        XCTAssertEqual(deckB.rate, 1.04, accuracy: 0.0001)
        XCTAssertEqual(deckA.rate, 1)
    }

    func testThePrerollMutesThenSetsTheTempoThenSchedulesTheStart() throws {
        preroll()

        let mute = try XCTUnwrap(deckB.calls.firstIndex(of: "gain:0.0"))
        let speed = try XCTUnwrap(deckB.calls.firstIndex(of: "speed:1.04"))
        XCTAssertLessThan(mute, speed)
        XCTAssertNotNil(deckB.scheduledHostTime)
    }

    func testADeckThatCannotScheduleItsStartDoesNotPreroll() {
        deckB.refuseSchedule = true
        deckB.seek(toMs: beatmatchPlan().prepareIncomingCueMs)
        deckA.positionMs = 167_500

        XCTAssertFalse(controller.beginPreroll(beatmatchPlan(), outgoing: deckA, incoming: deckB, now: Self.now))
        XCTAssertFalse(controller.isPrerolling)
        XCTAssertFalse(deckB.isPlaying)
        XCTAssertEqual(deckB.rate, 1)
        XCTAssertEqual(deckB.gain, 1)
    }

    func testTheHeldStartIsScheduledWhereTheIncomingCueMeetsTheOutgoingCue() throws {
        deckB.seek(toMs: beatmatchPlan().prepareIncomingCueMs)
        deckA.positionMs = 167_600

        XCTAssertTrue(controller.beginPreroll(beatmatchPlan(), outgoing: deckA, incoming: deckB, now: Self.now))

        // The outgoing cue sounds 2.4 s from now; the 1,040 ms of incoming audio before the start
        // cue take 1 s at 1.04.
        XCTAssertEqual(try XCTUnwrap(deckB.scheduledHostTime).seconds, 1000 + 2.4 - 1.0, accuracy: 1e-6)
    }

    func testAPrerollTooCloseToItsStartDoesNotPreroll() {
        deckB.seek(toMs: beatmatchPlan().prepareIncomingCueMs)
        deckA.positionMs = 170_000 - 1000 - NativeMixController.minimumPrerollScheduleMs + 10

        XCTAssertFalse(controller.beginPreroll(beatmatchPlan(), outgoing: deckA, incoming: deckB, now: Self.now))
        XCTAssertFalse(deckB.hasScheduledStart)
        XCTAssertEqual(deckB.rate, 1)
    }

    func testTheHeldStartIsNotRescheduledWhilePrerolling() {
        preroll()
        let scheduled = deckB.scheduledHostTime

        XCTAssertFalse(controller.beginPreroll(beatmatchPlan(), outgoing: deckA, incoming: deckB, now: Self.now))
        XCTAssertEqual(deckB.scheduledHostTime, scheduled)
    }

    func testPhaseIsNotMeasuredUntilTheHeldDeckStartsMoving() {
        preroll()
        deckA.positionMs = 168_000

        controller.measurePhase(now: Self.now)
        XCTAssertEqual(controller.lastPhaseErrorMs, 0)
        XCTAssertEqual(controller.phaseSamples, 0)

        deckB.startScheduledPlayback()
        controller.measurePhase(now: Self.now)
        XCTAssertEqual(controller.phaseSamples, 0, "not before it moved past its held cue")
    }

    func testCancellingThePrerollResetsTheStandby() {
        preroll()

        XCTAssertTrue(controller.cancelPreroll())

        XCTAssertFalse(controller.isPrerolling)
        XCTAssertFalse(deckB.hasScheduledStart)
        XCTAssertEqual(deckB.rate, 1)
        XCTAssertFalse(deckB.isPlaying)
        XCTAssertEqual(deckB.status, .empty, "released; the coordinator prepares it again")
        XCTAssertFalse(controller.cancelPreroll())
    }

    // MARK: - Engaging

    func testAnInPhasePrerollMixesWithTheTempoRatio() {
        prerollInPhase()

        XCTAssertTrue(begin(mixPlan()))

        XCTAssertFalse(controller.isPrerolling)
        XCTAssertTrue(controller.isBeatmatching)
        XCTAssertEqual(deckB.rate, 1.04, accuracy: 0.0001)
        XCTAssertTrue(deckB.calls.contains("envelope:incoming:8104:4160:0.0"))
        XCTAssertFalse(deckB.calls.contains("speed:1.0"), "the running deck keeps its tempo")
        XCTAssertEqual(deckB.playCalls, 0, "a prerolled deck is not started again")
        XCTAssertEqual(deckB.gain, 1)
    }

    func testPhaseAlignedBeatmatchAtUnityRatioRemainsAnEngagedBeatmatch() throws {
        let unity = beatmatchPlan(ratio: 1)
        preroll(unity)
        deckB.startScheduledPlayback()
        deckA.positionMs = unity.outgoingCueMs
        deckB.positionMs = unity.startIncomingCueMs
        measure(3)

        XCTAssertTrue(begin(unity.withTiming(outgoingCueMs: unity.outgoingCueMs, incomingCueMs: unity.startIncomingCueMs, durationMs: unity.durationMs)))

        XCTAssertTrue(controller.isBeatmatching)
        let state = try XCTUnwrap(controller.activeMixState(revision: "revision-one"))
        XCTAssertEqual(state.mode, "beatmatch")
        XCTAssertTrue(state.bassHandoff)
        XCTAssertEqual(state.phase, "mixing")
        controller.applyProgress(executionId: controller.executionId, progress: 1)
        XCTAssertNil(controller.activeMixState(revision: "revision-one"))
        XCTAssertEqual(deckB.rate, 1)
        XCTAssertEqual(deckA.envelopeBassAt, 0.5)
        XCTAssertEqual(deckB.envelopeBassAt, 0.5)
    }

    func testAnEngagedBeatmatchWithoutBassHandoffReportsOnlyBeatmatch() throws {
        prerollInPhase(beatmatchPlan(bassHandoff: false))

        XCTAssertTrue(begin(mixPlan(beatmatchPlan(bassHandoff: false))))

        let state = try XCTUnwrap(controller.activeMixState(revision: "revision-one"))
        XCTAssertEqual(state.mode, "beatmatch")
        XCTAssertFalse(state.bassHandoff)
        XCTAssertTrue(deckA.envelopeBassAt.isNaN)
        XCTAssertTrue(deckB.envelopeBassAt.isNaN)
    }

    func testAnEngagedDjBlendBeatmatchShapesBothDecks() {
        prerollInPhase(beatmatchPlan(curve: "dj-blend"))

        XCTAssertTrue(begin(mixPlan(beatmatchPlan(curve: "dj-blend"))))

        XCTAssertTrue(controller.isBeatmatching)
        XCTAssertTrue(deckA.envelopeDjBlend)
        XCTAssertTrue(deckB.envelopeDjBlend)
    }

    func testAnEqualPowerBeatmatchKeepsTheClassicCurve() {
        prerollInPhase()

        XCTAssertTrue(begin(mixPlan()))

        XCTAssertFalse(deckA.envelopeDjBlend)
        XCTAssertFalse(deckB.envelopeDjBlend)
    }

    func testAnEngagedBeatmatchSwapsBassAtTheHandoff() {
        prerollInPhase()

        XCTAssertTrue(begin(mixPlan()))

        XCTAssertEqual(deckA.envelopeBassAt, 0.5)
        XCTAssertEqual(deckB.envelopeBassAt, 0.5)
    }

    // MARK: - Falling back to a crossfade

    func testAnAdaptiveFallbackKeepsBothBasses() throws {
        preroll()

        XCTAssertTrue(begin(mixPlan()))

        XCTAssertTrue(deckA.envelopeBassAt.isNaN)
        XCTAssertTrue(deckB.envelopeBassAt.isNaN)
        let state = try XCTUnwrap(controller.activeMixState(revision: "revision-one"))
        XCTAssertEqual(state.mode, "crossfade")
        XCTAssertFalse(state.bassHandoff)
        controller.cancel("seek")
        XCTAssertNil(controller.activeMixState(revision: "revision-one"))
    }

    func testAnOutOfPhasePrerollMixesAsAdaptive() {
        preroll()
        deckB.startScheduledPlayback()
        alignPositions(incomingLagMs: 0)
        controller.measurePhase(now: Self.now)
        alignPositions(incomingLagMs: 100)
        controller.measurePhase(now: Self.now)
        controller.measurePhase(now: Self.now)

        XCTAssertTrue(begin(mixPlan()))

        XCTAssertFalse(controller.isBeatmatching)
        XCTAssertEqual(controller.activeMixState(revision: "revision-one")?.mode, "crossfade")
        XCTAssertEqual(controller.activeMixState(revision: "revision-one")?.bassHandoff, false)
        XCTAssertEqual(deckB.rate, 1)
        XCTAssertTrue(deckB.calls.contains("envelope:incoming:\(8104 - 104):4000:0.0"))
        XCTAssertFalse(deckA.envelopeDjBlend)
    }

    func testASingleNoisyPhaseSampleDoesNotPreventTheBeatmatch() {
        preroll()
        deckB.startScheduledPlayback()
        alignPositions(incomingLagMs: 0)
        measure(2)
        alignPositions(incomingLagMs: 30)
        measure(1)
        alignPositions(incomingLagMs: 0)
        measure(1)

        XCTAssertTrue(begin(mixPlan()))

        XCTAssertTrue(controller.isBeatmatching)
    }

    func testTheReportedPhaseErrorIgnoresASingleOutlier() {
        preroll()
        deckB.startScheduledPlayback()
        alignPositions(incomingLagMs: 0)
        measure(2)
        alignPositions(incomingLagMs: 60)
        measure(1)

        XCTAssertEqual(controller.medianPhaseErrorMs, 0, accuracy: 0.5)
        XCTAssertEqual(controller.lastPhaseErrorMs, 60, accuracy: 1)
    }

    func testTwoSamplesAreNotEnoughToEngage() {
        preroll()
        deckB.startScheduledPlayback()
        alignPositions(incomingLagMs: 0)
        measure(2)

        XCTAssertTrue(begin(mixPlan()))

        XCTAssertFalse(controller.isBeatmatching)
    }

    func testAPrerollThatNeverStartedReleasesTheHeldDeck() throws {
        preroll()

        XCTAssertTrue(begin(mixPlan(), startHostTime: CMTime(seconds: 1000.5, preferredTimescale: 1_000_000_000)))

        XCTAssertFalse(controller.isBeatmatching)
        XCTAssertEqual(deckB.rate, 1)
        XCTAssertEqual(try XCTUnwrap(deckB.scheduledHostTime).seconds, 1000.5, accuracy: 1e-9, "starts with the mix instead")
    }

    func testABeatmatchPlanWithoutPrerollMixesAsAdaptive() {
        deckB.seek(toMs: 8104)

        XCTAssertTrue(begin(mixPlan()))

        XCTAssertFalse(controller.isBeatmatching)
        XCTAssertFalse(deckB.calls.contains("speed:1.04"))
        XCTAssertTrue(deckB.calls.contains("envelope:incoming:8104:4000:0.0"))
    }

    func testAPrerolledMixStartsEvenWhenTheDeckDriftedFromItsCue() {
        preroll()
        deckB.startScheduledPlayback()
        alignPositions(incomingLagMs: 400)
        controller.measurePhase(now: Self.now)

        XCTAssertTrue(begin(mixPlan()))
        XCTAssertFalse(controller.isBeatmatching)
    }

    /// Review of phase 6: a plan that changed technique during the preroll never runs with the
    /// preroll's tempo, even when it reaches the controller.
    func testAPlanThatStoppedBeingABeatmatchMixesAtItsOwnTempo() throws {
        prerollInPhase()
        let adaptive = NativeTransitionPlan.safeFallback(outgoingTrackId: "one", incomingTrackId: "two", durationMs: 4000, reason: "test")
            .withTiming(outgoingCueMs: 170_000, incomingCueMs: 8104, durationMs: 4000)

        XCTAssertTrue(begin(adaptive))

        XCTAssertFalse(controller.isBeatmatching)
        XCTAssertEqual(try XCTUnwrap(controller.activeMixState(revision: "r")).mode, "crossfade")
        XCTAssertEqual(deckB.rate, 1, "back to its own tempo")
        XCTAssertTrue(deckB.calls.contains("envelope:incoming:8104:4000:0.0"))
    }

    func testThePrerollBelongsToItsExactPlan() {
        preroll()

        XCTAssertTrue(controller.isPrerolling(for: beatmatchPlan()))
        XCTAssertFalse(controller.isPrerolling(for: beatmatchPlan(ratio: 1.02)))
        XCTAssertFalse(controller.isPrerolling(for: beatmatchPlan(curve: "dj-blend")))
    }

    // MARK: - Tempo after the mix

    func testTheMixNeverChangesTheIncomingSpeed() {
        prerollInPhase()
        XCTAssertTrue(begin(mixPlan()))
        alignPositions(incomingLagMs: 50)

        controller.measurePhase(now: Self.now)

        XCTAssertEqual(controller.lastPhaseErrorMs, 50, accuracy: 1)
        XCTAssertEqual(deckB.rate, 1.04, accuracy: 0.0001)
    }

    func testCompletionLeavesTheTempoRestorePending() {
        prerollInPhase()
        XCTAssertTrue(begin(mixPlan()))

        controller.applyProgress(executionId: controller.executionId, progress: 1)

        XCTAssertEqual(controller.pendingTempoRestoreSpeed, 1.04, accuracy: 0.0001)
        XCTAssertEqual(deckB.rate, 1.04, accuracy: 0.0001)
        controller.clearPendingTempoRestore()
        XCTAssertEqual(controller.pendingTempoRestoreSpeed, 1)
    }

    func testACancellationAfterTheHandoffKeepsTheTempoForTheRestore() {
        prerollInPhase()
        XCTAssertTrue(begin(mixPlan()))
        controller.applyProgress(executionId: controller.executionId, progress: 0.6)

        controller.cancel("seek")

        XCTAssertEqual(controller.pendingTempoRestoreSpeed, 1.04, accuracy: 0.0001)
        XCTAssertEqual(deckB.rate, 1.04, accuracy: 0.0001)
        XCTAssertNil(deckB.envelopeRole)
    }

    func testACancellationBeforeTheHandoffDropsTheTempo() {
        prerollInPhase()
        XCTAssertTrue(begin(mixPlan()))

        controller.cancel("seek")

        XCTAssertEqual(controller.pendingTempoRestoreSpeed, 1)
        XCTAssertEqual(deckB.rate, 1)
        XCTAssertFalse(controller.isBeatmatching)
        XCTAssertEqual(deckA.gain, 1)
    }

    // MARK: - Helpers

    private func preroll(_ plan: NativeTransitionPlan? = nil) {
        let plan = plan ?? beatmatchPlan()
        deckB.seek(toMs: plan.prepareIncomingCueMs)
        deckA.positionMs = 167_500
        XCTAssertTrue(controller.beginPreroll(plan, outgoing: deckA, incoming: deckB, now: Self.now))
    }

    private func prerollInPhase(_ plan: NativeTransitionPlan? = nil) {
        preroll(plan)
        deckB.startScheduledPlayback()
        alignPositions(incomingLagMs: 0)
        measure(3)
    }

    private func measure(_ samples: Int) {
        for _ in 0..<samples { controller.measurePhase(now: Self.now) }
    }

    private func alignPositions(incomingLagMs: Int64) {
        deckA.positionMs = 170_000
        deckB.positionMs = 8104 - Int64((Double(incomingLagMs) * 1.04).rounded())
    }

    private func begin(_ plan: NativeTransitionPlan, startHostTime: CMTime? = nil) -> Bool {
        controller.beginTransition(
            plan,
            outgoing: deckA,
            incoming: deckB,
            outgoingStartItemMs: 170_000,
            startHostTime: startHostTime
        )
    }

    private func mixPlan(_ plan: NativeTransitionPlan? = nil) -> NativeTransitionPlan {
        (plan ?? beatmatchPlan()).withTiming(outgoingCueMs: 170_000, incomingCueMs: 8104, durationMs: 4000)
    }

    private func beatmatchPlan(ratio: Double = 1.04, bassHandoff: Bool = true, curve: String = "equal-power") -> NativeTransitionPlan {
        try! NativeTransitionPlan.parse(
            [
                "plannerVersion": 2, "outgoingTrackId": "one", "incomingTrackId": "two", "mode": "beatmatch",
                "durationMs": 4000, "outgoingCueMs": 170_000, "incomingCueMs": 8000,
                "incomingTempoRatio": ratio, "beatPhaseOffsetMs": 100, "handoffProgress": 0.5,
                "outgoingGainDb": 0.0, "incomingGainDb": 0.0, "curve": curve,
                "bassHandoff": bassHandoff ? "balanced" : "none", "confidence": 0.9,
            ],
            expectedOutgoing: "one",
            expectedIncoming: "two",
            fallbackDurationMs: 4000
        )
    }

    private final class Listener: NativeMixControllerListener {
        func mixHandedOff(executionId: Int64) {}
        func mixCompleted(executionId: Int64) {}
        func mixCancelled(executionId: Int64, reason: String, afterHandoff: Bool) {}
    }
}
