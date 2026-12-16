import AVFoundation
import XCTest
@testable import App

/// The reference transition battery of the design (§8, phase 6): beatmatched transitions end to
/// end through the coordinator, two real `NativeDeck`s and their taps, served by the loopback
/// server of the phase 1 spike. The tracks are generated here (clicks at a known BPM over a 55 Hz
/// bass and a 700 Hz tone), so the battery runs without `Fixtures/generated`.
///
/// Each tap records its output and every timing is content based, as in the spike (§2): clicks
/// are found in the capture and placed in host time by a regression of the callback host times
/// over the output frames.
///
/// - Phase: each incoming click against where the plan puts it. The plan says that incoming item
///   time `startIncomingCueMs` sounds with outgoing item time `outgoingCueMs` and that the
///   incoming item advances `ratio` times as fast; the outgoing clicks place the outgoing item
///   time in host time. Design threshold: |median| ≤ 10 ms (§3).
/// - Envelope: the 700 Hz level of each deck against `MixEnvelope`, and their summed power, in
///   100 ms windows. Each deck's curve is first laid on the model with the shift (±100 ms) that
///   fits it best; the shifts are reported, not gated (the tap anchors on `timeRange`, which runs
///   about 29 ms ahead of the content at rate 1 and less at 0.952).
/// - Bass handoff: the 55 Hz level of each deck against the envelope times the analytic gain of
///   the 150 Hz shelf at the plan's cut, the summed bass power against the same model, and the
///   depth of the cut on each side of the swap (≤ −15 dB; the shelf gives about −23 dB at 55 Hz).
///   Both decks are read with one shift, the mean of their bass crossings against the model's
///   (gated at 20 ms), not with the tone's fitted shifts: those differ by up to 96 ms between
///   decks, which over the swap alone reads as up to 3.8 dB of summed bass.
/// - Envelopes against each other, without fitted shifts: each deck's 55 Hz level crosses the
///   half-way cut at the swap, which each tap computes from its own envelope progress, so the two
///   crossings must coincide (Android's `bothDecksSwapAtTheSameMoment`). The cut is linear in dB,
///   so a window averages it above its instantaneous value: each crossing is compared with the
///   window model's crossing (without that, the two would seem 7–11 ms apart).
///   The 700 Hz crossings of 0.5 are reported only: at that slope 0.26 dB of level error moves a
///   crossing by about 40 ms.
///
/// A stretched deck is measured against its own level just after the mix, and gated on the
/// median of its windows: the stretcher alone changes a pure tone's level, and dips it by a few
/// dB in single windows. Decks at rate 1 are gated on every window.
@MainActor
final class NativeBeatmatchIntegrationTests: XCTestCase {
    nonisolated static let sampleRate = 44_100.0
    nonisolated static let volume: Float = 0.2
    nonisolated static let clickAmplitude: Float = 0.6
    nonisolated static let bassHz = 55.0
    nonisolated static let bassAmplitude: Float = 0.15
    nonisolated static let toneHz = 700.0
    nonisolated static let toneAmplitude: Float = 0.1
    nonisolated static let trackSeconds = 14.0
    nonisolated static let phaseThresholdMs = 10.0
    /// Phase 5's limit for the two envelopes against each other.
    nonisolated static let relativeStartThresholdMs = 10.0
    /// Both bass crossings against the outgoing click grid. They sit 4-7 ms late in the simulator
    /// (`.spectral`'s latency, plus the tap anchor's jitter of about ±6 ms), so 20 ms is a
    /// handoff displaced on both decks by 0.5 % of a 4 s mix.
    nonisolated static let bassAnchorThresholdMs = 20.0
    /// Summed bass power over the windows that overlap the swap: a gap there is about −6 dB and a
    /// doubled bass about +3 dB.
    nonisolated static let crossoverThresholdDb = 1.5
    nonisolated static let envelopeThresholdDb = 0.5
    nonisolated static let bassThresholdDb = 2.5

    struct Case {
        let name: String
        let outgoingBpm: Double
        let incomingBpm: Double
        let beatPhaseOffsetMs: Int64
        let curve: String
        let bassHandoff: Bool
        let handoffProgress: Double

        var ratio: Double { outgoingBpm / incomingBpm }
        let durationMs: Int64 = 4000
        let outgoingCueMs: Int64 = 6000
        let incomingCueMs: Int64 = 2000
    }

    static let battery = [
        Case(name: "120-126-equal-power-bass", outgoingBpm: 120, incomingBpm: 126, beatPhaseOffsetMs: 0, curve: "equal-power", bassHandoff: true, handoffProgress: 0.5),
        Case(name: "126-120-dj-blend-bass-offset40", outgoingBpm: 126, incomingBpm: 120, beatPhaseOffsetMs: 40, curve: "dj-blend", bassHandoff: true, handoffProgress: 0.5),
        Case(name: "120-120-unity-offset20-bass", outgoingBpm: 120, incomingBpm: 120, beatPhaseOffsetMs: 20, curve: "equal-power", bassHandoff: true, handoffProgress: 0.5),
        Case(name: "120-126-dj-blend-bass-offset100-at035", outgoingBpm: 120, incomingBpm: 126, beatPhaseOffsetMs: 100, curve: "dj-blend", bassHandoff: true, handoffProgress: 0.35),
    ]

    private var directory: URL!
    private var server: SpikeHTTPServer!
    private var coordinator: NativePlaybackCoordinator?
    private var recorders: [DeckTapRecorder] = []
    private var events: [(name: String, payload: [String: Any])] = []

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativeBeatmatchIntegrationTests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        for bpm in [120.0, 126.0] {
            try Self.writeClickTrack(to: directory.appendingPathComponent("click-\(Int(bpm)).wav"), bpm: bpm)
        }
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

    /// The gate: the battery with the engine's stretch algorithm.
    func testTheReferenceBatteryStaysInPhaseAndHandsTheBassOver() async throws {
        try await runBattery(algorithm: NativeStartSchedule.stretchAlgorithm, gate: true)
    }

    /// The other algorithm, for the record behind `stretchAlgorithm` (D-05). Opt in with
    /// `TEST_RUNNER_CRATE_BEATMATCH_BOTH_ALGORITHMS=1`.
    func testTheReferenceBatteryWithTheOtherStretchAlgorithm() async throws {
        guard ProcessInfo.processInfo.environment["CRATE_BEATMATCH_BOTH_ALGORITHMS"] == "1" else {
            throw XCTSkip("Set TEST_RUNNER_CRATE_BEATMATCH_BOTH_ALGORITHMS=1 to compare algorithms")
        }
        let other: AVAudioTimePitchAlgorithm = NativeStartSchedule.stretchAlgorithm == .timeDomain ? .spectral : .timeDomain
        try await runBattery(algorithm: other, gate: false)
    }

    // MARK: - Battery

    private func runBattery(algorithm: AVAudioTimePitchAlgorithm, gate: Bool) async throws {
        var lines: [String] = []
        for testCase in Self.battery {
            let result = try await run(testCase, algorithm: algorithm)
            lines.append(result.summary)
            print("BEATMATCH \(algorithm.rawValue) \(result.summary)")
            guard gate else { continue }
            XCTAssertTrue(result.engaged, "\(testCase.name): the beatmatch engaged")
            XCTAssertGreaterThanOrEqual(result.phaseErrorsMs.count, 4, testCase.name)
            XCTAssertLessThanOrEqual(abs(result.medianPhaseMs), Self.phaseThresholdMs, testCase.name)
            // A deck at rate 1 is gated on every window. A stretched deck is gated on its median:
            // the stretcher alone dips a pure tone by several dB in single windows (up to 5 dB
            // with `.spectral` at 1.05), which says nothing about the envelope or the shelf. The
            // windows over the bass swap get their own gate, so a gap or a doubled bass there
            // cannot hide among the 19.
            XCTAssertLessThanOrEqual(result.envelopeDb.outgoing.worst, Self.envelopeThresholdDb, testCase.name)
            XCTAssertLessThanOrEqual(result.bassDb.outgoing.worst, Self.bassThresholdDb, testCase.name)
            if testCase.ratio == 1 {
                XCTAssertLessThanOrEqual(result.envelopeDb.incoming.worst, Self.envelopeThresholdDb, testCase.name)
                XCTAssertLessThanOrEqual(result.bassDb.incoming.worst, Self.bassThresholdDb, testCase.name)
                XCTAssertLessThanOrEqual(result.powerDb.worst, Self.envelopeThresholdDb / 2, testCase.name)
                XCTAssertLessThanOrEqual(result.bassPowerDb.worst, Self.envelopeThresholdDb / 2, testCase.name)
                XCTAssertLessThanOrEqual(result.crossoverBassPowerDb.worst, Self.crossoverThresholdDb, testCase.name)
            } else {
                XCTAssertLessThanOrEqual(result.envelopeDb.incoming.median, Self.envelopeThresholdDb, testCase.name)
                XCTAssertLessThanOrEqual(result.bassDb.incoming.median, Self.envelopeThresholdDb, testCase.name)
                XCTAssertLessThanOrEqual(result.powerDb.median, Self.envelopeThresholdDb / 2, testCase.name)
                XCTAssertLessThanOrEqual(result.bassPowerDb.median, Self.envelopeThresholdDb / 2, testCase.name)
                XCTAssertLessThanOrEqual(result.crossoverBassPowerDb.median, Self.crossoverThresholdDb / 1.5, testCase.name)
            }
            if testCase.bassHandoff {
                XCTAssertLessThanOrEqual(abs(result.bassSwapDeltaMs), Self.relativeStartThresholdMs, "\(testCase.name): both decks swap the bass together")
                XCTAssertLessThanOrEqual(abs(result.bassAnchorMs), Self.bassAnchorThresholdMs, "\(testCase.name): the bass swaps where the plan puts it")
                XCTAssertLessThan(result.incomingBassBeforeSwapDb, -15, "\(testCase.name): incoming bass cut before the swap")
                XCTAssertLessThan(result.outgoingBassAfterSwapDb, -15, "\(testCase.name): outgoing bass cut after the swap")
            }
        }
        print("BEATMATCH \(algorithm.rawValue) battery\n" + lines.joined(separator: "\n"))
    }

    struct Stat {
        let median: Double
        let p90: Double
        let worst: Double

        init(_ values: [Double]) {
            median = values.isEmpty ? 0 : SpikeAnalysis.median(values)
            let sorted = values.sorted()
            p90 = sorted.isEmpty ? 0 : sorted[min(sorted.count - 1, Int((Double(sorted.count) * 0.9).rounded(.down)))]
            worst = sorted.last ?? 0
        }
    }

    struct Result {
        var name = ""
        var engaged = false
        var timebasePhaseMs: Float = .nan
        var phaseErrorsMs: [Double] = []
        var envelopeShiftMs = (outgoing: 0.0, incoming: 0.0)
        var stretcherDb = (tone: 0.0, bass: 0.0)
        var envelopeDb = (outgoing: Stat([]), incoming: Stat([]))
        var powerDb = Stat([])
        var bassDb = (outgoing: Stat([]), incoming: Stat([]))
        var bassPowerDb = Stat([])
        var incomingBassBeforeSwapDb = 0.0
        var outgoingBassAfterSwapDb = 0.0
        /// Incoming minus outgoing, without any fitted shift: each deck's 700 Hz crossing of 0.5
        /// against the model's, and the 55 Hz crossings of the half-way cut at the bass swap.
        var envelopeCrossingDeltaMs = Double.nan
        var bassSwapDeltaMs = Double.nan
        /// The same without the window model: what the earlier battery reported.
        var bassSwapRawDeltaMs = Double.nan
        /// Where both bass crossings sit against the outgoing click grid (their mean offset from
        /// the model's): gated, and the one shift every bass measurement uses.
        var bassAnchorMs = Double.nan
        /// Summed bass power in the windows that overlap the swap, against the model.
        var crossoverBassPowerDb = Stat([])

        var medianPhaseMs: Double { SpikeAnalysis.median(phaseErrorsMs) }
        var maxPhaseMs: Double { phaseErrorsMs.map(abs).max() ?? .nan }

        var summary: String {
            String(
                format: "%@ engaged=%@ timebasePhase=%.1f | phase median=%.2f max=%.2f n=%d | envelope shift out=%.0f in=%.0f crossings=%.1f ms bassSwap=%.1f (raw %.1f) ms bassAnchor=%.1f ms crossover=%.2f/%.2f dB | stretcher tone=%.2f bass=%.2f dB | envelope out=%.2f/%.2f in=%.2f/%.2f/%.2f power=%.2f/%.2f/%.2f | bass out=%.2f/%.2f in=%.2f/%.2f/%.2f power=%.2f/%.2f/%.2f | cut before=%.1f after=%.1f",
                name, engaged ? "yes" : "no", timebasePhaseMs, medianPhaseMs, maxPhaseMs, phaseErrorsMs.count,
                envelopeShiftMs.outgoing, envelopeShiftMs.incoming, envelopeCrossingDeltaMs, bassSwapDeltaMs, bassSwapRawDeltaMs, bassAnchorMs,
                crossoverBassPowerDb.median, crossoverBassPowerDb.worst, stretcherDb.tone, stretcherDb.bass,
                envelopeDb.outgoing.median, envelopeDb.outgoing.worst,
                envelopeDb.incoming.median, envelopeDb.incoming.p90, envelopeDb.incoming.worst,
                powerDb.median, powerDb.p90, powerDb.worst,
                bassDb.outgoing.median, bassDb.outgoing.worst,
                bassDb.incoming.median, bassDb.incoming.p90, bassDb.incoming.worst,
                bassPowerDb.median, bassPowerDb.p90, bassPowerDb.worst,
                incomingBassBeforeSwapDb, outgoingBassAfterSwapDb
            )
        }
    }

    /// What the plan expects from each deck over the mix.
    struct Model {
        let mixStart: Double
        let duration: Double
        let djBlend: Bool
        let bassAt: Float?

        /// Mean over the analysis window at `center` of the deck's envelope and, with `bass` and
        /// a bass handoff, the shelf's gain at the bass frequency.
        func expected(_ role: MixEnvelope.Role, at center: Double, frequency: Double, bass: Bool) -> Double {
            let half = Capture.window(frequency) / 2
            var sum = 0.0
            let points = 41
            for index in 0..<points {
                let host = center - half + 2 * half * Double(index) / Double(points - 1)
                let progress = Float(max(0, min(1, (host - mixStart) / duration)))
                var gain = Double(MixEnvelope.factor(role: role, progress: progress, stagingGain: 1, djBlend: djBlend))
                if bass, let bassAt {
                    let cut = DeckBassHandoff.cutDb(role: role, progress: progress, handoffAt: bassAt)
                    gain *= NativeBeatmatchIntegrationTests.shelfGain(cutDb: cut, frequency: frequency)
                }
                sum += gain
            }
            // Goertzel over a window measures the mean amplitude, not its RMS.
            return sum / Double(points)
        }

        /// The shift, within ±100 ms, that best lays the measured tone envelope on the model.
        func bestShift(_ role: MixEnvelope.Role, level: (Double) -> Double) -> Double {
            var best = (shift: 0.0, error: Double.infinity)
            for shiftMs in stride(from: -100, through: 100, by: 2) {
                let shift = Double(shiftMs) / 1000
                var error = 0.0
                for step in 1...19 {
                    let center = mixStart + Double(step) / 20 * duration
                    let expected = expected(role, at: center, frequency: NativeBeatmatchIntegrationTests.toneHz, bass: false)
                    guard expected > 0.1 else { continue }
                    let measured = level(center + shift)
                    error += pow(measured - expected, 2)
                }
                if error < best.error { best = (shift, error) }
            }
            return best.shift
        }
    }

    private func run(_ testCase: Case, algorithm: AVAudioTimePitchAlgorithm) async throws -> Result {
        coordinator?.shutdown()
        recorders = []
        events = []
        let coordinator = makeCoordinator(algorithm: algorithm)
        let outgoingName = "click-\(Int(testCase.outgoingBpm)).wav"
        let incomingName = "click-\(Int(testCase.incomingBpm)).wav"
        coordinator.setQueue(try NativeSetQueueRequest(json: [
            "revision": "battery-\(testCase.name)",
            "tracks": [track(outgoingName, id: "out", album: "A"), track(incomingName, id: "in", album: "B")],
            "autoplay": true,
            "positionMs": 2500,
            "crossfadeMs": Int(testCase.durationMs),
            "volume": Double(Self.volume),
            "transitionPlans": [[
                "plannerVersion": 2,
                "outgoingTrackId": "out",
                "incomingTrackId": "in",
                "mode": "beatmatch",
                "durationMs": testCase.durationMs,
                "outgoingCueMs": testCase.outgoingCueMs,
                "incomingCueMs": testCase.incomingCueMs,
                "incomingTempoRatio": testCase.ratio,
                "beatPhaseOffsetMs": testCase.beatPhaseOffsetMs,
                "handoffProgress": testCase.handoffProgress,
                "curve": testCase.curve,
                "bassHandoff": testCase.bassHandoff ? "balanced" : "none",
                "confidence": 0.9,
            ]],
        ]))

        var result = Result(name: testCase.name)
        try await waitFor(timeout: 15) { coordinator.activeTransitionPlan != nil }
        result.timebasePhaseMs = coordinator.mixController.medianPhaseErrorMs
        result.engaged = coordinator.mixController.activeMixState(revision: "")?.mode == "beatmatch"
        let started = try XCTUnwrap(coordinator.activeTransitionPlan)
        let plan = try XCTUnwrap(coordinator.queue.transitionPlan(from: "out", to: "in"))
        try await waitFor(timeout: 15) { self.events.contains { $0.name == "transitionEnded" } }
        // The reference window just after the mix, before the tempo restore moves much.
        try await Task.sleep(nanoseconds: 500_000_000)
        coordinator.pause()
        try await Task.sleep(nanoseconds: 200_000_000)

        let outgoing = try Capture(recorders[0], bpm: testCase.outgoingBpm)
        let incoming = try Capture(recorders[1], bpm: testCase.incomingBpm)
        // Outgoing item time in host time, from its clicks (rate 1).
        let outgoingOffsets = outgoing.clicks.map { $0.host - $0.item }
        let outgoingOffset = SpikeAnalysis.median(outgoingOffsets)
        let mixStart = outgoingOffset + Double(started.outgoingCueMs) / 1000
        let duration = Double(testCase.durationMs) / 1000
        let cueHost = outgoingOffset + Double(plan.outgoingCueMs) / 1000
        let startCue = Double(plan.startIncomingCueMs) / 1000
        result.phaseErrorsMs = incoming.clicks
            .filter { $0.host > mixStart && $0.host < mixStart + duration }
            .map { ($0.host - (cueHost + ($0.item - startCue) / testCase.ratio)) * 1000 }

        let djBlend = result.engaged && testCase.curve == "dj-blend"
        let bassAt: Float? = result.engaged && testCase.bassHandoff ? Float(testCase.handoffProgress) : nil
        let model = Model(mixStart: mixStart, duration: duration, djBlend: djBlend, bassAt: bassAt)
        // The stretcher changes a stretched deck's level by itself (the time-domain one loses
        // about 1.3 dB at 55 Hz): the incoming deck is measured against its own level just after
        // the mix, still at the ratio, without envelope or cut.
        let reference = mixStart + duration + 0.15
        let toneReference = incoming.level(Self.toneHz, atHost: reference, amplitude: Self.toneAmplitude)
        let bassReference = incoming.level(Self.bassHz, atHost: reference, amplitude: Self.bassAmplitude)
        result.stretcherDb = (Self.db(toneReference), Self.db(bassReference))
        // Where each envelope really starts, against the outgoing click grid.
        let shiftOut = model.bestShift(.outgoing) { outgoing.level(Self.toneHz, atHost: $0, amplitude: Self.toneAmplitude) }
        let shiftIn = model.bestShift(.incoming) { incoming.level(Self.toneHz, atHost: $0, amplitude: Self.toneAmplitude) / toneReference }
        result.envelopeShiftMs = (shiftOut * 1000, shiftIn * 1000)

        // Each deck where its own curve is steepest, through 0.5: the incoming one rising and
        // the outgoing one falling. Their offsets from the model compare the two envelopes.
        let modelRise = stride(from: mixStart, to: mixStart + duration, by: 0.001).first {
            model.expected(.incoming, at: $0, frequency: Self.toneHz, bass: false) >= 0.5
        } ?? mixStart
        let modelFall = stride(from: mixStart, to: mixStart + duration, by: 0.001).first {
            model.expected(.outgoing, at: $0, frequency: Self.toneHz, bass: false) <= 0.5
        } ?? mixStart
        if let rise = Self.crossing(from: modelRise - 0.3, to: modelRise + 0.3, target: 0.5, rising: true, {
            incoming.level(Self.toneHz, atHost: $0, amplitude: Self.toneAmplitude) / toneReference
        }), let fall = Self.crossing(from: modelFall - 0.3, to: modelFall + 0.3, target: 0.5, rising: false, {
            outgoing.level(Self.toneHz, atHost: $0, amplitude: Self.toneAmplitude)
        }) {
            result.envelopeCrossingDeltaMs = ((rise - modelRise) - (fall - modelFall)) * 1000
        }
        if let bassAt {
            let swap = mixStart + Double(bassAt) * duration
            let half = Self.shelfGain(cutDb: DeckBassRenderState.cutDb / 2, frequency: Self.bassHz)
            // The cut is linear in dB, so a window averages it above its instantaneous value: each
            // deck's crossing is compared with the same window model's crossing.
            let modelRatio = { (role: MixEnvelope.Role, time: Double) in
                model.expected(role, at: time, frequency: Self.bassHz, bass: true)
                    / model.expected(role, at: time, frequency: Self.bassHz, bass: false)
            }
            if let modelRise = Self.crossing(from: swap - 0.3, to: swap + 0.3, target: half, rising: true, { modelRatio(.incoming, $0) }),
               let modelFall = Self.crossing(from: swap - 0.3, to: swap + 0.3, target: half, rising: false, { modelRatio(.outgoing, $0) }),
               let rise = Self.crossing(from: swap - 0.3, to: swap + 0.3, target: half, rising: true, {
                incoming.level(Self.bassHz, atHost: $0, amplitude: Self.bassAmplitude) / bassReference
                    / model.expected(.incoming, at: $0, frequency: Self.bassHz, bass: false)
            }), let fall = Self.crossing(from: swap - 0.3, to: swap + 0.3, target: half, rising: false, {
                outgoing.level(Self.bassHz, atHost: $0, amplitude: Self.bassAmplitude)
                    / model.expected(.outgoing, at: $0, frequency: Self.bassHz, bass: false)
            }) {
                result.bassSwapRawDeltaMs = (rise - fall) * 1000
                result.bassSwapDeltaMs = ((rise - modelRise) - (fall - modelFall)) * 1000
                result.bassAnchorMs = ((rise - modelRise) + (fall - modelFall)) / 2 * 1000
            }
        }

        // Both decks' bass is read with one shift: where their bass crossings sit (`bassAnchorMs`,
        // gated on its own). The two cuts follow each tap's own envelope progress, which
        // `bassSwapDeltaMs` checks without any shift. The shifts fitted per deck on the 700 Hz
        // tone wander by up to 96 ms between decks and sit 10-25 ms off the crossings; over the
        // swap, where the cut moves about 75 dB/s, that alone showed as up to 3.8 dB of summed
        // bass with both decks swapping within 5 ms of each other.
        let bassShift = result.bassAnchorMs.isFinite ? result.bassAnchorMs / 1000 : shiftOut
        var envelopeErrors = (outgoing: [Double](), incoming: [Double]())
        var bassErrors = (outgoing: [Double](), incoming: [Double]())
        var powerErrors: [Double] = []
        var bassPowerErrors: [Double] = []
        var crossoverErrors: [Double] = []
        let crossoverHalfWidth = Double(DeckBassRenderState.swapFraction) / 2 * duration + Capture.window(Self.bassHz) / 2
        for step in 1...19 {
            let center = mixStart + Double(step) / 20 * duration
            let inCrossover = bassAt.map { abs(center - (mixStart + Double($0) * duration)) <= crossoverHalfWidth } ?? false
            let toneOut = outgoing.level(Self.toneHz, atHost: center + shiftOut, amplitude: Self.toneAmplitude)
            let toneIn = incoming.level(Self.toneHz, atHost: center + shiftIn, amplitude: Self.toneAmplitude) / toneReference
            let expectedOut = model.expected(.outgoing, at: center, frequency: Self.toneHz, bass: false)
            let expectedIn = model.expected(.incoming, at: center, frequency: Self.toneHz, bass: false)
            if expectedOut > 0.1 { envelopeErrors.outgoing.append(abs(Self.db(toneOut / expectedOut))) }
            if expectedIn > 0.1 { envelopeErrors.incoming.append(abs(Self.db(toneIn / expectedIn))) }
            powerErrors.append(abs(10 * log10((toneOut * toneOut + toneIn * toneIn) / (expectedOut * expectedOut + expectedIn * expectedIn))))

            let bassOut = outgoing.level(Self.bassHz, atHost: center + bassShift, amplitude: Self.bassAmplitude)
            let bassIn = incoming.level(Self.bassHz, atHost: center + bassShift, amplitude: Self.bassAmplitude) / bassReference
            let expectedBassOut = model.expected(.outgoing, at: center, frequency: Self.bassHz, bass: true)
            let expectedBassIn = model.expected(.incoming, at: center, frequency: Self.bassHz, bass: true)
            if expectedBassOut > 0.05 { bassErrors.outgoing.append(abs(Self.db(bassOut / expectedBassOut))) }
            if expectedBassIn > 0.05 { bassErrors.incoming.append(abs(Self.db(bassIn / expectedBassIn))) }
            let bassPowerError = abs(10 * log10((bassOut * bassOut + bassIn * bassIn) / (expectedBassOut * expectedBassOut + expectedBassIn * expectedBassIn)))
            if inCrossover { crossoverErrors.append(bassPowerError) } else { bassPowerErrors.append(bassPowerError) }
        }
        result.envelopeDb = (Stat(envelopeErrors.outgoing), Stat(envelopeErrors.incoming))
        result.powerDb = Stat(powerErrors)
        result.bassDb = (Stat(bassErrors.outgoing), Stat(bassErrors.incoming))
        result.bassPowerDb = Stat(bassPowerErrors)
        result.crossoverBassPowerDb = Stat(crossoverErrors)
        if let bassAt {
            // How far each deck's bass sits below its envelope where the plan cuts it fully.
            let before = mixStart + (Double(bassAt) - 0.15) * duration
            let after = mixStart + (Double(bassAt) + 0.15) * duration
            let envelopeIn = model.expected(.incoming, at: before, frequency: Self.bassHz, bass: false)
            let envelopeOut = model.expected(.outgoing, at: after, frequency: Self.bassHz, bass: false)
            result.incomingBassBeforeSwapDb = Self.db(incoming.level(Self.bassHz, atHost: before + bassShift, amplitude: Self.bassAmplitude) / bassReference / envelopeIn)
            result.outgoingBassAfterSwapDb = Self.db(outgoing.level(Self.bassHz, atHost: after + bassShift, amplitude: Self.bassAmplitude) / envelopeOut)
        }
        return result
    }

    /// Magnitude of `DeckBassHandoff`'s low shelf at `frequency`.
    nonisolated static func shelfGain(cutDb: Float, frequency: Double) -> Double {
        guard cutDb != 0 else { return 1 }
        let amplitude = pow(10, Double(cutDb) / 40)
        let omega = 2 * Double.pi * DeckBassRenderState.shelfHz / sampleRate
        let cosine = cos(omega), alpha = sin(omega) / 2 * 2.0.squareRoot()
        let root = 2 * amplitude.squareRoot() * alpha
        let a0 = (amplitude + 1) + (amplitude - 1) * cosine + root
        let b = [
            amplitude * ((amplitude + 1) - (amplitude - 1) * cosine + root) / a0,
            2 * amplitude * ((amplitude - 1) - (amplitude + 1) * cosine) / a0,
            amplitude * ((amplitude + 1) - (amplitude - 1) * cosine - root) / a0,
        ]
        let a = [1, -2 * ((amplitude - 1) + (amplitude + 1) * cosine) / a0, ((amplitude + 1) + (amplitude - 1) * cosine - root) / a0]
        let w = 2 * Double.pi * frequency / sampleRate
        func magnitude(_ c: [Double]) -> Double {
            let re = c[0] + c[1] * cos(w) + c[2] * cos(2 * w)
            let im = -c[1] * sin(w) - c[2] * sin(2 * w)
            return (re * re + im * im).squareRoot()
        }
        return magnitude(b) / magnitude(a)
    }

    /// First time in `from...to` (2 ms steps) at which `level` crosses `target`, interpolated.
    static func crossing(from: Double, to: Double, target: Double, rising: Bool, _ level: (Double) -> Double) -> Double? {
        var previous: (time: Double, value: Double)?
        for time in stride(from: from, through: to, by: 0.002) {
            let value = level(time)
            if let previous, rising ? (previous.value < target && value >= target) : (previous.value > target && value <= target) {
                return previous.time + (time - previous.time) * (target - previous.value) / (value - previous.value)
            }
            previous = (time, value)
        }
        return nil
    }

    nonisolated static func db(_ ratio: Double) -> Double { 20 * log10(max(ratio, 1e-9)) }

    // MARK: - Capture

    /// One deck's recording: host time by a regression of the callback host times over the
    /// output frames of its last continuous run (a prerolled deck renders a few priming blocks
    /// long before it starts), and its clicks with their item times.
    private struct Capture {
        let samples: [Float]
        let blocks: [DeckTapBlock]
        let host: SpikeAnalysis.Fit
        let clicks: [(host: Double, item: Double)]

        init(_ recorder: DeckTapRecorder, bpm: Double) throws {
            samples = recorder.samples
            blocks = recorder.blocks.filter { $0.frames > 0 }
            let hosts = blocks.map { SpikeDeck.seconds(ticks: $0.hostTicks) }
            var runStart = 0
            for index in 1..<max(1, hosts.count) where hosts[index] - hosts[index - 1] > 0.3 {
                runStart = index
            }
            let run = blocks[runStart...].dropFirst(8).dropLast(2)
            host = try XCTUnwrap(SpikeAnalysis.fit(run.map { (Double($0.sampleIndex), SpikeDeck.seconds(ticks: $0.hostTicks)) }))
            // Phase is measured against the output clock, so the battery needs render callbacks
            // paced by it. Virtualized CI runners (GitHub macOS) deliver them with 14-22 ms of
            // jitter, which says nothing about the engine; there the battery is skipped, not failed.
            guard host.residualStdMs < 10 else {
                throw XCTSkip(String(format: "the output clock does not pace the render callbacks (residual %.1f ms)", host.residualStdMs))
            }
            let period = 60 / bpm
            let filtered = Self.highPass(samples)
            let firstSample = Int(blocks[runStart].sampleIndex)
            let blocks = blocks
            let fit = host
            clicks = SpikeAnalysis.clickPeaks(filtered, sampleRate: NativeBeatmatchIntegrationTests.sampleRate, threshold: 0.03)
                .filter { $0 >= firstSample }
                .compactMap { index in
                    guard let item = Self.itemTime(ofSample: index, blocks: blocks), item.isFinite else { return nil }
                    let beat = ((item - 0.0025) / period).rounded()
                    return (fit.host(Double(index)), beat * period + 0.0025)
                }
        }

        /// Seconds of an integer number of cycles, at least 100 ms.
        static func window(_ frequency: Double) -> Double {
            (ceil(0.1 * frequency) / frequency)
        }

        /// The level of one frequency around `time`, relative to the source's at the queue volume.
        func level(_ frequency: Double, atHost time: Double, amplitude: Float) -> Double {
            let count = Int(Self.window(frequency) * NativeBeatmatchIntegrationTests.sampleRate)
            let start = Int(host.x(host: time)) - count / 2
            let measured = SpikeAnalysis.amplitude(samples, start: start, count: count, frequency: frequency, sampleRate: NativeBeatmatchIntegrationTests.sampleRate)
            return measured / Double(amplitude * NativeBeatmatchIntegrationTests.volume)
        }

        static func itemTime(ofSample sample: Int, blocks: [DeckTapBlock]) -> Double? {
            guard let block = blocks.last(where: { Int($0.sampleIndex) <= sample }), block.itemTime.isFinite else { return nil }
            let step = block.frames > 0 && block.itemDuration > 0 ? block.itemDuration / Double(block.frames) : 1 / NativeBeatmatchIntegrationTests.sampleRate
            return block.itemTime + Double(sample - Int(block.sampleIndex)) * step
        }

        /// Two RBJ high-pass biquads at 1.5 kHz: only the 3 kHz clicks remain.
        static func highPass(_ input: [Float]) -> [Float] {
            let omega = 2 * Double.pi * 1500 / NativeBeatmatchIntegrationTests.sampleRate
            let alpha = sin(omega) / (2 * 0.7071)
            let cosine = cos(omega)
            let a0 = 1 + alpha
            let b0 = (1 + cosine) / 2 / a0, b1 = -(1 + cosine) / a0, b2 = (1 + cosine) / 2 / a0
            let a1 = -2 * cosine / a0, a2 = (1 - alpha) / a0
            var output = input
            for _ in 0..<2 {
                var x1 = 0.0, x2 = 0.0, y1 = 0.0, y2 = 0.0
                for index in output.indices {
                    let x = Double(output[index])
                    let y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
                    x2 = x1; x1 = x; y2 = y1; y1 = y
                    output[index] = Float(y)
                }
            }
            return output
        }
    }

    // MARK: - Helpers

    /// `trackSeconds` of a 55 Hz bass and a 700 Hz tone, with a 5 ms 3 kHz click on every beat.
    static func writeClickTrack(to url: URL, bpm: Double) throws {
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: sampleRate, channels: 1))
        let frames = AVAudioFrameCount(trackSeconds * sampleRate)
        let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames))
        buffer.frameLength = frames
        let samples = try XCTUnwrap(buffer.floatChannelData?[0])
        for index in 0..<Int(frames) {
            let time = Double(index) / sampleRate
            samples[index] = bassAmplitude * Float(sin(2 * Double.pi * bassHz * time))
                + toneAmplitude * Float(sin(2 * Double.pi * toneHz * time))
        }
        let burst = Int(0.005 * sampleRate)
        var beat = 0
        while true {
            let start = Int((Double(beat) * 60 / bpm * sampleRate).rounded())
            guard start + burst < Int(frames) else { break }
            for offset in 0..<burst {
                let window = 0.5 - 0.5 * cos(2 * Double.pi * Double(offset) / Double(burst - 1))
                samples[start + offset] += clickAmplitude * Float(window * sin(2 * Double.pi * 3000 * Double(offset) / sampleRate))
            }
            beat += 1
        }
        let file = try AVAudioFile(forWriting: url, settings: [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVSampleRateKey: sampleRate,
            AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false,
            AVLinearPCMIsBigEndianKey: false,
        ])
        try file.write(from: buffer)
    }

    private func makeCoordinator(algorithm: AVAudioTimePitchAlgorithm) -> NativePlaybackCoordinator {
        let coordinator = NativePlaybackCoordinator(
            deckFactory: { [unowned self] in
                let recorder = DeckTapRecorder(seconds: 20, sampleRate: Self.sampleRate)
                self.recorders.append(recorder)
                return NativeDeck(algorithm: algorithm, approachingEndLeadMs: 1000, retryPolicy: .none, recorder: recorder)
            },
            checkpointStore: PlaybackCheckpointStore(fileURL: directory.appendingPathComponent("checkpoint-\(UUID().uuidString).json")),
            durableLog: NativeDurableEventLog(fileURL: directory.appendingPathComponent("events-\(UUID().uuidString).jsonl"), maxEntries: 100),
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

    private func track(_ name: String, id: String, album: String) -> [String: Any] {
        [
            "id": id,
            "url": "http://127.0.0.1:\(server.port)/\(name)",
            "authorization": SpikeHTTPServer.authorization,
            "title": name,
            "album": album,
            "durationMs": Int(Self.trackSeconds * 1000),
        ]
    }

    private func waitFor(timeout: TimeInterval, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() {
            if Date() > deadline {
                XCTFail("condition not met after \(timeout) s; events: \(events.map(\.name))")
                throw XCTSkip("timed out")
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
    }
}
