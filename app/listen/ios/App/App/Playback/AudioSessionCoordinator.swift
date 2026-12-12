import AVFoundation
import Foundation

protocol AudioSessionControlling: AnyObject {
    func configureForLongFormPlayback() throws
    func setActive(_ active: Bool) throws
}

final class SystemAudioSession: AudioSessionControlling {
    private let session = AVAudioSession.sharedInstance()

    /// `.longFormAudio` shares the route with AirPlay and the system's music playback; in that
    /// policy `.playback` already routes to AirPlay and Bluetooth A2DP, so no options are passed.
    func configureForLongFormPlayback() throws {
        try session.setCategory(.playback, mode: .default, policy: .longFormAudio, options: [])
    }

    func setActive(_ active: Bool) throws {
        if active {
            try session.setActive(true)
        } else {
            try session.setActive(false, options: .notifyOthersOnDeactivation)
        }
    }
}

enum AudioSessionPauseReason: Equatable {
    case interruption
    case outputDeviceUnavailable
}

@MainActor
protocol AudioSessionCoordinatorDelegate: AnyObject {
    func audioSessionRequestsPause(_ reason: AudioSessionPauseReason)
    func audioSessionRequestsResume()
    func audioSessionMediaServicesWereReset()
}

enum NativeRouteChangePolicy {
    private static let builtInOutputs: Set<AVAudioSession.Port> = [.builtInSpeaker, .builtInReceiver]

    /// Pause when headphones, a Bluetooth or wired device, or a car went away, never when the
    /// built-in speaker was the previous output.
    static func shouldPause(reason: AVAudioSession.RouteChangeReason, previousOutputs: [AVAudioSession.Port]) -> Bool {
        reason == .oldDeviceUnavailable && previousOutputs.contains { !builtInOutputs.contains($0) }
    }
}

/// Owns the audio session while native playback is active: the category, activation through
/// `CrateMediaSessionActivationState`, interruptions through `CrateMediaSessionInterruptionState`,
/// route changes and media services resets. Released, it stops observing and deactivates, so
/// it never competes with `CrateMediaSessionPlugin` while the web engine plays.
@MainActor
final class AudioSessionCoordinator {
    weak var delegate: AudioSessionCoordinatorDelegate?

    private let session: AudioSessionControlling
    private let notificationCenter: NotificationCenter
    private var activation = CrateMediaSessionActivationState()
    private var interruption = CrateMediaSessionInterruptionState()
    private var observers: [NSObjectProtocol] = []
    private var isPlaying = false
    private(set) var isClaimed = false
    private(set) var isConfigured = false

    init(session: AudioSessionControlling = SystemAudioSession(), notificationCenter: NotificationCenter = .default) {
        self.session = session
        self.notificationCenter = notificationCenter
    }

    var isActive: Bool { activation.isActive }
    var isInterrupted: Bool { activation.isInterrupted }

    func claim() {
        guard !isClaimed else { return }
        isClaimed = true
        configure()
        observe()
    }

    func release() {
        guard isClaimed else { return }
        isClaimed = false
        removeObservers()
        interruption.stop()
        activation.pausedByApp()
        isPlaying = false
        deactivate()
    }

    /// The engine's play intent changed. Activates the session when playback starts, unless the
    /// system still holds it for an interruption.
    func playbackChanged(isPlaying: Bool) {
        guard isClaimed else { return }
        self.isPlaying = isPlaying
        if activation.activate(forPlayback: isPlaying) {
            activate()
        }
    }

    /// The user (or JS) paused or stopped: an interruption that ends later must not resume.
    func userPaused() {
        interruption.pause()
        activation.pausedByApp()
    }

    // MARK: - Notifications

    private func observe() {
        observers = [
            notificationCenter.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: nil) { [weak self] notification in
                let info = notification.userInfo
                let type = (info?[AVAudioSessionInterruptionTypeKey] as? UInt).flatMap(AVAudioSession.InterruptionType.init(rawValue:))
                let options = AVAudioSession.InterruptionOptions(rawValue: info?[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0)
                enqueueOnMainActor { self?.interrupted(type, shouldResume: options.contains(.shouldResume)) }
            },
            notificationCenter.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: nil) { [weak self] notification in
                let info = notification.userInfo
                let reason = (info?[AVAudioSessionRouteChangeReasonKey] as? UInt).flatMap(AVAudioSession.RouteChangeReason.init(rawValue:))
                let previous = (info?[AVAudioSessionRouteChangePreviousRouteKey] as? AVAudioSessionRouteDescription)?
                    .outputs.map(\.portType) ?? []
                enqueueOnMainActor { self?.routeChanged(reason, previousOutputs: previous) }
            },
            notificationCenter.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: nil, queue: nil) { [weak self] _ in
                enqueueOnMainActor { self?.mediaServicesWereReset() }
            },
        ]
    }

    private func removeObservers() {
        observers.forEach { notificationCenter.removeObserver($0) }
        observers.removeAll()
    }

    private func interrupted(_ type: AVAudioSession.InterruptionType?, shouldResume: Bool) {
        guard isClaimed, let type else { return }
        switch type {
        case .began:
            interruption.begin(wasPlaying: isPlaying)
            activation.interrupted(wasPlaying: isPlaying)
            delegate?.audioSessionRequestsPause(.interruption)
        case .ended:
            if interruption.end(systemAllowsResume: shouldResume) {
                if activation.resumeAfterInterruption() {
                    activate()
                }
                delegate?.audioSessionRequestsResume()
            } else {
                activation.interruptionEnded()
            }
        @unknown default:
            break
        }
    }

    private func routeChanged(_ reason: AVAudioSession.RouteChangeReason?, previousOutputs: [AVAudioSession.Port]) {
        guard isClaimed, let reason, NativeRouteChangePolicy.shouldPause(reason: reason, previousOutputs: previousOutputs) else {
            return
        }
        userPaused()
        delegate?.audioSessionRequestsPause(.outputDeviceUnavailable)
    }

    /// Every audio object died with the media server: configure the session again and let the
    /// engine rebuild its decks; activation follows its next play intent.
    private func mediaServicesWereReset() {
        guard isClaimed else { return }
        activation = CrateMediaSessionActivationState()
        interruption = CrateMediaSessionInterruptionState()
        isConfigured = false
        configure()
        delegate?.audioSessionMediaServicesWereReset()
    }

    // MARK: - Session

    private func configure() {
        do {
            try session.configureForLongFormPlayback()
            isConfigured = true
        } catch {
            isConfigured = false
        }
    }

    private func activate() {
        do {
            try session.setActive(true)
        } catch {
            activation.activationFailed()
        }
    }

    private func deactivate() {
        guard activation.deactivate() else { return }
        do {
            try session.setActive(false)
        } catch {
            activation.deactivationFailed()
        }
    }
}
