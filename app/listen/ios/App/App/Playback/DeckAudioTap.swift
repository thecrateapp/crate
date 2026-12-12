import AVFoundation
import Foundation
import MediaToolbox

/// Parameters the main actor publishes to a deck's tap. Every field is atomic: the render
/// thread reads them without locks and the main actor may write at any time.
final class DeckTapParameters: @unchecked Sendable {
    let gain: NativeAtomicFloat

    init(gain: Float = 1) {
        self.gain = NativeAtomicFloat(gain)
    }
}

/// What the render thread touches: raw C atomics and plain values, never a Swift object, so the
/// render path does no reference counting. It lives as long as its `DeckAudioTap`, which the
/// processing tap retains until `finalize`.
struct DeckTapRenderState {
    let owner: Unmanaged<DeckAudioTap>
    let gain: OpaquePointer
    let renderedItemTime: OpaquePointer
    let renderedFrames: OpaquePointer
    var appliedGain: Float
    var isFloat = false
    var isInterleaved = false
}

/// The per-item MTAudioProcessingTap of a deck: a per-sample gain stage today, the place for the
/// mix envelope and the EQ biquads later. The tap runs after the time-pitch stage, so its frames
/// are output frames and item time advances by `timeRange.duration / frames` per frame; blocks
/// with an invalid range (priming, flush) carry no item time.
///
/// `prepare` and `process` run on AVFoundation's audio threads and only touch `renderState`,
/// which is the processing tap's storage. The main actor communicates through `parameters` and
/// reads `renderedItemTime` and `renderedFrames`, which are atomic.
final class DeckAudioTap: @unchecked Sendable {
    struct BlockTime: Equatable {
        let start: Double
        let step: Double

        static let invalid = BlockTime(start: .nan, step: 0)

        var isValid: Bool { start.isFinite }

        static func make(start: CMTime, duration: CMTime, frames: Int) -> BlockTime {
            guard frames > 0, start.isNumeric, duration.isNumeric else { return .invalid }
            return BlockTime(start: start.seconds, step: duration.seconds / Double(frames))
        }

        func itemTime(atFrame frame: Int) -> Double {
            start + Double(frame) * step
        }
    }

    let parameters: DeckTapParameters
    let renderedItemTime = NativeAtomicDouble(.nan)
    let renderedFrames = NativeAtomicWord()
    let renderState: UnsafeMutablePointer<DeckTapRenderState>

    init(parameters: DeckTapParameters) {
        self.parameters = parameters
        renderState = .allocate(capacity: 1)
        renderState.initialize(to: DeckTapRenderState(
            owner: Unmanaged.passUnretained(self),
            gain: parameters.gain.word.word,
            renderedItemTime: renderedItemTime.word.word,
            renderedFrames: renderedFrames.word,
            appliedGain: parameters.gain.load()
        ))
    }

    deinit {
        renderState.deinitialize(count: 1)
        renderState.deallocate()
    }

    func prepare(format: AudioStreamBasicDescription) {
        Self.prepare(renderState, format: format)
    }

    func process(_ list: UnsafeMutablePointer<AudioBufferList>, frames: Int, time: BlockTime) {
        Self.process(renderState, list, frames: frames, time: time)
    }

    static func prepare(_ state: UnsafeMutablePointer<DeckTapRenderState>, format: AudioStreamBasicDescription) {
        state.pointee.isFloat = format.mFormatFlags & kAudioFormatFlagIsFloat != 0 && format.mBitsPerChannel == 32
        state.pointee.isInterleaved = format.mFormatFlags & kAudioFormatFlagIsNonInterleaved == 0
        state.pointee.appliedGain = loadFloat(state.pointee.gain)
    }

    static func process(
        _ state: UnsafeMutablePointer<DeckTapRenderState>,
        _ list: UnsafeMutablePointer<AudioBufferList>,
        frames: Int,
        time: BlockTime
    ) {
        guard frames > 0 else { return }
        let target = loadFloat(state.pointee.gain)
        let from = state.pointee.appliedGain
        state.pointee.appliedGain = target
        if state.pointee.isFloat {
            let interleaved = state.pointee.isInterleaved
            let buffers = UnsafeMutableAudioBufferListPointer(list)
            for buffer in buffers {
                guard let data = buffer.mData?.assumingMemoryBound(to: Float.self) else { continue }
                let channels = interleaved ? max(1, Int(buffer.mNumberChannels)) : 1
                let samples = min(frames * channels, Int(buffer.mDataByteSize) / MemoryLayout<Float>.size)
                applyGain(data, samples: samples, channels: channels, from: from, to: target, frames: frames)
            }
        }
        if time.isValid {
            crate_atomic_word_store(state.pointee.renderedItemTime, time.itemTime(atFrame: frames).bitPattern)
        }
        let rendered = crate_atomic_word_load(state.pointee.renderedFrames)
        crate_atomic_word_store(state.pointee.renderedFrames, rendered &+ UInt64(frames))
    }

    @inline(__always)
    private static func loadFloat(_ word: OpaquePointer) -> Float {
        Float(bitPattern: UInt32(truncatingIfNeeded: crate_atomic_word_load(word)))
    }

    /// Ramps linearly from the previous block's gain so a volume change never clicks.
    @inline(__always)
    static func applyGain(
        _ data: UnsafeMutablePointer<Float>,
        samples: Int,
        channels: Int,
        from: Float,
        to: Float,
        frames: Int
    ) {
        if from == to {
            guard to != 1 else { return }
            for index in 0..<samples { data[index] *= to }
            return
        }
        let delta = (to - from) / Float(frames)
        for index in 0..<samples {
            data[index] *= from + delta * Float(index / channels + 1)
        }
    }

    /// The tap's storage is `renderState`; the tap holds one retain on `self` until `finalize`.
    func makeProcessingTap() throws -> MTAudioProcessingTap {
        let owner = Unmanaged.passRetained(self)
        var callbacks = MTAudioProcessingTapCallbacks(
            version: kMTAudioProcessingTapCallbacksVersion_0,
            clientInfo: UnsafeMutableRawPointer(renderState),
            init: deckTapInit,
            finalize: deckTapFinalize,
            prepare: deckTapPrepare,
            unprepare: deckTapUnprepare,
            process: deckTapProcess
        )
        var tap: MTAudioProcessingTap?
        let status = MTAudioProcessingTapCreate(
            kCFAllocatorDefault,
            &callbacks,
            kMTAudioProcessingTapCreationFlag_PostEffects,
            &tap
        )
        guard status == noErr, let tap else {
            owner.release()
            throw NativeDeckError.tapCreation(status)
        }
        return tap
    }
}

@inline(__always)
private func renderState(of tap: MTAudioProcessingTap) -> UnsafeMutablePointer<DeckTapRenderState> {
    MTAudioProcessingTapGetStorage(tap).assumingMemoryBound(to: DeckTapRenderState.self)
}

private let deckTapInit: MTAudioProcessingTapInitCallback = { _, clientInfo, storageOut in
    storageOut.pointee = clientInfo
}

private let deckTapFinalize: MTAudioProcessingTapFinalizeCallback = { tap in
    renderState(of: tap).pointee.owner.release()
}

private let deckTapPrepare: MTAudioProcessingTapPrepareCallback = { tap, _, format in
    DeckAudioTap.prepare(renderState(of: tap), format: format.pointee)
}

private let deckTapUnprepare: MTAudioProcessingTapUnprepareCallback = { _ in }

private let deckTapProcess: MTAudioProcessingTapProcessCallback = { tap, frames, _, bufferList, framesOut, flagsOut in
    var range = CMTimeRange()
    guard MTAudioProcessingTapGetSourceAudio(tap, frames, bufferList, flagsOut, &range, framesOut) == noErr else {
        return
    }
    let rendered = Int(framesOut.pointee)
    DeckAudioTap.process(
        renderState(of: tap),
        bufferList,
        frames: rendered,
        time: DeckAudioTap.BlockTime.make(start: range.start, duration: range.duration, frames: rendered)
    )
}
