import AVFoundation
import MediaPlayer
import XCTest
@testable import App

/// Smart Mix inside the coordinator, with fake decks: the trigger, the standby cue, the hand-off
/// and the rules that keep a transition from happening (album in order, repeat one, manual
/// transport, stale revisions). Covers the queue and standby cases of Android's
/// `NativeMixControllerTest` and `NativeMixLifecycleTest`, which iOS keeps in the coordinator.
@MainActor
final class NativeMixCoordinatorTests: XCTestCase {
    private static let fixturesURL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .appendingPathComponent("src/lib/native-playback-contract.fixtures.json")

    private var directory: URL!
    private var decks: [FakeDeck] = []
    private var clock: TestClock!
    private var scheduler: ManualScheduler!
    private var events: [(name: String, payload: [String: Any])] = []
    private var coordinator: NativePlaybackCoordinator!
    private var infoCenter: FakeInfoCenter!

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativeMixCoordinatorTests-\(UUID().uuidString)", isDirectory: true)
        clock = TestClock()
        scheduler = ManualScheduler(clock: clock)
        decks = []
        events = []
        infoCenter = FakeInfoCenter()
        coordinator = NativePlaybackCoordinator(
            deckFactory: { [unowned self] in
                let deck = FakeDeck()
                self.decks.append(deck)
                return deck
            },
            checkpointStore: PlaybackCheckpointStore(fileURL: directory.appendingPathComponent("checkpoint.json")),
            durableLog: NativeDurableEventLog(fileURL: directory.appendingPathComponent("events.jsonl"), maxEntries: 100),
            audioSession: AudioSessionCoordinator(session: FakeAudioSession(), notificationCenter: NotificationCenter()),
            nowPlaying: NowPlayingController(infoCenter: infoCenter, commands: FakeRemoteCommands(), artworkLoader: FakeArtworkLoader()),
            networkMonitor: FakeNetworkMonitor(),
            clock: clock,
            scheduler: scheduler
        )
        coordinator.hostNow = { CMTime(seconds: 1000, preferredTimescale: 1_000_000_000) }
        coordinator.setEventSink { [unowned self] name, payload in
            self.events.append((name, payload))
            return true
        }
    }

    override func tearDown() async throws {
        coordinator?.shutdown()
        try? FileManager.default.removeItem(at: directory)
    }

    // MARK: - A planned crossfade

    func testAPlannedCrossfadeStartsAtTheCueHandsOffOnceAndPreloadsTheNextTrack() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)

        reachTheFallbackCue(outgoing)

        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(outgoing.calls.filter { $0.hasPrefix("envelope:") }, ["envelope:outgoing:175900:4000:0.0"])
        XCTAssertEqual(incoming.calls.filter { $0.hasPrefix("envelope:") }, ["envelope:incoming:0:4000:0.0"])
        XCTAssertEqual(try XCTUnwrap(incoming.scheduledHostTime).seconds, 1000.5, accuracy: 1e-9, "the incoming deck starts on the host clock")
        XCTAssertEqual(coordinator.activeTransitionPlan?.fallbackReason, "missing_plan")
        XCTAssertEqual(coordinator.activeTransitionPlan?.outgoingCueMs, 175_900)
        XCTAssertEqual((coordinator.snapshot()["mixState"] as? [String: Any])?["mode"] as? String, "crossfade")

        incoming.startScheduledPlayback()
        incoming.send(.playingChanged(true))
        incoming.envelopeProgress = 0.5
        scheduler.advance(byMs: 20)

        XCTAssertEqual(coordinator.currentTrack?.id, "t2")
        XCTAssertEqual(automaticTrackChanges.map(\.index), [1])
        XCTAssertNil(deck(holding: "t3"), "nothing replaces the outgoing deck while it still sounds")

        incoming.envelopeProgress = 1
        scheduler.advance(byMs: 20)
        scheduler.advance(byMs: 20)

        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(automaticTrackChanges.map(\.index), [1], "the queue advances exactly once")
        XCTAssertNil(incoming.envelopeRole)
        XCTAssertTrue(incoming.isPlaying)
        XCTAssertFalse(outgoing.isPlaying)
        XCTAssertTrue(deck(holding: "t3") === outgoing, "the released deck preloads the next track")
        let ended = try XCTUnwrap(events.last { $0.name == "transitionEnded" }?.payload)
        XCTAssertEqual(ended["finalIndex"] as? Int, 1)
        XCTAssertEqual(ended["outgoingIndex"] as? Int, 0)
        XCTAssertEqual(names.filter { $0.hasPrefix("transition") }.first, "transitionStarted")
        XCTAssertEqual(names.filter { $0 == "transitionEnded" }.count, 1)
    }

    func testTheStandbyIsCuedAtThePlannedIncomingCueAndStartsOnlyOnceItsSeekCompleted() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, plans: [plan("t1", "t2", outgoingCueMs: 170_000, incomingCueMs: 8000)])
        scheduler.advance(byMs: 1000)
        XCTAssertEqual(incoming.seeks, [8000])

        outgoing.positionMs = 169_450
        scheduler.advance(byMs: 1000)
        XCTAssertFalse(coordinator.mixController.isTransitionActive, "never before the standby is at its cue")
        XCTAssertFalse(incoming.hasScheduledStart)

        incoming.send(.seekCompleted)
        scheduler.advance(byMs: 20)

        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(incoming.seeks, [8000], "cued once")
        XCTAssertEqual(incoming.calls.filter { $0.hasPrefix("envelope:") }, ["envelope:incoming:8000:6000:-1.5"])
        XCTAssertEqual(coordinator.activeTransitionPlan?.incomingCueMs, 8000)
    }

    // MARK: - Beatmatch

    func testABeatmatchTooLateForItsPrerollMixesAsACrossfadeFromThePrepareCue() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, plans: [beatmatchPlan()])
        outgoing.positionMs = 169_450
        scheduler.advance(byMs: 1000)
        XCTAssertEqual(incoming.seeks, [7064], "a beatmatch waits at its prepare cue")

        incoming.send(.seekCompleted)
        scheduler.advance(byMs: 20)

        XCTAssertFalse(coordinator.mixController.isPrerolling)
        XCTAssertEqual(coordinator.activeTransitionPlan?.mode, .beatmatch)
        XCTAssertEqual(coordinator.activeTransitionPlan?.incomingCueMs, 7064)
        XCTAssertEqual(incoming.calls.filter { $0.hasPrefix("envelope:") }, ["envelope:incoming:7064:6000:0.0"])
        XCTAssertFalse(incoming.calls.contains { $0.hasPrefix("speed:") })
        let mixState = try XCTUnwrap(coordinator.snapshot()["mixState"] as? [String: Any])
        XCTAssertEqual(mixState["mode"] as? String, "crossfade")
        XCTAssertEqual(mixState["bassHandoff"] as? Bool, false)
        XCTAssertTrue(incoming.envelopeBassAt.isNaN)
    }

    func testAnInPhasePrerollEngagesTheBeatmatchAndTheTempoReturnsToOneAfterIt() throws {
        let (outgoing, incoming) = try prerolledQueue()
        XCTAssertEqual(try XCTUnwrap(incoming.scheduledHostTime).seconds, 1000 + 2.4 - 1.0, accuracy: 1e-6)
        XCTAssertEqual(incoming.rate, 1.04, accuracy: 0.0001)
        XCTAssertEqual(incoming.gain, 0)

        incoming.startScheduledPlayback()
        align(outgoing, incoming, outgoingMs: 169_200)
        scheduler.advance(byMs: 60)
        XCTAssertFalse(coordinator.mixController.isTransitionActive, "the preroll ticks every 20 ms")
        XCTAssertEqual(coordinator.mixController.phaseSamples, 3)

        align(outgoing, incoming, outgoingMs: 169_450)
        scheduler.advance(byMs: 20)

        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(coordinator.activeTransitionPlan?.incomingCueMs, 8104)
        XCTAssertEqual(incoming.calls.filter { $0.hasPrefix("envelope:") }, ["envelope:incoming:8032:6240:0.0"], "from where it is at the mix's start host time")
        XCTAssertEqual(incoming.playCalls, 0, "the prerolled deck already runs")
        XCTAssertEqual(incoming.gain, 1)
        XCTAssertEqual(outgoing.envelopeBassAt, 0.5)
        let mixState = try XCTUnwrap(coordinator.snapshot()["mixState"] as? [String: Any])
        XCTAssertEqual(mixState["mode"] as? String, "beatmatch")
        XCTAssertEqual(mixState["bassHandoff"] as? Bool, true)
        XCTAssertEqual(events.last { $0.name == "transitionStarted" }?.payload["type"] as? String, "crossfade")

        incoming.envelopeProgress = 1
        scheduler.advance(byMs: 40)
        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(incoming.rate, 1.04, accuracy: 0.0001, "the new track keeps the ratio after the mix")

        scheduler.advance(byMs: 2000)
        XCTAssertEqual(incoming.rate, 1.02, accuracy: 0.0001, "halfway through the 4 s restore")
        scheduler.advance(byMs: 2500)
        XCTAssertEqual(incoming.rate, 1)
    }

    func testTheTempoRestoreStopsWhenThatTrackStopsPlaying() throws {
        let (outgoing, incoming) = try prerolledQueue()
        incoming.startScheduledPlayback()
        align(outgoing, incoming, outgoingMs: 169_200)
        scheduler.advance(byMs: 60)
        align(outgoing, incoming, outgoingMs: 169_450)
        scheduler.advance(byMs: 20)
        incoming.envelopeProgress = 1
        scheduler.advance(byMs: 40)
        XCTAssertNotEqual(incoming.rate, 1)

        coordinator.previous()
        let speeds = incoming.calls.filter { $0.hasPrefix("speed:") }.count
        scheduler.advance(byMs: 5000)

        XCTAssertEqual(incoming.calls.filter { $0.hasPrefix("speed:") }.count, speeds)
    }

    /// Android's `withPrerollRoom`: a start cue with less than 1 s of incoming audio before it
    /// moves both cues later, keeping the phase.
    func testABeatmatchWithoutPrerollRoomPrerollsAtTheShiftedCues() throws {
        var early = beatmatchPlan()
        early["incomingCueMs"] = 0
        early["beatPhaseOffsetMs"] = 0
        let (outgoing, _) = try playingQueue(count: 3, plans: [early])
        scheduler.advance(byMs: 1000)
        outgoing.positionMs = 168_600
        scheduler.advance(byMs: 1000)

        let preroll = try XCTUnwrap(coordinator.mixController.prerollPlan)
        XCTAssertEqual(preroll.outgoingCueMs, 171_000)
        XCTAssertEqual(preroll.incomingCueMs, 1040)
        XCTAssertEqual(preroll.prepareIncomingCueMs, 0)
    }

    // MARK: - Review of phase 6

    func testAPlanChangedDuringThePrerollCancelsIt() throws {
        let (_, incoming) = try prerolledQueue()
        var adaptive = beatmatchPlan()
        adaptive["mode"] = "adaptive"
        adaptive["incomingTempoRatio"] = 1

        XCTAssertTrue(coordinator.setTransitionPlans(revision: "queue-rev-1", [adaptive]))

        XCTAssertFalse(coordinator.mixController.isPrerolling)
        XCTAssertEqual(incoming.rate, 1)
        XCTAssertEqual(deck(holding: "t2")?.loads.last, "t2@0", "prepared again for the new plan")
    }

    func testTheTempoRestoreEndsBeforeTheNextPreroll() throws {
        var second = beatmatchPlan()
        second["outgoingTrackId"] = "t2"
        second["incomingTrackId"] = "t3"
        let (outgoing, incoming) = try engagedMixCompleted(nextPlan: second)
        XCTAssertEqual(incoming.rate, 1.04, accuracy: 0.0001)
        let next = try XCTUnwrap(deck(holding: "t3"))
        XCTAssertTrue(next === outgoing)
        incoming.positionMs = 100_000
        next.becomeReady()
        scheduler.advance(byMs: 1000)
        XCTAssertEqual(next.seeks, [7064])
        next.send(.seekCompleted)
        incoming.positionMs = 167_600

        scheduler.advance(byMs: 1000)

        XCTAssertTrue(coordinator.mixController.isPrerolling)
        XCTAssertEqual(incoming.rate, 1, "the outgoing deck of the preroll runs at rate 1")
        let speeds = incoming.calls.filter { $0.hasPrefix("speed:") }.count
        scheduler.advance(byMs: 2000)
        XCTAssertEqual(incoming.calls.filter { $0.hasPrefix("speed:") }.count, speeds, "and the ramp is over")
    }

    func testTheTempoRestoreEndsBeforeTheNextCrossfade() throws {
        let (outgoing, incoming) = try engagedMixCompleted(nextPlan: plan("t2", "t3", outgoingCueMs: 170_000, incomingCueMs: 8000))
        incoming.positionMs = 100_000
        outgoing.becomeReady()
        scheduler.advance(byMs: 1000)
        XCTAssertEqual(outgoing.seeks, [8000])
        outgoing.send(.seekCompleted)
        XCTAssertNotEqual(incoming.rate, 1, "still ramping")
        incoming.positionMs = 169_450

        scheduler.advance(byMs: 1000)

        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(incoming.rate, 1, "the outgoing envelope runs at rate 1")
    }

    func testRestartingTheTrackEndsTheTempoRestore() throws {
        let (_, incoming) = try engagedMixCompleted()
        XCTAssertEqual(incoming.rate, 1.04, accuracy: 0.0001)

        coordinator.jumpTo(1, autoplay: true)
        let restarted = try XCTUnwrap(deck(holding: "t2"))
        let speeds = restarted.calls.filter { $0.hasPrefix("speed:") }.count
        scheduler.advance(byMs: 2000)

        XCTAssertEqual(coordinator.currentTrack?.id, "t2")
        XCTAssertEqual(restarted.rate, 1, "the restarted track plays at its own tempo")
        XCTAssertEqual(restarted.calls.filter { $0.hasPrefix("speed:") }.count, speeds)
    }

    func testNowPlayingPublishesTheDeckTempo() throws {
        _ = try engagedMixCompleted()

        XCTAssertEqual(infoCenter.nowPlayingInfo?[MPNowPlayingInfoPropertyPlaybackRate] as? Double ?? 0, 1.04, accuracy: 0.0001)
        scheduler.advance(byMs: 4500)
        XCTAssertEqual(infoCenter.nowPlayingInfo?[MPNowPlayingInfoPropertyPlaybackRate] as? Double, 1)
    }

    func testABeatmatchPlanGetsACheckWhereItsPrerollWindowOpens() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, plans: [beatmatchPlan()])
        scheduler.advance(byMs: 1000)
        incoming.send(.seekCompleted)
        outgoing.positionMs = 167_400
        scheduler.advance(byMs: 1000)
        XCTAssertFalse(coordinator.mixController.isPrerolling)

        outgoing.positionMs = 167_500
        scheduler.advance(byMs: 100)

        XCTAssertTrue(coordinator.mixController.isPrerolling, "not a second later")
    }

    func testAPauseDuringThePrerollReleasesTheStandbyAndPreparesItAgain() throws {
        let (_, incoming) = try prerolledQueue()

        coordinator.pause()

        XCTAssertFalse(coordinator.mixController.isPrerolling)
        XCTAssertEqual(incoming.rate, 1)
        XCTAssertFalse(incoming.hasScheduledStart)
        XCTAssertEqual(deck(holding: "t2")?.loads.last, "t2@0")
    }

    func testAnOutOfPhasePrerollMixesTheSameWindowAsACrossfade() throws {
        let (outgoing, incoming) = try prerolledQueue()
        incoming.startScheduledPlayback()
        align(outgoing, incoming, outgoingMs: 169_200, incomingLagMs: 40)
        scheduler.advance(byMs: 60)
        align(outgoing, incoming, outgoingMs: 169_450, incomingLagMs: 40)
        scheduler.advance(byMs: 20)

        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(incoming.rate, 1)
        XCTAssertEqual((coordinator.snapshot()["mixState"] as? [String: Any])?["mode"] as? String, "crossfade")
        XCTAssertTrue(incoming.calls.contains { $0.hasPrefix("envelope:incoming:") && $0.hasSuffix(":6000:0.0") })
    }

    // MARK: - What never mixes

    func testAnAlbumInOrderStaysGaplessWithSmartMixOn() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, sameAlbum: true)

        reachTheFallbackCue(outgoing)
        outgoing.positionMs = 178_500
        outgoing.send(.approachingEnd)

        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertFalse((outgoing.calls + incoming.calls).contains { $0.hasPrefix("envelope") })
        XCTAssertTrue(coordinator.isHandoffScheduled)
        XCTAssertEqual((coordinator.snapshot()["mixState"] as? [String: Any])?["mode"] as? String, "gapless")
    }

    func testRepeatOneAndTheQueueEndNeverMix() throws {
        let (outgoing, _) = try playingQueue(count: 2)
        coordinator.setRepeat("one")

        reachTheFallbackCue(outgoing)

        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        coordinator.setRepeat("off")
        coordinator.jumpTo(1, autoplay: true)
        let last = try XCTUnwrap(deck(holding: "t2"))
        last.becomeReady()
        reachTheFallbackCue(last)
        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertFalse(names.contains("transitionStarted"))
    }

    /// Repeat one must not even evaluate the edge: a fall-back there would keep the edge gapless
    /// once repeat is off again.
    func testRepeatOneLeavesTheEdgeFreeToMixOnceItIsOff() throws {
        let (outgoing, _) = try playingQueue(count: 3)
        coordinator.setRepeat("one")
        outgoing.positionMs = 179_000
        scheduler.advance(byMs: 1000)

        coordinator.setRepeat("off")
        coordinator.seekTo(175_400)
        try XCTUnwrap(deck(holding: "t2")).becomeReady()
        scheduler.advance(byMs: 1000)

        XCTAssertTrue(coordinator.mixController.isTransitionActive)
    }

    func testTurningSmartMixOffWithACuedStandbyRewindsItBeforeTheGaplessHandOff() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, plans: [plan("t1", "t2", outgoingCueMs: 170_000, incomingCueMs: 8000)])
        scheduler.advance(byMs: 1000)
        incoming.send(.seekCompleted)
        coordinator.setCrossfadeMs(0)

        outgoing.positionMs = 178_500
        outgoing.send(.approachingEnd)

        XCTAssertFalse(coordinator.isHandoffScheduled, "a gapless start from the mix cue would skip 8 s")
        XCTAssertEqual(incoming.seeks, [8000, 0])
        incoming.send(.seekCompleted)
        XCTAssertTrue(coordinator.isHandoffScheduled)
    }

    func testSmartMixOffNeverStartsAMixAndTurningItOffCancelsOne() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, crossfadeMs: 0)
        reachTheFallbackCue(outgoing)
        XCTAssertFalse(coordinator.mixController.isTransitionActive)

        coordinator.setCrossfadeMs(4000)
        scheduler.advance(byMs: 20)
        XCTAssertTrue(coordinator.mixController.isTransitionActive)

        coordinator.setCrossfadeMs(0)

        XCTAssertEqual(lastCancellation?["reason"] as? String, "disabled")
        assertOutgoingAloneAudible(outgoing, incoming)
        XCTAssertEqual(names.filter { $0 == "crossfadeChanged" }.count, 2)
    }

    func testManualNextSeekPauseAndStopCancelAMixAndNeverBecomeOne() async throws {
        for (reason, action) in [
            ("skip", { (coordinator: NativePlaybackCoordinator) in coordinator.next() }),
            ("seek", { $0.seekTo(60_000) }),
            ("pause", { $0.pause() }),
            ("stop", { $0.stop() }),
        ] as [(String, (NativePlaybackCoordinator) -> Void)] {
            coordinator.shutdown()
            try await setUp()
            let (outgoing, _) = try playingQueue(count: 3)
            reachTheFallbackCue(outgoing)
            XCTAssertTrue(coordinator.mixController.isTransitionActive, reason)

            action(coordinator)

            XCTAssertFalse(coordinator.mixController.isTransitionActive, reason)
            XCTAssertEqual(lastCancellation?["reason"] as? String, reason)
            XCTAssertEqual(lastCancellation?["afterHandoff"] as? Bool, false, reason)
            XCTAssertTrue(decks.allSatisfy { $0.envelopeRole == nil }, reason)
            XCTAssertTrue(automaticTrackChanges.isEmpty, reason)
            XCTAssertEqual(names.filter { $0 == "transitionStarted" }.count, 1, reason)
        }
    }

    func testAManualNextWithoutAMixLoadsTheNextTrackFromItsStart() throws {
        let (_, incoming) = try playingQueue(count: 3, plans: [plan("t1", "t2", outgoingCueMs: 170_000, incomingCueMs: 8000)])
        scheduler.advance(byMs: 1000)
        incoming.send(.seekCompleted)
        XCTAssertEqual(incoming.seeks, [8000])

        coordinator.next()

        XCTAssertEqual(coordinator.currentTrack?.id, "t2")
        XCTAssertEqual(incoming.seeks, [8000, 0], "a skip plays the track from its start, not from the mix cue")
        XCTAssertFalse(names.contains("transitionStarted"))
        XCTAssertEqual(events.last { $0.name == "trackChanged" }?.payload["reason"] as? String, "seek")
    }

    // MARK: - Plans and revisions

    func testPlansOfAStaleRevisionAreRejectedAndPlansApplyOnlyToTheirEdge() throws {
        let (outgoing, _) = try playingQueue(count: 3)

        XCTAssertFalse(coordinator.setTransitionPlans(revision: "queue-rev-0", [plan("t1", "t2", outgoingCueMs: 170_000, incomingCueMs: 0)]))
        XCTAssertTrue(coordinator.setTransitionPlans(revision: "queue-rev-1", [plan("t2", "t3", outgoingCueMs: 170_000, incomingCueMs: 0)]))
        XCTAssertNil(coordinator.queue.transitionPlan(from: "t1", to: "t2"))

        reachTheFallbackCue(outgoing)

        XCTAssertEqual(coordinator.activeTransitionPlan?.durationMs, 4000, "the current edge has no plan: crossfadeMs")
        XCTAssertEqual(coordinator.activeTransitionPlan?.fallbackReason, "missing_plan")
    }

    func testANewQueueRevisionDropsThePlansOfThePreviousOne() throws {
        _ = try playingQueue(count: 3)
        XCTAssertTrue(coordinator.setTransitionPlans(revision: "queue-rev-1", [plan("t1", "t2", outgoingCueMs: 170_000, incomingCueMs: 0)]))
        XCTAssertNotNil(coordinator.queue.transitionPlan(from: "t1", to: "t2"))

        coordinator.setQueue(try NativeSetQueueRequest(json: requestJSON(count: 3, revision: "queue-rev-2")))

        XCTAssertNil(coordinator.queue.transitionPlan(from: "t1", to: "t2"))
        XCTAssertFalse(coordinator.setTransitionPlans(revision: "queue-rev-1", [plan("t1", "t2", outgoingCueMs: 170_000, incomingCueMs: 0)]))
    }

    func testAPlanThatNoLongerFitsFallsBackToGaplessAndRewindsTheStandby() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, plans: [plan("t1", "t2", outgoingCueMs: 170_000, incomingCueMs: 8000)])
        scheduler.advance(byMs: 1000)
        incoming.send(.seekCompleted)

        outgoing.positionMs = 179_000
        scheduler.advance(byMs: 1000)

        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(incoming.seeks, [8000, 0])
        XCTAssertEqual((coordinator.snapshot()["mixState"] as? [String: Any])?["mode"] as? String, "gapless")
        outgoing.send(.approachingEnd)
        XCTAssertFalse(coordinator.isHandoffScheduled, "not before the standby is back at 0")

        incoming.send(.seekCompleted)

        XCTAssertTrue(coordinator.isHandoffScheduled)
        scheduler.advance(byMs: 2000)
        XCTAssertFalse(names.contains("transitionStarted"), "a fallen-back edge stays gapless")
    }

    func testAStandbyThatFailedNeverStartsAMixAndTheOutgoingTrackKeepsPlaying() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)
        incoming.fail(NativeDeckFailure(error: nil, streamError: .httpStatus(500)))

        reachTheFallbackCue(outgoing)

        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(coordinator.currentIndex, 0)
        XCTAssertTrue(outgoing.isPlaying)
        XCTAssertNil(outgoing.envelopeRole)
    }

    // MARK: - During a mix

    func testQueueEditsKeepAMixWhoseEdgeStaysAndCancelOneTheyBreak() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)
        reachTheFallbackCue(outgoing)

        let four = NativeTrack(id: "t4", url: "https://api.example/api/tracks/4/stream", album: "Album 4")
        XCTAssertTrue(coordinator.appendTracks(revision: "queue-rev-1", [four]))
        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        XCTAssertNil(lastCancellation)

        let five = NativeTrack(id: "t5", url: "https://api.example/api/tracks/5/stream", album: "Album 5")
        XCTAssertTrue(coordinator.insertTrack(revision: "queue-rev-1", at: 3, five))
        XCTAssertTrue(coordinator.reorderTrack(revision: "queue-rev-1", from: 3, to: 2))
        XCTAssertTrue(coordinator.mixController.isTransitionActive, "edits after the mixed edge keep it")
        XCTAssertNil(lastCancellation)

        XCTAssertTrue(coordinator.removeTrack(revision: "queue-rev-1", at: 1))

        XCTAssertEqual(lastCancellation?["reason"] as? String, "queue_updated")
        assertOutgoingAloneAudible(outgoing, incoming)
        XCTAssertEqual(deck(holding: "t5")?.loads.last, "t5@0", "the new neighbour preloads")
    }

    /// Review of phase 5: a mix shorter than the gapless lead used to lose its edge to the
    /// gapless hand-off armed 2 s before the end.
    func testAShortMixIsNotPreemptedByTheGaplessHandOff() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, crossfadeMs: 1000)
        outgoing.positionMs = 178_100
        outgoing.send(.approachingEnd)

        XCTAssertNil(incoming.scheduledHostTime, "a pending mix keeps the gapless hand-off unarmed")

        outgoing.positionMs = 178_450
        scheduler.advance(byMs: 1000)

        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(coordinator.activeTransitionPlan?.durationMs, 1000)
    }

    /// Review of phase 5: a standby ready less than 2 s before the end goes to the plan's cue
    /// once, without the gapless rewind fighting it, and mixes if the time is enough.
    func testALateStandbyIsCuedOnceAndStillMixes() throws {
        coordinator.setQueue(try NativeSetQueueRequest(json: requestJSON(count: 3, plans: [plan("t1", "t2", outgoingCueMs: 0, incomingCueMs: 1000)])))
        let outgoing = try XCTUnwrap(deck(holding: "t1"))
        outgoing.becomeReady()
        let incoming = try XCTUnwrap(deck(holding: "t2"))
        outgoing.positionMs = 178_300
        scheduler.advance(byMs: 1000)

        incoming.becomeReady()
        XCTAssertNil(incoming.scheduledHostTime)
        scheduler.advance(byMs: 20)
        incoming.send(.seekCompleted)
        scheduler.advance(byMs: 20)

        XCTAssertEqual(incoming.seeks, [1000])
        XCTAssertTrue(coordinator.mixController.isTransitionActive)
    }

    /// When the late standby leaves too little time, the trigger falls back and the gapless
    /// hand-off is armed from 0.
    func testALateStandbyWithoutTimeFallsBackToGapless() throws {
        coordinator.setQueue(try NativeSetQueueRequest(json: requestJSON(count: 3, plans: [plan("t1", "t2", outgoingCueMs: 0, incomingCueMs: 1000)])))
        let outgoing = try XCTUnwrap(deck(holding: "t1"))
        outgoing.becomeReady()
        let incoming = try XCTUnwrap(deck(holding: "t2"))
        outgoing.positionMs = 178_700
        scheduler.advance(byMs: 1000)

        incoming.becomeReady()
        scheduler.advance(byMs: 20)

        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(incoming.seeks, [], "never cued away from 0")
        XCTAssertNotNil(incoming.scheduledHostTime, "the gapless hand-off is armed")
    }

    /// A mix that falls back with the standby already at 0 (no seek to wait for) arms the
    /// gapless hand-off right away.
    func testAFallBackWithTheStandbyAtZeroArmsTheGaplessHandOff() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, crossfadeMs: 1000)
        outgoing.positionMs = 179_300
        outgoing.send(.approachingEnd)
        XCTAssertNil(incoming.scheduledHostTime, "the mix is still pending")

        scheduler.advance(byMs: 1000)

        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertNotNil(incoming.scheduledHostTime, "the fall-back arms the gapless hand-off")
    }

    /// Review of phase 5: edits before the mixed edge move the indices the transition events
    /// report.
    func testTransitionEventsFollowEditsBeforeTheMixedEdge() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)
        reachTheFallbackCue(outgoing)
        let zero = NativeTrack(id: "t0", url: "https://api.example/api/tracks/0/stream", album: "Album 0")

        XCTAssertTrue(coordinator.insertTrack(revision: "queue-rev-1", at: 0, zero))
        XCTAssertTrue(coordinator.insertTrack(revision: "queue-rev-1", at: 0, NativeTrack(id: "tx", url: "https://api.example/x", album: "X")))
        XCTAssertTrue(coordinator.removeTrack(revision: "queue-rev-1", at: 0))
        XCTAssertTrue(coordinator.reorderTrack(revision: "queue-rev-1", from: 0, to: 3))
        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        incoming.startScheduledPlayback()
        incoming.envelopeProgress = 0.3
        scheduler.advance(byMs: 300)

        let progress = try XCTUnwrap(events.last { $0.name == "transitionProgress" }?.payload)
        XCTAssertEqual(progress["outgoingIndex"] as? Int, 0)
        XCTAssertEqual(progress["incomingIndex"] as? Int, 1)
        XCTAssertEqual(coordinator.queue.track(at: 0)?.id, "t1")
    }

    func testBufferingBeforeTheIncomingStartIsNotAStarvationButAfterItIs() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)
        reachTheFallbackCue(outgoing)

        incoming.send(.bufferingChanged(true))
        XCTAssertTrue(coordinator.mixController.isTransitionActive, "waiting for its host time is not a stall")

        incoming.startScheduledPlayback()
        incoming.send(.playingChanged(true))
        incoming.stall()

        XCTAssertEqual(lastCancellation?["reason"] as? String, "incoming_deck_starved")
        assertOutgoingAloneAudible(outgoing, incoming)
        XCTAssertEqual(deck(holding: "t2")?.loads.last, "t2@0", "the standby prepares again")
    }

    func testTheOutgoingItemEndingMidMixCompletesWithOneTrackChange() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)
        reachTheFallbackCue(outgoing)
        incoming.startScheduledPlayback()

        outgoing.end()

        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(coordinator.currentTrack?.id, "t2")
        XCTAssertEqual(automaticTrackChanges.map(\.index), [1])
        XCTAssertFalse(names.contains("queueEnded"))
        XCTAssertNil(incoming.envelopeRole)
    }

    func testVolumeDuringAMixReachesBothDecks() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)
        reachTheFallbackCue(outgoing)

        coordinator.setVolume(0.3)

        XCTAssertEqual(outgoing.gain, 0.3)
        XCTAssertEqual(incoming.gain, 0.3)
    }

    // MARK: - Audit fixes

    func testVolumeDuringAPrerollKeepsTheIncomingDeckMutedUntilTheMixStarts() throws {
        let (outgoing, incoming) = try prerolledQueue()

        coordinator.setVolume(0.3)

        XCTAssertEqual(outgoing.gain, 0.3)
        XCTAssertEqual(incoming.gain, 0, "a prerolling deck must stay silent")
        incoming.startScheduledPlayback()
        align(outgoing, incoming, outgoingMs: 169_200)
        scheduler.advance(byMs: 60)
        align(outgoing, incoming, outgoingMs: 169_450)
        scheduler.advance(byMs: 20)
        XCTAssertTrue(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(incoming.gain, 0.3, "the mix gives it the volume set meanwhile")
    }

    func testVolumeDuringACancelledPrerollReachesTheStandbyWhenItEnds() throws {
        let (_, incoming) = try prerolledQueue()

        coordinator.setVolume(0.4)
        XCTAssertEqual(incoming.gain, 0)
        coordinator.pause()

        XCTAssertEqual(deck(holding: "t2")?.gain, 0.4)
    }

    func testTheListenerRateReachesBothDecksAndNowPlaying() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)

        coordinator.setPlaybackRate(1.03)

        XCTAssertEqual(outgoing.baseRate, 1.03)
        XCTAssertEqual(incoming.baseRate, 1.03)
        XCTAssertEqual(outgoing.rate, 1, "the mix tempo stays its own")
        XCTAssertEqual(infoCenter.nowPlayingInfo?[MPNowPlayingInfoPropertyPlaybackRate] as? Double ?? 0, 1.03, accuracy: 0.0001)
        XCTAssertNil(coordinator.snapshot()["playbackRate"], "the contract's snapshot has no rate")
    }

    func testTheListenerRateWaitsForAPrerollAndComposesWithTheBeatmatchTempo() throws {
        let (outgoing, incoming) = try prerolledQueue()

        coordinator.setPlaybackRate(0.97)
        XCTAssertEqual(outgoing.baseRate, 1, "the phase is measured at the rate the preroll started with")
        XCTAssertEqual(incoming.baseRate, 1)

        coordinator.pause()
        XCTAssertEqual(outgoing.baseRate, 0.97)
        XCTAssertEqual(deck(holding: "t2")?.baseRate, 0.97)
    }

    func testAPrerollSchedulesItsStartAtTheComposedRate() throws {
        let (outgoing, incoming) = try playingQueue(count: 3, plans: [beatmatchPlan()])
        coordinator.setPlaybackRate(1.03)
        scheduler.advance(byMs: 1000)
        incoming.send(.seekCompleted)
        outgoing.positionMs = 167_600
        scheduler.advance(byMs: 1000)

        XCTAssertTrue(coordinator.mixController.isPrerolling)
        XCTAssertEqual(try XCTUnwrap(incoming.scheduledHostTime).seconds, 1000 + 2.4 - 1.0 / 1.03, accuracy: 1e-6)
    }

    func testAFailedStandbyIsLoadedAgainWithABackoff() throws {
        let (_, incoming) = try playingQueue(count: 3)
        incoming.fail(NativeDeckFailure(error: nil, streamError: .httpStatus(500)))
        let loads = { self.decks.flatMap(\.loads).filter { $0 == "t2@0" }.count }
        XCTAssertEqual(loads(), 1)

        scheduler.advance(byMs: 1900)
        XCTAssertEqual(loads(), 1)
        scheduler.advance(byMs: 100)
        XCTAssertEqual(loads(), 2, "first retry after 2 s")

        try XCTUnwrap(deck(holding: "t2")).fail(NativeDeckFailure(error: nil, streamError: .httpStatus(500)))
        scheduler.advance(byMs: 3900)
        XCTAssertEqual(loads(), 2)
        scheduler.advance(byMs: 100)
        XCTAssertEqual(loads(), 3, "then after 4 s")
    }

    func testARecoveredNetworkRetriesAFailedStandbyAtOnce() throws {
        let monitor = FakeNetworkMonitor()
        coordinator = NativePlaybackCoordinator(
            deckFactory: { [unowned self] in
                let deck = FakeDeck()
                self.decks.append(deck)
                return deck
            },
            checkpointStore: PlaybackCheckpointStore(fileURL: directory.appendingPathComponent("checkpoint-2.json")),
            durableLog: NativeDurableEventLog(fileURL: directory.appendingPathComponent("events-2.jsonl"), maxEntries: 100),
            audioSession: AudioSessionCoordinator(session: FakeAudioSession(), notificationCenter: NotificationCenter()),
            nowPlaying: NowPlayingController(infoCenter: infoCenter, commands: FakeRemoteCommands(), artworkLoader: FakeArtworkLoader()),
            networkMonitor: monitor,
            clock: clock,
            scheduler: scheduler
        )
        let (_, incoming) = try playingQueue(count: 3)
        incoming.fail(NativeDeckFailure(error: URLError(.notConnectedToInternet), streamError: nil))

        monitor.change(true)

        XCTAssertEqual(decks.flatMap(\.loads).filter { $0 == "t2@0" }.count, 2)
    }

    func testAStandbyThatIsNeitherReadyNorLoadingAtTheCueFallsBackToGapless() throws {
        let (outgoing, incoming) = try playingQueue(count: 3)
        incoming.fail(NativeDeckFailure(error: nil, streamError: .httpStatus(500)))

        reachTheFallbackCue(outgoing)

        let mixState = try XCTUnwrap(coordinator.snapshot()["mixState"] as? [String: Any])
        XCTAssertEqual(mixState["mode"] as? String, "gapless", "the edge fell back instead of polling for a standby")
        scheduler.advance(byMs: 1000)
        let next = try XCTUnwrap(deck(holding: "t2"), "the retry loaded it again")
        next.becomeReady()
        outgoing.positionMs = 178_500
        outgoing.send(.approachingEnd)
        XCTAssertNotNil(next.scheduledHostTime, "a retried standby takes the gapless hand-off")
        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        XCTAssertEqual(next.seeks, [], "never cued for the mix it missed")
    }

    func testInTheBackgroundACuedEdgeWaitsLongerBeforeItsCue() throws {
        let (outgoing, _) = try playingQueue(count: 3)
        coordinator.setAppInForeground(false)
        outgoing.positionMs = 160_000
        outgoing.send(.playingChanged(true))

        outgoing.positionMs = 175_400
        scheduler.advance(byMs: 1000)
        XCTAssertFalse(coordinator.mixController.isTransitionActive, "asleep until close to the cue")

        scheduler.advance(byMs: 9000)
        XCTAssertTrue(coordinator.mixController.isTransitionActive)
    }

    func testTransitionEventsMatchTheContractFixtures() throws {
        let data = try Data(contentsOf: Self.fixturesURL)
        let fixtures = try XCTUnwrap((try JSONSerialization.jsonObject(with: data) as? [String: Any])?["events"] as? [String: [String: Any]])
        let (outgoing, incoming) = try playingQueue(count: 4)
        reachTheFallbackCue(outgoing)
        incoming.startScheduledPlayback()
        incoming.envelopeProgress = 0.3
        scheduler.advance(byMs: 300)
        incoming.envelopeProgress = 1
        scheduler.advance(byMs: 20)
        let next = try XCTUnwrap(deck(holding: "t3"))
        next.becomeReady()
        reachTheFallbackCue(incoming)
        coordinator.pause()

        var checked: Set<String> = []
        for (name, payload) in events where name.hasPrefix("transition") || name == "mixStateChanged" {
            let fixture = try XCTUnwrap(fixtures[name], name)
            XCTAssertEqual(Set(payload.keys), Set(fixture.keys), name)
            XCTAssertTrue(JSONSerialization.isValidJSONObject(payload), name)
            if let state = payload["mixState"] as? [String: Any] {
                XCTAssertEqual(Set(state.keys), Set(try XCTUnwrap(fixture["mixState"] as? [String: Any]).keys))
            }
            checked.insert(name)
        }
        XCTAssertEqual(checked, ["transitionStarted", "transitionProgress", "transitionEnded", "transitionCancelled", "mixStateChanged"])
        XCTAssertEqual(names.filter { $0 == "transitionProgress" }.count, 2, "throttled to one every 250 ms, plus the final one")
    }

    // MARK: - Helpers

    private var names: [String] { events.map(\.name) }

    private var automaticTrackChanges: [(index: Int, trackId: String)] {
        events.filter { $0.name == "trackChanged" && $0.payload["reason"] as? String == "auto" }
            .map { ($0.payload["index"] as? Int ?? -1, $0.payload["trackId"] as? String ?? "") }
    }

    private var lastCancellation: [String: Any]? {
        events.last { $0.name == "transitionCancelled" }?.payload
    }

    private func deck(holding trackId: String) -> FakeDeck? {
        decks.last { $0.track?.id == trackId }
    }

    /// The fallback plan of a 180 s track with 4 s of crossfade cues at 175 950 ms; the mix is
    /// due once the position plus the start lead reaches it, minus the safety lead.
    private func reachTheFallbackCue(_ deck: FakeDeck) {
        deck.positionMs = 175_400
        scheduler.advance(byMs: 1000)
    }

    private func assertOutgoingAloneAudible(_ outgoing: FakeDeck, _ incoming: FakeDeck, line: UInt = #line) {
        XCTAssertFalse(coordinator.mixController.isTransitionActive, line: line)
        XCTAssertTrue(outgoing.isPlaying, line: line)
        XCTAssertNil(outgoing.envelopeRole, line: line)
        XCTAssertFalse(incoming.isPlaying, line: line)
        XCTAssertEqual(coordinator.currentIndex, 0, line: line)
    }

    /// An engaged t1 → t2 beatmatch run to completion, leaving t2 at 1.04 and its restore running.
    private func engagedMixCompleted(nextPlan: [String: Any]? = nil) throws -> (FakeDeck, FakeDeck) {
        var plans = [beatmatchPlan()]
        if let nextPlan { plans.append(nextPlan) }
        let (outgoing, incoming) = try prerolledQueue(plans: plans)
        incoming.startScheduledPlayback()
        align(outgoing, incoming, outgoingMs: 169_200)
        scheduler.advance(byMs: 60)
        align(outgoing, incoming, outgoingMs: 169_450)
        scheduler.advance(byMs: 20)
        XCTAssertTrue(coordinator.mixController.isBeatmatching)
        incoming.envelopeProgress = 1
        scheduler.advance(byMs: 40)
        XCTAssertFalse(coordinator.mixController.isTransitionActive)
        return (outgoing, incoming)
    }

    /// t1 → t2 with a beatmatch plan, the standby at its prepare cue and the preroll begun.
    private func prerolledQueue(plans: [[String: Any]]? = nil) throws -> (FakeDeck, FakeDeck) {
        let (outgoing, incoming) = try playingQueue(count: 3, plans: plans ?? [beatmatchPlan()])
        scheduler.advance(byMs: 1000)
        incoming.send(.seekCompleted)
        outgoing.positionMs = 167_600
        scheduler.advance(byMs: 1000)
        XCTAssertTrue(coordinator.mixController.isPrerolling)
        return (outgoing, incoming)
    }

    /// Places both decks where an in-phase beatmatch has them, the incoming one `incomingLagMs`
    /// of outgoing time behind.
    private func align(_ outgoing: FakeDeck, _ incoming: FakeDeck, outgoingMs: Int64, incomingLagMs: Int64 = 0) {
        outgoing.positionMs = outgoingMs
        incoming.positionMs = 8104 + Int64((Double(outgoingMs - 170_000 - incomingLagMs) * 1.04).rounded())
    }

    private func beatmatchPlan() -> [String: Any] {
        var beatmatch = plan("t1", "t2", outgoingCueMs: 170_000, incomingCueMs: 8000)
        beatmatch["mode"] = "beatmatch"
        beatmatch["incomingTempoRatio"] = 1.04
        beatmatch["beatPhaseOffsetMs"] = 100
        beatmatch["incomingGainDb"] = 0
        beatmatch["bassHandoff"] = "balanced"
        return beatmatch
    }

    private func playingQueue(
        count: Int,
        crossfadeMs: Int = 4000,
        plans: [[String: Any]] = [],
        sameAlbum: Bool = false
    ) throws -> (FakeDeck, FakeDeck) {
        coordinator.setQueue(try NativeSetQueueRequest(json: requestJSON(count: count, crossfadeMs: crossfadeMs, plans: plans, sameAlbum: sameAlbum)))
        let active = try XCTUnwrap(deck(holding: "t1"))
        active.becomeReady()
        let standby = try XCTUnwrap(deck(holding: "t2"))
        standby.becomeReady()
        return (active, standby)
    }

    private func requestJSON(
        count: Int,
        crossfadeMs: Int = 4000,
        plans: [[String: Any]] = [],
        sameAlbum: Bool = false,
        revision: String = "queue-rev-1"
    ) -> [String: Any] {
        [
            "revision": revision,
            "tracks": (1...count).map { number -> [String: Any] in
                [
                    "id": "t\(number)",
                    "url": "https://api.example/api/tracks/\(number)/stream",
                    "title": "Track \(number)",
                    "artist": "Artist",
                    "album": sameAlbum ? "Album" : "Album \(number)",
                    "durationMs": 180_000,
                ]
            },
            "currentIndex": 0,
            "autoplay": true,
            "crossfadeMs": crossfadeMs,
            "volume": 1,
            "transitionPlans": plans,
        ]
    }

    private func plan(_ outgoing: String, _ incoming: String, outgoingCueMs: Int64, incomingCueMs: Int64) -> [String: Any] {
        [
            "plannerVersion": 2,
            "outgoingTrackId": outgoing,
            "incomingTrackId": incoming,
            "mode": "adaptive",
            "durationMs": 6000,
            "outgoingCueMs": outgoingCueMs,
            "incomingCueMs": incomingCueMs,
            "handoffProgress": 0.5,
            "outgoingGainDb": 0,
            "incomingGainDb": -1.5,
            "curve": "equal-power",
            "bassHandoff": "none",
            "confidence": 0.8,
        ]
    }
}
