import AVFoundation
import Foundation

/// The EQ stage of a deck's tap as the render thread runs it: plain values and buffers allocated
/// by `DeckAudioTap` off the render thread, plus the raw C storage of `NativeEqParameters`.
///
/// A change never steps the filters. The tap interpolates every coefficient from where it is to
/// the published target over the ramp, sample by sample (linear between points computed every
/// `subBlockFrames`), and keeps the filter state. The ramp follows a smoothstep, so the
/// coefficients also start and stop moving without a kink. Each interpolated `(a1, a2)` pair is a convex combination of two stable ones and the
/// biquad stability triangle is convex, so every intermediate filter is stable. A change during
/// a ramp starts the next ramp from the interpolated coefficients.
///
/// Flat and finished, the stage keeps filtering `settleSeconds` (identity coefficients, so only
/// the state's decay is left), then bypasses and clears its state, like Android's bypass of a
/// band at 0 dB. A tap's first block takes the target directly: there is no earlier audio to
/// stay continuous with.
struct DeckEqRenderState {
    static let maxChannels = 8
    static let subBlockFrames = 32
    static let settleSeconds = 0.1
    static let stateCount = NativeEqState.bandCount * maxChannels * 2
    static let scratchCount = NativeEqParameters.headerCount + NativeEqState.coefficientsPerRate

    let generation: OpaquePointer?
    let doubles: OpaquePointer?
    let from: UnsafeMutablePointer<Double>
    let current: UnsafeMutablePointer<Double>
    let target: UnsafeMutablePointer<Double>
    let scratch: UnsafeMutablePointer<Double>
    let filter: UnsafeMutablePointer<Double>
    var rateIndex = 6
    var settleLimit = 4410
    var appliedGeneration = UInt64.max
    var isPrimed = false
    var isActive = false
    var isTargetFlat = true
    var rampFrames = 0
    var rampDone = 0
    var settledFrames = 0

    init(parameters: NativeEqParameters?) {
        generation = parameters?.generation.word
        doubles = parameters?.doubles
        let count = NativeEqState.coefficientsPerRate
        from = .allocate(capacity: count)
        current = .allocate(capacity: count)
        target = .allocate(capacity: count)
        scratch = .allocate(capacity: Self.scratchCount)
        filter = .allocate(capacity: Self.stateCount)
        for buffer in [from, current, target] { buffer.initialize(repeating: 0, count: count) }
        scratch.initialize(repeating: 0, count: Self.scratchCount)
        filter.initialize(repeating: 0, count: Self.stateCount)
    }

    /// Off the render thread, once the tap is gone.
    func deallocate() {
        for buffer in [from, current, target, scratch, filter] { buffer.deallocate() }
    }

    var isRamping: Bool { rampDone < rampFrames }
}

enum DeckEqualizer {
    static func prepare(_ state: inout DeckEqRenderState, sampleRate: Double) {
        state.rateIndex = NativeEqState.sampleRateIndex(for: sampleRate)
        state.settleLimit = Int(sampleRate * DeckEqRenderState.settleSeconds)
        state.appliedGeneration = .max
        state.isPrimed = false
        state.isActive = false
        state.rampFrames = 0
        state.rampDone = 0
        state.settledFrames = 0
        state.filter.update(repeating: 0, count: DeckEqRenderState.stateCount)
    }

    /// Takes a newly published target and filters `frames` frames in place.
    @inline(__always)
    static func process(
        _ state: inout DeckEqRenderState,
        _ list: UnsafeMutablePointer<AudioBufferList>,
        frames: Int,
        interleaved: Bool,
        sampleRate: Double
    ) {
        guard state.generation != nil else { return }
        pickUpTarget(&state, sampleRate: sampleRate)
        state.isPrimed = true
        guard state.isActive else { return }
        var start = 0
        while start < frames {
            let count = min(DeckEqRenderState.subBlockFrames, frames - start)
            var ramping = false
            if state.isRamping {
                state.scratch.update(from: state.current, count: NativeEqState.coefficientsPerRate)
                state.rampDone = min(state.rampFrames, state.rampDone + count)
                interpolate(&state, fraction: Double(state.rampDone) / Double(state.rampFrames))
                ramping = true
            }
            filter(state, list, start: start, count: count, interleaved: interleaved, ramping: ramping)
            start += count
        }
        guard !state.isRamping, state.isTargetFlat else {
            state.settledFrames = 0
            return
        }
        state.settledFrames += frames
        if state.settledFrames >= state.settleLimit {
            state.isActive = false
            state.filter.update(repeating: 0, count: DeckEqRenderState.stateCount)
        }
    }

    @inline(__always)
    private static func pickUpTarget(_ state: inout DeckEqRenderState, sampleRate: Double) {
        guard let generationWord = state.generation, let doubles = state.doubles else { return }
        let generation = crate_atomic_word_load(generationWord)
        guard generation != state.appliedGeneration else { return }
        let slot = NativeEqParameters.slotOffset(generation: generation)
        let rateOffset = NativeEqParameters.headerCount + state.rateIndex * NativeEqState.coefficientsPerRate
        crate_atomic_doubles_read(doubles, slot, state.scratch, NativeEqParameters.headerCount)
        crate_atomic_doubles_read(doubles, slot + rateOffset, state.scratch + NativeEqParameters.headerCount, NativeEqState.coefficientsPerRate)
        guard crate_atomic_word_load(generationWord) == generation else { return }
        state.appliedGeneration = generation
        let count = NativeEqState.coefficientsPerRate
        let rampSeconds = state.scratch[0]
        state.isTargetFlat = state.scratch[1] != 0
        state.target.update(from: state.scratch + NativeEqParameters.headerCount, count: count)
        state.settledFrames = 0
        if !state.isPrimed {
            state.current.update(from: state.target, count: count)
            state.rampFrames = 0
            state.rampDone = 0
            state.isActive = !state.isTargetFlat
            return
        }
        if !state.isActive {
            guard !state.isTargetFlat else { return }
            crate_atomic_doubles_read(
                doubles,
                NativeEqParameters.identityOffset + state.rateIndex * count,
                state.current,
                count
            )
            state.filter.update(repeating: 0, count: DeckEqRenderState.stateCount)
            state.isActive = true
        }
        state.from.update(from: state.current, count: count)
        state.rampFrames = max(1, Int(rampSeconds * sampleRate))
        state.rampDone = 0
    }

    @inline(__always)
    private static func interpolate(_ state: inout DeckEqRenderState, fraction: Double) {
        let x = min(1, max(0, fraction))
        let t = x * x * (3 - 2 * x)
        for index in 0..<NativeEqState.coefficientsPerRate {
            let from = state.from[index]
            state.current[index] = from + (state.target[index] - from) * t
        }
    }

    /// Runs the band cascade over `count` frames from `start` on every channel, in place. While
    /// `ramping`, each coefficient moves linearly per frame from `scratch` (where the previous
    /// sub-block ended) to `current`, so the output never steps.
    @inline(__always)
    private static func filter(
        _ state: DeckEqRenderState,
        _ list: UnsafeMutablePointer<AudioBufferList>,
        start: Int,
        count: Int,
        interleaved: Bool,
        ramping: Bool
    ) {
        let buffers = UnsafeMutableAudioBufferListPointer(list)
        var channelBase = 0
        for buffer in buffers {
            let channels = interleaved ? max(1, Int(buffer.mNumberChannels)) : 1
            defer { channelBase += channels }
            guard let data = buffer.mData?.assumingMemoryBound(to: Float.self) else { continue }
            let available = Int(buffer.mDataByteSize) / MemoryLayout<Float>.size / channels
            let end = min(start + count, available)
            guard end > start else { continue }
            for channel in 0..<channels {
                let globalChannel = channelBase + channel
                guard globalChannel < DeckEqRenderState.maxChannels else { break }
                for band in 0..<NativeEqState.bandCount {
                    let c = state.current + band * NativeEqState.coefficientsPerBand
                    let z = state.filter + (band * DeckEqRenderState.maxChannels + globalChannel) * 2
                    var z1 = z[0]
                    var z2 = z[1]
                    var index = start * channels + channel
                    if ramping {
                        let p = state.scratch + band * NativeEqState.coefficientsPerBand
                        let step = 1 / Double(count)
                        var b0 = p[0], b1 = p[1], b2 = p[2], a1 = p[3], a2 = p[4]
                        let d0 = (c[0] - b0) * step, d1 = (c[1] - b1) * step, d2 = (c[2] - b2) * step
                        let d3 = (c[3] - a1) * step, d4 = (c[4] - a2) * step
                        for _ in start..<end {
                            b0 += d0; b1 += d1; b2 += d2; a1 += d3; a2 += d4
                            let input = Double(data[index])
                            let output = b0 * input + z1
                            z1 = b1 * input - a1 * output + z2
                            z2 = b2 * input - a2 * output
                            data[index] = Float(output)
                            index += channels
                        }
                    } else {
                        let b0 = c[0], b1 = c[1], b2 = c[2], a1 = c[3], a2 = c[4]
                        for _ in start..<end {
                            let input = Double(data[index])
                            let output = b0 * input + z1
                            z1 = b1 * input - a1 * output + z2
                            z2 = b2 * input - a2 * output
                            data[index] = Float(output)
                            index += channels
                        }
                    }
                    z[0] = z1
                    z[1] = z2
                }
            }
        }
    }
}
