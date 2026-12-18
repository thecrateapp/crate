import AVFoundation
import XCTest
@testable import App

/// The EQ through a real `NativeDeck` and its tap, over the loopback server of the phase 1 spike.
/// The tap's recorder captures the output after the EQ, which is compared with the source file.
///
/// - Frequency response: pink noise through gains of ±6 and ±9 dB on alternate bands. The capture
///   is aligned to the source sample by sample and the response is the H1 estimate (cross
///   spectrum over source spectrum, Hann windows of 16 384 frames with 50 % overlap), which does
///   not depend on the noise spectrum. It is compared with the analytic response of the
///   published cascade within 0.25 dB; the spike measured the tap's own gain error at ≤ 0.001 dB,
///   so what is left is the estimator's bias at the window edges (the 32 Hz biquad rings for
///   about 15 ms). Each boosted or cut band also sits within 1.5 dB of its gain: bands two
///   octaves apart still add up to about 1 dB at Q 1.41.
/// - No discontinuities: a 1 kHz tone through 0 → +12 → −12 dB → flat while it plays. The
///   capture's fourth difference never exceeds the +12 dB plateau's (see
///   `NativeEqTests.testChangingTheEqMidPlaybackDoesNotClick`).
@MainActor
final class NativeEqIntegrationTests: XCTestCase {
    nonisolated static let sampleRate = 44_100.0
    nonisolated static let deckGain: Float = 0.1
    nonisolated static let bandGains: [Float] = [6, 0, -6, 0, 9, 0, -9, 0, 6, 0]

    private var directory: URL!
    private var server: SpikeHTTPServer!
    private var deck: NativeDeck?

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativeEqIntegrationTests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        try AVAudioSession.sharedInstance().setActive(true)
        server = try SpikeHTTPServer(root: directory)
        try await server.start()
    }

    override func tearDown() async throws {
        deck?.unload()
        deck = nil
        server?.stop()
        try? FileManager.default.removeItem(at: directory)
    }

    func testTheRenderedFrequencyResponseFollowsTheBandGains() async throws {
        let source = Self.pinkNoise(seconds: 5)
        try Self.writeFloatWav(source, to: directory.appendingPathComponent("pink.wav"))
        let eq = NativeEqParameters()
        eq.publish(gains: Self.bandGains, rampMs: 80)
        let recorder = DeckTapRecorder(seconds: 8, sampleRate: Self.sampleRate)

        try await play("pink.wav", eq: eq, recorder: recorder, untilItemTime: 4.5) { _ in }

        let capture = recorder.samples.map { $0 / Self.deckGain }
        let lag = try XCTUnwrap(Self.alignment(capture: capture, blocks: recorder.blocks, source: source, gains: Self.bandGains))
        let start = Int(0.3 * Self.sampleRate)
        let end = min(capture.count, source.count - lag) - Int(0.1 * Self.sampleRate)
        XCTAssertGreaterThan(end - start, Int(3 * Self.sampleRate), "at least 3 s of aligned audio")
        let x = Array(source[(start + lag)..<(end + lag)])
        let y = Array(capture[start..<end])

        let coefficients = NativeEqState.coefficients(gains: Self.bandGains, sampleRate: Self.sampleRate)
        var worstAnalytic = 0.0
        var frequencies = NativeEqState.bandsHz
        frequencies += zip(NativeEqState.bandsHz, NativeEqState.bandsHz.dropFirst()).map { ($0 * $1).squareRoot() }
        for frequency in frequencies {
            let measured = Self.responseDb(x: x, y: y, frequency: frequency)
            let expected = Self.analyticDb(coefficients, frequency: frequency)
            worstAnalytic = max(worstAnalytic, abs(measured - expected))
            XCTAssertEqual(measured, expected, accuracy: 0.25, "\(frequency) Hz")
        }
        for (band, gain) in Self.bandGains.enumerated() where gain != 0 {
            let measured = Self.responseDb(x: x, y: y, frequency: NativeEqState.bandsHz[band])
            XCTAssertEqual(measured, Double(gain), accuracy: 1.5, "band \(band)")
        }
        print("NativeEqIntegration worstAnalyticDb=\(worstAnalytic) lag=\(lag)")
    }

    func testChangingTheEqWhilePlayingDoesNotClick() async throws {
        let tone = (0..<Int(4 * Self.sampleRate)).map { Float(0.25 * sin(2 * Double.pi * 1000 * Double($0) / Self.sampleRate)) }
        try Self.writeFloatWav(tone, to: directory.appendingPathComponent("tone.wav"))
        let eq = NativeEqParameters()
        let recorder = DeckTapRecorder(seconds: 6, sampleRate: Self.sampleRate)
        var changes = 0

        try await play("tone.wav", eq: eq, recorder: recorder, untilItemTime: 3.6) { itemTime in
            let steps: [(Double, [Float])] = [(0.8, NativeEqTests.gains(5, 12)), (1.6, NativeEqTests.gains(5, -12)), (2.4, [])]
            guard changes < steps.count, itemTime >= steps[changes].0 else { return }
            eq.publish(gains: steps[changes].1, rampMs: 80)
            changes += 1
        }

        XCTAssertEqual(changes, 3)
        let capture = recorder.samples.map { $0 / Self.deckGain }
        let blocks = recorder.blocks
        let plateau = try XCTUnwrap(Self.sampleRange(blocks, from: 1.2, to: 1.5))
        let body = try XCTUnwrap(Self.sampleRange(blocks, from: 0.3, to: 3.4))
        let loudest = NativeEqTests.maxFourthDifference(Array(capture[plateau]))
        let everywhere = NativeEqTests.maxFourthDifference(Array(capture[body]))
        let expected = 0.25 * pow(10, 12.0 / 20) * pow(2 * Double.pi * 1000 / Self.sampleRate, 4)

        print("NativeEqIntegration loudest=\(loudest) everywhere=\(everywhere)")
        XCTAssertEqual(loudest, expected, accuracy: expected * 0.05, "the +12 dB plateau is a clean tone")
        XCTAssertLessThan(everywhere, 1.05 * loudest, "no EQ change steps the output")
    }

    // MARK: - Playback

    private func play(
        _ name: String,
        eq: NativeEqParameters,
        recorder: DeckTapRecorder,
        untilItemTime end: Double,
        tick: (Double) -> Void
    ) async throws {
        let deck = NativeDeck(retryPolicy: .none, recorder: recorder, eq: eq)
        self.deck = deck
        deck.gain = Self.deckGain
        deck.load(NativeTrack(id: name, url: "http://127.0.0.1:\(server.port)/\(name)", authorization: SpikeHTTPServer.authorization), startPositionMs: 0)
        try await waitFor { deck.status == .ready }
        deck.play()
        try await waitFor(timeout: 15) {
            let time = deck.renderedItemTime ?? 0
            tick(time)
            return time >= end
        }
        deck.pause()
        try await Task.sleep(nanoseconds: 200_000_000)
    }

    private func waitFor(timeout: TimeInterval = 8, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() {
            if Date() > deadline {
                XCTFail("condition not met after \(timeout) s")
                throw XCTSkip("timed out")
            }
            try await Task.sleep(nanoseconds: 5_000_000)
        }
    }

    // MARK: - Signals

    /// Deterministic pink noise: Paul Kellet's filter over a seeded white noise, about −14 dBFS RMS.
    nonisolated static func pinkNoise(seconds: Double) -> [Float] {
        var seed: UInt64 = 0x5EED_CAFE
        var b = [Double](repeating: 0, count: 7)
        return (0..<Int(seconds * sampleRate)).map { _ in
            seed = seed &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
            let white = Double(Int64(bitPattern: seed) >> 11) / Double(1 << 52)
            b[0] = 0.99886 * b[0] + white * 0.0555179
            b[1] = 0.99332 * b[1] + white * 0.0750759
            b[2] = 0.96900 * b[2] + white * 0.1538520
            b[3] = 0.86650 * b[3] + white * 0.3104856
            b[4] = 0.55000 * b[4] + white * 0.5329522
            b[5] = -0.7616 * b[5] - white * 0.0168980
            let pink = b[0] + b[1] + b[2] + b[3] + b[4] + b[5] + b[6] + white * 0.5362
            b[6] = white * 0.115926
            return Float(pink * 0.05)
        }
    }

    /// 32-bit float mono WAV, so the decoded samples are exactly `samples`.
    nonisolated static func writeFloatWav(_ samples: [Float], to url: URL) throws {
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: sampleRate, channels: 1))
        let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(samples.count)))
        buffer.frameLength = AVAudioFrameCount(samples.count)
        try XCTUnwrap(buffer.floatChannelData?[0]).update(from: samples, count: samples.count)
        let file = try AVAudioFile(forWriting: url, settings: [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVSampleRateKey: sampleRate,
            AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 32,
            AVLinearPCMIsFloatKey: true,
            AVLinearPCMIsBigEndianKey: false,
        ])
        try file.write(from: buffer)
    }

    // MARK: - Analysis

    /// Capture samples whose item time is in `[from, to)`, from the recorded blocks.
    nonisolated static func sampleRange(_ blocks: [DeckTapBlock], from: Double, to: Double) -> Range<Int>? {
        let valid = blocks.filter { $0.itemTime.isFinite && $0.frames > 0 }
        guard let first = valid.first(where: { $0.itemTime >= from }), let last = valid.last(where: { $0.itemTime < to }) else { return nil }
        let lower = Int(first.sampleIndex), upper = Int(last.sampleIndex)
        return lower < upper ? lower..<upper : nil
    }

    /// The source offset of capture sample 0: estimated from the blocks' item times (±6 ms of
    /// jitter), then the lag within ±30 ms where the capture best matches the source through the
    /// published cascade.
    nonisolated static func alignment(capture: [Float], blocks: [DeckTapBlock], source: [Float], gains: [Float]) -> Int? {
        guard let block = blocks.first(where: { $0.itemTime.isFinite && $0.itemTime >= 0.5 && $0.frames > 0 }) else { return nil }
        let estimate = Int((block.itemTime * sampleRate).rounded()) - Int(block.sampleIndex)
        let filtered = cascade(source, coefficients: NativeEqState.coefficients(gains: gains, sampleRate: sampleRate))
        let window = Int(block.sampleIndex)..<(Int(block.sampleIndex) + 4096)
        var best: (lag: Int, error: Double)?
        for lag in (estimate - 1323)...(estimate + 1323) {
            guard window.lowerBound + lag >= 0, window.upperBound + lag <= filtered.count, window.upperBound <= capture.count else { continue }
            var error = 0.0
            for index in window {
                let difference = Double(capture[index]) - filtered[index + lag]
                error += difference * difference
            }
            if best == nil || error < best!.error { best = (lag, error) }
        }
        guard let best else { return nil }
        var energy = 0.0
        for index in window { energy += Double(capture[index] * capture[index]) }
        return best.error < energy * 1e-6 ? best.lag : nil
    }

    nonisolated static func cascade(_ input: [Float], coefficients: [Double]) -> [Double] {
        var signal = input.map(Double.init)
        for band in 0..<NativeEqState.bandCount {
            let c = Array(coefficients[(band * 5)..<(band * 5 + 5)])
            var z1 = 0.0, z2 = 0.0
            for index in signal.indices {
                let x = signal[index]
                let y = c[0] * x + z1
                z1 = c[1] * x - c[3] * y + z2
                z2 = c[2] * x - c[4] * y
                signal[index] = y
            }
        }
        return signal
    }

    /// |H1| in dB at `frequency`: Σ Y·X̄ / Σ |X|² over Hann windows of 16 384 frames, 50 % overlap.
    nonisolated static func responseDb(x: [Float], y: [Float], frequency: Double) -> Double {
        let size = 16_384
        let omega = 2 * Double.pi * frequency / sampleRate
        var crossRe = 0.0, crossIm = 0.0, power = 0.0
        var start = 0
        while start + size <= x.count {
            var xr = 0.0, xi = 0.0, yr = 0.0, yi = 0.0
            for n in 0..<size {
                let window = 0.5 - 0.5 * cos(2 * Double.pi * Double(n) / Double(size))
                let phase = omega * Double(n)
                let c = cos(phase), s = sin(phase)
                let xv = Double(x[start + n]) * window, yv = Double(y[start + n]) * window
                xr += xv * c; xi -= xv * s
                yr += yv * c; yi -= yv * s
            }
            crossRe += yr * xr + yi * xi
            crossIm += yi * xr - yr * xi
            power += xr * xr + xi * xi
            start += size / 2
        }
        return 20 * log10((crossRe * crossRe + crossIm * crossIm).squareRoot() / power)
    }

    /// |H(e^jω)| in dB of the biquad cascade.
    nonisolated static func analyticDb(_ coefficients: [Double], frequency: Double) -> Double {
        let omega = 2 * Double.pi * frequency / sampleRate
        var magnitude = 1.0
        for band in 0..<NativeEqState.bandCount {
            let c = Array(coefficients[(band * 5)..<(band * 5 + 5)])
            func evaluate(_ k0: Double, _ k1: Double, _ k2: Double) -> Double {
                let re = k0 + k1 * cos(omega) + k2 * cos(2 * omega)
                let im = -k1 * sin(omega) - k2 * sin(2 * omega)
                return (re * re + im * im).squareRoot()
            }
            magnitude *= evaluate(c[0], c[1], c[2]) / evaluate(1, c[3], c[4])
        }
        return 20 * log10(magnitude)
    }
}
