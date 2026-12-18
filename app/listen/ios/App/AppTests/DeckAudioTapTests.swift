import AVFoundation
import XCTest
@testable import App

final class DeckAudioTapTests: XCTestCase {
    func testAtomicWordsAreLockFreeAndRoundTripFloats() {
        let word = NativeAtomicWord(7)
        XCTAssertTrue(word.isLockFree)
        XCTAssertEqual(word.increment(), 8)
        let gain = NativeAtomicFloat(0.25)
        XCTAssertEqual(gain.load(), 0.25)
        gain.store(-0.5)
        XCTAssertEqual(gain.load(), -0.5)
        let time = NativeAtomicDouble(.nan)
        XCTAssertTrue(time.load().isNaN)
        time.store(12.5)
        XCTAssertEqual(time.load(), 12.5)
    }

    func testBlockTimeInterpolatesItemTimeOverOutputFrames() {
        let time = DeckAudioTap.BlockTime.make(
            start: CMTime(value: 1000, timescale: 1000),
            duration: CMTime(value: 94, timescale: 1000),
            frames: 100
        )
        XCTAssertTrue(time.isValid)
        XCTAssertEqual(time.step, 0.00094, accuracy: 1e-12)
        XCTAssertEqual(time.itemTime(atFrame: 50), 1.047, accuracy: 1e-9)
        XCTAssertFalse(DeckAudioTap.BlockTime.make(start: .invalid, duration: .invalid, frames: 100).isValid)
        XCTAssertFalse(DeckAudioTap.BlockTime.make(start: .zero, duration: .zero, frames: 0).isValid)
    }

    func testAppliesASteadyGainAndPublishesTheRenderedItemTime() {
        let tap = DeckAudioTap(parameters: DeckTapParameters(gain: 0.5))
        tap.prepare(format: Self.format(interleaved: false))
        let buffers = Buffers(channels: 2, frames: 4, interleaved: false, value: 1)

        tap.process(buffers.list, frames: 4, time: DeckAudioTap.BlockTime(start: 2, step: 0.25))

        XCTAssertEqual(buffers.samples(0), [0.5, 0.5, 0.5, 0.5])
        XCTAssertEqual(buffers.samples(1), [0.5, 0.5, 0.5, 0.5])
        XCTAssertEqual(tap.renderedItemTime.load(), 3)
        XCTAssertEqual(tap.renderedFrames.load(), 4)
    }

    func testRampsToANewGainAcrossOneBlockWithoutAStep() {
        let parameters = DeckTapParameters(gain: 1)
        let tap = DeckAudioTap(parameters: parameters)
        tap.prepare(format: Self.format(interleaved: true))
        parameters.gain.store(0)
        let buffers = Buffers(channels: 2, frames: 4, interleaved: true, value: 1)

        tap.process(buffers.list, frames: 4, time: .invalid)

        XCTAssertEqual(buffers.samples(0), [0.75, 0.75, 0.5, 0.5, 0.25, 0.25, 0, 0])
        XCTAssertTrue(tap.renderedItemTime.load().isNaN)

        let next = Buffers(channels: 2, frames: 4, interleaved: true, value: 1)
        tap.process(next.list, frames: 4, time: .invalid)
        XCTAssertEqual(next.samples(0), [0, 0, 0, 0, 0, 0, 0, 0])
    }

    /// The render callbacks reach only the tap's raw render state, never the Swift object, so
    /// they do no retain or release; the processing tap keeps the object alive until finalize.
    func testTheProcessingTapStoresTheRawRenderStateAndOwnsItsTap() throws {
        weak var owner: DeckAudioTap?
        var processingTap: MTAudioProcessingTap?
        do {
            let tap = DeckAudioTap(parameters: DeckTapParameters(gain: 0.5))
            owner = tap
            processingTap = try tap.makeProcessingTap()
            XCTAssertEqual(MTAudioProcessingTapGetStorage(try XCTUnwrap(processingTap)), UnsafeMutableRawPointer(tap.renderState))
        }
        XCTAssertNotNil(owner, "the processing tap retains its deck tap")

        let state = MTAudioProcessingTapGetStorage(try XCTUnwrap(processingTap)).assumingMemoryBound(to: DeckTapRenderState.self)
        DeckAudioTap.prepare(state, format: Self.format(interleaved: false))
        let buffers = Buffers(channels: 2, frames: 4, interleaved: false, value: 1)
        DeckAudioTap.process(state, buffers.list, frames: 4, time: DeckAudioTap.BlockTime(start: 1, step: 0.25))

        XCTAssertEqual(buffers.samples(0), [0.5, 0.5, 0.5, 0.5])
        XCTAssertEqual(owner?.renderedFrames.load(), 4)
        XCTAssertEqual(owner?.renderedItemTime.load(), 2)

        processingTap = nil
        XCTAssertNil(owner, "finalize releases the deck tap")
    }

    func testLeavesNonFloatAudioUntouched() {
        var format = Self.format(interleaved: false)
        format.mFormatFlags = kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsNonInterleaved
        format.mBitsPerChannel = 16
        let tap = DeckAudioTap(parameters: DeckTapParameters(gain: 0))
        tap.prepare(format: format)
        let buffers = Buffers(channels: 1, frames: 2, interleaved: false, value: 1)

        tap.process(buffers.list, frames: 2, time: .invalid)

        XCTAssertEqual(buffers.samples(0), [1, 1])
    }

    func testStartScheduleIsExactAtRateOneAndInvertsTheMeasuredModelOtherwise() {
        XCTAssertEqual(NativeStartSchedule.requestedHostSeconds(target: 12, now: 10, rate: 1, algorithm: .timeDomain), 12)
        for rate: Float in [0.94, 0.952, 1.06] {
            for algorithm in [AVAudioTimePitchAlgorithm.timeDomain, .spectral] {
                let requested = NativeStartSchedule.requestedHostSeconds(target: 12, now: 10, rate: rate, algorithm: algorithm)
                let actual = NativeStartSchedule.actualStartSeconds(requested: requested, now: 10, rate: rate)
                let latency = algorithm == .timeDomain ? NativeStartSchedule.timeDomainLatencySeconds : 0
                XCTAssertEqual(actual, 12 + latency, accuracy: 1e-9, "rate \(rate) \(algorithm.rawValue)")
            }
        }
        let uncorrected = NativeStartSchedule.actualStartSeconds(requested: 12, now: 10, rate: 0.952)
        XCTAssertEqual((uncorrected - 12) * 1000, 89, accuracy: 1)
    }

    /// The time-domain stretcher's content runs 8 ms of host time ahead of the item timebase at
    /// rate ≠ 1 (spike §4.3); the phase measurement reads content through this.
    func testContentLeadsTheTimebaseOnlyForTheTimeDomainStretcherAwayFromRateOne() {
        XCTAssertEqual(NativeStartSchedule.contentLeadSeconds(rate: 0.952, algorithm: .timeDomain), 0.008)
        XCTAssertEqual(NativeStartSchedule.contentLeadSeconds(rate: 1.06, algorithm: .timeDomain), 0.008)
        XCTAssertEqual(NativeStartSchedule.contentLeadSeconds(rate: 1, algorithm: .timeDomain), 0)
        XCTAssertEqual(NativeStartSchedule.contentLeadSeconds(rate: 0.952, algorithm: .spectral), 0)
        XCTAssertEqual(NativeStartSchedule.contentLeadSeconds(rate: 0, algorithm: .timeDomain), 0)
    }

    @MainActor
    func testEveryDeckUsesTheEngineStretchAlgorithm() {
        XCTAssertEqual(NativeDeck().algorithm, NativeStartSchedule.stretchAlgorithm)
        XCTAssertEqual(NativeStartSchedule.stretchAlgorithm, .spectral, "D-05: switch here if the iPhone cannot afford it")
    }

    private static func format(interleaved: Bool) -> AudioStreamBasicDescription {
        AudioStreamBasicDescription(
            mSampleRate: 44_100,
            mFormatID: kAudioFormatLinearPCM,
            mFormatFlags: kAudioFormatFlagIsFloat | (interleaved ? 0 : kAudioFormatFlagIsNonInterleaved),
            mBytesPerPacket: 4,
            mFramesPerPacket: 1,
            mBytesPerFrame: 4,
            mChannelsPerFrame: 2,
            mBitsPerChannel: 32,
            mReserved: 0
        )
    }

    private final class Buffers {
        let list: UnsafeMutablePointer<AudioBufferList>
        private let storage: [UnsafeMutablePointer<Float>]
        private let count: Int

        init(channels: Int, frames: Int, interleaved: Bool, value: Float) {
            let bufferCount = interleaved ? 1 : channels
            count = interleaved ? frames * channels : frames
            list = AudioBufferList.allocate(maximumBuffers: bufferCount).unsafeMutablePointer
            var storage: [UnsafeMutablePointer<Float>] = []
            let buffers = UnsafeMutableAudioBufferListPointer(list)
            for index in 0..<bufferCount {
                let data = UnsafeMutablePointer<Float>.allocate(capacity: count)
                data.initialize(repeating: value, count: count)
                storage.append(data)
                buffers[index] = AudioBuffer(
                    mNumberChannels: UInt32(interleaved ? channels : 1),
                    mDataByteSize: UInt32(count * MemoryLayout<Float>.size),
                    mData: data
                )
            }
            self.storage = storage
        }

        deinit {
            storage.forEach { $0.deallocate() }
            free(list)
        }

        func samples(_ buffer: Int) -> [Float] {
            Array(UnsafeBufferPointer(start: storage[buffer], count: count))
        }
    }
}
