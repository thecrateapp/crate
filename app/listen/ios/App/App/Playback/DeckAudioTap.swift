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

/// The per-item MTAudioProcessingTap of a deck: a per-sample gain stage today, the place for the
/// mix envelope and the EQ biquads later. The tap runs after the time-pitch stage, so its frames
/// are output frames and item time advances by `timeRange.duration / frames` per frame; blocks
/// with an invalid range (priming, flush) carry no item time.
///
/// `prepare` and `process` run on AVFoundation's audio threads. Render state is touched only
/// there; the main actor communicates through `parameters` and reads `renderedItemTime` and
/// `renderedFrames`, which are atomic.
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

    private var appliedGain: Float
    private var isFloat = false
    private var isInterleaved = false

    init(parameters: DeckTapParameters) {
        self.parameters = parameters
        appliedGain = parameters.gain.load()
    }

    func prepare(format: AudioStreamBasicDescription) {
        isFloat = format.mFormatFlags & kAudioFormatFlagIsFloat != 0 && format.mBitsPerChannel == 32
        isInterleaved = format.mFormatFlags & kAudioFormatFlagIsNonInterleaved == 0
        appliedGain = parameters.gain.load()
    }

    func process(_ list: UnsafeMutablePointer<AudioBufferList>, frames: Int, time: BlockTime) {
        guard frames > 0 else { return }
        let target = parameters.gain.load()
        let from = appliedGain
        appliedGain = target
        if isFloat {
            let buffers = UnsafeMutableAudioBufferListPointer(list)
            for buffer in buffers {
                guard let data = buffer.mData?.assumingMemoryBound(to: Float.self) else { continue }
                let channels = isInterleaved ? max(1, Int(buffer.mNumberChannels)) : 1
                let samples = min(frames * channels, Int(buffer.mDataByteSize) / MemoryLayout<Float>.size)
                Self.applyGain(data, samples: samples, channels: channels, from: from, to: target, frames: frames)
            }
        }
        if time.isValid {
            renderedItemTime.store(time.itemTime(atFrame: frames))
        }
        renderedFrames.store(renderedFrames.load() &+ UInt64(frames))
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

    func makeProcessingTap() throws -> MTAudioProcessingTap {
        var callbacks = MTAudioProcessingTapCallbacks(
            version: kMTAudioProcessingTapCallbacksVersion_0,
            clientInfo: Unmanaged.passRetained(self).toOpaque(),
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
            Unmanaged.passUnretained(self).release()
            throw NativeDeckError.tapCreation(status)
        }
        return tap
    }
}

private let deckTapInit: MTAudioProcessingTapInitCallback = { _, clientInfo, storageOut in
    storageOut.pointee = clientInfo
}

private let deckTapFinalize: MTAudioProcessingTapFinalizeCallback = { tap in
    Unmanaged<DeckAudioTap>.fromOpaque(MTAudioProcessingTapGetStorage(tap)).release()
}

private let deckTapPrepare: MTAudioProcessingTapPrepareCallback = { tap, _, format in
    Unmanaged<DeckAudioTap>.fromOpaque(MTAudioProcessingTapGetStorage(tap)).takeUnretainedValue()
        .prepare(format: format.pointee)
}

private let deckTapUnprepare: MTAudioProcessingTapUnprepareCallback = { _ in }

private let deckTapProcess: MTAudioProcessingTapProcessCallback = { tap, frames, _, bufferList, framesOut, flagsOut in
    var range = CMTimeRange()
    guard MTAudioProcessingTapGetSourceAudio(tap, frames, bufferList, flagsOut, &range, framesOut) == noErr else {
        return
    }
    let rendered = Int(framesOut.pointee)
    Unmanaged<DeckAudioTap>.fromOpaque(MTAudioProcessingTapGetStorage(tap)).takeUnretainedValue().process(
        bufferList,
        frames: rendered,
        time: DeckAudioTap.BlockTime.make(start: range.start, duration: range.duration, frames: rendered)
    )
}
