import AVFoundation
import Foundation

/// The bass handoff of a deck's tap as the render thread runs it: Android's `BassHandoffFilter`
/// on the tap's Float32 audio. During an engaged beatmatch with `bassHandoff: "balanced"`, a
/// 150 Hz low shelf cuts the incoming deck's bass by 24 dB until the handoff and the outgoing
/// deck's after it. Both swap over the same 12.5 % of the mix on a raised cosine, so the two
/// basses never sum. The coefficients follow the cut every 10 ms and the filter keeps its state.
///
/// When the envelope goes away mid-cut, the cut ramps back to 0 dB over 100 ms, the filter runs
/// 50 ms more at 0 dB so its state decays, and then it is bypassed. The per-channel state is
/// allocated off the render thread by `DeckAudioTap`.
struct DeckBassRenderState {
    static let shelfHz = 150.0
    static let cutDb: Float = -24
    static let swapFraction: Float = 0.125
    static let releaseMs = 100
    static let tailMs = 50
    static let maxChannels = DeckEqRenderState.maxChannels

    let filter: UnsafeMutablePointer<Double>
    var b0 = 1.0
    var b1 = 0.0
    var b2 = 0.0
    var a1 = 0.0
    var a2 = 0.0
    var sampleRate = 44_100
    var updateFrames = 441
    var appliedCutDb: Float = 0
    var isFiltering = false
    var releaseFromDb: Float = 0
    var releaseTotalFrames = 0
    var releaseRemainingFrames = 0
    var tailRemainingFrames = 0

    init() {
        filter = .allocate(capacity: Self.maxChannels * 2)
        filter.initialize(repeating: 0, count: Self.maxChannels * 2)
    }

    /// Off the render thread, once the tap is gone.
    func deallocate() {
        filter.deallocate()
    }

    var isReleasing: Bool { releaseRemainingFrames > 0 || isFiltering }
}

enum DeckBassHandoff {
    /// The cut, in dB, of one deck at `progress` of a mix whose bass swaps at `handoffAt`.
    @inline(__always)
    static func cutDb(role: MixEnvelope.Role, progress: Float, handoffAt: Float) -> Float {
        let half = DeckBassRenderState.swapFraction / 2
        let center = max(half, min(1 - half, handoffAt))
        let position = (progress - (center - half)) / DeckBassRenderState.swapFraction
        let swapped: Float = position <= 0 ? 0 : position >= 1 ? 1 : Float(0.5 - 0.5 * cos(Double.pi * Double(position)))
        return role == .incoming
            ? DeckBassRenderState.cutDb * (1 - swapped)
            : DeckBassRenderState.cutDb * swapped
    }

    static func configure(_ state: inout DeckBassRenderState, sampleRate: Double) {
        state.sampleRate = max(1, Int(sampleRate))
        state.updateFrames = max(1, state.sampleRate / 100)
        reset(&state)
    }

    @inline(__always)
    static func reset(_ state: inout DeckBassRenderState) {
        state.filter.update(repeating: 0, count: DeckBassRenderState.maxChannels * 2)
        state.appliedCutDb = 0
        state.isFiltering = false
        state.releaseRemainingFrames = 0
        state.tailRemainingFrames = 0
    }

    /// The envelope went away: ramp a running cut back to 0 dB, or forget an idle filter.
    @inline(__always)
    static func release(_ state: inout DeckBassRenderState) {
        guard state.isFiltering else {
            reset(&state)
            return
        }
        state.releaseFromDb = state.appliedCutDb
        state.releaseTotalFrames = max(1, state.sampleRate * DeckBassRenderState.releaseMs / 1000)
        state.releaseRemainingFrames = state.releaseTotalFrames
    }

    /// Filters `frames` frames of a mix in place. `progress` is the envelope's progress at the
    /// first frame and `progressPerFrame` its step.
    @inline(__always)
    static func process(
        _ state: inout DeckBassRenderState,
        _ list: UnsafeMutablePointer<AudioBufferList>,
        frames: Int,
        interleaved: Bool,
        role: MixEnvelope.Role,
        handoffAt: Float,
        progress: Double,
        progressPerFrame: Double
    ) {
        var first = 0
        while first < frames {
            let count = min(state.updateFrames, frames - first)
            let at = Float(min(1, progress + Double(first) * progressPerFrame))
            updateCut(&state, cutDb(role: role, progress: at, handoffAt: handoffAt))
            if state.isFiltering {
                filterSpan(&state, list, start: first, count: count, interleaved: interleaved)
            }
            first += count
        }
    }

    /// The release after the envelope went away, in 1 ms steps, until the filter bypasses.
    @inline(__always)
    static func processRelease(
        _ state: inout DeckBassRenderState,
        _ list: UnsafeMutablePointer<AudioBufferList>,
        frames: Int,
        interleaved: Bool
    ) {
        let step = max(1, state.sampleRate / 1000)
        var first = 0
        while first < frames, state.isFiltering {
            let count = min(step, frames - first)
            if state.releaseRemainingFrames > 0 {
                state.releaseRemainingFrames = max(0, state.releaseRemainingFrames - count)
                updateCut(
                    &state,
                    state.releaseFromDb * Float(state.releaseRemainingFrames) / Float(state.releaseTotalFrames)
                )
            }
            filterSpan(&state, list, start: first, count: count, interleaved: interleaved)
            first += count
        }
        if !state.isFiltering { reset(&state) }
    }

    @inline(__always)
    private static func updateCut(_ state: inout DeckBassRenderState, _ cutDb: Float) {
        if cutDb == state.appliedCutDb, state.isFiltering || cutDb == 0 { return }
        let wasCutting = state.appliedCutDb != 0
        state.appliedCutDb = cutDb
        if cutDb == 0 {
            guard wasCutting else { return }
            state.tailRemainingFrames = max(1, state.sampleRate * DeckBassRenderState.tailMs / 1000)
        } else {
            state.tailRemainingFrames = 0
        }
        state.isFiltering = true
        let amplitude = pow(10, Double(cutDb) / 40)
        let omega = 2 * Double.pi * DeckBassRenderState.shelfHz / Double(state.sampleRate)
        let cosine = cos(omega)
        let alpha = sin(omega) / 2 * 2.0.squareRoot()
        let root = 2 * amplitude.squareRoot() * alpha
        let a0 = (amplitude + 1) + (amplitude - 1) * cosine + root
        state.b0 = amplitude * ((amplitude + 1) - (amplitude - 1) * cosine + root) / a0
        state.b1 = 2 * amplitude * ((amplitude - 1) - (amplitude + 1) * cosine) / a0
        state.b2 = amplitude * ((amplitude + 1) - (amplitude - 1) * cosine - root) / a0
        state.a1 = -2 * ((amplitude - 1) + (amplitude + 1) * cosine) / a0
        state.a2 = ((amplitude + 1) + (amplitude - 1) * cosine - root) / a0
    }

    @inline(__always)
    private static func filterSpan(
        _ state: inout DeckBassRenderState,
        _ list: UnsafeMutablePointer<AudioBufferList>,
        start: Int,
        count: Int,
        interleaved: Bool
    ) {
        let b0 = state.b0, b1 = state.b1, b2 = state.b2, a1 = state.a1, a2 = state.a2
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
                guard globalChannel < DeckBassRenderState.maxChannels else { break }
                let z = state.filter + globalChannel * 2
                var z1 = z[0]
                var z2 = z[1]
                var index = start * channels + channel
                for _ in start..<end {
                    let input = Double(data[index])
                    let output = b0 * input + z1
                    z1 = b1 * input - a1 * output + z2
                    z2 = b2 * input - a2 * output
                    data[index] = Float(output)
                    index += channels
                }
                z[0] = z1
                z[1] = z2
            }
        }
        if state.appliedCutDb == 0 {
            state.tailRemainingFrames -= count
            if state.tailRemainingFrames <= 0 {
                state.isFiltering = false
                state.filter.update(repeating: 0, count: DeckBassRenderState.maxChannels * 2)
            }
        }
    }
}
