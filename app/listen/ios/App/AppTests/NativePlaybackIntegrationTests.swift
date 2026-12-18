import AVFoundation
import Capacitor
import XCTest
@testable import App

/// The real engine end to end: `NativeDeck`, `NativeStreamLoader`, the coordinator and the plugin
/// against the loopback server of the phase 1 spike. Tones of 2–3 s (WAV and AAC in m4a) are
/// written at set-up, so the suite needs no generated fixtures. Only the audio session, Now
/// Playing and the network monitor are fakes, and the decks play at zero gain.
@MainActor
final class NativePlaybackIntegrationTests: XCTestCase {
    private struct Resolution {
        var data: [String: Any]?
        var rejected = false
    }

    private var directory: URL!
    private var server: SpikeHTTPServer!
    private var coordinators: [NativePlaybackCoordinator] = []
    private var plugins: [CrateNativePlaybackPlugin] = []
    private var events: [(name: String, payload: [String: Any])] = []

    private var checkpointURL: URL { directory.appendingPathComponent("checkpoint.json") }
    private var logURL: URL { directory.appendingPathComponent("events.jsonl") }

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativePlaybackIntegrationTests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try NativeDeckTests.writeTone(to: directory.appendingPathComponent("a.wav"), seconds: 2, frequency: 440)
        try Self.writeAAC(to: directory.appendingPathComponent("b.m4a"), seconds: 2, frequency: 550)
        try NativeDeckTests.writeTone(to: directory.appendingPathComponent("c.wav"), seconds: 2, frequency: 660)
        try NativeDeckTests.writeTone(to: directory.appendingPathComponent("long.wav"), seconds: 3, frequency: 330)
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        try AVAudioSession.sharedInstance().setActive(true)
        server = try SpikeHTTPServer(root: directory)
        try await server.start()
    }

    override func tearDown() async throws {
        plugins.forEach { $0.coordinator?.shutdown() }
        plugins.removeAll()
        coordinators.forEach { $0.shutdown() }
        coordinators.removeAll()
        server?.stop()
        try? FileManager.default.removeItem(at: directory)
    }

    // MARK: - Playback

    func testAQueuePlaysThroughWithGaplessHandOffsAndOneTrackChangePerTrack() async throws {
        let coordinator = makeCoordinator()
        coordinator.setQueue(try request(["a.wav", "b.m4a", "c.wav"]))

        var handOffs = 0
        var wasScheduled = false
        try await waitFor(timeout: 20) {
            if coordinator.isHandoffScheduled, !wasScheduled { handOffs += 1 }
            wasScheduled = coordinator.isHandoffScheduled
            return self.names.contains("queueEnded")
        }

        XCTAssertEqual(trackChanges.map(\.reason), ["playlist", "auto", "auto"])
        XCTAssertEqual(trackChanges.map(\.index), [0, 1, 2])
        XCTAssertEqual(trackChanges.map(\.trackId), ["a.wav", "b.m4a", "c.wav"])
        XCTAssertEqual(handOffs, 2, "each advance starts the preloaded deck at the end host time")
        XCTAssertEqual(coordinator.playbackState, "ended")
        let durable = coordinator.durableEvents().filter { $0["event"] as? String == "trackChanged" }
        XCTAssertEqual(durable.compactMap { ($0["payload"] as? [String: Any])?["trackId"] as? String }, ["a.wav", "b.m4a", "c.wav"])
    }

    func testSeekMovesThePlayingTrackAndReportsTheNewPosition() async throws {
        let coordinator = makeCoordinator()
        coordinator.setQueue(try request(["long.wav"]))
        try await waitFor { coordinator.isPlaying }

        events.removeAll()
        coordinator.seekTo(2000)
        try await waitFor { coordinator.isPlaying && coordinator.positionMs >= 2000 }
        coordinator.pause()

        XCTAssertLessThan(coordinator.positionMs, 2600)
        let positions = events.filter { $0.name == "positionChanged" }.compactMap { $0.payload["positionMs"] as? Int64 }
        XCTAssertTrue(positions.contains { $0 >= 2000 }, "\(positions)")
        XCTAssertFalse(events.contains { $0.name == "trackChanged" })
    }

    func testNextAndPreviousSwitchTheTrackAndReportASeek() async throws {
        let coordinator = makeCoordinator()
        coordinator.setQueue(try request(["a.wav", "b.m4a", "c.wav"]))
        try await waitFor { coordinator.isPlaying }

        coordinator.next()
        try await waitFor { coordinator.isPlaying && coordinator.currentTrack?.id == "b.m4a" }
        coordinator.previous()
        try await waitFor { coordinator.isPlaying && coordinator.currentTrack?.id == "a.wav" }
        coordinator.pause()

        XCTAssertEqual(trackChanges.map(\.reason), ["playlist", "seek", "seek"])
        XCTAssertEqual(trackChanges.map(\.trackId), ["a.wav", "b.m4a", "a.wav"])
        XCTAssertLessThan(coordinator.positionMs, 1500)
    }

    // MARK: - Revisions

    func testEditsWithAStaleRevisionAreDiscarded() async throws {
        let coordinator = makeCoordinator()
        coordinator.setQueue(try request(["a.wav", "b.m4a"], autoplay: false, revision: "rev-1"))
        coordinator.setQueue(try request(["a.wav", "b.m4a", "c.wav"], autoplay: false, revision: "rev-2"))
        try await waitFor { coordinator.playbackState == "paused" }

        let extra = NativeTrack(id: "x", url: "http://127.0.0.1:\(server.port)/c.wav", authorization: SpikeHTTPServer.authorization)
        XCTAssertFalse(coordinator.appendTracks(revision: "rev-1", [extra]))
        XCTAssertFalse(coordinator.insertTrack(revision: "rev-1", at: 0, extra))
        XCTAssertFalse(coordinator.removeTrack(revision: "rev-1", at: 0))
        XCTAssertFalse(coordinator.reorderTrack(revision: "rev-1", from: 0, to: 2))

        XCTAssertEqual(coordinator.queue.revision, "rev-2")
        XCTAssertEqual(coordinator.queue.tracks.map(\.id), ["a.wav", "b.m4a", "c.wav"])
        XCTAssertEqual(coordinator.currentTrack?.id, "a.wav")
        XCTAssertTrue(coordinator.appendTracks(revision: "rev-2", [extra]))
        XCTAssertEqual(coordinator.queue.count, 4)
    }

    // MARK: - Checkpoints and durable events

    func testACheckpointIsWrittenAndAFreshCoordinatorResumesFromIt() async throws {
        let first = makeCoordinator()
        first.setQueue(try request(["a.wav", "long.wav", "c.wav"], index: 1, positionMs: 500))
        try await waitFor { first.isPlaying && first.positionMs >= 800 }
        first.pause()
        let paused = first.positionMs
        first.shutdown()

        let stored = try String(contentsOf: checkpointURL, encoding: .utf8)
        for secret in [SpikeHTTPServer.authorization, "127.0.0.1", "http"] {
            XCTAssertFalse(stored.contains(secret), secret)
        }

        events.removeAll()
        let restored = makeCoordinator()
        restored.restoreCheckpoint()
        let snapshot = restored.snapshot()
        XCTAssertEqual(snapshot["index"] as? Int, 1)
        XCTAssertEqual(try XCTUnwrap(snapshot["positionMs"] as? Int64), paused)
        XCTAssertEqual(snapshot["playbackState"] as? String, "idle")
        XCTAssertEqual(restored.queue.tracks.map(\.id), ["a.wav", "long.wav", "c.wav"])

        restored.play()
        let authorization = try XCTUnwrap(events.last { $0.name == "resumeAuthorizationRequired" }?.payload)
        XCTAssertEqual(authorization["index"] as? Int, 1)
        XCTAssertEqual(authorization["positionMs"] as? Int64, paused)
        XCTAssertEqual(authorization["playWhenReady"] as? Bool, true)

        restored.setQueue(try request(
            ["a.wav", "long.wav", "c.wav"],
            index: authorization["index"] as? Int ?? 0,
            positionMs: authorization["positionMs"] as? Int64 ?? 0,
            autoplay: authorization["playWhenReady"] as? Bool ?? false
        ))
        try await waitFor { restored.isPlaying }
        restored.pause()
        XCTAssertEqual(restored.currentTrack?.id, "long.wav")
        XCTAssertGreaterThanOrEqual(restored.positionMs, paused)
    }

    /// The process dies after `getDurableEvents` and before `ackEvents`: the next process
    /// returns the same events (at least once), and only an ack removes them.
    func testDurableEventsSurviveAKillBetweenGetAndAck() async throws {
        let first = makeCoordinator(sink: false)
        first.setQueue(try request(["a.wav", "b.m4a", "c.wav"]))
        try await waitFor { first.isPlaying }
        first.next()

        let drained = first.drainEvents()
        XCTAssertTrue(drained.contains { $0["event"] as? String == "stateChanged" })
        XCTAssertEqual(drained.filter { $0["event"] as? String == "trackChanged" }.count, 2)
        XCTAssertTrue(first.drainEvents().isEmpty, "draining empties the buffer")

        let delivered = first.durableEvents()
        XCTAssertEqual(delivered.compactMap(Self.reason), ["playlist", "seek"])
        first.shutdown()

        let second = makeCoordinator(sink: false)
        let replayed = second.durableEvents()
        XCTAssertEqual(replayed.compactMap(Self.sequence), delivered.compactMap(Self.sequence), "nothing is lost")
        let firstSequence = try XCTUnwrap(replayed.first.flatMap(Self.sequence))
        second.acknowledgeDurableEvents(through: firstSequence)
        XCTAssertEqual(second.durableEvents().compactMap(Self.reason), ["seek"])
        second.shutdown()

        let third = makeCoordinator(sink: false)
        let remaining = third.durableEvents()
        XCTAssertEqual(remaining.compactMap(Self.reason), ["seek"])
        third.acknowledgeDurableEvents(through: try XCTUnwrap(remaining.last.flatMap(Self.sequence)))
        third.shutdown()

        XCTAssertTrue(makeCoordinator(sink: false).durableEvents().isEmpty)
    }

    // MARK: - Plugin

    func testThePluginDrivesTheRealEngineAndItsDurableEventsSurviveARestart() async throws {
        let plugin = makePlugin()
        let queue = await invoke(plugin, "setQueue", requestJSON(["a.wav", "b.m4a", "c.wav"]))
        XCTAssertEqual(queue.data?["queueSize"] as? Int, 3)
        try await waitFor { plugin.coordinator?.isPlaying == true }

        let next = await invoke(plugin, "next")
        XCTAssertEqual(next.data?["index"] as? Int, 1)
        try await waitFor { plugin.coordinator?.isPlaying == true }
        let stale = await invoke(plugin, "appendTracks", ["revision": "stale", "tracks": [trackJSON("c.wav")]])
        XCTAssertEqual(stale.data?["queueSize"] as? Int, 3)
        _ = await invoke(plugin, "pause")

        let drained = await invoke(plugin, "drainEvents")
        let drainedNames = (drained.data?["events"] as? [[String: Any]])?.compactMap { $0["event"] as? String } ?? []
        XCTAssertTrue(drainedNames.contains("trackChanged"))
        let pending = try durable(await invoke(plugin, "getDurableEvents"))
        XCTAssertEqual(pending.compactMap(Self.reason), ["playlist", "seek"])
        plugin.coordinator?.shutdown()

        let restarted = makePlugin()
        let replayed = try durable(await invoke(restarted, "getDurableEvents"))
        XCTAssertEqual(replayed.compactMap(Self.sequence), pending.compactMap(Self.sequence))
        let ack = await invoke(restarted, "ackEvents", ["sequence": try XCTUnwrap(replayed.last.flatMap(Self.sequence))])
        XCTAssertFalse(ack.rejected)
        let afterAck = try durable(await invoke(restarted, "getDurableEvents"))
        XCTAssertTrue(afterAck.isEmpty)
        let state = await invoke(restarted, "getState")
        XCTAssertEqual(state.data?["index"] as? Int, 1)
        XCTAssertEqual(state.data?["playbackState"] as? String, "idle")
    }

    // MARK: - Helpers

    private func makeCoordinator(sink: Bool = true) -> NativePlaybackCoordinator {
        let coordinator = NativePlaybackCoordinator(
            deckFactory: { NativeDeck(approachingEndLeadMs: 1000, retryPolicy: .none) },
            checkpointStore: PlaybackCheckpointStore(fileURL: checkpointURL),
            durableLog: NativeDurableEventLog(fileURL: logURL, maxEntries: 100),
            audioSession: AudioSessionCoordinator(session: FakeAudioSession(), notificationCenter: NotificationCenter()),
            nowPlaying: NowPlayingController(
                infoCenter: FakeInfoCenter(),
                commands: FakeRemoteCommands(),
                artworkLoader: FakeArtworkLoader()
            ),
            networkMonitor: FakeNetworkMonitor(),
            scheduler: MainQueuePlaybackScheduler()
        )
        if sink {
            coordinator.setEventSink { [weak self] name, payload in
                self?.events.append((name, payload))
                return true
            }
        }
        coordinators.append(coordinator)
        return coordinator
    }

    private func makePlugin() -> CrateNativePlaybackPlugin {
        let plugin = CrateNativePlaybackPlugin(makeCoordinator: { [unowned self] in
            self.makeCoordinator(sink: false)
        })
        plugin.eventListeners = NSMutableDictionary()
        plugin.startCoordinator()
        plugins.append(plugin)
        return plugin
    }

    private func trackJSON(_ name: String) -> [String: Any] {
        [
            "id": name,
            "url": "http://127.0.0.1:\(server.port)/\(name)",
            "authorization": SpikeHTTPServer.authorization,
            "title": name,
            "durationMs": 2000,
        ]
    }

    private func requestJSON(
        _ names: [String],
        index: Int = 0,
        positionMs: Int64 = 0,
        autoplay: Bool = true,
        revision: String = "rev-1"
    ) -> [String: Any] {
        [
            "revision": revision,
            "tracks": names.map(trackJSON),
            "currentIndex": index,
            "positionMs": positionMs,
            "autoplay": autoplay,
            "volume": 0,
        ]
    }

    private func request(
        _ names: [String],
        index: Int = 0,
        positionMs: Int64 = 0,
        autoplay: Bool = true,
        revision: String = "rev-1"
    ) throws -> NativeSetQueueRequest {
        try NativeSetQueueRequest(json: requestJSON(names, index: index, positionMs: positionMs, autoplay: autoplay, revision: revision))
    }

    private var names: [String] { events.map(\.name) }

    private var trackChanges: [(reason: String, index: Int, trackId: String)] {
        events.filter { $0.name == "trackChanged" }.map {
            ($0.payload["reason"] as? String ?? "", $0.payload["index"] as? Int ?? -1, $0.payload["trackId"] as? String ?? "")
        }
    }

    private static func reason(_ event: [String: Any]) -> String? {
        (event["payload"] as? [String: Any])?["reason"] as? String
    }

    private static func sequence(_ event: [String: Any]) -> Int64? {
        ((event["payload"] as? [String: Any])?["nativeSequence"] as? NSNumber)?.int64Value
    }

    private func durable(_ resolution: Resolution) throws -> [[String: Any]] {
        try XCTUnwrap(resolution.data?["events"] as? [[String: Any]])
    }

    private func invoke(_ plugin: CrateNativePlaybackPlugin, _ name: String, _ options: [String: Any] = [:]) async -> Resolution {
        let resolved = expectation(description: "\(name) answers")
        var resolution = Resolution()
        let call = CAPPluginCall(
            callbackId: name,
            methodName: name,
            options: options,
            success: { result, _ in
                resolution.data = result?.data as? [String: Any] ?? [:]
                resolved.fulfill()
            },
            error: { _ in
                resolution.rejected = true
                resolved.fulfill()
            }
        )!
        nonisolated(unsafe) let target = plugin
        let selector = NSSelectorFromString("\(name):")
        DispatchQueue.global().async { _ = target.perform(selector, with: call) }
        await fulfillment(of: [resolved], timeout: 5)
        return resolution
    }

    private func waitFor(timeout: TimeInterval = 8, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() {
            if Date() > deadline {
                XCTFail("condition not met after \(timeout) s; events: \(names)")
                throw XCTSkip("timed out")
            }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
    }

    private static func writeAAC(to url: URL, seconds: Double, frequency: Double) throws {
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 44_100, channels: 1))
        let frames = AVAudioFrameCount(seconds * 44_100)
        let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames))
        buffer.frameLength = frames
        let samples = try XCTUnwrap(buffer.floatChannelData?[0])
        for index in 0..<Int(frames) {
            samples[index] = Float(0.5 * sin(2 * Double.pi * frequency * Double(index) / 44_100))
        }
        let file = try AVAudioFile(forWriting: url, settings: [
            AVFormatIDKey: kAudioFormatMPEG4AAC,
            AVSampleRateKey: 44_100,
            AVNumberOfChannelsKey: 1,
            AVEncoderBitRateKey: 128_000,
        ])
        try file.write(from: buffer)
    }
}
