struct CrateMediaSessionInterruptionState {
    private var resumeRequested = false

    mutating func begin(wasPlaying: Bool) {
        resumeRequested = wasPlaying
    }

    mutating func stop() {
        resumeRequested = false
    }

    mutating func pause() {
        resumeRequested = false
    }

    mutating func end(systemAllowsResume: Bool) -> Bool {
        let shouldResume = resumeRequested && systemAllowsResume
        resumeRequested = false
        return shouldResume
    }
}

/// Decides when the audio session may be activated.
///
/// During an interruption (call, Siri) the session belongs to the system. JS keeps sending
/// once-a-second updates, and one may still say "playing" before JS has handled the pause,
/// so a "playing" update is ignored until JS has reported a pause. iOS does not always send
/// `.ended`, so once JS has paused, the next "playing" update is a user resume and may
/// activate the session again.
struct CrateMediaSessionActivationState {
    private enum Interruption {
        case none
        case began
        case pausedDuringInterruption
    }

    private(set) var isActive = false
    private var interruption = Interruption.none

    var isInterrupted: Bool { interruption != .none }

    /// Returns true when the caller must activate the audio session now.
    mutating func activate(forPlayback isPlaying: Bool) -> Bool {
        switch (interruption, isPlaying) {
        case (.began, false):
            interruption = .pausedDuringInterruption
            return false
        case (.began, true):
            return false
        case (.pausedDuringInterruption, true):
            interruption = .none
        case (_, false):
            return false
        case (.none, true):
            break
        }
        guard !isActive else { return false }
        isActive = true
        return true
    }

    /// The system ended the interruption and allows resuming.
    mutating func resumeAfterInterruption() -> Bool {
        interruption = .none
        guard !isActive else { return false }
        isActive = true
        return true
    }

    /// The system ended the interruption without asking to resume.
    mutating func interruptionEnded() {
        if interruption == .began {
            interruption = .pausedDuringInterruption
        }
    }

    mutating func deactivate() -> Bool {
        guard isActive else { return false }
        isActive = false
        return true
    }

    /// When playback was already paused, no pause update will follow, so the next
    /// "playing" update is already a user resume.
    mutating func interrupted(wasPlaying: Bool) {
        isActive = false
        interruption = wasPlaying ? .began : .pausedDuringInterruption
    }

    /// JS paused or stopped explicitly (lock screen, stop, cancelled resume).
    mutating func pausedByApp() {
        if interruption == .began {
            interruption = .pausedDuringInterruption
        }
    }

    /// Activation failed: the session is not ours.
    mutating func activationFailed() {
        isActive = false
    }

    /// Deactivation failed: the session is still ours.
    mutating func deactivationFailed() {
        isActive = true
    }
}
