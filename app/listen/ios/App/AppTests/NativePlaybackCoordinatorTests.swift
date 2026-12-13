import AVFoundation
import MediaPlayer
import XCTest
@testable import App

@MainActor
final class NativePlaybackCoordinatorTests: XCTestCase {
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
    private var session: FakeAudioSession!
    private var notifications: NotificationCenter!
    private var commands: FakeRemoteCommands!
    private var infoCenter: FakeInfoCenter!
    private var network: FakeNetworkMonitor!
    private var events: [(name: String, payload: [String: Any])] = []
    private var coordinator: NativePlaybackCoordinator!

    private var checkpointURL: URL { directory.appendingPathComponent("checkpoint.json") }
    private var logURL: URL { directory.appendingPathComponent("events.jsonl") }

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativePlaybackCoordinatorTests-\(UUID().uuidString)", isDirectory: true)
        clock = TestClock()
        scheduler = ManualScheduler(clock: clock)
        coordinator = makeCoordinator()
    }

    override func tearDown() async throws {
        coordinator?.shutdown()
        try? FileManager.default.removeItem(at: directory)
    }

    // MARK: - Queue and gapless

    func testSetQueueLoadsTheCurrentTrackClaimsTheSessionAndPreloadsTheNext() {
        coordinator.setQueue(request(count: 3, index: 1, positionMs: 1500))

        let active = deck(holding: "t2")
        XCTAssertEqual(active?.loads, ["t2@1500"])
        XCTAssertEqual(active?.wantsPlay, true)
        XCTAssertEqual(coordinator.playbackState, "buffering")
        XCTAssertTrue(coordinator.ownsSession)
        XCTAssertEqual(session.configureCount, 1)
        XCTAssertEqual(session.activeCalls, [true])
        XCTAssertTrue(commands.isRegistered)
        XCTAssertTrue(network.isStarted)

        active?.becomeReady()

        XCTAssertEqual(coordinator.playbackState, "playing")
        XCTAssertTrue(coordinator.isPlaying)
        XCTAssertEqual(deck(holding: "t3")?.loads, ["t3@0"])
        XCTAssertEqual(eventNames.filter { $0 == "stateChanged" }.count, 2)
        XCTAssertEqual(eventNames.filter { $0 == "bufferingChanged" }, ["bufferingChanged", "bufferingChanged"])
    }

    func testTracksWithoutAUrlAreDroppedAndTheStartIndexFollows() throws {
        var json = requestJSON(count: 3, index: 2)
        var tracks = try XCTUnwrap(json["tracks"] as? [[String: Any]])
        tracks[0]["url"] = ""
        json["tracks"] = tracks
        coordinator.setQueue(try NativeSetQueueRequest(json: json))

        XCTAssertEqual(coordinator.queue.count, 2)
        XCTAssertEqual(coordinator.currentIndex, 1)
        XCTAssertEqual(coordinator.currentTrack?.id, "t3")
    }

    func testGaplessHandOffStartsTheStandbyAtTheEndHostTimeAndChangesTrackOnce() throws {
        let (active, standby) = try playingQueue(count: 3)
        active.positionMs = 178_500

        active.send(.approachingEnd)

        XCTAssertTrue(coordinator.isHandoffScheduled)
        let scheduled = try XCTUnwrap(standby.scheduledHostTime)
        XCTAssertEqual(scheduled.seconds, try XCTUnwrap(active.hostTime(ofItemMs: 180_000)).seconds, accuracy: 1e-9)

        standby.startScheduledPlayback()
        active.end()

        XCTAssertEqual(coordinator.currentIndex, 1)
        XCTAssertEqual(coordinator.currentTrack?.id, "t2")
        let trackChanges = events.filter { $0.name == "trackChanged" && $0.payload["reason"] as? String != "playlist" }
        XCTAssertEqual(trackChanges.count, 1)
        XCTAssertEqual(trackChanges.first?.payload["reason"] as? String, "auto")
        XCTAssertEqual(trackChanges.first?.payload["index"] as? Int, 1)
        XCTAssertEqual(standby.loads, ["t2@0"], "the standby deck took over without reloading")
        XCTAssertEqual(active.loads.last, "t3@0", "the old active deck preloads the next track")
        XCTAssertEqual(
            coordinator.durableEvents().compactMap { ($0["payload"] as? [String: Any])?["reason"] as? String },
            ["playlist", "auto"]
        )
    }

    func testAnEndArrivingBeforeTheScheduledStartLeavesThePreciseStartAlone() throws {
        let (active, standby) = try playingQueue(count: 3)
        active.positionMs = 179_000
        active.send(.approachingEnd)
        let scheduled = try XCTUnwrap(standby.scheduledHostTime)

        active.end()

        XCTAssertEqual(coordinator.currentTrack?.id, "t2")
        XCTAssertEqual(standby.playCalls, 0, "play() would replace the host-time start")
        XCTAssertEqual(standby.scheduledHostTime, scheduled)
        XCTAssertTrue(standby.hasScheduledStart)
        standby.startScheduledPlayback()
        XCTAssertTrue(coordinator.isPlaying)
        XCTAssertEqual(events.filter { $0.name == "trackChanged" }.count, 2)
    }

    func testAnEndWithoutAScheduledStartStillStartsTheStandby() throws {
        let (active, standby) = try playingQueue(count: 3)

        active.end()

        XCTAssertEqual(coordinator.currentTrack?.id, "t2")
        XCTAssertEqual(standby.playCalls, 1)
        XCTAssertTrue(standby.isPlaying)
    }

    func testAStallAfterTheHandOffWasScheduledCancelsItAndResumingReArmsIt() throws {
        let (active, standby) = try playingQueue(count: 3)
        active.positionMs = 179_000
        active.send(.approachingEnd)
        XCTAssertTrue(coordinator.isHandoffScheduled)

        active.stall()

        XCTAssertFalse(coordinator.isHandoffScheduled)
        XCTAssertNil(standby.scheduledHostTime, "the standby must not start over the stalled track")
        XCTAssertEqual(standby.cancelledSchedules, 1)
        XCTAssertEqual(coordinator.currentTrack?.id, "t1")

        active.resume()

        XCTAssertTrue(coordinator.isHandoffScheduled)
        XCTAssertNotNil(standby.scheduledHostTime)
    }

    func testAnActiveDeckStoppingAtItsEndKeepsTheScheduledHandOff() throws {
        let (active, standby) = try playingQueue(count: 3)
        active.positionMs = 179_000
        active.send(.approachingEnd)

        active.positionMs = active.durationMs
        active.isPlaying = false
        active.send(.playingChanged(false))

        XCTAssertTrue(coordinator.isHandoffScheduled)
        XCTAssertNotNil(standby.scheduledHostTime)
    }

    func testSetQueueReportsAPlaylistTrackChangeLikeAndroid() throws {
        coordinator.setQueue(request(count: 3, index: 1, positionMs: 1500))

        let changes = events.filter { $0.name == "trackChanged" }.map(\.payload)
        XCTAssertEqual(changes.count, 1)
        XCTAssertEqual(changes.first?["reason"] as? String, "playlist")
        XCTAssertEqual(changes.first?["index"] as? Int, 1)
        XCTAssertEqual(changes.first?["trackId"] as? String, "t2")
        XCTAssertEqual(changes.first?["positionMs"] as? Int64, 1500)
        XCTAssertEqual(changes.first?["isPlaying"] as? Bool, false)
        XCTAssertEqual(eventNames.filter { $0 == "stateChanged" }.count, 1)
        XCTAssertEqual(coordinator.durableEvents().count, 1, "trackChanged is durable")

        coordinator.setQueue(try NativeSetQueueRequest(json: ["revision": "empty", "tracks": [Any]()]))
        let cleared = try XCTUnwrap(events.last { $0.name == "trackChanged" }?.payload)
        XCTAssertEqual(cleared["reason"] as? String, "playlist")
        XCTAssertEqual(cleared["trackId"] as? String, "")
        XCTAssertEqual(cleared["index"] as? Int, 0)

        events.removeAll()
        coordinator.setQueue(try NativeSetQueueRequest(json: ["revision": "still-empty", "tracks": [Any]()]))
        XCTAssertFalse(eventNames.contains("trackChanged"), "an empty queue that stays empty changes no track")
        XCTAssertEqual(eventNames.filter { $0 == "stateChanged" }.count, 1)
    }

    func testAHandOffWaitsForTheStandbyAndIsNotScheduledTooEarly() throws {
        coordinator.setQueue(request(count: 2))
        let active = try XCTUnwrap(deck(holding: "t1"))
        active.becomeReady()
        let standby = try XCTUnwrap(deck(holding: "t2"))

        active.positionMs = 10_000
        active.send(.approachingEnd)
        XCTAssertFalse(coordinator.isHandoffScheduled)

        active.positionMs = 179_000
        active.send(.approachingEnd)
        XCTAssertFalse(coordinator.isHandoffScheduled, "the standby is still loading")

        standby.becomeReady()
        XCTAssertTrue(coordinator.isHandoffScheduled)
    }

    func testPauseAndSeekCancelAScheduledHandOff() throws {
        let (active, standby) = try playingQueue(count: 3)
        active.positionMs = 179_000
        active.send(.approachingEnd)
        XCTAssertNotNil(standby.scheduledHostTime)

        coordinator.pause()

        XCTAssertNil(standby.scheduledHostTime)
        XCTAssertFalse(coordinator.isHandoffScheduled)
        XCTAssertEqual(coordinator.playbackState, "paused")

        coordinator.play()
        active.send(.playingChanged(true))
        XCTAssertTrue(coordinator.isHandoffScheduled)
        coordinator.seekTo(60_000)
        XCTAssertFalse(coordinator.isHandoffScheduled)
        XCTAssertEqual(active.seeks, [60_000])
    }

    func testManualNextUsesThePreloadedStandbyAndReportsASeek() throws {
        let (active, standby) = try playingQueue(count: 3)

        coordinator.next()

        XCTAssertEqual(coordinator.currentIndex, 1)
        XCTAssertEqual(standby.loads, ["t2@0"])
        XCTAssertTrue(standby.wantsPlay)
        XCTAssertEqual(events.last { $0.name == "trackChanged" }?.payload["reason"] as? String, "seek")
        XCTAssertEqual(active.loads.last, "t3@0", "the old active deck preloads the next track")

        coordinator.previous()
        XCTAssertEqual(coordinator.currentIndex, 0)
        XCTAssertEqual(coordinator.currentTrack?.id, "t1")
    }

    func testTheEndOfTheQueueStopsAndReportsQueueEnded() throws {
        coordinator.setQueue(request(count: 1))
        let active = try XCTUnwrap(deck(holding: "t1"))
        active.becomeReady()

        active.end()

        XCTAssertEqual(coordinator.playbackState, "ended")
        XCTAssertFalse(coordinator.isPlaying)
        XCTAssertEqual(eventNames.last, "queueEnded")
        XCTAssertEqual(session.activeCalls, [true], "the session stays active until stop")
    }

    func testRepeatOneReplaysTheTrackAndRepeatAllWraps() throws {
        coordinator.setQueue(request(count: 2, repeatMode: "one"))
        let active = try XCTUnwrap(deck(holding: "t1"))
        active.becomeReady()
        let standby = try XCTUnwrap(decks.first { $0 !== active && $0.track?.id == "t1" })
        standby.becomeReady()

        active.end()

        XCTAssertEqual(coordinator.currentIndex, 0)
        XCTAssertEqual(events.last { $0.name == "trackChanged" }?.payload["reason"] as? String, "repeat")

        coordinator.setRepeat("all")
        coordinator.jumpTo(1, autoplay: true)
        coordinator.next()
        XCTAssertEqual(coordinator.currentIndex, 0)
    }

    func testQueueEditsKeepTheCurrentTrackAndRefreshTheStandby() throws {
        let (_, standby) = try playingQueue(count: 3)
        let revision = coordinator.queue.revision

        XCTAssertFalse(coordinator.insertTrack(revision: "stale", at: 0, NativeTrack(id: "x", url: "https://api.example/x")))
        XCTAssertTrue(coordinator.insertTrack(revision: revision, at: 0, NativeTrack(id: "x", url: "https://api.example/x")))
        XCTAssertEqual(coordinator.currentIndex, 1)
        XCTAssertEqual(coordinator.currentTrack?.id, "t1")

        XCTAssertTrue(coordinator.insertTrack(revision: revision, at: 2, NativeTrack(id: "y", url: "https://api.example/y")))
        XCTAssertEqual(standby.loads.last, "y@0", "the new next track replaces the preloaded one")

        XCTAssertTrue(coordinator.reorderTrack(revision: revision, from: 1, to: 3))
        XCTAssertEqual(coordinator.currentIndex, 3)
        XCTAssertEqual(coordinator.currentTrack?.id, "t1")

        XCTAssertTrue(coordinator.removeTrack(revision: revision, at: 3))
        XCTAssertEqual(coordinator.currentTrack?.id, "t3")
        XCTAssertEqual(events.last { $0.name == "trackChanged" }?.payload["reason"] as? String, "playlist")

        XCTAssertTrue(coordinator.appendTracks(revision: revision, [NativeTrack(id: "z", url: "https://api.example/z")]))
        XCTAssertEqual(coordinator.queue.tracks.map(\.id), ["x", "y", "t2", "t3", "z"])
    }

    // MARK: - Failures and recovery

    func testALostNetworkIsRecoverableAndRetriesWhenThePathReturns() throws {
        let (active, _) = try playingQueue(count: 2)
        active.positionMs = 42_000
        coordinator.drainAndDiscard()

        active.fail(NativeDeckFailure(error: URLError(.notConnectedToInternet), streamError: .connectivity(URLError.notConnectedToInternet.rawValue)))

        let error = try XCTUnwrap(events.last { $0.name == "error" }?.payload)
        XCTAssertEqual(error["networkRecoverable"] as? Bool, true)
        XCTAssertEqual(error["code"] as? Int, 2001)
        XCTAssertEqual(error["url"] as? String, "https://api.example/api/tracks/1/stream")
        XCTAssertNil(error["httpStatus"])
        XCTAssertEqual(coordinator.playbackState, "idle")

        network.change(false)
        network.change(true)
        XCTAssertEqual(active.loads.last, "t1@42000")

        active.becomeReady()
        let loads = active.loads.count
        scheduler.advance(byMs: 60_000)
        XCTAssertEqual(active.loads.count, loads, "recovery disarms once the deck is ready")
    }

    func testRecoveryRetriesOnATimerUntilItsWindowCloses() throws {
        let (active, _) = try playingQueue(count: 2)
        let failure = NativeDeckFailure(error: URLError(.timedOut), streamError: .connectivity(URLError.timedOut.rawValue))
        active.fail(failure)
        XCTAssertEqual(events.last { $0.name == "error" }?.payload["code"] as? Int, 2002)

        scheduler.advance(byMs: 5000)
        XCTAssertEqual(active.loads.count, 2)
        active.fail(failure)
        scheduler.advance(byMs: 5000)
        XCTAssertEqual(active.loads.count, 3)

        coordinator.pause()
        scheduler.advance(byMs: 60_000)
        XCTAssertEqual(active.loads.count, 3, "pausing disarms the recovery")
    }

    func testAnAuthorizationFailureReportsItsStatusAndIsNotRetried() throws {
        let (active, _) = try playingQueue(count: 2)

        active.fail(NativeDeckFailure(error: nil, streamError: .httpStatus(401)))

        let error = try XCTUnwrap(events.last { $0.name == "error" }?.payload)
        XCTAssertEqual(error["httpStatus"] as? Int, 401)
        XCTAssertEqual(error["networkRecoverable"] as? Bool, false)
        XCTAssertEqual(error["code"] as? Int, 2004)
        network.change(false)
        network.change(true)
        scheduler.advance(byMs: 60_000)
        XCTAssertEqual(active.loads.count, 1)
    }

    // MARK: - Checkpoints and durable events

    func testARestoredCheckpointAsksJsForAuthorizationBeforePlaying() throws {
        coordinator.setQueue(request(count: 3, index: 1, positionMs: 42_000))
        coordinator.pause()
        coordinator.shutdown()

        let restored = makeCoordinator()
        restored.restoreCheckpoint()
        let snapshot = restored.snapshot()
        XCTAssertEqual(snapshot["index"] as? Int, 1)
        XCTAssertEqual(snapshot["positionMs"] as? Int64, 42_000)
        XCTAssertEqual(snapshot["playbackState"] as? String, "idle")
        XCTAssertTrue(restored.queue.tracks.allSatisfy { $0.url.isEmpty && $0.authorization.isEmpty })

        restored.play()
        restored.next()

        let requests = events.filter { $0.name == "resumeAuthorizationRequired" }.map(\.payload)
        XCTAssertEqual(requests.count, 2)
        XCTAssertEqual(requests[0]["index"] as? Int, 1)
        XCTAssertEqual(requests[0]["positionMs"] as? Int64, 42_000)
        XCTAssertEqual(requests[0]["playWhenReady"] as? Bool, true)
        XCTAssertEqual(requests[1]["index"] as? Int, 2)
        XCTAssertEqual(requests[1]["positionMs"] as? Int64, 0)
        XCTAssertFalse(restored.ownsSession)
        XCTAssertTrue(decks.suffix(2).allSatisfy { $0.loads.isEmpty })

        restored.setQueue(request(count: 3, index: 2))
        XCTAssertFalse(restored.resumeAuthorizationPending)
        XCTAssertEqual(decks.suffix(2).flatMap(\.loads).first, "t3@0")
        restored.shutdown()
    }

    func testCheckpointsAndDurableEventsNeverStoreUrlsOrCredentials() throws {
        let (active, standby) = try playingQueue(count: 3)
        active.positionMs = 179_000
        active.send(.approachingEnd)
        standby.startScheduledPlayback()
        active.end()
        scheduler.advance(byMs: 6000)

        let stored = try String(contentsOf: checkpointURL, encoding: .utf8) + String(contentsOf: logURL, encoding: .utf8)
        XCTAssertTrue(stored.contains("t2"))
        for secret in ["secret", "Bearer", "media_ticket", "/stream", "authorization"] {
            XCTAssertFalse(stored.contains(secret), secret)
        }
        let checkpoint = try XCTUnwrap(PlaybackCheckpointStore(fileURL: checkpointURL).load())
        XCTAssertEqual(checkpoint.index, 1)
        XCTAssertTrue(checkpoint.playWhenReady)
    }

    func testThePositionTickerEmitsPositionsAndPlayCheckpoints() throws {
        let (active, _) = try playingQueue(count: 2)
        coordinator.setEventSink(nil)
        _ = coordinator.drainEvents()

        for second in 1...6 {
            active.positionMs = Int64(second) * 1000
            scheduler.advance(byMs: 1000)
        }

        let buffered = coordinator.drainEvents()
        XCTAssertEqual(buffered.filter { $0["event"] as? String == "positionChanged" }.count, 1, "positions coalesce without a listener")
        let checkpoints = buffered.compactMap { $0["event"] as? String == "playEventCheckpoint" ? $0["payload"] as? [String: Any] : nil }
        XCTAssertEqual(checkpoints.map { $0["positionMs"] as? Int64 }, [1000, 6000])
        XCTAssertEqual(checkpoints.first?["checkpointMs"] as? Int64, 5000)

        var live: [String] = []
        coordinator.setEventSink { name, _ in
            live.append(name)
            return true
        }
        scheduler.advance(byMs: 1000)
        XCTAssertEqual(live.filter { $0 == "positionChanged" }.count, 2, "a listener gets positions every 500 ms")

        coordinator.pause()
        live.removeAll()
        scheduler.advance(byMs: 5000)
        XCTAssertFalse(live.contains("positionChanged"))
    }

    func testInTheBackgroundTheTickerOnlyFeedsCheckpointsEveryFiveSeconds() throws {
        let (active, _) = try playingQueue(count: 2)
        var live: [(name: String, payload: [String: Any])] = []
        coordinator.setEventSink { name, payload in
            live.append((name, payload))
            return true
        }
        coordinator.setAppInForeground(false)
        live.removeAll()

        var elapsed: Int64 = 0
        while elapsed < 20_000 {
            elapsed += 250
            active.positionMs = elapsed
            scheduler.advance(byMs: 250)
        }

        XCTAssertFalse(live.contains { $0.name == "positionChanged" }, "nothing for the suspended WebView")
        let checkpoints = live.filter { $0.name == "playEventCheckpoint" }.compactMap { $0.payload["positionMs"] as? Int64 }
        XCTAssertEqual(checkpoints.count, 4)
        XCTAssertTrue(zip(checkpoints, checkpoints.dropFirst()).allSatisfy { $1 - $0 >= 5000 && $1 - $0 <= 5250 }, "\(checkpoints)")
        XCTAssertEqual(coordinator.positionTickDelayMs(), 1020, "it wakes when the next checkpoint is due")

        coordinator.setAppInForeground(true)
        XCTAssertEqual(live.last?.name, "positionChanged", "the position is published on return")
        XCTAssertEqual(live.last?.payload["positionMs"] as? Int64, 20_000)
        XCTAssertEqual(coordinator.positionTickDelayMs(), 500)
    }

    // MARK: - Session, Now Playing and commands

    func testRemoteCommandsDriveTransport() throws {
        let (active, _) = try playingQueue(count: 3)

        XCTAssertTrue(commands.send(.togglePlayPause))
        XCTAssertFalse(coordinator.playWhenReady)
        XCTAssertTrue(commands.send(.togglePlayPause))
        XCTAssertTrue(coordinator.playWhenReady)
        XCTAssertTrue(commands.send(.seek(positionMs: 30_000)))
        XCTAssertEqual(active.seeks, [30_000])
        XCTAssertTrue(commands.send(.next))
        XCTAssertEqual(coordinator.currentIndex, 1)
        XCTAssertTrue(commands.send(.pause))
        XCTAssertFalse(coordinator.playWhenReady)
    }

    func testNowPlayingShowsTheQueuePositionAndAZeroRateWhileBuffering() throws {
        coordinator.setQueue(request(count: 3, index: 1))
        var info = try XCTUnwrap(infoCenter.nowPlayingInfo)
        XCTAssertEqual(info[MPMediaItemPropertyTitle] as? String, "Track 2")
        XCTAssertEqual(info[MPNowPlayingInfoPropertyPlaybackRate] as? Double, 0)
        XCTAssertEqual(info[MPNowPlayingInfoPropertyPlaybackQueueIndex] as? Int, 1)
        XCTAssertEqual(info[MPNowPlayingInfoPropertyPlaybackQueueCount] as? Int, 3)
        XCTAssertEqual(info[MPNowPlayingInfoPropertyMediaType] as? UInt, MPNowPlayingInfoMediaType.audio.rawValue)

        try XCTUnwrap(deck(holding: "t2")).becomeReady()
        info = try XCTUnwrap(infoCenter.nowPlayingInfo)
        XCTAssertEqual(info[MPNowPlayingInfoPropertyPlaybackRate] as? Double, 1)
    }

    func testStopReleasesTheSessionNowPlayingAndCommands() throws {
        _ = try playingQueue(count: 2)

        coordinator.stop()

        XCTAssertFalse(coordinator.ownsSession)
        XCTAssertEqual(session.activeCalls, [true, false])
        XCTAssertNil(infoCenter.nowPlayingInfo)
        XCTAssertFalse(commands.isRegistered)
        XCTAssertFalse(network.isStarted)
        XCTAssertEqual(coordinator.playbackState, "idle")
    }

    func testAnInterruptionPausesAndResumesOnlyWhenTheSystemAllows() async throws {
        _ = try playingQueue(count: 2)

        postInterruption(.began)
        await drainMainQueue()
        XCTAssertFalse(coordinator.playWhenReady)

        postInterruption(.ended, shouldResume: true)
        await drainMainQueue()
        XCTAssertTrue(coordinator.playWhenReady)
        XCTAssertEqual(session.activeCalls, [true, true])

        postInterruption(.began)
        await drainMainQueue()
        coordinator.pause()
        postInterruption(.ended, shouldResume: true)
        await drainMainQueue()
        XCTAssertFalse(coordinator.playWhenReady, "a user pause during the interruption wins")
    }

    func testAnUnavailableOutputPausesWithoutResumingAfterAnInterruption() async throws {
        _ = try playingQueue(count: 2)
        postInterruption(.began)
        await drainMainQueue()

        coordinator.audioSessionRequestsPause(.outputDeviceUnavailable)
        postInterruption(.ended, shouldResume: true)
        await drainMainQueue()

        XCTAssertFalse(coordinator.playWhenReady)
    }

    func testAMediaServicesResetRebuildsTheDecksWhereTheyWere() async throws {
        let (active, _) = try playingQueue(count: 2)
        active.positionMs = 90_000
        scheduler.advance(byMs: 1000)
        active.positionMs = 0

        notifications.post(name: AVAudioSession.mediaServicesWereResetNotification, object: nil)
        await drainMainQueue()

        XCTAssertEqual(decks.count, 4)
        XCTAssertEqual(session.configureCount, 2)
        XCTAssertEqual(decks[2].loads, ["t1@90000"])
        XCTAssertTrue(decks[2].wantsPlay)
        XCTAssertEqual(session.activeCalls.last, true)
    }

    // MARK: - Contract

    func testEmittedPayloadsMatchTheContractFixtures() throws {
        let data = try Data(contentsOf: Self.fixturesURL)
        let fixtures = try XCTUnwrap((try JSONSerialization.jsonObject(with: data) as? [String: Any])?["events"] as? [String: [String: Any]])

        let (active, standby) = try playingQueue(count: 5)
        coordinator.setCrossfadeMs(4000)
        active.positionMs = 1000
        scheduler.advance(byMs: 1000)
        active.positionMs = 179_000
        active.send(.approachingEnd)
        standby.startScheduledPlayback()
        active.end()
        coordinator.jumpTo(4, autoplay: true)
        try XCTUnwrap(deck(holding: "t5")).end()
        coordinator.jumpTo(0, autoplay: true)
        try XCTUnwrap(deck(holding: "t1")).fail(NativeDeckFailure(error: nil, streamError: .httpStatus(503)))
        _ = coordinator.drainEvents()

        let restored = makeCoordinator()
        restored.restoreCheckpoint()
        restored.play()
        restored.shutdown()

        var checked: Set<String> = []
        for (name, payload) in events {
            guard let fixture = fixtures[name] else {
                XCTFail("\(name) is not in the contract fixtures")
                continue
            }
            XCTAssertEqual(Set(payload.keys), Set(fixture.keys), name)
            XCTAssertTrue(JSONSerialization.isValidJSONObject(payload), name)
            checked.insert(name)
        }
        XCTAssertEqual(checked, [
            "stateChanged", "bufferingChanged", "positionChanged", "playEventCheckpoint", "trackChanged",
            "nearQueueEnd", "queueEnded", "error", "crossfadeChanged", "resumeAuthorizationRequired",
            "mixStateChanged", "eqChanged",
        ])
    }

    func testTheSnapshotMatchesTheGetStateFixture() throws {
        let data = try Data(contentsOf: Self.fixturesURL)
        let methods = try XCTUnwrap((try JSONSerialization.jsonObject(with: data) as? [String: Any])?["methods"] as? [String: Any])
        let getState = try XCTUnwrap((methods["getState"] as? [String: Any])?["response"] as? [String: Any])
        let getQueue = try XCTUnwrap((methods["getQueue"] as? [String: Any])?["response"] as? [String: Any])

        _ = try playingQueue(count: 2)

        XCTAssertEqual(Set(coordinator.snapshot().keys), Set(getState.keys))
        XCTAssertEqual(Set(coordinator.queueSnapshot().keys), Set(getQueue.keys))
        let events = try XCTUnwrap((try JSONSerialization.jsonObject(with: data) as? [String: Any])?["events"] as? [String: Any])
        let fixtureMixState = try XCTUnwrap((events["mixStateChanged"] as? [String: Any])?["mixState"] as? [String: Any])
        let mixState = try XCTUnwrap(coordinator.snapshot()["mixState"] as? [String: Any], "an adjacent pair without Smart Mix is a confirmed gapless")
        XCTAssertEqual(Set(mixState.keys), Set(fixtureMixState.keys))
        XCTAssertEqual(mixState["mode"] as? String, "gapless")
        XCTAssertEqual(mixState["phase"] as? String, "idle")
    }

    // MARK: - Helpers

    private func makeCoordinator() -> NativePlaybackCoordinator {
        session = FakeAudioSession()
        notifications = NotificationCenter()
        commands = FakeRemoteCommands()
        infoCenter = FakeInfoCenter()
        network = FakeNetworkMonitor()
        let coordinator = NativePlaybackCoordinator(
            deckFactory: { [unowned self] in
                let deck = FakeDeck()
                self.decks.append(deck)
                return deck
            },
            checkpointStore: PlaybackCheckpointStore(fileURL: checkpointURL),
            durableLog: NativeDurableEventLog(fileURL: logURL, maxEntries: 100),
            audioSession: AudioSessionCoordinator(session: session, notificationCenter: notifications),
            nowPlaying: NowPlayingController(infoCenter: infoCenter, commands: commands, artworkLoader: FakeArtworkLoader()),
            networkMonitor: network,
            clock: clock,
            scheduler: scheduler
        )
        coordinator.setEventSink { [unowned self] name, payload in
            self.events.append((name, payload))
            return true
        }
        return coordinator
    }

    private var eventNames: [String] { events.map(\.name) }

    private func deck(holding trackId: String) -> FakeDeck? {
        decks.last { $0.track?.id == trackId }
    }

    /// A queue playing its first track with the second preloaded and ready.
    private func playingQueue(count: Int) throws -> (FakeDeck, FakeDeck) {
        coordinator.setQueue(request(count: count))
        let active = try XCTUnwrap(deck(holding: "t1"))
        active.becomeReady()
        let standby = try XCTUnwrap(deck(holding: "t2"))
        standby.becomeReady()
        return (active, standby)
    }

    private func requestJSON(count: Int, index: Int = 0, positionMs: Int64 = 0, repeatMode: String = "off") -> [String: Any] {
        [
            "revision": "queue-rev-1",
            "tracks": (1...count).map { number -> [String: Any] in
                [
                    "id": "t\(number)",
                    "entityUid": "uid-\(number)",
                    "url": "https://api.example/api/tracks/\(number)/stream?media_ticket=secret",
                    "authorization": "Bearer secret",
                    "artworkAuthorization": "Bearer secret",
                    "title": "Track \(number)",
                    "artist": "Artist",
                    "album": "Album",
                    "artwork": "https://api.example/api/albums/1/cover?token=secret",
                    "durationMs": 180_000,
                ]
            },
            "currentIndex": index,
            "positionMs": positionMs,
            "autoplay": true,
            "repeat": repeatMode,
            "crossfadeMs": 0,
            "volume": 0.8,
        ]
    }

    private func request(count: Int, index: Int = 0, positionMs: Int64 = 0, repeatMode: String = "off") -> NativeSetQueueRequest {
        try! NativeSetQueueRequest(json: requestJSON(count: count, index: index, positionMs: positionMs, repeatMode: repeatMode))
    }

    private func postInterruption(_ type: AVAudioSession.InterruptionType, shouldResume: Bool = false) {
        var info: [AnyHashable: Any] = [AVAudioSessionInterruptionTypeKey: type.rawValue]
        if type == .ended {
            info[AVAudioSessionInterruptionOptionKey] = shouldResume ? AVAudioSession.InterruptionOptions.shouldResume.rawValue : 0
        }
        notifications.post(name: AVAudioSession.interruptionNotification, object: nil, userInfo: info)
    }
}

private extension NativePlaybackCoordinator {
    func drainAndDiscard() {
        _ = drainEvents()
    }
}
