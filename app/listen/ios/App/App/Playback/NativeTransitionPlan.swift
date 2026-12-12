import Foundation

struct NativeTransitionPlan: Equatable, Sendable {
    enum Mode: String, Sendable {
        case gapless
        case adaptive
        case beatmatch
    }

    static let supportedPlannerVersion = 2

    let plannerVersion: Int
    let outgoingTrackId: String
    let incomingTrackId: String
    let mode: Mode
    let durationMs: Int64
    let fallbackReason: String?

    static func safeFallback(
        outgoingTrackId: String,
        incomingTrackId: String,
        durationMs: Int64,
        reason: String?
    ) -> NativeTransitionPlan {
        NativeTransitionPlan(
            plannerVersion: supportedPlannerVersion,
            outgoingTrackId: outgoingTrackId,
            incomingTrackId: incomingTrackId,
            mode: durationMs > 0 ? .adaptive : .gapless,
            durationMs: max(0, durationMs),
            fallbackReason: reason
        )
    }

    var isClientFallback: Bool {
        switch fallbackReason {
        case "planner_timeout", "planner_unavailable", "capability_unavailable", "offline", "missing_plan":
            return true
        default:
            return false
        }
    }
}
