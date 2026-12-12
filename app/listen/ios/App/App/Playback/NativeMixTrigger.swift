import Foundation

/// When a planned transition starts, as Android's `NativeMixTrigger` without the beatmatch
/// preroll: wait until the cue, start if enough of the outgoing track is left, otherwise fall
/// back to the gapless hand-off.
enum NativeMixTrigger {
    static let minimumTransitionMs: Int64 = 1000
    static let startSafetyLeadMs: Int64 = 50
    static let activeCheckMs: Int64 = 20
    static let idleCheckMs: Int64 = 1000

    enum Action: Equatable {
        case wait
        case start
        case fallBack
    }

    struct Decision: Equatable {
        let action: Action
        let durationMs: Int64
        let nextCheckDelayMs: Int64
    }

    static func evaluate(
        isPlaying: Bool,
        positionMs: Int64,
        outgoingDurationMs: Int64,
        plan: NativeTransitionPlan?,
        standbyReady: Bool
    ) -> Decision {
        guard let plan, plan.mode != .gapless, plan.durationMs > 0 else {
            return Decision(action: .fallBack, durationMs: 0, nextCheckDelayMs: idleCheckMs)
        }
        guard isPlaying, outgoingDurationMs > 0 else {
            return Decision(action: .wait, durationMs: 0, nextCheckDelayMs: idleCheckMs)
        }
        let safePosition = max(0, positionMs)
        let cueMs = effectiveCueMs(plan, outgoingDurationMs: outgoingDurationMs)
        let untilStartMs = cueMs - startSafetyLeadMs - safePosition
        if untilStartMs > 0 {
            return Decision(
                action: .wait,
                durationMs: 0,
                nextCheckDelayMs: max(activeCheckMs, min(idleCheckMs, untilStartMs))
            )
        }
        let startMs = max(cueMs, safePosition)
        let durationMs = min(plan.durationMs, outgoingDurationMs - startMs - startSafetyLeadMs)
        if durationMs < min(plan.durationMs, minimumTransitionMs) {
            return Decision(action: .fallBack, durationMs: 0, nextCheckDelayMs: idleCheckMs)
        }
        guard standbyReady else {
            return Decision(action: .wait, durationMs: 0, nextCheckDelayMs: activeCheckMs)
        }
        return Decision(action: .start, durationMs: durationMs, nextCheckDelayMs: activeCheckMs)
    }

    static func effectiveCueMs(_ plan: NativeTransitionPlan, outgoingDurationMs: Int64) -> Int64 {
        let latestCueMs = max(0, outgoingDurationMs - plan.durationMs - startSafetyLeadMs)
        guard plan.outgoingCueMs > 0 else { return latestCueMs }
        return min(plan.outgoingCueMs, latestCueMs)
    }
}
