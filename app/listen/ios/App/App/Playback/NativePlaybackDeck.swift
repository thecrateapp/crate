import AVFoundation
import Foundation

enum NativeDeckStatus: Equatable, Sendable {
    case empty
    case loading
    case ready
    case failed
}

enum NativeDeckError: Error, Equatable {
    case tapCreation(OSStatus)
    case noAudioTrack
}

/// Why a deck could not play, without URLs or credentials.
struct NativeDeckFailure: Error, Equatable, Sendable {
    let streamError: NativeStreamError?
    let domain: String
    let code: Int
    let message: String
    let isConnectivity: Bool

    init(error: Error?, streamError: NativeStreamError?) {
        let nsError = error.map { $0 as NSError } ?? streamError?.nsError ?? NSError(domain: NativeStreamError.domain, code: -1)
        self.streamError = streamError
        domain = nsError.domain
        code = nsError.code
        message = nsError.localizedDescription
        if let streamError {
            if case .connectivity = streamError {
                isConnectivity = true
            } else {
                isConnectivity = false
            }
        } else {
            isConnectivity = NativeNetworkErrors.isConnectivityFailure(error)
        }
    }

    var httpStatus: Int? { streamError?.httpStatus }

    var isAuthorizationFailure: Bool { streamError?.isAuthorizationFailure ?? false }
}

enum NativeDeckEvent: Equatable, Sendable {
    case ready
    case bufferingChanged(Bool)
    case playingChanged(Bool)
    case approachingEnd
    case seekCompleted
    case ended
    case failed(NativeDeckFailure)
}

/// One playback deck as the coordinator sees it. `NativeDeck` is the AVFoundation one; tests
/// drive the coordinator with a fake.
@MainActor
protocol NativePlaybackDeck: AnyObject {
    var onEvent: ((NativeDeckEvent) -> Void)? { get set }
    var track: NativeTrack? { get }
    var status: NativeDeckStatus { get }
    var isBuffering: Bool { get }
    var isPlaying: Bool { get }
    /// A `scheduleStart` is pending: the deck will start on its own at the host time.
    var hasScheduledStart: Bool { get }
    var positionMs: Int64 { get }
    var durationMs: Int64 { get }
    var gain: Float { get set }
    /// Playback rate (tempo) without changing pitch; 1 after `load` and `unload`. This is the
    /// mix's tempo: the deck plays at `rate * baseRate`.
    var rate: Float { get }
    /// The listener's rate (Jam drift correction), composed with `rate`. It survives `unload`.
    var baseRate: Float { get set }

    func load(_ track: NativeTrack, startPositionMs: Int64)
    func play()
    func pause()
    func seek(toMs positionMs: Int64)
    /// Starts at the current item time so it sounds at `hostTime`; false when not ready.
    func scheduleStart(atHostTime hostTime: CMTime) -> Bool
    func cancelScheduledStart()
    /// Sets the tempo: live while playing, otherwise for the next start.
    func setRate(_ rate: Float)
    /// Host time at which the content at `itemMs` sounds, or nil while the item is not running.
    func hostTime(ofItemMs itemMs: Int64) -> CMTime?
    /// Item time of the content sounding at `hostTime`, or nil while the item is not running.
    func itemMs(atHostTime hostTime: CMTime) -> Int64?
    /// Progress (0…1) of the mix envelope as the tap last rendered it.
    var envelopeProgress: Float { get }
    /// Shapes the deck's output with a Smart Mix envelope from item time `startItemMs` over
    /// `durationMs` of item time at the deck's rate; `bassHandoffAt` (NaN for none) swaps the
    /// bass at that progress.
    func startEnvelope(
        role: MixEnvelope.Role,
        startItemMs: Int64,
        durationMs: Int64,
        stagingGainDb: Float,
        djBlend: Bool,
        bassHandoffAt: Float
    )
    /// Drops the envelope keeping the current level, then ramps back to `gain`.
    func clearEnvelope()
    func unload()
}
