@testable import App
import XCTest

/// Answers every request of a test session from `handler` and records what was sent. A redirect
/// drops `Authorization`, as URLSession does, so only the transport's redirect rule restores it.
final class ContinuationStubProtocol: URLProtocol {
    struct Sent {
        let url: URL
        let authorization: String?
        let body: [String: Any]
    }

    nonisolated(unsafe) static var handler: ((URLRequest) throws -> (Int, Data, [String: String]))?
    nonisolated(unsafe) static var sent: [Sent] = []

    static func reset() {
        handler = nil
        sent = []
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let body = Self.bodyData(of: request).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        Self.sent.append(Sent(url: request.url!, authorization: request.value(forHTTPHeaderField: "Authorization"), body: body))
        do {
            guard let handler = Self.handler else { throw URLError(.notConnectedToInternet) }
            let (status, data, headers) = try handler(request)
            let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!
            if (300..<400).contains(status), let location = headers["Location"], let target = URL(string: location, relativeTo: request.url) {
                var next = URLRequest(url: target.absoluteURL)
                next.httpMethod = request.httpMethod
                next.httpBody = Self.bodyData(of: request)
                request.allHTTPHeaderFields?
                    .filter { $0.key.caseInsensitiveCompare("Authorization") != .orderedSame }
                    .forEach { next.setValue($0.value, forHTTPHeaderField: $0.key) }
                client?.urlProtocol(self, wasRedirectedTo: next, redirectResponse: response)
                return
            }
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}

    private static func bodyData(of request: URLRequest) -> Data? {
        if let body = request.httpBody { return body }
        guard let stream = request.httpBodyStream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let read = stream.read(&buffer, maxLength: buffer.count)
            if read <= 0 { break }
            data.append(buffer, count: read)
        }
        return data
    }
}

/// Port of Android's `NativeContinuationClientTest`, over the real URLSession transport with a
/// stub `URLProtocol`. `aDeviceConfigurationUsesTheDeviceTokenAndJsModes` has no iOS counterpart:
/// iOS has no device profile.
@MainActor
final class NativeContinuationClientTests: XCTestCase {
    private static let config = NativeContinuationConfig(
        apiBase: "https://api.example/",
        token: "crv_continuation",
        expiresAtMs: 2_000_000,
        source: "playlist",
        preferredDurationMs: 12_000
    )
    private static let refillConfig = NativeContinuationConfig(
        apiBase: "https://api.example",
        token: "crv_continuation",
        expiresAtMs: 2_000_000,
        source: "radio",
        preferredDurationMs: 12_000,
        delivery: "balanced",
        refill: true
    )

    private let tracks = [
        NativeContinuationClientTests.track("runtime-1", "uid-1"),
        NativeContinuationClientTests.track("runtime-2", "uid-2"),
        NativeContinuationClientTests.track("runtime-3", ""),
        NativeContinuationClientTests.track("runtime-4", "uid-4"),
        NativeContinuationClientTests.track("runtime-5", "uid-5"),
    ]
    private var client: NativeContinuationClient!

    override func setUp() async throws {
        ContinuationStubProtocol.reset()
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [ContinuationStubProtocol.self]
        client = NativeContinuationClient(transport: URLSessionContinuationTransport(configuration: configuration))
    }

    override func tearDown() async throws {
        ContinuationStubProtocol.reset()
    }

    private func respond(_ status: Int, _ json: Any? = nil, headers: [String: String] = [:]) {
        let data = json.flatMap { try? JSONSerialization.data(withJSONObject: $0) } ?? Data()
        ContinuationStubProtocol.handler = { _ in (status, data, headers) }
    }

    private func config(_ json: [String: Any]) -> NativeContinuationConfig {
        NativeContinuationConfig.fromJSON(json)!
    }

    private func edges(_ body: [String: Any]) -> [[String: Any]] {
        body["edges"] as? [[String: Any]] ?? []
    }

    private func context(_ config: NativeContinuationConfig) -> [String: Any] {
        edges(NativeContinuationClient.requestBody(config, tracks: tracks, fromIndex: 0, edgeCount: 4))[0]["context"] as! [String: Any]
    }

    private static let plan: [String: Any] = [
        "outgoingTrackEntityUid": "uid-4",
        "incomingTrackEntityUid": "uid-5",
        "plannerVersion": 2,
        "mode": "adaptive",
        "outgoingCueMs": 204_101,
    ]

    func testRequestsOnlyEdgesWithEntityUidsAndTheQueueContext() {
        let body = NativeContinuationClient.requestBody(Self.config, tracks: tracks, fromIndex: 0, edgeCount: 4)

        XCTAssertEqual(body["plannerVersion"] as? String, "smart-mix-v2")
        let edges = edges(body)
        XCTAssertEqual(edges.count, 2)
        XCTAssertEqual(edges[0]["outgoingTrackEntityUid"] as? String, "uid-1")
        XCTAssertEqual(edges[0]["incomingTrackEntityUid"] as? String, "uid-2")
        XCTAssertEqual(edges[1]["outgoingTrackEntityUid"] as? String, "uid-4")
        let context = edges[0]["context"] as! [String: Any]
        XCTAssertEqual(context["source"] as? String, "playlist")
        XCTAssertEqual(context["preferredDurationMs"] as? Int64, 12_000)
        XCTAssertEqual(context["allowBeatmatch"] as? Bool, false)
        XCTAssertNil(context["allowBassHandoff"])
        XCTAssertNil(context["allowLongBeatmatch"])
    }

    func testContinuationsAskForLongPhraseMixesOnlyWhenTheServerOffersThem() {
        XCTAssertEqual(context(config(["token": "crv_x", "allowBeatmatch": true, "allowLongBeatmatch": true]))["allowLongBeatmatch"] as? Bool, true)
        XCTAssertNil(context(config(["token": "crv_x", "allowBeatmatch": true]))["allowLongBeatmatch"])
        XCTAssertNil(context(config(["token": "crv_x", "allowBeatmatch": false, "allowLongBeatmatch": true]))["allowLongBeatmatch"])
    }

    func testMapsServerPlansBackToRuntimeTrackIds() async {
        respond(200, ["plannerVersion": "smart-mix-v2", "plans": [Self.plan]])

        let result = await client.fetchPlans(Self.config, tracks: tracks, fromIndex: 0, edgeCount: 4)

        XCTAssertEqual(ContinuationStubProtocol.sent.last?.url.absoluteString, "https://api.example/api/playback/transition-plans")
        XCTAssertEqual(ContinuationStubProtocol.sent.last?.authorization, "Bearer crv_continuation")
        XCTAssertEqual(result.outcome, .planned)
        XCTAssertEqual(result.plans.count, 1)
        XCTAssertEqual(result.plans[0]["outgoingTrackId"] as? String, "runtime-4")
        XCTAssertEqual(result.plans[0]["incomingTrackId"] as? String, "runtime-5")
        XCTAssertEqual(NativePayload.int64(result.plans[0]["outgoingCueMs"]), 204_101)
    }

    func testReportsUnauthorizedAndFailedRequests() async {
        respond(401)
        let unauthorized = await client.fetchPlans(Self.config, tracks: tracks, fromIndex: 0, edgeCount: 2)
        XCTAssertEqual(unauthorized.outcome, .unauthorized)
        respond(503)
        let failed = await client.fetchPlans(Self.config, tracks: tracks, fromIndex: 0, edgeCount: 2)
        XCTAssertEqual(failed.outcome, .failed)
        ContinuationStubProtocol.handler = { _ in throw URLError(.cannotConnectToHost) }
        let refused = await client.fetchPlans(Self.config, tracks: tracks, fromIndex: 0, edgeCount: 2)
        XCTAssertEqual(refused.outcome, .failed)
    }

    func testIgnoresAResponseFromAnotherPlannerVersion() {
        XCTAssertTrue(NativeContinuationClient.parsePlans(
            ["plannerVersion": "smart-mix-v1", "plans": [Any]()],
            plannerVersion: NativeContinuationClient.defaultPlannerVersion,
            tracks: tracks, fromIndex: 0, edgeCount: 4
        ).isEmpty)
    }

    func testRequestsTheConfiguredPlanner() {
        let v3 = config(["token": "crv_x", "plannerVersion": "smart-mix-v3"])
        XCTAssertEqual(NativeContinuationClient.requestBody(v3, tracks: tracks, fromIndex: 0, edgeCount: 4)["plannerVersion"] as? String, "smart-mix-v3")
        XCTAssertEqual(NativeContinuationClient.continuationBody(v3, queue: tracks, limit: 10)["plannerVersion"] as? String, "smart-mix-v3")
    }

    func testFallsBackToV2ForAMissingOrUnknownPlanner() {
        XCTAssertEqual(config(["token": "crv_x"]).plannerVersion, "smart-mix-v2")
        XCTAssertEqual(config(["token": "crv_x", "plannerVersion": "smart-mix-v9"]).plannerVersion, "smart-mix-v2")
        XCTAssertEqual(Self.config.plannerVersion, "smart-mix-v2")
        XCTAssertEqual(NativeContinuationClient.supportedPlanner("smart-mix-v3"), "smart-mix-v3")
        XCTAssertEqual(NativeContinuationClient.supportedPlanner(nil), "smart-mix-v2")
    }

    func testAcceptsOnlyTheResponseOfTheRequestedPlanner() {
        XCTAssertTrue(NativeContinuationClient.parsePlans(
            ["plannerVersion": "smart-mix-v2", "plans": [Self.plan]], plannerVersion: "smart-mix-v3",
            tracks: tracks, fromIndex: 0, edgeCount: 4
        ).isEmpty)
        XCTAssertEqual(NativeContinuationClient.parsePlans(
            ["plannerVersion": "smart-mix-v3", "plans": [Self.plan]], plannerVersion: "smart-mix-v3",
            tracks: tracks, fromIndex: 0, edgeCount: 4
        ).count, 1)
    }

    func testInstallsTheContinuationPlansOfTheConfiguredPlanner() {
        let v3 = config(["token": "crv_x", "apiBase": "https://api.example", "plannerVersion": "smart-mix-v3"])
        let continuation = NativeContinuationClient.parseContinuation([
            "tracks": [["id": "uid-6", "entityUid": "uid-6", "url": "/api/tracks/by-entity/uid-6/stream", "durationMs": 201_500]],
            "plans": [["outgoingTrackEntityUid": "uid-5", "incomingTrackEntityUid": "uid-6", "plannerVersion": 2, "outgoingCueMs": 170_000]],
        ], config: v3, queue: tracks)

        XCTAssertEqual(continuation.plans.count, 1)
    }

    func testReadsAnEpochExpiryThatDoesNotFitInAnInt() {
        let config = config([
            "token": "crv_x", "expiresAtMs": 1_792_356_133_889 as Int64, "apiBase": "http://localhost:8585/",
            "source": "playlist", "preferredDurationMs": 12_000, "allowBeatmatch": false,
        ])

        XCTAssertEqual(config.expiresAtMs, 1_792_356_133_889)
        XCTAssertEqual(config.apiBase, "http://localhost:8585")
        XCTAssertEqual(config.preferredDurationMs, 12_000)
        XCTAssertTrue(config.isUsable(nowWallMs: 1_792_313_242_000))
    }

    func testBassHandoffIsOnlyRequestedWithBeatmatch() {
        XCTAssertTrue(config(["token": "crv_x", "allowBeatmatch": true, "allowBassHandoff": true]).allowBassHandoff)
        XCTAssertFalse(config(["token": "crv_x", "allowBeatmatch": false, "allowBassHandoff": true]).allowBassHandoff)
    }

    func testAnEmptyTokenClearsTheConfiguration() {
        XCTAssertNil(NativeContinuationConfig.fromJSON(["token": ""]))
    }

    func testAsksToContinueAfterTheLastQueuedEntity() {
        let body = NativeContinuationClient.continuationBody(Self.refillConfig, queue: tracks, limit: 10)

        XCTAssertEqual(body["afterTrackEntityUid"] as? String, "uid-5")
        XCTAssertEqual(body["limit"] as? Int, 10)
        XCTAssertEqual(body["delivery"] as? String, "balanced")
        XCTAssertEqual(body["recentEntityUids"] as? [String], ["uid-5", "uid-4", "uid-2", "uid-1"])
        XCTAssertEqual((body["context"] as? [String: Any])?["source"] as? String, "radio")
    }

    func testBuildsNativeTracksAndJoinPlansFromAContinuation() {
        let continuation = NativeContinuationClient.parseContinuation([
            "tracks": [[
                "id": "uid-6", "entityUid": "uid-6",
                "url": "/api/tracks/by-entity/uid-6/stream?delivery=balanced",
                "title": "Six", "artist": "Band", "durationMs": 201_500,
                "source": ["entity_uid": "uid-6"],
            ]],
            "plans": [["outgoingTrackEntityUid": "uid-5", "incomingTrackEntityUid": "uid-6", "plannerVersion": 2, "outgoingCueMs": 170_000]],
            "exhausted": false,
        ], config: Self.refillConfig, queue: tracks)

        XCTAssertEqual(continuation.tracks.count, 1)
        let track = continuation.tracks[0]
        XCTAssertEqual(track.id, "uid-6")
        XCTAssertEqual(track.url, "https://api.example/api/tracks/by-entity/uid-6/stream?delivery=balanced")
        XCTAssertEqual(track.durationMs, 201_500)
        XCTAssertEqual(track.authorization, "")
        XCTAssertEqual(continuation.sources[0] as? [String: String], ["entity_uid": "uid-6"])
        XCTAssertEqual(continuation.plans.count, 1)
        XCTAssertEqual(continuation.plans[0]["outgoingTrackId"] as? String, "runtime-5")
        XCTAssertEqual(continuation.plans[0]["incomingTrackId"] as? String, "uid-6")
        XCTAssertFalse(continuation.exhausted)
    }

    func testReportsContinuationFailures() async {
        respond(401)
        let unauthorized = await client.fetchContinuation(Self.refillConfig, queue: tracks, limit: 10)
        XCTAssertEqual(unauthorized.outcome, .unauthorized)
        XCTAssertEqual(ContinuationStubProtocol.sent.last?.url.absoluteString, "https://api.example/api/playback/continuation")
        respond(500)
        let failed = await client.fetchContinuation(Self.refillConfig, queue: tracks, limit: 10)
        XCTAssertEqual(failed.outcome, .failed)
    }

    func testRetriesTheSameBatchIndexWithoutConsumingItOnAnHttpFailure() async {
        let config = config(["token": "crv_token", "apiBase": "https://api.example", "sessionId": "radio-1", "batchIndex": 4])
        respond(503)
        let failed = await client.fetchContinuation(config, queue: tracks, limit: 10, batchIndex: 4)
        XCTAssertEqual(failed.outcome, .failed)
        XCTAssertEqual(ContinuationStubProtocol.sent.last?.body["batchIndex"] as? Int, 4)

        respond(200, ["tracks": [Any](), "plans": [Any](), "status": "retryable_empty", "sessionId": "radio-1", "batchIndex": 4])
        let result = await client.fetchContinuation(config, queue: tracks, limit: 10, batchIndex: 4)
        XCTAssertEqual(ContinuationStubProtocol.sent.last?.body["batchIndex"] as? Int, 4)
        XCTAssertNil(ContinuationStubProtocol.sent.last?.body["revision"])
        XCTAssertEqual(result.outcome, .planned)
        XCTAssertEqual(result.batchIndex, 4)
        XCTAssertEqual(result.sessionId, "radio-1")
        XCTAssertFalse(result.exhausted)
    }

    func testRejectsAResponseForAnotherSessionOrBatch() async {
        let config = config(["token": "crv_token", "apiBase": "https://api.example", "sessionId": "radio-1", "batchIndex": 4])
        respond(200, ["tracks": [Any](), "plans": [Any](), "batchIndex": 3])
        let otherBatch = await client.fetchContinuation(config, queue: tracks, limit: 10, batchIndex: 4)
        XCTAssertEqual(otherBatch.outcome, .failed)
        respond(200, ["tracks": [Any](), "plans": [Any](), "batchIndex": 4, "sessionId": "radio-2"])
        let otherSession = await client.fetchContinuation(config, queue: tracks, limit: 10, batchIndex: 4)
        XCTAssertEqual(otherSession.outcome, .failed)
    }

    func testAcceptsTheServerCursorWhenHandoffRequestsAnOutOfOrderBatch() async {
        let config = config(["token": "crv_token", "apiBase": "https://api.example", "sessionId": "radio-1", "batchIndex": 4])
        respond(200, ["tracks": [Any](), "plans": [Any](), "status": "retryable_empty", "sessionId": "radio-1", "batchIndex": 2])
        let result = await client.fetchContinuation(config, queue: tracks, limit: 10, batchIndex: 4)
        XCTAssertEqual(result.outcome, .planned)
        XCTAssertEqual(result.batchIndex, 2)
    }

    func testUnderstandsExplicitExpiredAndAuthorizationStatuses() {
        let expired = NativeContinuationClient.parseContinuation(["status": "exhausted", "tracks": [Any](), "plans": [Any]()], config: Self.refillConfig, queue: tracks)
        XCTAssertTrue(expired.exhausted)
        let auth = NativeContinuationClient.parseContinuation(["status": "auth_required", "tracks": [Any](), "plans": [Any]()], config: Self.refillConfig, queue: tracks)
        XCTAssertEqual(auth.outcome, .unauthorized)
    }

    func testDeduplicatesAgainstTheActiveBufferAndWithinTheBatch() {
        let duplicate: [String: Any] = ["id": "uid-5", "entityUid": "uid-5", "url": "/stream/uid-5"]
        let fresh: [String: Any] = ["id": "uid-6", "entityUid": "uid-6", "url": "/stream/uid-6"]
        let result = NativeContinuationClient.parseContinuation(["tracks": [duplicate, fresh, fresh]], config: Self.refillConfig, queue: tracks)
        XCTAssertEqual(result.tracks.map(\.entityUid), ["uid-6"])
    }

    func testOnlyAnAuthoritativeServerCursorCanRewindTheNativeBatch() {
        let ordinary = config(["token": "crv_token", "sessionId": "session-1", "batchIndex": 6])
        XCTAssertEqual(ordinary.nextBatchIndex(previousSessionId: "session-1", previousBatchIndex: 10), 10)
        let authoritative = config(["token": "crv_token", "sessionId": "session-1", "batchIndex": 6, "authoritativeCursor": true])
        let next = authoritative.nextBatchIndex(previousSessionId: "session-1", previousBatchIndex: 10)
        XCTAssertEqual(next, 6)
        let body = NativeContinuationClient.continuationBody(authoritative, queue: tracks, limit: 10, batchIndex: next)
        XCTAssertEqual(body["batchIndex"] as? Int, 6)
        XCTAssertNil(body["authoritativeCursor"])
        XCTAssertEqual(ordinary.nextBatchIndex(previousSessionId: "another-session", previousBatchIndex: 10), 6)
    }

    func testRevisionRemovalDoesNotSendAnObsoleteNumericRevision() {
        let config = config(["token": "crv_token", "apiBase": "https://api.example", "sessionId": "session-1", "batchIndex": 4, "revision": 99])
        let body = NativeContinuationClient.continuationBody(config, queue: tracks, limit: 10, batchIndex: 4)
        XCTAssertEqual(body["batchIndex"] as? Int, 4)
        XCTAssertEqual(body["afterTrackEntityUid"] as? String, "uid-5")
        XCTAssertNil(body["revision"])
    }

    func testRevisionRemovalKeepsTheSameSessionMonotonicDespiteAnObsoleteExtra() {
        let ordinary = config(["token": "crv_token", "sessionId": "session-1", "batchIndex": 6, "revision": 99])
        XCTAssertEqual(ordinary.nextBatchIndex(previousSessionId: "session-1", previousBatchIndex: 10), 10)
        XCTAssertEqual(ordinary.nextBatchIndex(previousSessionId: "new-session", previousBatchIndex: 10), 6)
        let authoritative = config(["token": "crv_token", "sessionId": "session-1", "batchIndex": 6, "revision": 99, "authoritativeCursor": true])
        XCTAssertEqual(authoritative.nextBatchIndex(previousSessionId: "session-1", previousBatchIndex: 10), 6)
    }

    func testATokenIsUsableOnlyBeforeItExpires() {
        XCTAssertTrue(Self.config.isUsable(nowWallMs: 1_999_999))
        XCTAssertFalse(Self.config.isUsable(nowWallMs: 2_000_000))
        XCTAssertFalse(NativeContinuationConfig(apiBase: "", token: "crv_x", expiresAtMs: 2_000_000).isUsable(nowWallMs: 0))
    }

    func testContinuationTracksKeepTheirArtworkOnTheSameServer() {
        let result = NativeContinuationClient.parseContinuation([
            "status": "ok",
            "plans": [Any](),
            "tracks": [
                ["id": "n1", "entityUid": "uid-n1", "url": "/api/tracks/by-entity/uid-n1/stream", "artwork": "/api/albums/by-entity/a1/cover?size=512"],
                ["id": "n2", "entityUid": "uid-n2", "url": "/api/tracks/by-entity/uid-n2/stream", "artwork": "https://elsewhere.example/cover.jpg"],
            ],
        ], config: Self.config, queue: tracks)

        XCTAssertEqual(result.tracks[0].artwork, "https://api.example/api/albums/by-entity/a1/cover?size=512")
        XCTAssertEqual(result.tracks[1].artwork, "")
    }

    // MARK: - iOS transport

    func testTheTokenGoesOnlyToATrustedOrigin() async {
        respond(200, ["tracks": [Any](), "plans": [Any]()])
        let insecure = NativeContinuationConfig(apiBase: "http://api.example", token: "crv_secret", expiresAtMs: .max, refill: true)

        let result = await client.fetchContinuation(insecure, queue: tracks, limit: 10)

        XCTAssertEqual(result.outcome, .planned)
        XCTAssertEqual(ContinuationStubProtocol.sent.count, 1)
        XCTAssertNil(ContinuationStubProtocol.sent[0].authorization)
    }

    func testTheTokenFollowsARedirectOnlyWithinItsOrigin() async {
        ContinuationStubProtocol.handler = { request in
            switch request.url?.host {
            case "api.example" where request.url?.path == "/api/playback/continuation":
                return (307, Data(), ["Location": "https://api.example/api/playback/continuation-v2"])
            case "api.example":
                return (307, Data(), ["Location": "https://cdn.example/continuation"])
            default:
                return (200, Data(#"{"tracks":[],"plans":[]}"#.utf8), [:])
            }
        }

        _ = await client.fetchContinuation(Self.refillConfig, queue: tracks, limit: 10)

        XCTAssertEqual(ContinuationStubProtocol.sent.map(\.url.absoluteString), [
            "https://api.example/api/playback/continuation",
            "https://api.example/api/playback/continuation-v2",
            "https://cdn.example/continuation",
        ])
        XCTAssertEqual(ContinuationStubProtocol.sent.map(\.authorization), ["Bearer crv_continuation", "Bearer crv_continuation", nil])
    }

    func testARedirectWithoutItsOriginalRequestIsNotFollowed() {
        let next = URLRequest(url: URL(string: "https://api.example/next")!)
        XCTAssertNil(URLSessionContinuationTransport.redirect(next, from: nil, allowLoopbackHttp: false))
        var original = URLRequest(url: URL(string: "https://api.example/first")!)
        original.setValue("Bearer crv_x", forHTTPHeaderField: "Authorization")
        XCTAssertEqual(
            URLSessionContinuationTransport.redirect(next, from: original, allowLoopbackHttp: false)?.value(forHTTPHeaderField: "Authorization"),
            "Bearer crv_x"
        )
    }

    func testTheConfigurationNeverDescribesItsToken() {
        let config = config(["token": "crv_secret", "apiBase": "https://api.example"])
        XCTAssertFalse(String(describing: config).contains("crv_secret"))
        XCTAssertFalse(String(reflecting: config).contains("crv_secret"))
        var dumped = ""
        dump(config, to: &dumped)
        XCTAssertFalse(dumped.contains("crv_secret"))
    }

    private static func track(_ id: String, _ entityUid: String) -> NativeTrack {
        NativeTrack(id: id, entityUid: entityUid, url: "https://api.example/stream/\(id)", title: id, artist: "Artist", album: "Album", durationMs: 180_000)
    }
}
