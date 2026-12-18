import Foundation

/// What `setContinuation` configures, as Android's `NativeContinuationClient.Config`. The `crv_`
/// token lives only in memory: it is never persisted, logged or described.
struct NativeContinuationConfig: Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    let apiBase: String
    let token: String
    let expiresAtMs: Int64
    let source: String
    let preferredDurationMs: Int64
    let allowBeatmatch: Bool
    let allowBassHandoff: Bool
    let allowLongBeatmatch: Bool
    let delivery: String
    let refill: Bool
    let authoritativeCursor: Bool
    let sessionId: String
    let batchIndex: Int
    let plannerVersion: String

    init(
        apiBase: String,
        token: String,
        expiresAtMs: Int64,
        source: String = "manual",
        preferredDurationMs: Int64 = 0,
        allowBeatmatch: Bool = false,
        allowBassHandoff: Bool = false,
        allowLongBeatmatch: Bool = false,
        delivery: String = "",
        refill: Bool = false,
        sessionId: String = "",
        batchIndex: Int = 0,
        authoritativeCursor: Bool = false,
        plannerVersion: String? = nil
    ) {
        self.apiBase = Self.trimTrailingSlash(apiBase)
        self.token = token
        self.expiresAtMs = expiresAtMs
        self.source = source.isEmpty ? "manual" : source
        self.preferredDurationMs = max(0, preferredDurationMs)
        self.allowBeatmatch = allowBeatmatch
        self.allowBassHandoff = allowBeatmatch && allowBassHandoff
        self.allowLongBeatmatch = allowBeatmatch && allowLongBeatmatch
        self.delivery = delivery.isEmpty ? "original" : delivery
        self.refill = refill
        self.sessionId = sessionId
        self.batchIndex = max(0, batchIndex)
        self.authoritativeCursor = authoritativeCursor
        self.plannerVersion = NativeContinuationClient.supportedPlanner(plannerVersion)
    }

    /// The configuration in a `setContinuation` payload, or nil when it clears it (no token).
    static func fromJSON(_ json: [String: Any]) -> NativeContinuationConfig? {
        let token = NativePayload.string(json["token"])
        guard !token.isEmpty else { return nil }
        return NativeContinuationConfig(
            apiBase: NativePayload.string(json["apiBase"]),
            token: token,
            expiresAtMs: NativePayload.int64(json["expiresAtMs"]),
            source: NativePayload.string(json["source"], default: "manual"),
            preferredDurationMs: NativePayload.int64(json["preferredDurationMs"]),
            allowBeatmatch: NativePayload.bool(json["allowBeatmatch"], default: false),
            allowBassHandoff: NativePayload.bool(json["allowBassHandoff"], default: false),
            allowLongBeatmatch: NativePayload.bool(json["allowLongBeatmatch"], default: false),
            delivery: NativePayload.string(json["delivery"]),
            refill: NativePayload.bool(json["refill"], default: false),
            sessionId: NativePayload.string(json["sessionId"]),
            batchIndex: NativePayload.int(json["batchIndex"]),
            authoritativeCursor: NativePayload.bool(json["authoritativeCursor"], default: false),
            plannerVersion: json["plannerVersion"] as? String
        )
    }

    func nextBatchIndex(previousSessionId: String, previousBatchIndex: Int) -> Int {
        !authoritativeCursor && sessionId == previousSessionId ? max(previousBatchIndex, batchIndex) : batchIndex
    }

    func isUsable(nowWallMs: Int64) -> Bool {
        !apiBase.isEmpty && !token.isEmpty && nowWallMs < expiresAtMs
    }

    var description: String { "NativeContinuationConfig(source: \(source), refill: \(refill))" }
    var debugDescription: String { description }
    var customMirror: Mirror { Mirror(self, children: ["source": source, "refill": refill]) }

    private static func trimTrailingSlash(_ value: String) -> String {
        var trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        while trimmed.hasSuffix("/") { trimmed.removeLast() }
        return trimmed
    }
}

struct NativeContinuationResponse: Sendable {
    let status: Int
    let body: Data
}

protocol NativeContinuationTransport: Sendable {
    func post(_ url: URL, bearerToken: String, body: Data) async throws -> NativeContinuationResponse
}

enum NativeContinuationOutcome: Equatable, Sendable {
    case planned
    case unauthorized
    case failed
}

struct NativeContinuation {
    let outcome: NativeContinuationOutcome
    var tracks: [NativeTrack] = []
    var sources: [[String: Any]] = []
    var plans: [[String: Any]] = []
    var exhausted = false
    var sessionId = ""
    var batchIndex = -1
    var status = "ok"

    static func failed(_ outcome: NativeContinuationOutcome) -> NativeContinuation {
        NativeContinuation(outcome: outcome)
    }
}

struct NativeContinuationPlans {
    let outcome: NativeContinuationOutcome
    let plans: [[String: Any]]
}

/// Asks the server to continue a queue (`/api/playback/continuation`) and to plan its edges
/// (`/api/playback/transition-plans`), as Android's `NativeContinuationClient`.
@MainActor
struct NativeContinuationClient {
    nonisolated static let defaultPlannerVersion = "smart-mix-v2"
    nonisolated static let plannerV3 = "smart-mix-v3"
    nonisolated static let plansPath = "/api/playback/transition-plans"
    nonisolated static let continuationPath = "/api/playback/continuation"
    nonisolated static let maxRecentEntityUids = 200

    let transport: NativeContinuationTransport

    nonisolated static func supportedPlanner(_ requested: String?) -> String {
        requested == plannerV3 ? plannerV3 : defaultPlannerVersion
    }

    func fetchPlans(_ config: NativeContinuationConfig, tracks: [NativeTrack], fromIndex: Int, edgeCount: Int) async -> NativeContinuationPlans {
        let body = Self.requestBody(config, tracks: tracks, fromIndex: fromIndex, edgeCount: edgeCount)
        if (body["edges"] as? [Any])?.isEmpty ?? true {
            return NativeContinuationPlans(outcome: .planned, plans: [])
        }
        guard
            let url = URL(string: config.apiBase + Self.plansPath),
            let data = try? JSONSerialization.data(withJSONObject: body),
            let response = try? await transport.post(url, bearerToken: config.token, body: data)
        else { return NativeContinuationPlans(outcome: .failed, plans: []) }
        if response.status == 401 || response.status == 403 {
            return NativeContinuationPlans(outcome: .unauthorized, plans: [])
        }
        guard response.status == 200, let json = Self.object(response.body) else {
            return NativeContinuationPlans(outcome: .failed, plans: [])
        }
        return NativeContinuationPlans(
            outcome: .planned,
            plans: Self.parsePlans(json, plannerVersion: config.plannerVersion, tracks: tracks, fromIndex: fromIndex, edgeCount: edgeCount)
        )
    }

    func fetchContinuation(_ config: NativeContinuationConfig, queue: [NativeTrack], limit: Int, batchIndex: Int? = nil) async -> NativeContinuation {
        let batchIndex = batchIndex ?? config.batchIndex
        let body = Self.continuationBody(config, queue: queue, limit: limit, batchIndex: batchIndex)
        guard
            let url = URL(string: config.apiBase + Self.continuationPath),
            let data = try? JSONSerialization.data(withJSONObject: body),
            let response = try? await transport.post(url, bearerToken: config.token, body: data)
        else { return .failed(.failed) }
        if response.status == 401 || response.status == 403 { return .failed(.unauthorized) }
        guard response.status == 200, let json = Self.object(response.body) else { return .failed(.failed) }
        let result = Self.parseContinuation(json, config: config, queue: queue)
        let otherBatch = result.batchIndex >= 0 && result.batchIndex != batchIndex
            && !(result.status == "retryable_empty" && result.tracks.isEmpty)
        let otherSession = !result.sessionId.isEmpty && !config.sessionId.isEmpty && result.sessionId != config.sessionId
        return otherBatch || otherSession ? .failed(.failed) : result
    }

    nonisolated static func continuationBody(_ config: NativeContinuationConfig, queue: [NativeTrack], limit: Int, batchIndex: Int? = nil) -> [String: Any] {
        var recent: [String] = []
        var after = ""
        for track in queue.reversed() where !track.entityUid.isEmpty {
            if after.isEmpty { after = track.entityUid }
            if recent.count >= maxRecentEntityUids { break }
            recent.append(track.entityUid)
        }
        var body: [String: Any] = [
            "plannerVersion": config.plannerVersion,
            "recentEntityUids": recent,
            "limit": limit,
            "delivery": config.delivery,
            "context": edgeContext(config),
        ]
        if !after.isEmpty { body["afterTrackEntityUid"] = after }
        if !config.sessionId.isEmpty { body["batchIndex"] = batchIndex ?? config.batchIndex }
        return body
    }

    nonisolated static func parseContinuation(_ response: [String: Any], config: NativeContinuationConfig, queue: [NativeTrack]) -> NativeContinuation {
        let status = NativePayload.string(response["status"], default: "ok")
        if status == "auth_required" { return .failed(.unauthorized) }
        guard ["ok", "retryable_empty", "exhausted"].contains(status) else { return .failed(.failed) }
        var known = Set(queue.map(\.entityUid).filter { !$0.isEmpty })
        var result = NativeContinuation(outcome: .planned)
        for case let raw as [String: Any] in response["tracks"] as? [Any] ?? [] {
            let url = NativePayload.string(raw["url"])
            let entityUid = NativePayload.string(raw["entityUid"])
            guard !url.isEmpty, !entityUid.isEmpty, known.insert(entityUid).inserted else { continue }
            result.tracks.append(NativeTrack(
                id: NativePayload.string(raw["id"]),
                entityUid: entityUid,
                url: url.hasPrefix("/") ? config.apiBase + url : url,
                title: NativePayload.string(raw["title"], default: "Unknown"),
                artist: NativePayload.string(raw["artist"]),
                album: NativePayload.string(raw["album"]),
                artwork: absoluteArtwork(config.apiBase, NativePayload.string(raw["artwork"])),
                durationMs: NativePayload.int64(raw["durationMs"])
            ))
            result.sources.append(raw["source"] as? [String: Any] ?? [:])
        }
        let extended = queue + result.tracks
        let fromIndex = max(0, queue.count - 1)
        result.plans = parsePlans(
            ["plannerVersion": config.plannerVersion, "plans": response["plans"] as? [Any] ?? []],
            plannerVersion: config.plannerVersion,
            tracks: extended,
            fromIndex: fromIndex,
            edgeCount: extended.count - 1 - fromIndex
        )
        result.exhausted = NativePayload.bool(response["exhausted"], default: false) || status == "exhausted"
        result.sessionId = NativePayload.string(response["sessionId"], default: config.sessionId)
        result.batchIndex = NativePayload.int(response["batchIndex"], default: -1)
        result.status = status
        return result
    }

    /// Continuation tracks carry the album cover as an API path; it is made absolute on the server
    /// the stream comes from.
    nonisolated static func absoluteArtwork(_ apiBase: String, _ artwork: String) -> String {
        guard artwork.hasPrefix("/"), !artwork.hasPrefix("//") else { return "" }
        return apiBase + artwork
    }

    nonisolated static func requestBody(_ config: NativeContinuationConfig, tracks: [NativeTrack], fromIndex: Int, edgeCount: Int) -> [String: Any] {
        var edges: [[String: Any]] = []
        for index in edgeIndices(tracks: tracks, fromIndex: fromIndex, edgeCount: edgeCount) {
            let outgoing = tracks[index]
            let incoming = tracks[index + 1]
            guard !outgoing.entityUid.isEmpty, !incoming.entityUid.isEmpty else { continue }
            edges.append([
                "outgoingTrackEntityUid": outgoing.entityUid,
                "incomingTrackEntityUid": incoming.entityUid,
                "context": edgeContext(config),
            ])
        }
        return ["plannerVersion": config.plannerVersion, "edges": edges]
    }

    nonisolated static func parsePlans(_ response: [String: Any], plannerVersion: String, tracks: [NativeTrack], fromIndex: Int, edgeCount: Int) -> [[String: Any]] {
        guard NativePayload.string(response["plannerVersion"]) == plannerVersion else { return [] }
        let serverPlans = (response["plans"] as? [Any] ?? []).compactMap { $0 as? [String: Any] }
        var plans: [[String: Any]] = []
        for index in edgeIndices(tracks: tracks, fromIndex: fromIndex, edgeCount: edgeCount) {
            let outgoing = tracks[index]
            let incoming = tracks[index + 1]
            guard !outgoing.entityUid.isEmpty, !incoming.entityUid.isEmpty, var plan = serverPlans.first(where: {
                NativePayload.string($0["outgoingTrackEntityUid"]) == outgoing.entityUid
                    && NativePayload.string($0["incomingTrackEntityUid"]) == incoming.entityUid
            }) else { continue }
            plan["outgoingTrackId"] = outgoing.id
            plan["incomingTrackId"] = incoming.id
            plans.append(plan)
        }
        return plans
    }

    private nonisolated static func edgeIndices(tracks: [NativeTrack], fromIndex: Int, edgeCount: Int) -> [Int] {
        guard edgeCount > 0 else { return [] }
        var indices: [Int] = []
        for index in fromIndex..<(fromIndex + edgeCount) {
            if index < 0 || index + 1 >= tracks.count { break }
            indices.append(index)
        }
        return indices
    }

    private nonisolated static func edgeContext(_ config: NativeContinuationConfig) -> [String: Any] {
        var context: [String: Any] = [
            "source": config.source,
            "automatic": true,
            "offline": false,
            "preferredDurationMs": config.preferredDurationMs,
            "userCueProfile": "default",
            "allowBeatmatch": config.allowBeatmatch,
            "allowTempoAdjustment": config.allowBeatmatch,
        ]
        if config.allowBassHandoff { context["allowBassHandoff"] = true }
        if config.allowLongBeatmatch { context["allowLongBeatmatch"] = true }
        return context
    }

    private nonisolated static func object(_ data: Data) -> [String: Any]? {
        (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }
}

/// The continuation client's HTTP: an ephemeral session (no cache, cookies or credential
/// storage). The token goes only to a trusted origin (`NativeTrustedOrigin`), and follows a
/// redirect only within that origin.
final class URLSessionContinuationTransport: NSObject, NativeContinuationTransport, URLSessionTaskDelegate, @unchecked Sendable {
    static let requestTimeout: TimeInterval = 15

    private let allowLoopbackHttp: Bool
    private var session: URLSession!

    init(
        configuration: URLSessionConfiguration = .ephemeral,
        allowLoopbackHttp: Bool = NativeTrustedOrigin.allowsLoopbackHttp
    ) {
        self.allowLoopbackHttp = allowLoopbackHttp
        super.init()
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.timeoutIntervalForRequest = Self.requestTimeout
        session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    }

    deinit {
        session.invalidateAndCancel()
    }

    func post(_ url: URL, bearerToken: String, body: Data) async throws -> NativeContinuationResponse {
        var request = URLRequest(url: url, timeoutInterval: Self.requestTimeout)
        request.httpMethod = "POST"
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if NativeTrustedOrigin.isTrusted(url, allowLoopbackHttp: allowLoopbackHttp) {
            request.setValue("Bearer \(bearerToken)", forHTTPHeaderField: "Authorization")
        }
        let (data, response) = try await session.data(for: request)
        return NativeContinuationResponse(status: (response as? HTTPURLResponse)?.statusCode ?? 0, body: data)
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(Self.redirect(request, from: task.originalRequest, allowLoopbackHttp: allowLoopbackHttp))
    }

    /// A redirect whose original request is unknown is not followed.
    static func redirect(_ request: URLRequest, from original: URLRequest?, allowLoopbackHttp: Bool) -> URLRequest? {
        guard let original else { return nil }
        return NativeTrustedOrigin.redirect(request, from: original, allowLoopbackHttp: allowLoopbackHttp)
    }
}
