import AVFoundation
import Foundation
import MediaToolbox

/// Parameters the main actor publishes to a deck's tap. Every field is atomic: the render
/// thread reads them without locks and the main actor may write at any time.
///
/// The mix envelope spans several words, so it is published as a sequence lock: the main actor
/// makes `envelopeSequence` odd, writes the fields and makes it even again; the render thread
/// takes an envelope only when it read the same even sequence before and after its fields, and
/// otherwise keeps the one it has until the next block. Neither side ever waits.
final class DeckTapParameters: @unchecked Sendable {
    static let djBlendFlag: UInt64 = 4

    let gain: NativeAtomicFloat
    let envelopeSequence = NativeAtomicWord()
    /// 0 for no envelope, otherwise a `MixEnvelope.Role` with `djBlendFlag`.
    let envelopeShape = NativeAtomicWord()
    /// Item time, in seconds, at which the envelope's progress is 0.
    let envelopeStart = NativeAtomicDouble(0)
    let envelopeDuration = NativeAtomicDouble(1)
    let envelopeStaging = NativeAtomicFloat(1)
    /// The deck's rate while the envelope runs: item time advances `rate / sampleRate` per
    /// output frame, because the tap runs after the time-pitch stage.
    let envelopeRate = NativeAtomicDouble(1)
    /// Progress at which the bass swaps (`DeckBassHandoff`); NaN for no bass handoff.
    let envelopeBassAt = NativeAtomicFloat(.nan)
    /// Written by the render thread: the low 32 bits are the progress, the high ones the
    /// sequence of the envelope it belongs to.
    let envelopeProgress = NativeAtomicWord()
    /// The EQ every deck applies, shared by both decks; nil for none.
    let eq: NativeEqParameters?

    init(gain: Float = 1, eq: NativeEqParameters? = nil) {
        self.gain = NativeAtomicFloat(gain)
        self.eq = eq
    }

    /// Starts an envelope whose progress is 0 at item time `startSeconds` and 1 after
    /// `durationSeconds` of item time, played at `rate`. Main actor only.
    func startEnvelope(
        role: MixEnvelope.Role,
        startSeconds: Double,
        durationSeconds: Double,
        stagingGain: Float,
        djBlend: Bool,
        rate: Double = 1,
        bassHandoffAt: Float = .nan
    ) {
        publishEnvelope(
            shape: role.rawValue | (djBlend ? Self.djBlendFlag : 0),
            start: startSeconds,
            duration: max(0.001, durationSeconds),
            staging: stagingGain,
            rate: rate.isFinite && rate > 0 ? rate : 1,
            bassAt: bassHandoffAt
        )
    }

    /// Drops the envelope; the tap keeps its current level and ramps back to `gain`.
    func clearEnvelope() {
        guard envelopeShape.load() != 0 else { return }
        publishEnvelope(shape: 0, start: 0, duration: 1, staging: 1, rate: 1, bassAt: .nan)
    }

    var hasEnvelope: Bool { envelopeShape.load() != 0 }

    /// Progress of the current envelope as the tap last rendered it; 0 until it renders one.
    var envelopeProgressValue: Float {
        let word = envelopeProgress.load()
        guard word >> 32 == envelopeSequence.load() & 0xFFFF_FFFF else { return 0 }
        return Float(bitPattern: UInt32(truncatingIfNeeded: word))
    }

    private func publishEnvelope(shape: UInt64, start: Double, duration: Double, staging: Float, rate: Double, bassAt: Float) {
        envelopeSequence.increment()
        envelopeShape.store(shape)
        envelopeStart.store(start)
        envelopeDuration.store(duration)
        envelopeStaging.store(staging)
        envelopeRate.store(rate)
        envelopeBassAt.store(bassAt)
        envelopeSequence.increment()
    }
}

/// One callback of a recorded tap: when it ran, the item time it carried and where its first
/// frame landed in the recording.
struct DeckTapBlock {
    var hostTicks: UInt64
    var itemTime: Double
    var itemDuration: Double
    var frames: Int32
    var sampleIndex: Int32
}

/// The preallocated storage a recorder exposes to the render thread.
struct DeckTapRecording {
    let samples: UnsafeMutablePointer<Float>
    let capacity: Int
    var sampleCount = 0
    let blocks: UnsafeMutablePointer<DeckTapBlock>
    let blockCapacity: Int
    var blockCount = 0
}

/// Records the first channel of what a deck's tap outputs, after gain and envelope, in buffers
/// allocated up front so the render thread never allocates; it stops when they are full. Read
/// it only once the deck has stopped. Used by the integration tests to measure the envelope,
/// like Android's `PcmBusRecorder`.
final class DeckTapRecorder: @unchecked Sendable {
    let recording: UnsafeMutablePointer<DeckTapRecording>

    init(seconds: Double, sampleRate: Double = 48_000) {
        let capacity = Int(seconds * sampleRate)
        let blockCapacity = max(64, capacity / 256)
        recording = .allocate(capacity: 1)
        recording.initialize(to: DeckTapRecording(
            samples: .allocate(capacity: capacity),
            capacity: capacity,
            blocks: .allocate(capacity: blockCapacity),
            blockCapacity: blockCapacity
        ))
    }

    deinit {
        recording.pointee.samples.deallocate()
        recording.pointee.blocks.deallocate()
        recording.deinitialize(count: 1)
        recording.deallocate()
    }

    var samples: [Float] {
        Array(UnsafeBufferPointer(start: recording.pointee.samples, count: recording.pointee.sampleCount))
    }

    var blocks: [DeckTapBlock] {
        Array(UnsafeBufferPointer(start: recording.pointee.blocks, count: recording.pointee.blockCount))
    }

    @inline(__always)
    static func record(
        _ recording: UnsafeMutablePointer<DeckTapRecording>,
        _ first: UnsafeMutablePointer<Float>?,
        frames: Int,
        time: DeckAudioTap.BlockTime,
        hostTicks: UInt64
    ) {
        let sampleIndex = recording.pointee.sampleCount
        if recording.pointee.blockCount < recording.pointee.blockCapacity {
            recording.pointee.blocks[recording.pointee.blockCount] = DeckTapBlock(
                hostTicks: hostTicks,
                itemTime: time.start,
                itemDuration: time.step * Double(frames),
                frames: Int32(frames),
                sampleIndex: Int32(sampleIndex)
            )
            recording.pointee.blockCount += 1
        }
        guard let first else { return }
        let count = min(frames, recording.pointee.capacity - sampleIndex)
        guard count > 0 else { return }
        (recording.pointee.samples + sampleIndex).update(from: first, count: count)
        recording.pointee.sampleCount += count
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
    let envelopeSequence: OpaquePointer
    let envelopeShape: OpaquePointer
    let envelopeStart: OpaquePointer
    let envelopeDuration: OpaquePointer
    let envelopeStaging: OpaquePointer
    let envelopeRate: OpaquePointer
    let envelopeBassAt: OpaquePointer
    let envelopeProgress: OpaquePointer
    let recording: UnsafeMutablePointer<DeckTapRecording>?
    var appliedGain: Float
    var isFloat = false
    var isInterleaved = false
    var sampleRate = 44_100.0
    var appliedSequence: UInt64 = 0
    var envelope = DeckTapEnvelope()
    var eq: DeckEqRenderState
    var bass = DeckBassRenderState()
}

/// The envelope as the render thread runs it. `position` is the item time elapsed since the
/// envelope's start, in seconds; it is anchored on the first block with a valid item time and
/// then advances `rate / sampleRate` per output frame, so the jitter of `timeRange` never reaches
/// the curve.
struct DeckTapEnvelope {
    var role: MixEnvelope.Role?
    var djBlend = false
    var start = 0.0
    var duration = 1.0
    var staging: Float = 1
    var rate = 1.0
    var bassAt: Float = .nan
    var position = 0.0
    var isAnchored = false
    var lastFactor: Float = 1

    @inline(__always)
    func factor(at position: Double) -> Float {
        guard let role else { return 1 }
        return MixEnvelope.factor(role: role, progress: Float(position / duration), stagingGain: staging, djBlend: djBlend)
    }
}

/// The per-item MTAudioProcessingTap of a deck: the EQ biquads (`DeckEqualizer`), then a
/// per-sample gain stage and the Smart Mix envelope, then the bass handoff (`DeckBassHandoff`). The tap runs after the time-pitch stage,
/// so its frames are output frames and item time advances by `timeRange.duration / frames` per
/// frame; blocks with an invalid range (priming, flush) carry no item time.
///
/// `prepare` and `process` run on AVFoundation's audio threads and only touch `renderState`,
/// which is the processing tap's storage. The main actor communicates through `parameters` and
/// reads `renderedItemTime`, `renderedFrames` and the envelope progress, which are atomic.
///
/// An output frame is `rate / sampleRate` seconds of item time, so the envelope advances by the
/// rate published with it (Android's envelope counts input frames, before its speed stage).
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
    let recorder: DeckTapRecorder?
    let renderedItemTime = NativeAtomicDouble(.nan)
    let renderedFrames = NativeAtomicWord()
    let renderState: UnsafeMutablePointer<DeckTapRenderState>

    init(parameters: DeckTapParameters, recorder: DeckTapRecorder? = nil) {
        self.parameters = parameters
        self.recorder = recorder
        renderState = .allocate(capacity: 1)
        renderState.initialize(to: DeckTapRenderState(
            owner: Unmanaged.passUnretained(self),
            gain: parameters.gain.word.word,
            renderedItemTime: renderedItemTime.word.word,
            renderedFrames: renderedFrames.word,
            envelopeSequence: parameters.envelopeSequence.word,
            envelopeShape: parameters.envelopeShape.word,
            envelopeStart: parameters.envelopeStart.word.word,
            envelopeDuration: parameters.envelopeDuration.word.word,
            envelopeStaging: parameters.envelopeStaging.word.word,
            envelopeRate: parameters.envelopeRate.word.word,
            envelopeBassAt: parameters.envelopeBassAt.word.word,
            envelopeProgress: parameters.envelopeProgress.word,
            recording: recorder?.recording,
            appliedGain: parameters.gain.load(),
            eq: DeckEqRenderState(parameters: parameters.eq)
        ))
    }

    deinit {
        renderState.pointee.eq.deallocate()
        renderState.pointee.bass.deallocate()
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
        state.pointee.sampleRate = format.mSampleRate > 0 ? format.mSampleRate : 44_100
        state.pointee.appliedGain = loadFloat(state.pointee.gain)
        DeckEqualizer.prepare(&state.pointee.eq, sampleRate: state.pointee.sampleRate)
        DeckBassHandoff.configure(&state.pointee.bass, sampleRate: state.pointee.sampleRate)
    }

    static func process(
        _ state: UnsafeMutablePointer<DeckTapRenderState>,
        _ list: UnsafeMutablePointer<AudioBufferList>,
        frames: Int,
        time: BlockTime,
        hostTicks: UInt64 = 0
    ) {
        guard frames > 0 else { return }
        if state.pointee.isFloat {
            DeckEqualizer.process(
                &state.pointee.eq,
                list,
                frames: frames,
                interleaved: state.pointee.isInterleaved,
                sampleRate: state.pointee.sampleRate
            )
        }
        pickUpEnvelope(state)
        let target = loadFloat(state.pointee.gain)
        let from = state.pointee.appliedGain
        state.pointee.appliedGain = target
        let envelopeActive = anchorEnvelope(state, time: time)
        let envelope = state.pointee.envelope
        let frameSeconds = envelope.rate / state.pointee.sampleRate
        if state.pointee.isFloat {
            let interleaved = state.pointee.isInterleaved
            let buffers = UnsafeMutableAudioBufferListPointer(list)
            for buffer in buffers {
                guard let data = buffer.mData?.assumingMemoryBound(to: Float.self) else { continue }
                let channels = interleaved ? max(1, Int(buffer.mNumberChannels)) : 1
                let samples = min(frames * channels, Int(buffer.mDataByteSize) / MemoryLayout<Float>.size)
                if envelope.role == nil {
                    applyGain(data, samples: samples, channels: channels, from: from, to: target, frames: frames)
                } else {
                    applyGainAndEnvelope(
                        data,
                        samples: samples,
                        channels: channels,
                        from: from,
                        to: target,
                        frames: frames,
                        envelope: envelope,
                        frameSeconds: envelopeActive ? frameSeconds : 0
                    )
                }
            }
        }
        if state.pointee.isFloat {
            if let role = envelope.role, !envelope.bassAt.isNaN {
                DeckBassHandoff.process(
                    &state.pointee.bass,
                    list,
                    frames: frames,
                    interleaved: state.pointee.isInterleaved,
                    role: role,
                    handoffAt: envelope.bassAt,
                    progress: envelope.position / envelope.duration,
                    progressPerFrame: envelopeActive ? frameSeconds / envelope.duration : 0
                )
            } else if state.pointee.bass.isReleasing {
                DeckBassHandoff.processRelease(&state.pointee.bass, list, frames: frames, interleaved: state.pointee.isInterleaved)
            }
        }
        if envelope.role != nil {
            advanceEnvelope(state, frames: frames, frameSeconds: envelopeActive ? frameSeconds : 0)
        }
        if let recording = state.pointee.recording {
            let first = UnsafeMutableAudioBufferListPointer(list).first?.mData?.assumingMemoryBound(to: Float.self)
            DeckTapRecorder.record(recording, state.pointee.isFloat ? first : nil, frames: frames, time: time, hostTicks: hostTicks)
        }
        if time.isValid {
            crate_atomic_word_store(state.pointee.renderedItemTime, time.itemTime(atFrame: frames).bitPattern)
        }
        let rendered = crate_atomic_word_load(state.pointee.renderedFrames)
        crate_atomic_word_store(state.pointee.renderedFrames, rendered &+ UInt64(frames))
    }

    /// Takes a newly published envelope, or folds a cleared one into the gain so the level holds.
    @inline(__always)
    private static func pickUpEnvelope(_ state: UnsafeMutablePointer<DeckTapRenderState>) {
        let sequence = crate_atomic_word_load(state.pointee.envelopeSequence)
        guard sequence != state.pointee.appliedSequence, sequence & 1 == 0 else { return }
        let shape = crate_atomic_word_load(state.pointee.envelopeShape)
        let start = loadDouble(state.pointee.envelopeStart)
        let duration = loadDouble(state.pointee.envelopeDuration)
        let staging = loadFloat(state.pointee.envelopeStaging)
        let rate = loadDouble(state.pointee.envelopeRate)
        let bassAt = loadFloat(state.pointee.envelopeBassAt)
        guard crate_atomic_word_load(state.pointee.envelopeSequence) == sequence else { return }
        state.pointee.appliedSequence = sequence
        let previous = state.pointee.envelope
        guard let role = MixEnvelope.Role(rawValue: shape & ~DeckTapParameters.djBlendFlag) else {
            if previous.role != nil {
                state.pointee.appliedGain *= previous.lastFactor
            }
            state.pointee.envelope = DeckTapEnvelope()
            DeckBassHandoff.release(&state.pointee.bass)
            return
        }
        DeckBassHandoff.reset(&state.pointee.bass)
        var envelope = DeckTapEnvelope()
        envelope.role = role
        envelope.djBlend = shape & DeckTapParameters.djBlendFlag != 0
        envelope.start = start
        envelope.duration = duration > 0 && duration.isFinite ? duration : 1
        envelope.staging = staging.isFinite ? staging : 1
        envelope.rate = rate > 0 && rate.isFinite ? rate : 1
        envelope.bassAt = bassAt.isFinite ? max(0, min(1, bassAt)) : .nan
        envelope.lastFactor = envelope.factor(at: 0)
        state.pointee.envelope = envelope
        publishProgress(state, 0)
    }

    /// Anchors the envelope's position on the first valid item time; until then (priming or
    /// flush blocks) it holds progress 0. A deck started at a host time renders the audio before
    /// its start item time too, and progress 0 keeps that audio where the envelope begins: silent
    /// for an incoming deck. Returns whether the envelope is running.
    @inline(__always)
    private static func anchorEnvelope(_ state: UnsafeMutablePointer<DeckTapRenderState>, time: BlockTime) -> Bool {
        guard state.pointee.envelope.role != nil else { return false }
        if state.pointee.envelope.isAnchored { return true }
        guard time.isValid else { return false }
        state.pointee.envelope.position = time.start - state.pointee.envelope.start
        state.pointee.envelope.isAnchored = true
        return true
    }

    @inline(__always)
    private static func advanceEnvelope(_ state: UnsafeMutablePointer<DeckTapRenderState>, frames: Int, frameSeconds: Double) {
        let envelope = state.pointee.envelope
        state.pointee.envelope.lastFactor = envelope.factor(at: envelope.position + Double(frames - 1) * frameSeconds)
        state.pointee.envelope.position += Double(frames) * frameSeconds
        let progress = min(1, max(0, state.pointee.envelope.position / envelope.duration))
        publishProgress(state, Float(progress))
    }

    @inline(__always)
    private static func publishProgress(_ state: UnsafeMutablePointer<DeckTapRenderState>, _ progress: Float) {
        let tag = (state.pointee.appliedSequence & 0xFFFF_FFFF) << 32
        crate_atomic_word_store(state.pointee.envelopeProgress, tag | UInt64(progress.bitPattern))
    }

    @inline(__always)
    private static func loadFloat(_ word: OpaquePointer) -> Float {
        Float(bitPattern: UInt32(truncatingIfNeeded: crate_atomic_word_load(word)))
    }

    @inline(__always)
    private static func loadDouble(_ word: OpaquePointer) -> Double {
        Double(bitPattern: crate_atomic_word_load(word))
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

    /// The gain ramp times the envelope at each frame's position.
    @inline(__always)
    static func applyGainAndEnvelope(
        _ data: UnsafeMutablePointer<Float>,
        samples: Int,
        channels: Int,
        from: Float,
        to: Float,
        frames: Int,
        envelope: DeckTapEnvelope,
        frameSeconds: Double
    ) {
        let delta = (to - from) / Float(frames)
        var frame = -1
        var factor: Float = 1
        for index in 0..<samples {
            let current = index / channels
            if current != frame {
                frame = current
                let gain = from == to ? to : from + delta * Float(frame + 1)
                factor = gain * envelope.factor(at: envelope.position + Double(frame) * frameSeconds)
            }
            data[index] *= factor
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
        let (status, tap) = createProcessingTap {
            MTAudioProcessingTapCreate(
                kCFAllocatorDefault,
                &callbacks,
                kMTAudioProcessingTapCreationFlag_PostEffects,
                $0
            )
        }
        guard status == noErr, let tap else {
            owner.release()
            throw NativeDeckError.tapCreation(status)
        }
        return tap
    }
}

// MTAudioProcessingTapCreate returns the tap as `MTAudioProcessingTap?` in newer SDKs and as a
// +1 `Unmanaged<MTAudioProcessingTap>?` in the iOS 18 SDK. Overload resolution picks whichever
// signature the SDK declares, so the same call compiles on both.
private func createProcessingTap(
    _ create: (UnsafeMutablePointer<MTAudioProcessingTap?>) -> OSStatus
) -> (OSStatus, MTAudioProcessingTap?) {
    var tap: MTAudioProcessingTap?
    let status = create(&tap)
    return (status, tap)
}

private func createProcessingTap(
    _ create: (UnsafeMutablePointer<Unmanaged<MTAudioProcessingTap>?>) -> OSStatus
) -> (OSStatus, MTAudioProcessingTap?) {
    var tap: Unmanaged<MTAudioProcessingTap>?
    let status = create(&tap)
    return (status, tap?.takeRetainedValue())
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
        time: DeckAudioTap.BlockTime.make(start: range.start, duration: range.duration, frames: rendered),
        hostTicks: mach_absolute_time()
    )
}
