import Foundation

enum NativeTransitionPlanError: Error, Equatable {
    case invalid(String)
}

/// One Smart Mix plan for an adjacent queue edge, validated as Android's `NativeTransitionPlan`.
///
/// An engine without tempo or bass handoff turns a `beatmatch` plan into the `adaptive` crossfade
/// Android mixes when its beatmatch does not engage, with an explicit `fallbackReason`
/// (`forCurrentEngine`). The iOS engine beatmatches since phase 6, so it keeps them.
struct NativeTransitionPlan: Equatable, Sendable {
    enum Mode: String, Sendable {
        case gapless
        case adaptive
        case beatmatch
    }

    static let supportedPlannerVersion = 2
    static let minTempoRatio: Float = 0.94
    static let maxTempoRatio: Float = 1.06
    static let djBlendCurve = "dj-blend"
    static let beatmatchUnsupportedReason = "beatmatch_unsupported"
    /// Whether this engine runs tempo, phase-aligned starts and bass handoff; `getCapabilities`
    /// reports it as `beatmatch` and `bassHandoff`.
    static let engineSupportsBeatmatch = true

    let plannerVersion: Int
    let outgoingTrackId: String
    let incomingTrackId: String
    let mode: Mode
    let durationMs: Int64
    var outgoingCueMs: Int64 = 0
    var incomingCueMs: Int64 = 0
    var incomingTempoRatio: Float = 1
    var beatPhaseOffsetMs: Int64 = 0
    var handoffProgress: Float = 0.5
    var outgoingGainDb: Float = 0
    var incomingGainDb: Float = 0
    var curve = "equal-power"
    var bassHandoff = "none"
    var confidence: Float = 0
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

    /// Parses a plan for the edge `expectedOutgoing → expectedIncoming`; a missing payload is an
    /// explicit safe fallback. Throws on anything Android's parser rejects.
    static func parse(
        _ payload: [String: Any]?,
        expectedOutgoing: String,
        expectedIncoming: String,
        fallbackDurationMs: Int64
    ) throws -> NativeTransitionPlan {
        guard let payload else {
            return safeFallback(
                outgoingTrackId: expectedOutgoing,
                incomingTrackId: expectedIncoming,
                durationMs: fallbackDurationMs,
                reason: "missing_plan"
            )
        }
        let plannerVersion = NativePayload.int(payload["plannerVersion"], default: -1)
        guard plannerVersion == supportedPlannerVersion else {
            throw NativeTransitionPlanError.invalid("Unsupported Smart Mix planner version: \(plannerVersion)")
        }
        let outgoing = NativePayload.string(payload["outgoingTrackId"])
        let incoming = NativePayload.string(payload["incomingTrackId"])
        guard outgoing == expectedOutgoing, incoming == expectedIncoming else {
            throw NativeTransitionPlanError.invalid("Transition plan does not match its adjacent queue edge")
        }
        let modeName = NativePayload.string(payload["mode"]).lowercased()
        guard let mode = Mode(rawValue: modeName) else {
            throw NativeTransitionPlanError.invalid("Unsupported transition mode: \(modeName)")
        }
        let tempoRatio = try finite("incomingTempoRatio", payload["incomingTempoRatio"], default: 1)
        guard tempoRatio >= minTempoRatio, tempoRatio <= maxTempoRatio else {
            throw NativeTransitionPlanError.invalid("incomingTempoRatio is outside the supported range")
        }
        let curve = NativePayload.string(payload["curve"], default: "equal-power")
        guard curve == "equal-power" || curve == djBlendCurve else {
            throw NativeTransitionPlanError.invalid("Unsupported transition curve: \(curve)")
        }
        let bassHandoff = NativePayload.string(payload["bassHandoff"], default: "none")
        guard bassHandoff == "none" || bassHandoff == "balanced" else {
            throw NativeTransitionPlanError.invalid("Unsupported bass handoff: \(bassHandoff)")
        }
        let reason = NativePayload.string(payload["fallbackReason"])
        return NativeTransitionPlan(
            plannerVersion: plannerVersion,
            outgoingTrackId: outgoing,
            incomingTrackId: incoming,
            mode: mode,
            durationMs: try nonNegative("durationMs", payload["durationMs"], default: -1),
            outgoingCueMs: try nonNegative("outgoingCueMs", payload["outgoingCueMs"], default: 0),
            incomingCueMs: try nonNegative("incomingCueMs", payload["incomingCueMs"], default: 0),
            incomingTempoRatio: tempoRatio,
            beatPhaseOffsetMs: try nonNegative("beatPhaseOffsetMs", payload["beatPhaseOffsetMs"], default: 0),
            handoffProgress: try unit("handoffProgress", payload["handoffProgress"], default: 0.5),
            outgoingGainDb: try finite("outgoingGainDb", payload["outgoingGainDb"], default: 0),
            incomingGainDb: try finite("incomingGainDb", payload["incomingGainDb"], default: 0),
            curve: curve,
            bassHandoff: bassHandoff,
            confidence: try unit("confidence", payload["confidence"], default: 0),
            fallbackReason: reason.isEmpty ? nil : reason
        )
    }

    var isBeatmatch: Bool { mode == .beatmatch }
    var isDjBlend: Bool { curve == Self.djBlendCurve }
    var hasBassHandoff: Bool { bassHandoff == "balanced" }

    /// Where the incoming deck must be when the outgoing one reaches its cue: the phase offset
    /// is wall time, so it covers `ratio` times as much incoming audio (Android's
    /// `startIncomingCueMs`).
    var startIncomingCueMs: Int64 {
        guard isBeatmatch else { return incomingCueMs }
        return incomingCueMs + Int64((Double(beatPhaseOffsetMs) * Double(incomingTempoRatio)).rounded())
    }

    /// Where the standby waits before a beatmatch preroll: `prerollLeadMs` of wall time before
    /// the start cue, at the incoming tempo.
    var prepareIncomingCueMs: Int64 {
        guard isBeatmatch else { return incomingCueMs }
        let leadMs = Int64((Double(NativeMixController.prerollLeadMs) * Double(incomingTempoRatio)).rounded())
        return max(0, startIncomingCueMs - leadMs)
    }

    /// A beatmatch whose start cue leaves less than `prerollLeadMs` of incoming audio before it
    /// moves both cues later by the missing time, keeping the phase, if the outgoing track still
    /// has room for the whole mix.
    func withPrerollRoom(outgoingDurationMs: Int64) -> NativeTransitionPlan {
        guard isBeatmatch, incomingTempoRatio > 0 else { return self }
        let roomMs = Int64((Double(startIncomingCueMs) / Double(incomingTempoRatio)).rounded())
        guard roomMs < NativeMixController.prerollLeadMs else { return self }
        let shiftMs = NativeMixController.prerollLeadMs - roomMs
        if outgoingDurationMs > 0,
           outgoingCueMs + shiftMs + durationMs + NativeMixTrigger.startSafetyLeadMs > outgoingDurationMs {
            return self
        }
        return withTiming(
            outgoingCueMs: outgoingCueMs + shiftMs,
            incomingCueMs: incomingCueMs + Int64((Double(shiftMs) * Double(incomingTempoRatio)).rounded()),
            durationMs: durationMs
        )
    }

    /// What an engine can play: one without beatmatch plays a beatmatch as the adaptive
    /// crossfade over the same window, at the incoming track's own tempo and without bass handoff.
    func forCurrentEngine(supportsBeatmatch: Bool = engineSupportsBeatmatch) -> NativeTransitionPlan {
        guard isBeatmatch, !supportsBeatmatch else { return self }
        return NativeTransitionPlan(
            plannerVersion: plannerVersion,
            outgoingTrackId: outgoingTrackId,
            incomingTrackId: incomingTrackId,
            mode: .adaptive,
            durationMs: durationMs,
            outgoingCueMs: outgoingCueMs,
            incomingCueMs: incomingCueMs,
            incomingTempoRatio: 1,
            beatPhaseOffsetMs: 0,
            handoffProgress: handoffProgress,
            outgoingGainDb: outgoingGainDb,
            incomingGainDb: incomingGainDb,
            curve: curve,
            bassHandoff: "none",
            confidence: confidence,
            fallbackReason: Self.beatmatchUnsupportedReason
        )
    }

    func withTiming(outgoingCueMs: Int64, incomingCueMs: Int64, durationMs: Int64) -> NativeTransitionPlan {
        NativeTransitionPlan(
            plannerVersion: plannerVersion,
            outgoingTrackId: outgoingTrackId,
            incomingTrackId: incomingTrackId,
            mode: mode,
            durationMs: max(0, durationMs),
            outgoingCueMs: max(0, outgoingCueMs),
            incomingCueMs: max(0, incomingCueMs),
            incomingTempoRatio: incomingTempoRatio,
            beatPhaseOffsetMs: beatPhaseOffsetMs,
            handoffProgress: handoffProgress,
            outgoingGainDb: outgoingGainDb,
            incomingGainDb: incomingGainDb,
            curve: curve,
            bassHandoff: bassHandoff,
            confidence: confidence,
            fallbackReason: fallbackReason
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

    /// The plans of `payloads` that match an adjacent edge of `tracks`, ready for this engine.
    /// Non-adjacent and invalid plans are dropped one by one, as Android does.
    static func resolve(_ payloads: [[String: Any]], tracks: [NativeTrack], fallbackDurationMs: Int64) -> [NativeTransitionPlan] {
        guard !tracks.isEmpty else { return [] }
        return payloads.compactMap { payload in
            let outgoingId = NativePayload.string(payload["outgoingTrackId"])
            guard
                let index = tracks.firstIndex(where: { $0.id == outgoingId }),
                index + 1 < tracks.count,
                tracks[index + 1].id == NativePayload.string(payload["incomingTrackId"])
            else { return nil }
            return (try? parse(
                payload,
                expectedOutgoing: tracks[index].id,
                expectedIncoming: tracks[index + 1].id,
                fallbackDurationMs: fallbackDurationMs
            ))?.forCurrentEngine()
        }
    }

    private static func number(_ field: String, _ value: Any?, default fallback: Double) -> Double {
        guard let value, !(value is NSNull) else { return fallback }
        return NativePayload.number(value) ?? fallback
    }

    private static func finite(_ field: String, _ value: Any?, default fallback: Double) throws -> Float {
        let parsed = number(field, value, default: fallback)
        guard parsed.isFinite else { throw NativeTransitionPlanError.invalid("\(field) must be finite") }
        return Float(parsed)
    }

    private static func unit(_ field: String, _ value: Any?, default fallback: Double) throws -> Float {
        let parsed = try finite(field, value, default: fallback)
        guard parsed >= 0, parsed <= 1 else { throw NativeTransitionPlanError.invalid("\(field) must be between zero and one") }
        return parsed
    }

    private static func nonNegative(_ field: String, _ value: Any?, default fallback: Int64) throws -> Int64 {
        let parsed = number(field, value, default: Double(fallback))
        guard parsed.isFinite, parsed >= 0 else { throw NativeTransitionPlanError.invalid("\(field) must not be negative") }
        return Int64(parsed)
    }
}
