import AVFoundation
import XCTest
@testable import App

/// The EQ of the native engine: the pure state, the coefficients the main actor publishes and the
/// tap's filter stage. The tap cases are Android's `PcmBusEqualizerTest`, at its rate (48 kHz);
/// the coordinator cases follow `NativeEqControllerTest` and the service's
/// `applyEqForCurrentTrack`.
@MainActor
final class NativeEqTests: XCTestCase {
    nonisolated static let rate = 48_000.0

    // MARK: - Pure state

    func testBandsQAndClampMatchAndroid() {
        XCTAssertEqual(NativeEqState.bandsHz, [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000])
        XCTAssertEqual(NativeEqState.q, 1.41)
        XCTAssertEqual(NativeEqState.clamp(30), 12)
        XCTAssertEqual(NativeEqState.clamp(-30), -12)
        XCTAssertEqual(NativeEqState.clamp(.nan), 0)
        XCTAssertEqual(NativeEqState.defaultRampMs, 80)
    }

    /// Android's `peaking` for 1 kHz +6 dB at 48 kHz, computed by hand from the RBJ formulas.
    func testPeakingCoefficientsAreAndroidsAndFlatIsTheIdentity() {
        let amplitude = pow(10, 6.0 / 40)
        let omega = 2 * Double.pi * 1000 / Self.rate
        let alpha = sin(omega) / (2 * 1.41)
        let a0 = 1 + alpha / amplitude
        let expected = [(1 + alpha * amplitude) / a0, -2 * cos(omega) / a0, (1 - alpha * amplitude) / a0, -2 * cos(omega) / a0, (1 - alpha / amplitude) / a0]
        let actual = NativeEqState.peaking(frequencyHz: 1000, gainDb: 6, sampleRate: Self.rate)
        for (a, e) in zip(actual, expected) { XCTAssertEqual(a, e, accuracy: 1e-15) }

        let flat = NativeEqState.peaking(frequencyHz: 1000, gainDb: 0, sampleRate: Self.rate)
        XCTAssertEqual(flat[0], 1, accuracy: 1e-15)
        XCTAssertEqual(flat[1], flat[3], accuracy: 1e-15)
        XCTAssertEqual(flat[2], flat[4], accuracy: 1e-15)
        XCTAssertEqual(NativeEqState.peaking(frequencyHz: 16000, gainDb: 6, sampleRate: 32_000), [1, 0, 0, 0, 0], "a band at Nyquist stays flat")
    }

    func testTrackGainsWinOverGlobalOnesAndOffIsFlat() {
        let global = NativeEqState.resolve(enabled: true, globalGains: [3], trackGains: nil)
        XCTAssertEqual(global.source, "global")
        XCTAssertEqual(global.gains, [3, 0, 0, 0, 0, 0, 0, 0, 0, 0])
        XCTAssertTrue(global.isApplied)

        let track = NativeEqState.resolve(enabled: true, globalGains: [3], trackGains: [0, 20])
        XCTAssertEqual(track.source, "track")
        XCTAssertEqual(track.targetGains, [0, 12, 0, 0, 0, 0, 0, 0, 0, 0])

        let off = NativeEqState.resolve(enabled: false, globalGains: [3], trackGains: nil)
        XCTAssertFalse(off.isApplied)
        XCTAssertEqual(off.targetGains, [Float](repeating: 0, count: 10))
        XCTAssertEqual(off.gains[0], 3, "the event still reports the gains, as Android")

        XCTAssertFalse(NativeEqState.resolve(enabled: true, globalGains: [0.005, -0.01], trackGains: nil).isApplied)
    }

    func testSampleRateIndexPicksTheNearestPublishedRate() {
        XCTAssertEqual(NativeEqState.sampleRate(at: NativeEqState.sampleRateIndex(for: 44_100)), 44_100)
        XCTAssertEqual(NativeEqState.sampleRate(at: NativeEqState.sampleRateIndex(for: 48_000)), 48_000)
        XCTAssertEqual(NativeEqState.sampleRate(at: NativeEqState.sampleRateIndex(for: 96_000)), 96_000)
        XCTAssertEqual(NativeEqState.sampleRate(at: NativeEqState.sampleRateIndex(for: 47_000)), 48_000)
        XCTAssertEqual(NativeEqState.sampleRate(at: NativeEqState.sampleRateIndex(for: 0)), 44_100)
    }

    /// Two slots alternate, so a publish never writes the slot a tap may be reading.
    func testPublishingAlternatesSlotsAndKeepsTheLastSet() {
        let parameters = NativeEqParameters()
        XCTAssertTrue(parameters.published(sampleRateIndex: 7).isFlat)
        parameters.publish(gains: [0, 0, 0, 0, 0, 6], rampMs: 200)
        XCTAssertEqual(parameters.generation.load(), 1)
        parameters.publish(gains: [0, 0, 0, 0, 0, 9], rampMs: 5)
        XCTAssertEqual(parameters.generation.load(), 2)
        XCTAssertNotEqual(NativeEqParameters.slotOffset(generation: 1), NativeEqParameters.slotOffset(generation: 2))

        let published = parameters.published(sampleRateIndex: 7)
        XCTAssertFalse(published.isFlat)
        XCTAssertEqual(published.rampSeconds, 0.02, "ramps are at least 20 ms")
        XCTAssertEqual(published.coefficients, NativeEqState.coefficients(gains: [0, 0, 0, 0, 0, 9], sampleRate: 48_000))
    }

    // MARK: - Tap (PcmBusEqualizerTest)

    func testAFlatEqualizerLeavesTheAudioUntouched() {
        let rig = TapRig(gains: [Float](repeating: 0, count: 10))
        let samples = Self.sine(1000, frames: 480)

        let output = rig.process(samples)

        XCTAssertFalse(rig.isActive)
        XCTAssertEqual(output, samples)
    }

    func testABandBoostsItsCenterFrequency() {
        let rig = TapRig(gains: Self.gains(5, 6))
        let samples = Self.sine(1000, frames: 9600)

        XCTAssertEqual(Self.tailGainDb(samples, rig.process(samples)), 6, accuracy: 0.1)
    }

    func testALowBandLeavesTheMidrangeAlone() {
        let rig = TapRig(gains: Self.gains(0, 12))
        let samples = Self.sine(2000, frames: 9600)

        XCTAssertEqual(Self.tailGainDb(samples, rig.process(samples)), 0, accuracy: 0.2)
    }

    func testGainsAreClampedToTwelveDecibels() {
        let rig = TapRig(gains: Self.gains(5, 30))
        let samples = Self.sine(1000, frames: 9600)

        XCTAssertEqual(Self.tailGainDb(samples, rig.process(samples)), 12, accuracy: 0.1)
    }

    /// Android ramps linearly in dB, so its first 480-frame block of an 80 ms ramp is above
    /// 0.5 dB. iOS follows a smoothstep in coefficients, which starts slower: the first block
    /// is above 0.05 dB, the middle one near half, and every block is louder than the last.
    func testARampedChangeReachesItsGainGradually() {
        let rig = TapRig(gains: [Float](repeating: 0, count: 10))
        let signal = Self.sine(1000, frames: 480 * 40)
        for block in 0..<20 { _ = rig.blockGainDb(signal, block: block) }

        rig.parameters.publish(gains: Self.gains(5, 12), rampMs: 80)
        let ramp = (20..<30).map { rig.blockGainDb(signal, block: $0) }
        let settled = rig.blockGainDb(signal, block: 30)

        XCTAssertTrue(ramp[0] > 0.05 && ramp[0] < 6, "first block \(ramp[0]) dB")
        XCTAssertTrue(ramp[3] > 3 && ramp[3] < 9, "middle block \(ramp[3]) dB")
        XCTAssertEqual(zip(ramp, ramp.dropFirst()).filter { $1 < $0 - 0.01 }.count, 0, "\(ramp)")
        XCTAssertEqual(settled, 12, accuracy: 0.3)
    }

    /// Android bypasses as soon as the ramp ends; iOS filters `settleSeconds` more (identity
    /// coefficients, only the state's decay) and then bypasses, untouched from there on.
    func testRampingBackToFlatBypassesTheFilters() {
        let rig = TapRig(gains: Self.gains(5, 6))
        _ = rig.process(Self.sine(1000, frames: 480))

        rig.parameters.publish(gains: [], rampMs: 20)
        _ = rig.process(Self.sine(1000, frames: 480))
        XCTAssertTrue(rig.isActive)
        for _ in 0..<12 { _ = rig.process(Self.sine(1000, frames: 480)) }

        XCTAssertFalse(rig.isActive)
        let samples = Self.sine(1000, frames: 480)
        XCTAssertEqual(rig.process(samples), samples)
    }

    // MARK: - Tap (iOS)

    func testChannelsFilterIndependentlyInBothLayouts() {
        let left = Self.sine(1000, frames: 4800)
        let right = Self.sine(60, frames: 4800)
        let planar = TapRig(gains: Self.gains(5, 6), channels: 2, interleaved: false)
        let interleaved = TapRig(gains: Self.gains(5, 6), channels: 2, interleaved: true)
        let mono = TapRig(gains: Self.gains(5, 6))

        let planarOut = planar.processChannels([left, right])
        let interleavedOut = interleaved.processChannels([left, right])

        XCTAssertEqual(planarOut[0], mono.process(left))
        XCTAssertEqual(planarOut[1], TapRig(gains: Self.gains(5, 6)).process(right))
        XCTAssertEqual(interleavedOut[0], planarOut[0])
        XCTAssertEqual(interleavedOut[1], planarOut[1])
    }

    /// A tap that starts with the EQ already set applies it from its first frame: there is no
    /// earlier audio to ramp from.
    func testANewTapStartsWithTheCurrentTargetWithoutARamp() {
        let parameters = NativeEqParameters()
        parameters.publish(gains: Self.gains(5, 12), rampMs: 500)
        let rig = TapRig(parameters: parameters)
        let samples = Self.sine(1000, frames: 4800)

        let output = rig.process(samples)

        XCTAssertEqual(Self.gainDb(Array(samples[2400...]), Array(output[2400...])), 12, accuracy: 0.1)
    }

    /// Changing the EQ under a steady tone adds no click. The fourth difference is a steep
    /// high-pass: a 1 kHz tone of amplitude A at 48 kHz gives A·(2π/48)⁴ ≈ 2.9·10⁻⁴·A, while a
    /// step of size s gives up to 3s. Through 0 → +12 → −12 dB and back to flat (and the bypass),
    /// it never exceeds the +12 dB plateau's own value: the output only changes amplitude
    /// smoothly. Coefficients stepped every 32 frames instead of per frame reach 6× that.
    func testChangingTheEqMidPlaybackDoesNotClick() {
        let rig = TapRig(gains: [Float](repeating: 0, count: 10))
        let signal = Self.sine(1000, frames: 48_000, amplitude: 0.25)
        var output: [Float] = []
        let block = 512
        for start in stride(from: 0, to: signal.count, by: block) {
            switch start {
            case 9728: rig.parameters.publish(gains: Self.gains(5, 12), rampMs: 80)
            case 19_968: rig.parameters.publish(gains: Self.gains(5, -12), rampMs: 80)
            case 30_208: rig.parameters.publish(gains: [], rampMs: 80)
            default: break
            }
            output += rig.process(Array(signal[start..<min(signal.count, start + block)]))
        }
        let loudest = Self.maxFourthDifference(Array(output[15_000..<19_000]))
        let everywhere = Self.maxFourthDifference(output)

        XCTAssertEqual(loudest, 0.25 * 3.98 * pow(2 * Double.pi / 48, 4), accuracy: 1e-5, "the +12 dB plateau is a clean tone")
        XCTAssertLessThan(everywhere, 1.05 * loudest, "no change, ramp or bypass rises above the loudest steady tone")
        XCTAssertFalse(rig.isActive, "flat again, the stage bypasses")
    }

    /// Review of phase 5: one thread publishes two coefficient sets back to back while another
    /// renders; every set the tap takes is one of the two (or the initial flat one), never a
    /// mix.
    func testATapNeverTakesAHalfPublishedSet() {
        XCTAssertEqual(Self.tornSetsUnderLoad(publishes: 200_000), 0)
    }

    nonisolated static func tornSetsUnderLoad(publishes: Int) -> Int {
        let parameters = NativeEqParameters()
        let a = [Float](repeating: 6, count: 10)
        let b = [Float](repeating: -6, count: 10)
        let setA = NativeEqState.coefficients(gains: a, sampleRate: rate)
        let setB = NativeEqState.coefficients(gains: b, sampleRate: rate)
        let flat = NativeEqState.coefficients(gains: [], sampleRate: rate)
        let rig = TapRig(parameters: parameters)
        let done = NativeAtomicWord()
        var torn = 0
        DispatchQueue.concurrentPerform(iterations: 2) { worker in
            if worker == 0 {
                // The tables are written raw, without computing them, so the writer laps the
                // reader as often as possible.
                let tables = [a, b].map { gains -> [Double] in
                    let other = NativeEqParameters()
                    other.publish(gains: gains, rampMs: 20)
                    var table = [Double](repeating: 0, count: NativeEqParameters.slotCount)
                    crate_atomic_doubles_read(other.doubles, NativeEqParameters.slotOffset(generation: 1), &table, table.count)
                    return table
                }
                for index in 0..<publishes {
                    let next = parameters.generation.load() &+ 1
                    tables[index % 2].withUnsafeBufferPointer { buffer in
                        crate_atomic_doubles_write(parameters.doubles, NativeEqParameters.slotOffset(generation: next), buffer.baseAddress!, buffer.count)
                    }
                    parameters.generation.store(next)
                }
                done.store(1)
            } else {
                let samples = [Float](repeating: 0.1, count: 64)
                while done.load() == 0 {
                    _ = rig.process(samples)
                    let target = Array(UnsafeBufferPointer(start: rig.tap.renderState.pointee.eq.target, count: NativeEqState.coefficientsPerRate))
                    if target != setA, target != setB, target != flat { torn += 1 }
                }
            }
        }
        return torn
    }

    // MARK: - Coordinator (NativeEqControllerTest, applyEqForCurrentTrack)

    func testSetEqPublishesToTheSharedParametersAndEmitsEqChanged() throws {
        let harness = try CoordinatorHarness()
        defer { harness.close() }
        harness.coordinator.setQueue(try NativeSetQueueRequest(json: harness.request()))
        harness.events.removeAll()

        harness.coordinator.setEq(enabled: true, gains: [2, 1.5, 1, 0.5, 0, 0, -0.5, -1, -1.5, -2], rampMs: 80)

        let event = try XCTUnwrap(harness.events.last { $0.name == "eqChanged" }?.payload)
        XCTAssertEqual(Set(event.keys), Set(try harness.fixture("eqChanged").keys))
        XCTAssertTrue(JSONSerialization.isValidJSONObject(event))
        XCTAssertEqual(event["enabled"] as? Bool, true)
        XCTAssertEqual(event["applied"] as? Bool, true)
        XCTAssertEqual(event["source"] as? String, "global")
        XCTAssertEqual(event["trackId"] as? String, "t1")
        XCTAssertEqual(event["audioSessionId"] as? Int, 0)
        XCTAssertEqual(event["gains"] as? [Double], [2, 1.5, 1, 0.5, 0, 0, -0.5, -1, -1.5, -2])
        let published = harness.coordinator.eqParameters.published(sampleRateIndex: 6)
        XCTAssertEqual(published.coefficients, NativeEqState.coefficients(gains: [2, 1.5, 1, 0.5, 0, 0, -0.5, -1, -1.5, -2], sampleRate: 44_100))
        XCTAssertEqual(published.rampSeconds, 0.08)
        XCTAssertEqual(harness.coordinator.snapshot()["eqEnabled"] as? Bool, true)
    }

    func testTrackChangesKeepTheEqAndUseTrackGains() throws {
        let harness = try CoordinatorHarness()
        defer { harness.close() }
        harness.coordinator.setEq(enabled: true, gains: [3], rampMs: 80)
        XCTAssertTrue(harness.events.isEmpty, "without a track there is nothing to apply, as Android")

        harness.coordinator.setQueue(try NativeSetQueueRequest(json: harness.request(trackGains: [1: [0, 0, 6]])))
        XCTAssertEqual(harness.lastEq?["source"] as? String, "global")
        XCTAssertEqual(harness.coordinator.eqParameters.published(sampleRateIndex: 6).coefficients, NativeEqState.coefficients(gains: [3], sampleRate: 44_100))

        harness.coordinator.next()

        XCTAssertEqual(harness.lastEq?["trackId"] as? String, "t2")
        XCTAssertEqual(harness.lastEq?["source"] as? String, "track")
        XCTAssertEqual(harness.coordinator.eqParameters.published(sampleRateIndex: 6).coefficients, NativeEqState.coefficients(gains: [0, 0, 6], sampleRate: 44_100))

        harness.coordinator.next()

        XCTAssertEqual(harness.lastEq?["source"] as? String, "global", "the next track without gains goes back to the global ones")
        XCTAssertEqual(harness.coordinator.eqParameters.published(sampleRateIndex: 6).coefficients, NativeEqState.coefficients(gains: [3], sampleRate: 44_100))
    }

    func testDisablingTheEqRampsBothDecksToFlat() throws {
        let harness = try CoordinatorHarness()
        defer { harness.close() }
        harness.coordinator.setQueue(try NativeSetQueueRequest(json: harness.request()))
        harness.coordinator.setEq(enabled: true, gains: [3], rampMs: 80)

        harness.coordinator.setEq(enabled: false, gains: [3], rampMs: 0)

        XCTAssertEqual(harness.lastEq?["applied"] as? Bool, false)
        XCTAssertEqual(harness.lastEq?["enabled"] as? Bool, false)
        let published = harness.coordinator.eqParameters.published(sampleRateIndex: 6)
        XCTAssertTrue(published.isFlat)
        XCTAssertEqual(published.rampSeconds, 0.02, "even an immediate change ramps")
    }

    /// Both decks of the live engine share one parameter set, so a promoted deck keeps the EQ.
    func testTheLiveDecksShareTheCoordinatorsEq() throws {
        let eq = NativeEqParameters()
        let a = NativeDeck(eq: eq)
        let b = NativeDeck(eq: eq)
        eq.publish(gains: [6], rampMs: 80)

        XCTAssertTrue(a.eqParameters === eq)
        XCTAssertTrue(b.eqParameters === eq)
    }

    // MARK: - Helpers

    nonisolated static func gains(_ band: Int, _ db: Float) -> [Float] {
        var gains = [Float](repeating: 0, count: 10)
        gains[band] = db
        return gains
    }

    nonisolated static func sine(_ frequency: Double, frames: Int, amplitude: Double = 0.1) -> [Float] {
        (0..<frames).map { Float(amplitude * sin(2 * Double.pi * frequency * Double($0) / rate)) }
    }

    nonisolated static func gainDb(_ before: [Float], _ after: [Float]) -> Double {
        var input = 0.0, output = 0.0
        for (x, y) in zip(before, after) {
            input += Double(x * x)
            output += Double(y * y)
        }
        return 10 * log10(output / input)
    }

    nonisolated static func tailGainDb(_ before: [Float], _ after: [Float]) -> Double {
        gainDb(Array(before[(before.count / 2)...]), Array(after[(after.count / 2)...]))
    }

    nonisolated static func maxFourthDifference(_ samples: [Float]) -> Double {
        guard samples.count > 4 else { return 0 }
        var worst = 0.0
        for i in 4..<samples.count {
            let d = Double(samples[i]) - 4 * Double(samples[i - 1]) + 6 * Double(samples[i - 2]) - 4 * Double(samples[i - 3]) + Double(samples[i - 4])
            worst = max(worst, abs(d))
        }
        return worst
    }

    /// One tap fed blocks of samples at 48 kHz, unity gain.
    final class TapRig {
        let parameters: NativeEqParameters
        let tap: DeckAudioTap
        let channels: Int
        let interleaved: Bool

        convenience init(gains: [Float], channels: Int = 1, interleaved: Bool = false) {
            let parameters = NativeEqParameters()
            parameters.publish(gains: gains, rampMs: 0)
            self.init(parameters: parameters, channels: channels, interleaved: interleaved)
        }

        init(parameters: NativeEqParameters, channels: Int = 1, interleaved: Bool = false) {
            self.parameters = parameters
            self.channels = channels
            self.interleaved = interleaved
            tap = DeckAudioTap(parameters: DeckTapParameters(gain: 1, eq: parameters))
            tap.prepare(format: AudioStreamBasicDescription(
                mSampleRate: NativeEqTests.rate,
                mFormatID: kAudioFormatLinearPCM,
                mFormatFlags: kAudioFormatFlagIsFloat | (interleaved ? 0 : kAudioFormatFlagIsNonInterleaved),
                mBytesPerPacket: UInt32(4 * (interleaved ? channels : 1)),
                mFramesPerPacket: 1,
                mBytesPerFrame: UInt32(4 * (interleaved ? channels : 1)),
                mChannelsPerFrame: UInt32(channels),
                mBitsPerChannel: 32,
                mReserved: 0
            ))
        }

        var isActive: Bool { tap.renderState.pointee.eq.isActive }

        func process(_ samples: [Float]) -> [Float] {
            processChannels([samples])[0]
        }

        func processChannels(_ input: [[Float]]) -> [[Float]] {
            let frames = input[0].count
            let bufferCount = interleaved ? 1 : input.count
            let perBuffer = interleaved ? frames * input.count : frames
            let list = AudioBufferList.allocate(maximumBuffers: bufferCount)
            defer { free(list.unsafeMutablePointer) }
            var storage: [UnsafeMutablePointer<Float>] = []
            defer { storage.forEach { $0.deallocate() } }
            for index in 0..<bufferCount {
                let data = UnsafeMutablePointer<Float>.allocate(capacity: perBuffer)
                if interleaved {
                    for frame in 0..<frames {
                        for channel in 0..<input.count { data[frame * input.count + channel] = input[channel][frame] }
                    }
                } else {
                    data.initialize(from: input[index], count: frames)
                }
                storage.append(data)
                list[index] = AudioBuffer(
                    mNumberChannels: UInt32(interleaved ? input.count : 1),
                    mDataByteSize: UInt32(perBuffer * 4),
                    mData: data
                )
            }
            tap.process(list.unsafeMutablePointer, frames: frames, time: .invalid)
            if interleaved {
                return (0..<input.count).map { channel in (0..<frames).map { storage[0][$0 * input.count + channel] } }
            }
            return storage.map { Array(UnsafeBufferPointer(start: $0, count: frames)) }
        }

        /// Android's `blockGainDb`: one 480-frame block of `signal`.
        func blockGainDb(_ signal: [Float], block: Int) -> Double {
            let chunk = Array(signal[(block * 480)..<((block + 1) * 480)])
            return NativeEqTests.gainDb(chunk, process(chunk))
        }
    }

    @MainActor
    final class CoordinatorHarness {
        let directory: URL
        let coordinator: NativePlaybackCoordinator
        var events: [(name: String, payload: [String: Any])] = []
        private var decks: [FakeDeck] = []

        init(prefetcher: NativeStreamPrefetching? = nil, networkMonitor: FakeNetworkMonitor? = nil) throws {
            directory = FileManager.default.temporaryDirectory
                .appendingPathComponent("NativeEqTests-\(UUID().uuidString)", isDirectory: true)
            let clock = TestClock()
            var made: [FakeDeck] = []
            coordinator = NativePlaybackCoordinator(
                deckFactory: {
                    let deck = FakeDeck()
                    made.append(deck)
                    return deck
                },
                checkpointStore: PlaybackCheckpointStore(fileURL: directory.appendingPathComponent("checkpoint.json")),
                durableLog: NativeDurableEventLog(fileURL: directory.appendingPathComponent("events.jsonl"), maxEntries: 100),
                audioSession: AudioSessionCoordinator(session: FakeAudioSession(), notificationCenter: NotificationCenter()),
                nowPlaying: NowPlayingController(infoCenter: FakeInfoCenter(), commands: FakeRemoteCommands(), artworkLoader: FakeArtworkLoader()),
                networkMonitor: networkMonitor ?? FakeNetworkMonitor(),
                clock: clock,
                scheduler: ManualScheduler(clock: clock),
                streamPrefetcher: prefetcher
            )
            decks = made
            coordinator.setEventSink { [unowned self] name, payload in
                self.events.append((name, payload))
                return true
            }
        }

        func close() {
            coordinator.shutdown()
            try? FileManager.default.removeItem(at: directory)
        }

        var lastEq: [String: Any]? { events.last { $0.name == "eqChanged" }?.payload }

        func request(trackGains: [Int: [Double]] = [:], count: Int = 3, urls: [Int: String] = [:]) -> [String: Any] {
            [
                "revision": "eq-1",
                "tracks": (0..<count).map { index -> [String: Any] in
                    var track: [String: Any] = [
                        "id": "t\(index + 1)",
                        "url": urls[index] ?? "https://api.example/api/tracks/t\(index + 1)",
                        "album": "Album \(index + 1)",
                        "durationMs": 180_000,
                    ]
                    if let gains = trackGains[index] { track["eqGains"] = gains }
                    return track
                },
                "autoplay": false,
            ]
        }

        func fixture(_ event: String) throws -> [String: Any] {
            let url = URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
                .appendingPathComponent("src/lib/native-playback-contract.fixtures.json")
            let json = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any]
            return try XCTUnwrap((json?["events"] as? [String: Any])?[event] as? [String: Any])
        }
    }
}
