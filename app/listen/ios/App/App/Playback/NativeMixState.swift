import Foundation

/// Confirmed engine state only, as Android's `NativeMixState`: never a technique the planner
/// proposed but the engine is not running.
struct NativeMixState: Equatable, Sendable {
    let revision: String
    let executionId: Int64
    let mode: String
    let phase: String
    let bassHandoff: Bool
    let outgoingTrackId: String
    let incomingTrackId: String
    let durationMs: Int64

    static func mixing(revision: String, executionId: Int64, plan: NativeTransitionPlan) -> NativeMixState {
        NativeMixState(
            revision: revision,
            executionId: executionId,
            mode: "crossfade",
            phase: "mixing",
            bassHandoff: false,
            outgoingTrackId: plan.outgoingTrackId,
            incomingTrackId: plan.incomingTrackId,
            durationMs: plan.durationMs
        )
    }

    static func confirmedGapless(
        revision: String,
        executionId: Int64,
        outgoingTrackId: String?,
        incomingTrackId: String?,
        crossfadeMs: Int,
        mixableAdjacent: Bool,
        repeatOne: Bool,
        gaplessPlan: Bool,
        fellBack: Bool
    ) -> NativeMixState? {
        guard let outgoingTrackId, let incomingTrackId, !repeatOne else { return nil }
        if crossfadeMs > 0, mixableAdjacent, !gaplessPlan, !fellBack { return nil }
        return NativeMixState(
            revision: revision,
            executionId: executionId,
            mode: "gapless",
            phase: "idle",
            bassHandoff: false,
            outgoingTrackId: outgoingTrackId,
            incomingTrackId: incomingTrackId,
            durationMs: 0
        )
    }

    var json: [String: Any] {
        [
            "revision": revision,
            "executionId": executionId,
            "mode": mode,
            "phase": phase,
            "bassHandoff": bassHandoff,
            "outgoingTrackId": outgoingTrackId,
            "incomingTrackId": incomingTrackId,
            "durationMs": durationMs,
        ]
    }
}
