import Foundation

/// The Smart Mix gain curves, with the same math as Android's `NativeMixAudioProcessor`:
/// equal-power (cos/sin) crossfade, the dj-blend progress that holds both decks at −3 dB through
/// the middle, and staging gain eased in on the outgoing deck and out on the incoming one.
///
/// Pure functions on values: the tap calls them on the render thread.
enum MixEnvelope {
    enum Role: UInt64, Sendable {
        case outgoing = 1
        case incoming = 2
    }

    static let djBlendEntry: Float = 0.3
    static let djBlendExit: Float = 0.7

    @inline(__always)
    static func clampUnit(_ value: Float) -> Float {
        guard value.isFinite else { return 1 }
        return max(0, min(1, value))
    }

    @inline(__always)
    static func smoothstep(_ value: Float) -> Float {
        let x = max(0, min(1, value))
        return x * x * (3 - 2 * x)
    }

    @inline(__always)
    static func djBlendProgress(_ progress: Float) -> Float {
        let safe = clampUnit(progress)
        if safe <= djBlendEntry { return 0.5 * smoothstep(safe / djBlendEntry) }
        if safe < djBlendExit { return 0.5 }
        return 0.5 + 0.5 * smoothstep((safe - djBlendExit) / (1 - djBlendExit))
    }

    @inline(__always)
    static func equalPowerOutgoing(_ progress: Float) -> Float {
        let safe = clampUnit(progress)
        if safe >= 1 { return 0 }
        return Float(cos(Double(safe) * Double.pi * 0.5))
    }

    @inline(__always)
    static func equalPowerIncoming(_ progress: Float) -> Float {
        Float(sin(Double(clampUnit(progress)) * Double.pi * 0.5))
    }

    /// A plan's staging gain in dB as a linear factor; boosts are never applied.
    static func stagingGain(db: Float) -> Float {
        guard db.isFinite else { return 1 }
        return Float(pow(10, Double(min(0, db)) / 20))
    }

    @inline(__always)
    static func easeIn(_ progress: Float) -> Float {
        if progress >= 0.5 { return 1 }
        return Float(0.5 - 0.5 * cos(Double.pi * Double(progress) / 0.5))
    }

    @inline(__always)
    static func easeOut(_ progress: Float) -> Float {
        if progress <= 0.5 { return 1 }
        return Float(0.5 + 0.5 * cos(Double.pi * Double(progress - 0.5) / 0.5))
    }

    @inline(__always)
    static func staging(_ stagingGain: Float, weight: Float) -> Float {
        1 + (stagingGain - 1) * weight
    }

    /// The envelope factor of one deck at `progress` (0…1) of the transition.
    @inline(__always)
    static func factor(role: Role, progress requested: Float, stagingGain: Float, djBlend: Bool) -> Float {
        let progress = min(1, max(0, requested))
        let crossfade = djBlend ? djBlendProgress(progress) : progress
        switch role {
        case .outgoing:
            return equalPowerOutgoing(crossfade) * staging(stagingGain, weight: easeIn(progress))
        case .incoming:
            return equalPowerIncoming(crossfade) * staging(stagingGain, weight: easeOut(progress))
        }
    }
}
