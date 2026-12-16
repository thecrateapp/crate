import AVFoundation
import XCTest
@testable import App

/// A Smart Mix crossfade end to end: the coordinator, two real `NativeDeck`s and their taps
/// against the loopback server of the phase 1 spike. Each tap records its output, and the
/// recordings are compared with the plan the coordinator ran:
///
/// - Gain curve: within 0.5 dB of `MixEnvelope` over 100 ms windows wherever the expected gain is
///   above 0.1, and the summed power within 0.5 dB of 0 dB. The spike measured ≤ 0.45 dB per
///   deck and 0.001 dB of power with the same windows (spike §3).
/// - Start: the incoming cue sounds within 10 ms of the outgoing envelope's start. That is the
///   design's simulator threshold (§3); the spike's host-time starts at rate 1 were 0.31 ms off,
///   and each envelope is anchored on a `timeRange` with ±6 ms of jitter.
///
/// Times come from regressions over the recorded blocks (item time and callback host time
/// against the output frame), as in `SpikeAnalysis`, because a single block's `timeRange` jitters.
@MainActor
final class NativeMixIntegrationTests: XCTestCase {
    nonisolated static let sampleRate = 44_100.0
    nonisolated static let amplitude = 0.5
    nonisolated static let volume: Float = 0.2

    private var directory: URL!
    private var server: SpikeHTTPServer!
    private var coordinator: NativePlaybackCoordinator?
    private var recorders: [DeckTapRecorder] = []
    private var events: [(name: String, payload: [String: Any])] = []

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativeMixIntegrationTests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try NativeDeckTests.writeTone(to: directory.appendingPathComponent("a.wav"), seconds: 6, frequency: 440)
        try NativeDeckTests.writeTone(to: directory.appendingPathComponent("b.wav"), seconds: 6, frequency: 550)
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        try AVAudioSession.sharedInstance().setActive(true)
        server = try SpikeHTTPServer(root: directory)
        try await server.start()
    }

    override func tearDown() async throws {
        coordinator?.shutdown()
        coordinator = nil
        server?.stop()
        try? FileManager.default.removeItem(at: directory)
    }

    func testTheRenderedCrossfadeFollowsThePlan() async throws {
        let coordinator = makeCoordinator()
        coordinator.setQueue(try NativeSetQueueRequest(json: [
            "revision": "mix-1",
            "tracks": [track("a.wav", album: "A"), track("b.wav", album: "B")],
            "autoplay": true,
            "crossfadeMs": 3000,
            "volume": Double(Self.volume),
            "transitionPlans": [[
                "plannerVersion": 2,
                "outgoingTrackId": "a.wav",
                "incomingTrackId": "b.wav",
                "mode": "adaptive",
                "durationMs": 3000,
                "outgoingCueMs": 2000,
                "incomingCueMs": 1000,
                "handoffProgress": 0.5,
                "curve": "equal-power",
                "bassHandoff": "none",
                "confidence": 0.9,
            ]],
        ]))

        try await waitFor(timeout: 10) { coordinator.activeTransitionPlan != nil }
        let plan = try XCTUnwrap(coordinator.activeTransitionPlan)
        try await waitFor(timeout: 10) { self.names.contains("transitionEnded") }
        try await Task.sleep(nanoseconds: 300_000_000)
        coordinator.pause()
        try await Task.sleep(nanoseconds: 200_000_000)

        XCTAssertEqual(plan.durationMs, 3000)
        XCTAssertEqual(plan.incomingCueMs, 1000)
        XCTAssertEqual(Double(plan.outgoingCueMs), 1950, accuracy: 40, "the mix starts at the cue minus the safety lead")
        XCTAssertEqual(trackChanges, ["playlist", "auto"])
        XCTAssertEqual(coordinator.currentTrack?.id, "b.wav")

        let outgoing = try Capture(recorders[0])
        let incoming = try Capture(recorders[1])
        let duration = Double(plan.durationMs) / 1000
        let outgoingMid = try XCTUnwrap(outgoing.firstCrossing(of: 0.5.squareRoot(), rising: false), "outgoing never faded")
        let incomingMid = try XCTUnwrap(incoming.firstCrossing(of: 0.5.squareRoot(), rising: true), "incoming never rose")

        let startErrorMs = (incomingMid - outgoingMid) * 1000
        XCTAssertLessThanOrEqual(abs(startErrorMs), 10, "both envelopes run on one clock")

        var worstOutgoingDb = 0.0, worstIncomingDb = 0.0, worstPowerDb = 0.0
        for step in 1...19 {
            let progress = Double(step) / 20
            let expectedOut = Double(MixEnvelope.factor(role: .outgoing, progress: Float(progress), stagingGain: 1, djBlend: false))
            let expectedIn = Double(MixEnvelope.factor(role: .incoming, progress: Float(progress), stagingGain: 1, djBlend: false))
            let measuredOut = outgoing.gain(atHost: outgoingMid + (progress - 0.5) * duration)
            let measuredIn = incoming.gain(atHost: incomingMid + (progress - 0.5) * duration)
            if expectedOut > 0.1 { worstOutgoingDb = max(worstOutgoingDb, abs(SpikeAnalysis.decibels(measuredOut / expectedOut))) }
            if expectedIn > 0.1 { worstIncomingDb = max(worstIncomingDb, abs(SpikeAnalysis.decibels(measuredIn / expectedIn))) }
            let host = outgoingMid + (progress - 0.5) * duration
            let power = pow(outgoing.gain(atHost: host), 2) + pow(incoming.gain(atHost: host), 2)
            worstPowerDb = max(worstPowerDb, abs(10 * log10(power)))
        }
        let startHost = outgoingMid - duration / 2
        print("NativeMixIntegration startErrorMs=\(startErrorMs) outDb=\(worstOutgoingDb) inDb=\(worstIncomingDb) powerDb=\(worstPowerDb)")
        XCTAssertLessThan(worstOutgoingDb, 0.5)
        XCTAssertLessThan(worstIncomingDb, 0.5)
        XCTAssertLessThan(worstPowerDb, 0.5)
        XCTAssertEqual(outgoing.gain(atHost: startHost - 0.2), 1, accuracy: 0.02, "the outgoing deck is untouched before the mix")
        XCTAssertLessThan(incoming.gain(atHost: startHost - 0.12), 0.01, "audio before the incoming cue stays silent")
        XCTAssertLessThan(incoming.gain(atHost: startHost + 0.05), 0.06, "the incoming deck starts silent")
        XCTAssertLessThan(outgoing.gain(atHost: startHost + duration - 0.05), 0.06, "and the outgoing one ends silent")
    }

    // MARK: - Helpers

    /// One deck's recording, with its output frames placed in host time by a regression of the
    /// callback host times, skipping the first callbacks of each start, which run back to back
    /// to fill the output (spike §2).
    private struct Capture {
        let samples: [Float]
        let host: SpikeAnalysis.Fit

        init(_ recorder: DeckTapRecorder) throws {
            samples = recorder.samples
            let blocks = recorder.blocks.filter { $0.frames > 0 }
            let points = blocks.dropFirst(8).dropLast(2).map { (Double($0.sampleIndex), SpikeDeck.seconds(ticks: $0.hostTicks)) }
            host = try XCTUnwrap(SpikeAnalysis.fit(Array(points)))
            XCTAssertLessThan(host.residualStdMs, 10, "the output clock paces the callbacks")
        }

        /// First host time at which the windowed gain crosses `level`, interpolated.
        func firstCrossing(of level: Double, rising: Bool) -> Double? {
            let first = host.host(0) + 0.2, last = host.host(Double(samples.count)) - 0.1
            var previous: (time: Double, gain: Double)?
            for time in stride(from: first, through: last, by: 0.002) {
                let value = gain(atHost: time)
                if let previous, rising ? (previous.gain < level && value >= level) : (previous.gain > level && value <= level) {
                    return previous.time + (time - previous.time) * (level - previous.gain) / (value - previous.gain)
                }
                previous = (time, value)
            }
            return nil
        }

        /// RMS over 100 ms around `time`, relative to the source tone at the queue volume.
        func gain(atHost time: Double) -> Double {
            let half = Int(0.05 * NativeMixIntegrationTests.sampleRate)
            let reference = NativeMixIntegrationTests.amplitude / 2.0.squareRoot() * Double(NativeMixIntegrationTests.volume)
            return SpikeAnalysis.rms(samples, start: Int(host.x(host: time)) - half, count: 2 * half) / reference
        }
    }

    private func makeCoordinator() -> NativePlaybackCoordinator {
        let coordinator = NativePlaybackCoordinator(
            deckFactory: { [unowned self] in
                let recorder = DeckTapRecorder(seconds: 20, sampleRate: Self.sampleRate)
                self.recorders.append(recorder)
                return NativeDeck(approachingEndLeadMs: 1000, retryPolicy: .none, recorder: recorder)
            },
            checkpointStore: PlaybackCheckpointStore(fileURL: directory.appendingPathComponent("checkpoint.json")),
            durableLog: NativeDurableEventLog(fileURL: directory.appendingPathComponent("events.jsonl"), maxEntries: 100),
            audioSession: AudioSessionCoordinator(session: FakeAudioSession(), notificationCenter: NotificationCenter()),
            nowPlaying: NowPlayingController(infoCenter: FakeInfoCenter(), commands: FakeRemoteCommands(), artworkLoader: FakeArtworkLoader()),
            networkMonitor: FakeNetworkMonitor(),
            scheduler: MainQueuePlaybackScheduler()
        )
        coordinator.setEventSink { [weak self] name, payload in
            self?.events.append((name, payload))
            return true
        }
        self.coordinator = coordinator
        return coordinator
    }

    private func track(_ name: String, album: String) -> [String: Any] {
        [
            "id": name,
            "url": "http://127.0.0.1:\(server.port)/\(name)",
            "authorization": SpikeHTTPServer.authorization,
            "title": name,
            "album": album,
            "durationMs": 6000,
        ]
    }

    private var names: [String] { events.map(\.name) }

    private var trackChanges: [String] {
        events.filter { $0.name == "trackChanged" }.compactMap { $0.payload["reason"] as? String }
    }

    private func waitFor(timeout: TimeInterval, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() {
            if Date() > deadline {
                XCTFail("condition not met after \(timeout) s; events: \(names)")
                throw XCTSkip("timed out")
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
    }
}
