import AVFoundation
import Foundation

/// Host-time arithmetic of `AVPlayer.setRate(_:time:atHostTime:)`, measured in the phase 1 spike.
///
/// At rate 1 AVPlayer starts exactly at the requested host time. At any other rate it also scales
/// the wait after an anchor delay c, so the start lands at `now + c + (requested − now − c) / rate`.
/// The request is therefore pre-distorted by the inverse, plus the extra latency of the
/// time-domain stretcher, which only runs at rate ≠ 1.
enum NativeStartSchedule {
    static let anchorDelaySeconds = 0.24
    static let timeDomainLatencySeconds = 0.008

    /// The time-stretch algorithm of every deck (D-05). Both decks must use the same one: the
    /// start correction and the phase measurement assume their latencies only differ by the
    /// time-domain stretcher's, which only runs at rate ≠ 1.
    static let stretchAlgorithm = AVAudioTimePitchAlgorithm.spectral

    /// How far a deck's audible content runs ahead of its item timebase, in seconds of host
    /// time: the time-domain stretcher's latency at rate ≠ 1, which the corrected start
    /// compensates (spike §4.3: content = timebase − 8 ms). Zero at rate 1 and for `.spectral`,
    /// whose latency is the same on every deck.
    static func contentLeadSeconds(rate: Float, algorithm: AVAudioTimePitchAlgorithm) -> Double {
        guard rate != 1, rate > 0, algorithm == .timeDomain else { return 0 }
        return timeDomainLatencySeconds
    }

    static func requestedHostSeconds(
        target: Double,
        now: Double,
        rate: Float,
        algorithm: AVAudioTimePitchAlgorithm
    ) -> Double {
        guard rate != 1, rate > 0 else { return target }
        let latency = contentLeadSeconds(rate: rate, algorithm: algorithm)
        return now + anchorDelaySeconds + Double(rate) * (target + latency - now - anchorDelaySeconds)
    }

    /// Where AVPlayer actually starts for a raw request, the model the correction inverts.
    static func actualStartSeconds(requested: Double, now: Double, rate: Float) -> Double {
        guard rate != 1, rate > 0 else { return requested }
        return now + anchorDelaySeconds + (requested - now - anchorDelaySeconds) / Double(rate)
    }

    static func hostTime(seconds: Double) -> CMTime {
        CMTime(seconds: seconds, preferredTimescale: 1_000_000_000)
    }

    static func hostNow() -> CMTime {
        CMClockGetTime(CMClockGetHostTimeClock())
    }
}
