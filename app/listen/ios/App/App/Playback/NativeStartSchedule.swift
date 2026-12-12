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

    static func requestedHostSeconds(
        target: Double,
        now: Double,
        rate: Float,
        algorithm: AVAudioTimePitchAlgorithm
    ) -> Double {
        guard rate != 1, rate > 0 else { return target }
        let latency = algorithm == .timeDomain ? timeDomainLatencySeconds : 0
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
