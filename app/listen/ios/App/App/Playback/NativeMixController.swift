import AVFoundation
import Foundation

@MainActor
protocol NativeMixControllerListener: AnyObject {
    /// The incoming deck became the audible one: the queue advances exactly once per execution.
    func mixHandedOff(executionId: Int64)
    func mixCompleted(executionId: Int64)
    func mixCancelled(executionId: Int64, reason: String, afterHandoff: Bool)
}

/// Runs one Smart Mix transition between two decks, as Android's `NativeMixController` without
/// tempo, preroll or bass handoff (phase 6).
///
/// Unlike Android, the coordinator keeps the queue and prepares the standby deck, because on iOS
/// the same standby also makes the gapless hand-off. This controller owns only the execution:
/// both envelopes, the hand-off at `handoffProgress`, completion, cancellation, stalls and deck
/// failures. Every outcome leaves exactly one audible deck without an envelope.
@MainActor
final class NativeMixController {
    nonisolated static let stallTimeoutMs: Int64 = 3000

    private enum Phase {
        case idle
        case mixing
        case handedOff
    }

    weak var listener: NativeMixControllerListener?

    private(set) var executionId: Int64 = 0
    private(set) var plan: NativeTransitionPlan?
    private(set) var outgoingDeck: NativePlaybackDeck?
    private(set) var incomingDeck: NativePlaybackDeck?
    private(set) var outputVolume: Float = 1
    private var phase = Phase.idle
    private var observedProgress: Float = -1
    private var observedProgressAtMs: Int64 = 0

    var isTransitionActive: Bool { phase != .idle }
    var isHandoffComplete: Bool { phase == .handedOff }

    /// Progress of the incoming envelope as its tap last rendered it.
    var transitionProgress: Float { incomingDeck?.envelopeProgress ?? 0 }

    /// Starts `plan` from `outgoing` (playing) to `incoming` (ready at the plan's incoming cue).
    /// The outgoing envelope starts at item time `outgoingStartItemMs`; the incoming deck starts
    /// at `startHostTime`, or now without one. Plans that are gapless, empty or for another edge
    /// are refused and leave both decks untouched.
    func beginTransition(
        _ plan: NativeTransitionPlan,
        outgoing: NativePlaybackDeck,
        incoming: NativePlaybackDeck,
        outgoingStartItemMs: Int64,
        startHostTime: CMTime? = nil
    ) -> Bool {
        guard
            phase == .idle,
            outgoing !== incoming,
            plan.mode != .gapless,
            plan.durationMs > 0,
            outgoing.track?.id == plan.outgoingTrackId,
            incoming.track?.id == plan.incomingTrackId,
            incoming.status == .ready
        else { return false }
        // dj-blend shapes only an engaged beatmatch, as on Android; there is none before phase 6.
        outgoing.startEnvelope(
            role: .outgoing,
            startItemMs: outgoingStartItemMs,
            durationMs: plan.durationMs,
            stagingGainDb: plan.outgoingGainDb,
            djBlend: false
        )
        incoming.startEnvelope(
            role: .incoming,
            startItemMs: incoming.positionMs,
            durationMs: plan.durationMs,
            stagingGainDb: plan.incomingGainDb,
            djBlend: false
        )
        incoming.gain = outputVolume
        if let startHostTime {
            guard incoming.scheduleStart(atHostTime: startHostTime) else {
                outgoing.clearEnvelope()
                incoming.clearEnvelope()
                return false
            }
        } else {
            incoming.play()
        }
        executionId += 1
        self.plan = plan
        outgoingDeck = outgoing
        incomingDeck = incoming
        observedProgress = -1
        phase = .mixing
        return true
    }

    /// Progress read on a tick: also cancels (before the hand-off) or completes (after it) a mix
    /// whose progress has not moved for `stallTimeoutMs`.
    func observeProgress(executionId requested: Int64, progress: Float, nowMs: Int64) {
        guard isTransitionActive, requested == executionId else { return }
        if progress > observedProgress {
            observedProgress = progress
            observedProgressAtMs = nowMs
        } else if nowMs - observedProgressAtMs >= Self.stallTimeoutMs {
            if phase == .handedOff {
                completeTransition()
            } else {
                cancel("transition_stalled")
            }
            return
        }
        applyProgress(executionId: requested, progress: progress)
    }

    func applyProgress(executionId requested: Int64, progress requestedProgress: Float) {
        guard isTransitionActive, requested == executionId, let plan else { return }
        let progress = max(0, min(1, requestedProgress))
        if phase == .mixing, progress >= plan.handoffProgress {
            handoff()
        }
        if progress >= 1 {
            completeTransition()
        }
    }

    /// A mix deck failed. The outgoing one hands the mix over to the incoming deck (returns true:
    /// handled); the incoming one cancels it and the caller treats an active deck as failed.
    @discardableResult
    func onDeckError(_ deck: NativePlaybackDeck) -> Bool {
        abandon(deck, cause: "error")
    }

    /// A mix deck ran out of buffer while playing.
    @discardableResult
    func onDeckStarved(_ deck: NativePlaybackDeck) -> Bool {
        abandon(deck, cause: "starved")
    }

    /// The outgoing item reached its end before the envelope did.
    func onDeckEnded(_ deck: NativePlaybackDeck) {
        guard isTransitionActive, deck === outgoingDeck else { return }
        completeTransition()
    }

    func cancel(_ reason: String) {
        guard isTransitionActive, let outgoing = outgoingDeck, let incoming = incomingDeck else { return }
        let afterHandoff = phase == .handedOff
        if afterHandoff {
            incoming.clearEnvelope()
            incoming.gain = outputVolume
            outgoing.unload()
        } else {
            outgoing.clearEnvelope()
            outgoing.gain = outputVolume
            incoming.unload()
        }
        let cancelled = executionId
        reset()
        listener?.mixCancelled(executionId: cancelled, reason: reason, afterHandoff: afterHandoff)
    }

    func setOutputVolume(_ requested: Float) {
        outputVolume = requested.isFinite ? max(0, min(1, requested)) : 1
        guard isTransitionActive else { return }
        outgoingDeck?.gain = outputVolume
        incomingDeck?.gain = outputVolume
    }

    func activeMixState(revision: String) -> NativeMixState? {
        guard isTransitionActive, let plan else { return nil }
        return NativeMixState.mixing(revision: revision, executionId: executionId, plan: plan)
    }

    /// Whether the edge being mixed is still adjacent in `tracks`.
    func keepsMixedEdge(_ tracks: [NativeTrack]) -> Bool {
        guard let plan else { return false }
        return zip(tracks, tracks.dropFirst()).contains {
            $0.id == plan.outgoingTrackId && $1.id == plan.incomingTrackId
        }
    }

    private func abandon(_ deck: NativePlaybackDeck, cause: String) -> Bool {
        guard isTransitionActive else { return false }
        if deck === outgoingDeck {
            completeTransition()
            return true
        }
        if deck === incomingDeck {
            cancel((phase == .handedOff ? "active_deck_" : "incoming_deck_") + cause)
        }
        return false
    }

    private func handoff() {
        phase = .handedOff
        listener?.mixHandedOff(executionId: executionId)
    }

    private func completeTransition() {
        guard isTransitionActive else { return }
        if phase == .mixing { handoff() }
        guard isTransitionActive, let outgoing = outgoingDeck, let incoming = incomingDeck else { return }
        outgoing.unload()
        incoming.gain = outputVolume
        incoming.clearEnvelope()
        let completed = executionId
        reset()
        listener?.mixCompleted(executionId: completed)
    }

    private func reset() {
        phase = .idle
        plan = nil
        outgoingDeck = nil
        incomingDeck = nil
        observedProgress = -1
    }
}
