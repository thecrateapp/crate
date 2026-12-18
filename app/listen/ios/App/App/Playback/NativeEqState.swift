import Foundation

/// The 10-band EQ of the native engine, with the filters of Android's `PcmBusEqualizer`: one RBJ
/// peaking biquad per band at Q 1.41, gains clamped to ±12 dB, no preamp or limiter.
///
/// It is pure: the coordinator resolves which gains apply (`resolve`, as Android's
/// `applyEqForCurrentTrack`) and `NativeEqParameters` publishes their coefficients to the taps.
enum NativeEqState {
    static let bandsHz: [Double] = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
    static let bandCount = 10
    static let q = 1.41
    static let maxGainDb: Float = 12
    static let defaultRampMs = 80
    /// Shorter ramps, including Android's 0 (an immediate change), are raised to this so a
    /// change never steps the filters.
    static let minimumRampMs = 20
    /// Gains within this of 0 dB count as flat, as in Android.
    static let flatToleranceDb: Float = 0.01

    static let coefficientsPerBand = 5
    static let coefficientsPerRate = bandCount * coefficientsPerBand
    /// Bands at or above this fraction of the sample rate stay flat: their biquad would sit at
    /// or past Nyquist.
    static let maxBandFraction = 0.45

    /// What applies to the current track: its own gains when it has them, else the global ones.
    struct Resolution: Equatable {
        let gains: [Float]
        let source: String
        let enabled: Bool

        /// The EQ is on and not flat, so the taps shape the audio.
        var isApplied: Bool { enabled && !NativeEqState.isFlat(gains) }

        /// The gains the taps ramp to: flat when the EQ is off.
        var targetGains: [Float] {
            isApplied ? gains.map(NativeEqState.clamp) : [Float](repeating: 0, count: NativeEqState.bandCount)
        }
    }

    static func resolve(enabled: Bool, globalGains: [Float], trackGains: [Float]?) -> Resolution {
        if let trackGains {
            return Resolution(gains: padded(trackGains), source: "track", enabled: enabled)
        }
        return Resolution(gains: padded(globalGains), source: "global", enabled: enabled)
    }

    static func padded(_ gains: [Float]) -> [Float] {
        var result = [Float](repeating: 0, count: bandCount)
        for index in 0..<min(bandCount, gains.count) { result[index] = gains[index] }
        return result
    }

    static func clamp(_ gainDb: Float) -> Float {
        guard gainDb.isFinite else { return 0 }
        return max(-maxGainDb, min(maxGainDb, gainDb))
    }

    static func isFlat(_ gains: [Float]) -> Bool {
        gains.allSatisfy { !$0.isFinite || abs($0) <= flatToleranceDb }
    }

    static func rampSeconds(milliseconds: Int) -> Double {
        Double(max(minimumRampMs, milliseconds)) / 1000
    }

    /// `[b0, b1, b2, a1, a2]` of Android's peaking filter, normalised by a0. 0 dB gives the
    /// identity (b equals a), so a ramp from or to flat stays on the peaking family.
    static func peaking(frequencyHz: Double, gainDb: Float, sampleRate: Double) -> [Double] {
        guard frequencyHz < sampleRate * maxBandFraction else { return [1, 0, 0, 0, 0] }
        let amplitude = pow(10, Double(clamp(gainDb)) / 40)
        let omega = 2 * Double.pi * frequencyHz / sampleRate
        let alpha = sin(omega) / (2 * q)
        let cosine = cos(omega)
        let a0 = 1 + alpha / amplitude
        return [
            (1 + alpha * amplitude) / a0,
            (-2 * cosine) / a0,
            (1 - alpha * amplitude) / a0,
            (-2 * cosine) / a0,
            (1 - alpha / amplitude) / a0,
        ]
    }

    /// Coefficients of every band at one sample rate, band after band.
    static func coefficients(gains: [Float], sampleRate: Double) -> [Double] {
        let gains = padded(gains)
        var result: [Double] = []
        result.reserveCapacity(coefficientsPerRate)
        for band in 0..<bandCount {
            result += peaking(frequencyHz: bandsHz[band], gainDb: gains[band], sampleRate: sampleRate)
        }
        return result
    }

    // MARK: - Sample rates

    /// The rates the coefficients are published for; a tap uses the nearest one to its format.
    static let sampleRateCount = 12

    @inline(__always)
    static func sampleRate(at index: Int) -> Double {
        switch index {
        case 0: return 8000
        case 1: return 11_025
        case 2: return 16_000
        case 3: return 22_050
        case 4: return 24_000
        case 5: return 32_000
        case 6: return 44_100
        case 7: return 48_000
        case 8: return 88_200
        case 9: return 96_000
        case 10: return 176_400
        default: return 192_000
        }
    }

    /// The published rate nearest to `sampleRate` (by ratio). Runs on the tap's thread: no
    /// allocation, no arrays.
    @inline(__always)
    static func sampleRateIndex(for sampleRate: Double) -> Int {
        guard sampleRate > 0, sampleRate.isFinite else { return 6 }
        var best = 0
        var bestDistance = Double.greatestFiniteMagnitude
        for index in 0..<sampleRateCount {
            let distance = abs(log(sampleRate / Self.sampleRate(at: index)))
            if distance < bestDistance {
                best = index
                bestDistance = distance
            }
        }
        return best
    }
}

/// The EQ coefficients the main actor publishes to every deck's tap, computed off the render
/// thread for each rate in `NativeEqState.sampleRate(at:)`.
///
/// Storage is one `CrateAtomicDoubles` with a constant identity region and two slots. A publish
/// writes the slot readers are not taking and then advances `generation`, whose low bit names
/// the live slot. A tap reads the live slot's header and its rate's coefficients and keeps them
/// only if `generation` did not move meanwhile; otherwise it retries on its next block. Neither
/// side locks or waits. One instance is shared by both decks, so they apply the same EQ, like
/// Android's bus equalizer.
final class NativeEqParameters: @unchecked Sendable {
    /// Ramp seconds and a flat flag (1 when every band is 0 dB), ahead of the coefficients.
    static let headerCount = 2
    static let identityOffset = 0
    static let slotCount = headerCount + NativeEqState.sampleRateCount * NativeEqState.coefficientsPerRate
    static let slotsOffset = NativeEqState.sampleRateCount * NativeEqState.coefficientsPerRate

    let generation = NativeAtomicWord()
    let doubles: OpaquePointer

    init() {
        doubles = crate_atomic_doubles_create(Self.slotsOffset + 2 * Self.slotCount)
        let flat = Self.table(gains: [], rampSeconds: NativeEqState.rampSeconds(milliseconds: NativeEqState.defaultRampMs), flat: true)
        Self.write(doubles, offset: Self.identityOffset, Array(flat.dropFirst(Self.headerCount)))
        Self.write(doubles, offset: Self.slotsOffset, flat)
    }

    deinit {
        crate_atomic_doubles_destroy(doubles)
    }

    /// Ramps every tap to `gains` (dB, clamped) over `rampMs`. Main actor only: there is one
    /// writer.
    func publish(gains: [Float], rampMs: Int) {
        let next = generation.load() &+ 1
        let table = Self.table(
            gains: gains,
            rampSeconds: NativeEqState.rampSeconds(milliseconds: rampMs),
            flat: NativeEqState.isFlat(gains)
        )
        Self.write(doubles, offset: Self.slotOffset(generation: next), table)
        generation.store(next)
    }

    /// The live slot's ramp, flat flag and coefficients at one rate, for tests.
    func published(sampleRateIndex: Int) -> (rampSeconds: Double, isFlat: Bool, coefficients: [Double]) {
        let offset = Self.slotOffset(generation: generation.load())
        var header = [Double](repeating: 0, count: Self.headerCount)
        var coefficients = [Double](repeating: 0, count: NativeEqState.coefficientsPerRate)
        crate_atomic_doubles_read(doubles, offset, &header, header.count)
        crate_atomic_doubles_read(doubles, offset + Self.headerCount + sampleRateIndex * NativeEqState.coefficientsPerRate, &coefficients, coefficients.count)
        return (header[0], header[1] != 0, coefficients)
    }

    @inline(__always)
    static func slotOffset(generation: UInt64) -> Int {
        slotsOffset + Int(generation & 1) * slotCount
    }

    private static func table(gains: [Float], rampSeconds: Double, flat: Bool) -> [Double] {
        var result: [Double] = [rampSeconds, flat ? 1 : 0]
        result.reserveCapacity(slotCount)
        let gains = flat ? [] : gains
        for index in 0..<NativeEqState.sampleRateCount {
            result += NativeEqState.coefficients(gains: gains, sampleRate: NativeEqState.sampleRate(at: index))
        }
        return result
    }

    private static func write(_ doubles: OpaquePointer, offset: Int, _ values: [Double]) {
        values.withUnsafeBufferPointer { buffer in
            crate_atomic_doubles_write(doubles, offset, buffer.baseAddress!, buffer.count)
        }
    }
}
