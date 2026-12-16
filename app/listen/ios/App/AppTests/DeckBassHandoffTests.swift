import AVFoundation
import XCTest
@testable import App

/// Port of Android's `BassHandoffFilterTest` on `DeckBassHandoff` (Float32 instead of PCM16), the
/// bass case of `NativeMixAudioProcessorTest` on the tap, and the iOS tap's own parts: the
/// release after the envelope goes away, interleaved channels and the envelope at rate ≠ 1.
final class DeckBassHandoffTests: XCTestCase {
    // MARK: - BassHandoffFilterTest

    func testTheIncomingDeckGetsItsBassBackAtTheHandoff() {
        let cut = DeckBassRenderState.cutDb
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .incoming, progress: 0, handoffAt: 0.5), cut)
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .incoming, progress: 0.5, handoffAt: 0.5), cut / 2, accuracy: 0.01)
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .incoming, progress: 0.6, handoffAt: 0.5), 0)
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .outgoing, progress: 0.4, handoffAt: 0.5), 0)
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .outgoing, progress: 0.5, handoffAt: 0.5), cut / 2, accuracy: 0.01)
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .outgoing, progress: 1, handoffAt: 0.5), cut)
    }

    func testBothDecksSwapAtTheSameMoment() {
        for step in 0...100 {
            let progress = Float(step) / 100
            let incoming = DeckBassHandoff.cutDb(role: .incoming, progress: progress, handoffAt: 0.5)
            let outgoing = DeckBassHandoff.cutDb(role: .outgoing, progress: progress, handoffAt: 0.5)
            XCTAssertEqual(incoming + outgoing, DeckBassRenderState.cutDb, accuracy: 0.01)
        }
    }

    func testTheSwapStaysInsideTheMix() {
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .incoming, progress: 0, handoffAt: 0), DeckBassRenderState.cutDb)
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .incoming, progress: 0.125, handoffAt: 0), 0)
        XCTAssertEqual(DeckBassHandoff.cutDb(role: .outgoing, progress: 1, handoffAt: 1), DeckBassRenderState.cutDb)
    }

    func testACutDeckLosesItsBassButKeepsItsMids() {
        XCTAssertEqual(tailGainDb(frequency: 40, sampleRate: 48_000, role: .incoming), -24, accuracy: 1.5)
        XCTAssertEqual(tailGainDb(frequency: 2000, sampleRate: 48_000, role: .incoming), 0, accuracy: 0.3)
    }

    func testTheFilterStaysStableAtEverySampleRate() {
        for sampleRate in [44_100.0, 48_000, 96_000] {
            let gain = tailGainDb(frequency: 40, sampleRate: sampleRate, role: .incoming)
            XCTAssertTrue(gain < -20 && gain > -26, "rate \(sampleRate) gain \(gain)")
        }
    }

    func testTheSwapIsContinuous() {
        let sampleRate = 48_000.0, frames = 96_000
        let original = Self.sine(60, sampleRate: sampleRate, frames: frames, amplitude: 0.3)
        var filtered = original
        var state = Self.state(sampleRate)
        defer { state.deallocate() }
        for first in stride(from: 0, to: frames, by: 480) {
            Self.process(&state, &filtered, first: first, count: 480, role: .incoming, progress: Double(first) / Double(frames), perFrame: 1 / Double(frames))
        }

        XCTAssertLessThanOrEqual(Self.maximumStep(filtered), Self.maximumStep(original) * 1.2)
    }

    /// The cut follows the mix every 10 ms even inside one long render block, as Android's
    /// `updateFrames`: a whole second at once still swaps the incoming bass back in.
    func testTheCutFollowsTheMixInsideALongBlock() {
        let sampleRate = 48_000.0, frames = 48_000
        let original = Self.sine(40, sampleRate: sampleRate, frames: frames, amplitude: 0.25)
        var filtered = original
        var state = Self.state(sampleRate)
        defer { state.deallocate() }

        Self.process(&state, &filtered, first: 0, count: frames, role: .incoming, progress: 0, perFrame: 1 / Double(frames))

        let head = Self.rms(Array(filtered[4800..<14_400])) / Self.rms(Array(original[4800..<14_400]))
        let tail = Self.rms(Array(filtered[38_400...])) / Self.rms(Array(original[38_400...]))
        XCTAssertLessThan(head, 0.1, "cut before the swap")
        XCTAssertEqual(tail, 1, accuracy: 0.05, "back after the swap")
    }

    func testCorrelatedBassNeverSumsAboveTheUnfilteredDecks() {
        let sampleRate = 48_000.0, frames = 96_000
        var outgoing = Self.sine(60, sampleRate: sampleRate, frames: frames, amplitude: 0.25)
        var incoming = outgoing
        var outgoingState = Self.state(sampleRate), incomingState = Self.state(sampleRate)
        defer {
            outgoingState.deallocate()
            incomingState.deallocate()
        }
        for first in stride(from: 0, to: frames, by: 480) {
            let progress = Double(first) / Double(frames)
            Self.process(&outgoingState, &outgoing, first: first, count: 480, role: .outgoing, progress: progress, perFrame: 1 / Double(frames))
            Self.process(&incomingState, &incoming, first: first, count: 480, role: .incoming, progress: progress, perFrame: 1 / Double(frames))
        }

        for index in 0..<frames {
            XCTAssertLessThanOrEqual(abs(outgoing[index] + incoming[index]), 0.5 * 1.01)
        }
    }

    func testReleasingMidSwapRampsTheBassBackWithoutAJump() {
        let sampleRate = 48_000.0, frames = 48_000
        let signal = Self.sine(60, sampleRate: sampleRate, frames: frames, amplitude: 0.3)
        var filtered = signal
        var state = Self.state(sampleRate)
        defer { state.deallocate() }
        Self.process(&state, &filtered, first: 0, count: 24_000, role: .incoming, progress: 0, perFrame: 0)

        DeckBassHandoff.release(&state)
        for first in stride(from: 24_000, to: frames, by: 480) {
            Self.release(&state, &filtered, first: first, count: 480)
        }

        let window = Array(filtered[23_000..<30_000]), reference = Array(signal[23_000..<30_000])
        XCTAssertLessThanOrEqual(Self.maximumStep(window), Self.maximumStep(reference) * 1.2)
        XCTAssertFalse(state.isReleasing)
        XCTAssertEqual(filtered[frames - 1], signal[frames - 1], "bypassed after the tail")
    }

    func testResetForgetsThePreviousMix() {
        var state = Self.state(48_000)
        defer { state.deallocate() }
        var bass = Self.sine(40, sampleRate: 48_000, frames: 4800, amplitude: 0.25)
        Self.process(&state, &bass, first: 0, count: 4800, role: .incoming, progress: 0, perFrame: 0)

        DeckBassHandoff.reset(&state)
        var silence = [Float](repeating: 0, count: 480)
        Self.process(&state, &silence, first: 0, count: 480, role: .incoming, progress: 1, perFrame: 0)

        XCTAssertEqual(silence, [Float](repeating: 0, count: 480))
    }

    // MARK: - On the tap

    func testAnIncomingBassHandoffCutsTheBassBeforeTheSwap() {
        let deck = Deck(sampleRate: 48_000)
        deck.parameters.startEnvelope(role: .incoming, startSeconds: 0, durationSeconds: 10, stagingGain: 1, djBlend: false, bassHandoffAt: 0.5)
        let input = Self.sine(40, sampleRate: 48_000, frames: 48_000, amplitude: 0.25)

        let output = deck.process(input)

        let rms = Self.rms(Array(output[24_000...]))
        let envelopeGain = Float(sin(0.1 * Double.pi * 0.5))
        XCTAssertLessThan(rms, 0.25 * envelopeGain * 0.1, "rms \(rms)")
    }

    func testWithoutABassHandoffTheEnvelopeKeepsTheBass() {
        let deck = Deck(sampleRate: 48_000)
        deck.parameters.startEnvelope(role: .outgoing, startSeconds: 0, durationSeconds: 100, stagingGain: 1, djBlend: false)
        let input = Self.sine(40, sampleRate: 48_000, frames: 48_000, amplitude: 0.25)

        let output = deck.process(input)

        XCTAssertEqual(Self.rms(Array(output[24_000...])), Self.rms(Array(input[24_000...])), accuracy: 0.002)
    }

    func testClearingTheEnvelopeMidCutReleasesTheBassWithoutAJump() {
        let deck = Deck(sampleRate: 48_000)
        deck.parameters.startEnvelope(role: .outgoing, startSeconds: 0, durationSeconds: 1, stagingGain: 1, djBlend: false, bassHandoffAt: 0.2)
        let signal = Self.sine(60, sampleRate: 48_000, frames: 96_000, amplitude: 0.3)
        var output = deck.process(Array(signal[0..<24_000]))
        XCTAssertLessThan(Self.rms(Array(output[18_000..<24_000])), Self.rms(Array(signal[18_000..<24_000])) * 0.2, "cut")

        deck.parameters.clearEnvelope()
        output += deck.process(Array(signal[24_000...]))

        XCTAssertEqual(Self.rms(Array(output[40_000...])), Self.rms(Array(signal[40_000...])), accuracy: 0.002, "the bass is back")
        let around = Array(output[23_000..<30_000])
        XCTAssertLessThanOrEqual(Self.maximumStep(around), Self.maximumStep(Array(signal[23_000..<30_000])) * 1.2)
        XCTAssertFalse(deck.renderState.pointee.bass.isReleasing)
    }

    func testEveryInterleavedChannelIsCut() {
        let deck = Deck(sampleRate: 48_000, channels: 2)
        deck.parameters.startEnvelope(role: .incoming, startSeconds: 0, durationSeconds: 10, stagingGain: 1, djBlend: false, bassHandoffAt: 0.5)
        let mono = Self.sine(40, sampleRate: 48_000, frames: 48_000, amplitude: 0.25)
        let interleaved = mono.flatMap { [$0, $0] }

        let output = deck.process(interleaved)

        let left = stride(from: 48_000, to: output.count, by: 2).map { output[$0] }
        let right = stride(from: 48_001, to: output.count, by: 2).map { output[$0] }
        XCTAssertEqual(left, right)
        let envelopeGain = Float(sin(0.1 * Double.pi * 0.5))
        XCTAssertLessThan(Self.rms(right), 0.25 * envelopeGain * 0.1)
    }

    /// An output frame at rate r covers r frames of item time: the envelope ends after
    /// `duration / r` of output, as Android's ends after `duration` input frames before its
    /// speed stage.
    func testTheEnvelopeAdvancesByItemTimeAtTheDeckRate() {
        let deck = Deck(sampleRate: 1000)
        deck.parameters.startEnvelope(role: .outgoing, startSeconds: 0, durationSeconds: 1.04, stagingGain: 1, djBlend: false, rate: 1.04)

        _ = deck.process([Float](repeating: 1, count: 500), step: 0.00104)
        XCTAssertEqual(deck.parameters.envelopeProgressValue, 0.5, accuracy: 0.001)
        let end = deck.process([Float](repeating: 1, count: 500), step: 0.00104)

        XCTAssertEqual(deck.parameters.envelopeProgressValue, 1, accuracy: 0.001)
        XCTAssertLessThan(end[499], 0.01)
    }

    // MARK: - Helpers

    private func tailGainDb(frequency: Double, sampleRate: Double, role: MixEnvelope.Role) -> Double {
        var state = Self.state(sampleRate)
        defer { state.deallocate() }
        let frames = Int(sampleRate)
        let original = Self.sine(frequency, sampleRate: sampleRate, frames: frames * 2, amplitude: 0.25)
        var filtered = original
        Self.process(&state, &filtered, first: 0, count: frames * 2, role: role, progress: 0, perFrame: 0)
        return 20 * log10(Double(Self.rms(Array(filtered[frames...])) / Self.rms(Array(original[frames...]))))
    }

    private static func state(_ sampleRate: Double) -> DeckBassRenderState {
        var state = DeckBassRenderState()
        DeckBassHandoff.configure(&state, sampleRate: sampleRate)
        return state
    }

    private static func process(
        _ state: inout DeckBassRenderState,
        _ samples: inout [Float],
        first: Int,
        count: Int,
        role: MixEnvelope.Role,
        progress: Double,
        perFrame: Double
    ) {
        withBuffer(&samples, first: first, count: count) { list in
            DeckBassHandoff.process(
                &state, list, frames: count, interleaved: false, role: role, handoffAt: 0.5,
                progress: progress, progressPerFrame: perFrame
            )
        }
    }

    private static func release(_ state: inout DeckBassRenderState, _ samples: inout [Float], first: Int, count: Int) {
        withBuffer(&samples, first: first, count: count) { list in
            DeckBassHandoff.processRelease(&state, list, frames: count, interleaved: false)
        }
    }

    private static func withBuffer(
        _ samples: inout [Float],
        first: Int,
        count: Int,
        _ body: (UnsafeMutablePointer<AudioBufferList>) -> Void
    ) {
        samples.withUnsafeMutableBufferPointer { pointer in
            let list = AudioBufferList.allocate(maximumBuffers: 1)
            defer { free(list.unsafeMutablePointer) }
            list[0] = AudioBuffer(mNumberChannels: 1, mDataByteSize: UInt32(count * 4), mData: pointer.baseAddress! + first)
            body(list.unsafeMutablePointer)
        }
    }

    static func sine(_ frequency: Double, sampleRate: Double, frames: Int, amplitude: Float) -> [Float] {
        (0..<frames).map { amplitude * Float(sin(2 * Double.pi * frequency * Double($0) / sampleRate)) }
    }

    static func rms(_ samples: [Float]) -> Float {
        (samples.map { $0 * $0 }.reduce(0, +) / Float(max(1, samples.count))).squareRoot()
    }

    private static func maximumStep(_ samples: [Float]) -> Float {
        zip(samples, samples.dropFirst()).map { abs($1 - $0) }.max() ?? 0
    }

    /// A float tap fed in blocks of 480 frames with item time advancing `step` per frame.
    private final class Deck {
        let parameters = DeckTapParameters()
        let tap: DeckAudioTap
        let channels: Int
        var itemTime = 0.0

        init(sampleRate: Double, channels: Int = 1) {
            self.channels = channels
            tap = DeckAudioTap(parameters: parameters)
            let flags = channels == 1 ? kAudioFormatFlagIsFloat | kAudioFormatFlagIsNonInterleaved : kAudioFormatFlagIsFloat
            tap.prepare(format: AudioStreamBasicDescription(
                mSampleRate: sampleRate,
                mFormatID: kAudioFormatLinearPCM,
                mFormatFlags: flags,
                mBytesPerPacket: UInt32(4 * channels),
                mFramesPerPacket: 1,
                mBytesPerFrame: UInt32(4 * channels),
                mChannelsPerFrame: UInt32(channels),
                mBitsPerChannel: 32,
                mReserved: 0
            ))
            sampleRateValue = sampleRate
        }

        private let sampleRateValue: Double

        var renderState: UnsafeMutablePointer<DeckTapRenderState> { tap.renderState }

        func process(_ input: [Float], step: Double? = nil) -> [Float] {
            var samples = input
            let frames = input.count / channels
            let frameStep = step ?? 1 / sampleRateValue
            var first = 0
            samples.withUnsafeMutableBufferPointer { pointer in
                while first < frames {
                    let count = min(480, frames - first)
                    let list = AudioBufferList.allocate(maximumBuffers: 1)
                    list[0] = AudioBuffer(
                        mNumberChannels: UInt32(channels),
                        mDataByteSize: UInt32(count * channels * 4),
                        mData: pointer.baseAddress! + first * channels
                    )
                    tap.process(list.unsafeMutablePointer, frames: count, time: DeckAudioTap.BlockTime(start: itemTime, step: frameStep))
                    free(list.unsafeMutablePointer)
                    itemTime += Double(count) * frameStep
                    first += count
                }
            }
            return samples
        }
    }
}
