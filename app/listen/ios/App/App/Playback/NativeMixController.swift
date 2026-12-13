import AVFoundation
import Foundation

@MainActor
protocol NativeMixControllerListener: AnyObject {
    /// The incoming deck became the audible one: the queue advances exactly once per execution.
    func mixHandedOff(executionId: Int64)
    func mixCompleted(executionId: Int64)
    func mixCancelled(executionId: Int64, reason: String, afterHandoff: Bool)
}

/// Runs one Smart Mix transition between two decks, as Android's `NativeMixController`.
///
/// Unlike Android, the coordinator keeps the queue and prepares the standby deck, because on iOS
/// the same standby also makes the gapless hand-off. This controller owns the execution: both
/// envelopes, the hand-off at `handoffProgress`, completion, cancellation, stalls and deck
/// failures. Every outcome leaves exactly one audible deck without an envelope.
///
/// Beatmatch, as Android: a beatmatch plan first prerolls the incoming deck muted at
/// `incomingTempoRatio`, started at the host time where its start cue meets the outgoing cue
/// (`setRate(_:time:atHostTime:)` in place of Android's bus frame). The phase of the two running
/// decks is measured on every tick from their item timebases. The mix engages the beatmatch
/// (tempo, dj-blend, bass handoff) only after `minPhaseSamplesToEngage` samples whose median is
/// within `maxStartPhaseErrorMs`; otherwise it mixes the same window as a plain crossfade at rate
/// 1. The mix never changes the tempo; after it, the incoming deck keeps the ratio and the
/// coordinator ramps it back to 1 (`pendingTempoRestoreSpeed`).
@MainActor
final class NativeMixController {
    nonisolated static let stallTimeoutMs: Int64 = 3000
    nonisolated static let prerollMs: Int64 = 2500
    nonisolated static let prerollLeadMs: Int64 = 1000
    nonisolated static let prerollStartedMs: Int64 = 5
    nonisolated static let maxStartPhaseErrorMs: Float = 10
    nonisolated static let minPhaseSamplesToEngage = 3
    nonisolated static let phaseWindow = 9
    /// The earliest a preroll may start ahead of now: past AVPlayer's anchor delay, which the
    /// rate correction needs, with room for the call itself.
    nonisolated static let minimumPrerollScheduleMs: Int64 = 400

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

    private(set) var prerollPlan: NativeTransitionPlan?
    private var prerollOutgoing: NativePlaybackDeck?
    private var prerollIncoming: NativePlaybackDeck?
    private var prerollStarted = false
    private var phaseOutgoingCueMs: Int64 = 0
    private var phaseIncomingCueMs: Int64 = 0
    private var prerollIncomingStartMs: Int64 = 0
    private(set) var prerollStartHostTime: CMTime?
    private var recentPhaseErrorsMs = [Float](repeating: 0, count: NativeMixController.phaseWindow)
    private(set) var phaseSamples = 0
    private(set) var lastPhaseErrorMs: Float = 0
    private(set) var beatmatchSpeed: Float = 1
    private(set) var beatmatchEngaged = false
    private(set) var bassHandoffEngaged = false
    private(set) var pendingTempoRestoreSpeed: Float = 1

    var isTransitionActive: Bool { phase != .idle }
    var isPrerolling: Bool { prerollPlan != nil }
    /// A running engaged beatmatch, or a preroll measuring its phase.
    var isBeatmatching: Bool { (isTransitionActive && beatmatchEngaged) || isPrerolling }
    var isHandoffComplete: Bool { phase == .handedOff }

    /// Progress of the incoming envelope as its tap last rendered it.
    var transitionProgress: Float { incomingDeck?.envelopeProgress ?? 0 }

    /// Starts `plan` from `outgoing` (playing) to `incoming` (ready at the plan's incoming cue).
    /// The outgoing envelope starts at item time `outgoingStartItemMs`; the incoming deck starts
    /// at `startHostTime`, or now without one. A prerolled incoming deck already runs: its
    /// envelope starts at the item time it has at `startHostTime`. Plans that are gapless, empty
    /// or for another edge are refused and leave both decks untouched.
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
        // The coordinator cancels a preroll whose plan changed; the bounded plan it passes here
        // keeps the preroll's edge, technique and ratio.
        let ratio = prerollPlan?.incomingTempoRatio ?? 1
        let prerolled = prerollPlan.map {
            $0.outgoingTrackId == plan.outgoingTrackId
                && $0.incomingTrackId == plan.incomingTrackId
                && plan.isBeatmatch
                && plan.incomingTempoRatio == ratio
        } ?? false && incoming === prerollIncoming && outgoing === prerollOutgoing
        let running = prerolled && prerollStarted
        let beatmatch = running
            && phaseSamples >= Self.minPhaseSamplesToEngage
            && abs(medianPhaseErrorMs) <= Self.maxStartPhaseErrorMs
        if !beatmatch, incoming.rate != 1 { incoming.setRate(1) }
        let speed: Float = beatmatch ? ratio : 1
        let bassAt: Float = beatmatch && plan.hasBassHandoff ? plan.handoffProgress : .nan
        let djBlend = beatmatch && plan.isDjBlend
        let incomingStartItemMs = running
            ? startHostTime.flatMap { incoming.itemMs(atHostTime: $0) } ?? incoming.positionMs
            : incoming.positionMs
        outgoing.startEnvelope(
            role: .outgoing,
            startItemMs: outgoingStartItemMs,
            durationMs: plan.durationMs,
            stagingGainDb: plan.outgoingGainDb,
            djBlend: djBlend,
            bassHandoffAt: bassAt
        )
        incoming.startEnvelope(
            role: .incoming,
            startItemMs: incomingStartItemMs,
            durationMs: Int64((Double(plan.durationMs) * Double(speed)).rounded()),
            stagingGainDb: plan.incomingGainDb,
            djBlend: djBlend,
            bassHandoffAt: bassAt
        )
        incoming.gain = outputVolume
        if !running {
            if let startHostTime {
                guard incoming.scheduleStart(atHostTime: startHostTime) else {
                    outgoing.clearEnvelope()
                    incoming.clearEnvelope()
                    incoming.gain = prerolled ? 0 : outputVolume
                    return false
                }
            } else {
                incoming.play()
            }
        }
        clearPreroll()
        beatmatchEngaged = beatmatch
        bassHandoffEngaged = beatmatch && plan.hasBassHandoff
        beatmatchSpeed = speed
        executionId += 1
        self.plan = plan
        outgoingDeck = outgoing
        incomingDeck = incoming
        observedProgress = -1
        phase = .mixing
        return true
    }

    // MARK: - Beatmatch preroll

    /// Starts `incoming` (ready at the plan's prepare cue) muted at the tempo ratio, so that it
    /// reaches the start cue when `outgoing` reaches the outgoing cue. False, leaving the decks
    /// untouched, when the plan is not a beatmatch for these decks or that start is too close.
    func beginPreroll(
        _ plan: NativeTransitionPlan,
        outgoing: NativePlaybackDeck,
        incoming: NativePlaybackDeck,
        now: CMTime
    ) -> Bool {
        guard
            phase == .idle,
            prerollPlan == nil,
            plan.isBeatmatch,
            plan.incomingTempoRatio > 0,
            outgoing !== incoming,
            outgoing.track?.id == plan.outgoingTrackId,
            incoming.track?.id == plan.incomingTrackId,
            incoming.status == .ready,
            !incoming.isPlaying,
            !incoming.hasScheduledStart,
            let cueHostTime = outgoing.hostTime(ofItemMs: plan.outgoingCueMs)
        else { return false }
        let heldMs = incoming.positionMs
        let startIncomingCueMs = plan.startIncomingCueMs
        // The incoming deck runs at the ratio composed with the listener's base rate.
        let leadSeconds = Double(startIncomingCueMs - heldMs) / 1000
            / Double(plan.incomingTempoRatio * incoming.baseRate)
        let startHostTime = cueHostTime - NativeStartSchedule.hostTime(seconds: leadSeconds)
        guard (startHostTime - now).seconds * 1000 >= Double(Self.minimumPrerollScheduleMs) else { return false }
        incoming.gain = 0
        incoming.setRate(plan.incomingTempoRatio)
        guard incoming.scheduleStart(atHostTime: startHostTime) else {
            incoming.setRate(1)
            incoming.gain = outputVolume
            return false
        }
        prerollPlan = plan
        prerollOutgoing = outgoing
        prerollIncoming = incoming
        prerollStarted = false
        prerollStartHostTime = startHostTime
        phaseOutgoingCueMs = plan.outgoingCueMs
        phaseIncomingCueMs = startIncomingCueMs
        prerollIncomingStartMs = heldMs
        beatmatchSpeed = plan.incomingTempoRatio
        lastPhaseErrorMs = 0
        phaseSamples = 0
        return true
    }

    /// Whether the running preroll was built from exactly `plan`.
    func isPrerolling(for plan: NativeTransitionPlan) -> Bool {
        prerollPlan == plan
    }

    /// Phase error, in outgoing milliseconds, of the incoming deck against the plan at `now`:
    /// positive when the incoming deck is behind. Read from both item timebases at the same host
    /// time, during the preroll and an engaged mix. Not measured until the prerolled deck moves.
    @discardableResult
    func measurePhase(now: CMTime) -> Float {
        guard isBeatmatching else { return 0 }
        let prerolling = phase == .idle
        let outgoing = prerolling ? prerollOutgoing : outgoingDeck
        let incoming = prerolling ? prerollIncoming : incomingDeck
        guard
            let outgoingMs = outgoing?.itemMs(atHostTime: now),
            let incomingMs = incoming?.itemMs(atHostTime: now),
            !prerolling || incomingMs >= prerollIncomingStartMs + Self.prerollStartedMs
        else {
            if prerolling { phaseSamples = 0 }
            return lastPhaseErrorMs
        }
        if prerolling { prerollStarted = true }
        let outgoingElapsed = Float(outgoingMs - phaseOutgoingCueMs)
        let incomingElapsed = Float(incomingMs - phaseIncomingCueMs)
        lastPhaseErrorMs = outgoingElapsed - incomingElapsed / beatmatchSpeed
        recentPhaseErrorsMs[phaseSamples % Self.phaseWindow] = lastPhaseErrorMs
        phaseSamples += 1
        return lastPhaseErrorMs
    }

    var medianPhaseErrorMs: Float {
        let count = min(phaseSamples, Self.phaseWindow)
        guard count > 0 else { return lastPhaseErrorMs }
        return recentPhaseErrorsMs.prefix(count).sorted()[count / 2]
    }

    /// Stops a preroll: the incoming deck stops, returns to rate 1 and is released; the
    /// coordinator prepares the standby again. Returns whether there was one.
    @discardableResult
    func cancelPreroll() -> Bool {
        guard prerollPlan != nil else { return false }
        let incoming = prerollIncoming
        clearPreroll()
        beatmatchSpeed = 1
        incoming?.cancelScheduledStart()
        incoming?.pause()
        incoming?.setRate(1)
        incoming?.gain = outputVolume
        incoming?.unload()
        return true
    }

    func clearPendingTempoRestore() {
        pendingTempoRestoreSpeed = 1
    }

    private func clearPreroll() {
        prerollPlan = nil
        prerollOutgoing = nil
        prerollIncoming = nil
        prerollStarted = false
        prerollStartHostTime = nil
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
            if beatmatchSpeed != 1 {
                incoming.setRate(beatmatchSpeed)
                pendingTempoRestoreSpeed = beatmatchSpeed
            }
        } else {
            outgoing.clearEnvelope()
            outgoing.gain = outputVolume
            incoming.unload()
            if beatmatchSpeed != 1 { incoming.setRate(1) }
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
        return NativeMixState.mixing(
            revision: revision,
            executionId: executionId,
            plan: plan,
            beatmatchEngaged: beatmatchEngaged,
            bassHandoffEngaged: bassHandoffEngaged
        )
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
        if beatmatchSpeed != 1 {
            incoming.setRate(beatmatchSpeed)
            pendingTempoRestoreSpeed = beatmatchSpeed
        }
        let completed = executionId
        reset()
        listener?.mixCompleted(executionId: completed)
    }

    private func reset() {
        beatmatchSpeed = 1
        beatmatchEngaged = false
        bassHandoffEngaged = false
        phase = .idle
        plan = nil
        outgoingDeck = nil
        incomingDeck = nil
        observedProgress = -1
    }
}
