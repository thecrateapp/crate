import AVFoundation
import XCTest
@testable import App

/// Port of Android's `NativeMixEnvelopeTest` on the iOS tap, at 1 kHz and one channel as there,
/// plus the iOS-only parts: the item-time anchor and the lock-free publication of the envelope.
final class MixEnvelopeTests: XCTestCase {
    private static let sampleRate = 1000.0
    private static let stagingDb: Float = -4.0103
    private static let staging = Float(pow(10.0, Double(stagingDb) / 20.0))

    func testDjBlendHoldsBothDecksAtMinusThreeDecibelsThroughTheMiddle() {
        let outgoing = Deck(), incoming = Deck()
        outgoing.start(.outgoing, durationSeconds: 1, stagingDb: 0, djBlend: true)
        incoming.start(.incoming, durationSeconds: 1, stagingDb: 0, djBlend: true)

        let out = outgoing.process(1000)
        let into = incoming.process(1000)
        let half = Float(cos(Double.pi / 4))

        XCTAssertEqual(out[0], 1, accuracy: 0.001)
        XCTAssertEqual(into[0], 0, accuracy: 0.001)
        for index in [300, 400, 500, 600, 699] {
            XCTAssertEqual(out[index], half, accuracy: 0.002)
            XCTAssertEqual(into[index], half, accuracy: 0.002)
        }
        XCTAssertLessThan(out[999], 0.005)
        XCTAssertEqual(into[999], 1, accuracy: 0.005)
        for index in stride(from: 0, to: 1000, by: 25) {
            XCTAssertEqual(out[index] * out[index] + into[index] * into[index], 1, accuracy: 0.01)
        }
        XCTAssertLessThan(Self.maximumStep(out), 0.01)
        XCTAssertLessThan(Self.maximumStep(into), 0.01)
    }

    func testDjBlendProgressEntersHoldsAndExits() {
        XCTAssertEqual(MixEnvelope.djBlendProgress(0), 0)
        XCTAssertEqual(MixEnvelope.djBlendProgress(0.15), 0.25, accuracy: 0.0001)
        XCTAssertEqual(MixEnvelope.djBlendProgress(0.3), 0.5, accuracy: 0.0001)
        XCTAssertEqual(MixEnvelope.djBlendProgress(0.5), 0.5)
        XCTAssertEqual(MixEnvelope.djBlendProgress(0.85), 0.75, accuracy: 0.0001)
        XCTAssertEqual(MixEnvelope.djBlendProgress(1), 1, accuracy: 0.0001)
    }

    func testEqualPowerCurvesKeepTheCombinedPowerAndEndExactly() {
        for step in 0...20 {
            let progress = Float(step) / 20
            let out = MixEnvelope.equalPowerOutgoing(progress), into = MixEnvelope.equalPowerIncoming(progress)
            XCTAssertEqual(out * out + into * into, 1, accuracy: 0.0001)
        }
        XCTAssertEqual(MixEnvelope.equalPowerOutgoing(1), 0)
        XCTAssertEqual(MixEnvelope.equalPowerIncoming(1), 1)
        XCTAssertEqual(MixEnvelope.equalPowerOutgoing(.nan), 0, "a broken progress ends the outgoing deck")
        XCTAssertEqual(MixEnvelope.stagingGain(db: 3), 1, "a plan never boosts")
        XCTAssertEqual(MixEnvelope.stagingGain(db: Self.stagingDb), Self.staging, accuracy: 0.00001)
    }

    func testOutgoingEnvelopeEasesIntoStagingAndFadesOutInFrames() {
        let deck = Deck()
        deck.start(.outgoing, durationSeconds: 1, stagingDb: Self.stagingDb)

        let samples = deck.process(1000)

        XCTAssertEqual(samples[0], 1, accuracy: 0.001)
        XCTAssertEqual(samples[500], Float(cos(Double.pi / 4)) * Self.staging, accuracy: 0.002)
        XCTAssertLessThan(samples[999], 0.005)
        XCTAssertEqual(deck.process(10)[9], 0)
    }

    func testIncomingEnvelopeReturnsToUnityWithoutAStep() {
        let deck = Deck()
        deck.start(.incoming, durationSeconds: 1, stagingDb: Self.stagingDb)

        let samples = deck.process(1000)
        let after = deck.process(10)
        deck.parameters.clearEnvelope()
        let cleared = deck.process(10)

        XCTAssertEqual(samples[0], 0, accuracy: 0.001)
        XCTAssertEqual(samples[500], Float(sin(Double.pi / 4)) * Self.staging, accuracy: 0.002)
        XCTAssertEqual(samples[999], 1, accuracy: 0.005)
        XCTAssertEqual(after[0], 1)
        XCTAssertEqual(cleared[9], 1)
        XCTAssertLessThan(Self.maximumStep(samples), 0.005)
    }

    func testEnvelopeAdvancesByProcessedFramesAcrossUnevenBuffers() {
        let whole = Deck(), split = Deck()
        whole.start(.incoming, durationSeconds: 1, stagingDb: Self.stagingDb)
        split.start(.incoming, durationSeconds: 1, stagingDb: Self.stagingDb)

        let expected = whole.process(600)
        let first = split.process(7)
        let second = split.process(593)

        XCTAssertEqual(expected[6], first[6], accuracy: 1e-6)
        XCTAssertEqual(expected[599], second[592], accuracy: 1e-6)
        XCTAssertEqual(split.parameters.envelopeProgressValue, 0.6, accuracy: 0.001)
    }

    func testVolumeChangesDuringTheEnvelopeDoNotRestartIt() {
        let deck = Deck()
        deck.start(.outgoing, durationSeconds: 1, stagingDb: Self.stagingDb)
        _ = deck.process(400)

        deck.parameters.gain.store(0.5)
        let samples = deck.process(200)

        XCTAssertEqual(deck.parameters.envelopeProgressValue, 0.6, accuracy: 0.001)
        let expected = 0.5 * Float(cos(0.599 * Double.pi / 2)) * Self.staging
        XCTAssertEqual(samples[199], expected, accuracy: 0.003)
    }

    /// Android ramps back over 50 frames from the held level; the iOS gain stage ramps over the
    /// next block, so its first frame already moves by one step of that ramp.
    func testClearingMidEnvelopeKeepsTheCurrentLevelAndRampsToTheBaseGain() {
        let deck = Deck()
        deck.start(.outgoing, durationSeconds: 1, stagingDb: Self.stagingDb)
        let before = deck.process(500)

        deck.parameters.clearEnvelope()
        let after = deck.process(60)

        let held = before[499]
        XCTAssertEqual(after[0], held, accuracy: (1 - held) / 60 + 0.003)
        XCTAssertGreaterThanOrEqual(after[1], after[0])
        XCTAssertEqual(after[59], 1)
        XCTAssertLessThan(Self.maximumStep(after), 0.01)
    }

    // MARK: - iOS anchor and publication

    func testTheOutgoingEnvelopeStartsAtItsItemTimeNotWhenTheTapPicksItUp() {
        let deck = Deck()
        deck.itemTime = 10
        deck.start(.outgoing, durationSeconds: 1, stagingDb: 0, atItemTime: 10.2)

        let samples = deck.process(400)

        XCTAssertEqual(samples[0], 1)
        XCTAssertEqual(samples[199], 1, "progress stays 0 before the start item time")
        XCTAssertEqual(samples[399], Float(cos(0.199 * Double.pi / 2)), accuracy: 0.001)
        XCTAssertEqual(deck.parameters.envelopeProgressValue, 0.2, accuracy: 0.001)
    }

    /// Measured in `NativeMixIntegrationTests`: a deck started at a host time first renders a
    /// priming block and then audio from before its start item time.
    func testAnIncomingDeckStaysSilentUntilItsStartItemTime() {
        let deck = Deck()
        deck.itemTime = 2.7
        deck.start(.incoming, durationSeconds: 1, stagingDb: 0, atItemTime: 3)

        let priming = deck.process(100, time: .invalid)
        let early = deck.process(200)
        let started = deck.process(100)

        XCTAssertEqual(priming, [Float](repeating: 0, count: 100))
        XCTAssertEqual(early, [Float](repeating: 0, count: 200), "audio before the start item time stays silent")
        XCTAssertEqual(started[0], 0, accuracy: 1e-6)
        XCTAssertEqual(started[99], Float(sin(0.099 * Double.pi / 2)), accuracy: 0.001)
    }

    func testAnOutgoingDeckWithoutItemTimeHoldsUntilItHasOne() {
        let deck = Deck()
        deck.itemTime = 5
        deck.start(.outgoing, durationSeconds: 1, stagingDb: 0, atItemTime: 5)

        let held = deck.process(100, time: .invalid)

        XCTAssertEqual(held, [Float](repeating: 1, count: 100))
        XCTAssertEqual(deck.parameters.envelopeProgressValue, 0)
    }

    func testAnEnvelopeBeingPublishedIsNotTakenHalfWritten() {
        let deck = Deck()
        deck.parameters.envelopeSequence.increment()
        deck.parameters.envelopeShape.store(MixEnvelope.Role.incoming.rawValue)

        let samples = deck.process(10)

        XCTAssertEqual(samples, [Float](repeating: 1, count: 10), "an odd sequence means a write in progress")
        deck.parameters.envelopeSequence.increment()
        XCTAssertLessThan(deck.process(10)[0], 0.02, "once complete the envelope applies")
    }

    func testProgressBelongsToTheEnvelopeThatRenderedIt() {
        let deck = Deck()
        deck.start(.incoming, durationSeconds: 0.01, stagingDb: 0)
        _ = deck.process(20)
        XCTAssertEqual(deck.parameters.envelopeProgressValue, 1)

        deck.start(.incoming, durationSeconds: 1, stagingDb: 0)

        XCTAssertEqual(deck.parameters.envelopeProgressValue, 0, "the previous envelope's 1 must not complete the new one")
    }

    func testTheRecorderKeepsTheOutputAndItsBlocks() {
        let recorder = DeckTapRecorder(seconds: 1, sampleRate: Self.sampleRate)
        let deck = Deck(recorder: recorder)
        deck.parameters.gain.store(0.5)
        _ = deck.process(10)
        _ = deck.process(10)

        XCTAssertEqual(recorder.samples.count, 20)
        XCTAssertEqual(recorder.samples.last, 0.5)
        XCTAssertEqual(recorder.blocks.map(\.sampleIndex), [0, 10])
        XCTAssertEqual(recorder.blocks[1].itemTime, 0.01, accuracy: 1e-9)
    }

    // MARK: - Helpers

    /// One mono float tap at 1 kHz fed with ones, with item time advancing 1 ms per frame.
    private final class Deck {
        let parameters = DeckTapParameters()
        let tap: DeckAudioTap
        var itemTime = 0.0

        init(recorder: DeckTapRecorder? = nil) {
            tap = DeckAudioTap(parameters: parameters, recorder: recorder)
            tap.prepare(format: AudioStreamBasicDescription(
                mSampleRate: MixEnvelopeTests.sampleRate,
                mFormatID: kAudioFormatLinearPCM,
                mFormatFlags: kAudioFormatFlagIsFloat | kAudioFormatFlagIsNonInterleaved,
                mBytesPerPacket: 4,
                mFramesPerPacket: 1,
                mBytesPerFrame: 4,
                mChannelsPerFrame: 1,
                mBitsPerChannel: 32,
                mReserved: 0
            ))
        }

        func start(_ role: MixEnvelope.Role, durationSeconds: Double, stagingDb: Float, djBlend: Bool = false, atItemTime: Double? = nil) {
            parameters.startEnvelope(
                role: role,
                startSeconds: atItemTime ?? itemTime,
                durationSeconds: durationSeconds,
                stagingGain: MixEnvelope.stagingGain(db: stagingDb),
                djBlend: djBlend
            )
        }

        func process(_ frames: Int, time: DeckAudioTap.BlockTime? = nil) -> [Float] {
            let data = UnsafeMutablePointer<Float>.allocate(capacity: frames)
            defer { data.deallocate() }
            data.initialize(repeating: 1, count: frames)
            let list = AudioBufferList.allocate(maximumBuffers: 1)
            defer { free(list.unsafeMutablePointer) }
            list[0] = AudioBuffer(mNumberChannels: 1, mDataByteSize: UInt32(frames * 4), mData: data)
            tap.process(list.unsafeMutablePointer, frames: frames, time: time ?? DeckAudioTap.BlockTime(start: itemTime, step: 0.001))
            itemTime += Double(frames) / MixEnvelopeTests.sampleRate
            return Array(UnsafeBufferPointer(start: data, count: frames))
        }
    }

    private static func maximumStep(_ samples: [Float]) -> Float {
        zip(samples, samples.dropFirst()).map { abs($1 - $0) }.max() ?? 0
    }
}
