import Foundation

struct NativeSetQueueRequest {
    let revision: String
    let tracks: [NativeTrack]
    let currentIndex: Int
    let positionMs: Int64
    let autoplay: Bool
    let repeatMode: String
    let crossfadeMs: Int
    let volume: Float
    let transitionPlans: [[String: Any]]

    init(json: [String: Any]) throws {
        revision = NativePayload.string(json["revision"])
        tracks = try NativeTrack.parseTracks(json["tracks"])
        currentIndex = NativePayload.int(json["currentIndex"])
        positionMs = NativePayload.roundedMs(json["positionMs"])
        autoplay = NativePayload.bool(json["autoplay"], default: true)
        repeatMode = NativePayload.string(json["repeat"], default: "off")
        crossfadeMs = NativePayload.int(json["crossfadeMs"])
        volume = Float(NativePayload.number(json["volume"]) ?? 1)
        transitionPlans = try Self.parseTransitionPlans(json["transitionPlans"])
    }

    static func parseTransitionPlans(_ value: Any?) throws -> [[String: Any]] {
        guard let value, !(value is NSNull) else { return [] }
        guard let plans = value as? [Any] else { throw NativePayloadError.invalidArray("transitionPlans") }
        return try plans.map {
            guard let plan = $0 as? [String: Any] else { throw NativePayloadError.missingObject("transitionPlan") }
            return plan
        }
    }
}
