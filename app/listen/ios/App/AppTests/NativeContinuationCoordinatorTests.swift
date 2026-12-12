import AVFoundation
import XCTest
@testable import App

@MainActor
final class FakeContinuationTransport: NativeContinuationTransport {
    struct Sent {
        let url: URL
        let token: String
        let body: [String: Any]
    }

    private(set) var sent: [Sent] = []
    var responses: [NativeContinuationResponse] = []

    func post(_ url: URL, bearerToken: String, body: Data) async throws -> NativeContinuationResponse {
        let json = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] ?? [:]
        sent.append(Sent(url: url, token: bearerToken, body: json))
        guard !responses.isEmpty else { throw URLError(.notConnectedToInternet) }
        return responses.removeFirst()
    }

    func respond(_ status: Int, _ json: [String: Any] = [:]) {
        responses.append(NativeContinuationResponse(status: status, body: try! JSONSerialization.data(withJSONObject: json)))
    }
}

/// The coordinator side of the continuation: the background refill, `getAppendedTracks`,
/// `continuationAuthorizationRequired` and the ended wait, plus the cases of Android's
/// `NativeContinuationServiceContractTest` that apply without Media3 (audio focus and stopping
/// the service have no iOS counterpart).
@MainActor
final class NativeContinuationCoordinatorTests: XCTestCase {
    private static let fixturesURL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .appendingPathComponent("src/lib/native-playback-contract.fixtures.json")

    private var directory: URL!
    private var decks: [FakeDeck] = []
    private var clock: TestClock!
    private var scheduler: ManualScheduler!
    private var session: FakeAudioSession!
    private var transport: FakeContinuationTransport!
    private var events: [(name: String, payload: [String: Any])] = []
    private var coordinator: NativePlaybackCoordinator!

    private var checkpointURL: URL { directory.appendingPathComponent("checkpoint.json") }
    private var logURL: URL { directory.appendingPathComponent("events.jsonl") }

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativeContinuationCoordinatorTests-\(UUID().uuidString)", isDirectory: true)
        clock = TestClock()
        scheduler = ManualScheduler(clock: clock)
        transport = FakeContinuationTransport()
        session = FakeAudioSession()
        coordinator = NativePlaybackCoordinator(
            deckFactory: { [unowned self] in
                let deck = FakeDeck()
                self.decks.append(deck)
                return deck
            },
            checkpointStore: PlaybackCheckpointStore(fileURL: checkpointURL),
            durableLog: NativeDurableEventLog(fileURL: logURL, maxEntries: 100),
            audioSession: AudioSessionCoordinator(session: session, notificationCenter: NotificationCenter()),
            nowPlaying: NowPlayingController(infoCenter: FakeInfoCenter(), commands: FakeRemoteCommands(), artworkLoader: FakeArtworkLoader()),
            networkMonitor: FakeNetworkMonitor(),
            clock: clock,
            scheduler: scheduler,
            continuationTransport: transport,
            streamCredentials: NativeStreamCredentials(nowWallMs: { [clock] in clock!.wallMs })
        )
        coordinator.setEventSink { [unowned self] name, payload in
            self.events.append((name, payload))
            return true
        }
    }

    override func tearDown() async throws {
        coordinator?.shutdown()
        try? FileManager.default.removeItem(at: directory)
    }

    // MARK: - Refill

    func testRefillsInTheBackgroundOnlyAndRecordsTheAppendedTracks() async throws {
        try playQueue(count: 4)
        transport.respond(200, continuationResponse(["n1", "n2"], batchIndex: 2))

        coordinator.setContinuation(config())
        await settle()
        XCTAssertTrue(transport.sent.isEmpty, "the foreground continuation is JS's")

        coordinator.setAppInForeground(false)
        await settle()

        let request = try XCTUnwrap(transport.sent.first)
        XCTAssertEqual(request.url.absoluteString, "https://api.example/api/playback/continuation")
        XCTAssertEqual(request.token, "crv_continuation")
        XCTAssertEqual(request.body["afterTrackEntityUid"] as? String, "uid-4")
        XCTAssertEqual(request.body["batchIndex"] as? Int, 2)
        XCTAssertEqual(coordinator.queue.tracks.map(\.id), ["t1", "t2", "t3", "t4", "n1", "n2"])

        let appended = coordinator.appendedTracks(revision: "queue-rev-1", afterSequence: 1)
        XCTAssertEqual(appended["revision"] as? String, "queue-rev-1")
        XCTAssertEqual((appended["tracks"] as? [[String: Any]])?.map { $0["id"] as? String }, ["n2"])
        XCTAssertEqual(appended["continuationSessionId"] as? String, "session-1")
        XCTAssertEqual(appended["continuationBatchIndex"] as? Int, 3)
        XCTAssertEqual(coordinator.queueSnapshot()["appendedSequence"] as? Int64, 2)
        let entry = try XCTUnwrap((appended["tracks"] as? [[String: Any]])?.first)
        XCTAssertEqual(Set(entry.keys), ["sequence", "id", "entityUid", "durationMs", "source"])
        XCTAssertEqual((coordinator.appendedTracks(revision: "other", afterSequence: 0)["tracks"] as? [Any])?.count, 0)
    }

    func testAppendedTracksStreamWithTheSessionBearerAndThenTheContinuationToken() async throws {
        let session = Self.sessionBearer(expiresAtMs: clock.wallMs + 10 * 60_000)
        try playQueue(count: 4, authorization: session)
        transport.respond(200, continuationResponse(["n1"]))
        coordinator.setContinuation(config())
        coordinator.setAppInForeground(false)
        await settle()
        let appended = try XCTUnwrap(coordinator.queue.track(at: 4))
        XCTAssertEqual(appended.authorization, "", "the queue keeps no credential")
        let url = try XCTUnwrap(URL(string: appended.url))

        XCTAssertEqual(coordinator.streamCredentials.authorization(for: url, fallback: appended.authorization), session)
        clock.wallMs += 9 * 60_000 + 30_000
        XCTAssertEqual(
            coordinator.streamCredentials.authorization(for: url, fallback: appended.authorization),
            "Bearer crv_continuation",
            "resolved again for each request, not once at load"
        )
        let foreign = try XCTUnwrap(URL(string: "https://elsewhere.example/stream"))
        XCTAssertEqual(coordinator.streamCredentials.authorization(for: foreign, fallback: ""), "")

        coordinator.setQueue(request(count: 1, revision: "queue-rev-2", authorization: ""))
        XCTAssertEqual(coordinator.streamCredentials.authorization(for: url, fallback: ""), "", "a new queue drops the old credentials")

        let checkpoint = try String(contentsOf: checkpointURL, encoding: .utf8)
        let log = try String(contentsOf: logURL, encoding: .utf8)
        for text in [checkpoint, log, String(describing: coordinator.streamCredentials)] {
            XCTAssertFalse(text.contains("crv_continuation"))
            XCTAssertFalse(text.contains(session))
        }
    }

    func testARefusedTokenAsksJsOnceAndStopsRefilling() async throws {
        try playQueue(count: 4)
        transport.respond(401)
        coordinator.setContinuation(config())
        coordinator.setAppInForeground(false)
        await settle()

        XCTAssertEqual(eventNames.filter { $0 == "continuationAuthorizationRequired" }.count, 1)
        XCTAssertEqual(events.last { $0.name == "continuationAuthorizationRequired" }?.payload["revision"] as? String, "queue-rev-1")
        XCTAssertNil(coordinator.continuationConfig)
        coordinator.jumpTo(1, autoplay: true)
        scheduler.advance(byMs: 600_000)
        await settle()
        XCTAssertEqual(transport.sent.count, 1)
    }

    func testAnExpiredRefillTokenAsksJsWithoutARequest() async throws {
        try playQueue(count: 4)
        coordinator.setAppInForeground(false)
        coordinator.setContinuation(config(expiresAtMs: clock.wallMs - 1))
        await settle()

        XCTAssertTrue(transport.sent.isEmpty)
        XCTAssertEqual(eventNames.filter { $0 == "continuationAuthorizationRequired" }.count, 1)
    }

    func testAFailedRefillRetriesAfterTheBackoff() async throws {
        try playQueue(count: 4)
        transport.respond(503)
        coordinator.setContinuation(config())
        coordinator.setAppInForeground(false)
        await settle()
        XCTAssertEqual(transport.sent.count, 1)

        transport.respond(200, continuationResponse(["n1"]))
        scheduler.advance(byMs: 9_999)
        await settle()
        XCTAssertEqual(transport.sent.count, 1)
        scheduler.advance(byMs: 1)
        await settle()
        XCTAssertEqual(transport.sent.count, 2)
        XCTAssertEqual(coordinator.queue.count, 5)
    }

    func testAnExhaustedSourceStopsRefilling() async throws {
        try playQueue(count: 4)
        transport.respond(200, ["status": "exhausted", "tracks": [Any](), "plans": [Any]()])
        coordinator.setContinuation(config())
        coordinator.setAppInForeground(false)
        await settle()

        XCTAssertTrue(coordinator.refillPolicy.isTerminal)
        coordinator.jumpTo(1, autoplay: true)
        await settle()
        XCTAssertEqual(transport.sent.count, 1)
    }

    func testAResultForAReplacedQueueIsDropped() async throws {
        try playQueue(count: 4)
        transport.respond(200, continuationResponse(["n1"]))
        coordinator.setContinuation(config())
        coordinator.setAppInForeground(false)
        coordinator.setQueue(request(count: 2, revision: "queue-rev-2"))
        await settle()

        XCTAssertEqual(coordinator.queue.tracks.map(\.id), ["t1", "t2"])
        XCTAssertNil(coordinator.continuationConfig, "a new queue waits for its own configuration")
    }

    func testARefillThatReturnsAfterTheAppCameBackIsDropped() async throws {
        try playQueue(count: 4)
        transport.respond(200, continuationResponse(["n1"]))
        coordinator.setContinuation(config())
        coordinator.setAppInForeground(false)
        coordinator.setAppInForeground(true)
        await settle()

        XCTAssertEqual(transport.sent.count, 1)
        XCTAssertEqual(coordinator.queue.count, 4, "JS continues the queue in the foreground")
    }

    func testANearQueueEndEventAccompaniesTheTrackChangeIntoTheTail() throws {
        try playQueue(count: 5)
        coordinator.jumpTo(2, autoplay: true)

        let near = try XCTUnwrap(events.last { $0.name == "nearQueueEnd" })
        XCTAssertEqual(near.payload["remainingTracks"] as? Int, 2)
    }

    // MARK: - Ended wait

    func testAnEndedQueueWaitsForTheRefillAndResumesOnTheFirstAppendedTrack() async throws {
        try playQueue(count: 1)
        coordinator.setAppInForeground(false)
        transport.respond(503)
        coordinator.setContinuation(config())
        await settle()

        try XCTUnwrap(decks.last { $0.track?.id == "t1" }).end()
        XCTAssertEqual(coordinator.playbackState, "ended")
        XCTAssertFalse(coordinator.isPlaying)
        XCTAssertTrue(coordinator.playWhenReady)
        XCTAssertTrue(eventNames.contains("queueEnded"))

        transport.respond(200, continuationResponse(["n1"]))
        scheduler.advance(byMs: 10_000)
        await settle()

        XCTAssertEqual(coordinator.currentIndex, 1)
        XCTAssertEqual(coordinator.currentTrack?.id, "n1")
        XCTAssertEqual(decks.last { $0.track?.id == "n1" }?.wantsPlay, true)
        XCTAssertEqual(events.last { $0.name == "trackChanged" }?.payload["reason"] as? String, "seek")
    }

    func testAnEndedQueueGivesUpItsPlayIntentAfterSixtySeconds() async throws {
        try playQueue(count: 1)
        coordinator.setAppInForeground(false)
        coordinator.setContinuation(config())
        await settle()

        try XCTUnwrap(decks.last { $0.track?.id == "t1" }).end()
        scheduler.advance(byMs: 59_999)
        XCTAssertTrue(coordinator.playWhenReady)
        scheduler.advance(byMs: 1)
        XCTAssertFalse(coordinator.playWhenReady)
        XCTAssertTrue(coordinator.refillPolicy.endedDeadlineExpired(nowMs: clock.uptimeMs))
    }

    func testResumingAnEndedQueueByHandEndsItsRefillWait() async throws {
        try playQueue(count: 2)
        coordinator.jumpTo(1, autoplay: true)
        coordinator.setAppInForeground(false)
        transport.respond(503)
        coordinator.setContinuation(config())
        await settle()
        let last = try XCTUnwrap(decks.last { $0.track?.id == "t2" })
        last.becomeReady()
        last.end()

        coordinator.previous()
        scheduler.advance(byMs: 61_000)
        await settle()
        XCTAssertTrue(coordinator.playWhenReady)
        XCTAssertFalse(coordinator.refillPolicy.endedDeadlineExpired(nowMs: clock.uptimeMs))

        transport.respond(200, continuationResponse(["n1"]))
        scheduler.advance(byMs: 60_000)
        await settle()
        XCTAssertEqual(coordinator.queue.count, 3, "the refill keeps going after the manual resume")
    }

    func testRepeatWhileWaitingAtTheEndPlaysAgainInsteadOfFakingPlayback() async throws {
        try playQueue(count: 1)
        coordinator.setAppInForeground(false)
        transport.respond(503)
        coordinator.setContinuation(config())
        await settle()
        let deck = try XCTUnwrap(decks.last { $0.track?.id == "t1" })
        deck.end()
        XCTAssertTrue(coordinator.playWhenReady)

        coordinator.setRepeat("all")

        XCTAssertFalse(coordinator.isPlaying, "nothing sounds until the track reloads")
        XCTAssertEqual(coordinator.playbackState, "buffering")
        let reloaded = try XCTUnwrap(decks.last { $0.track?.id == "t1" })
        XCTAssertEqual(reloaded.loads.last, "t1@0")
        reloaded.becomeReady()
        XCTAssertTrue(coordinator.isPlaying)
    }

    func testRepeatAfterAStoppedEndWaitsPaused() throws {
        try playQueue(count: 1)
        try XCTUnwrap(decks.last { $0.track?.id == "t1" }).end()

        coordinator.setRepeat("all")

        XCTAssertFalse(coordinator.isPlaying)
        XCTAssertEqual(coordinator.playbackState, "paused")
    }

    func testAnEndedQueueWithoutContinuationStopsAsBefore() throws {
        try playQueue(count: 1)
        try XCTUnwrap(decks.last { $0.track?.id == "t1" }).end()

        XCTAssertFalse(coordinator.playWhenReady)
        XCTAssertEqual(coordinator.playbackState, "ended")
        XCTAssertTrue(eventNames.contains("queueEnded"))
    }

    // MARK: - NativeContinuationServiceContractTest

    func testSameConfigurationKeepsExhaustionAcrossForegroundAndReconfiguration() async throws {
        try playQueue(count: 4)
        transport.respond(200, ["status": "exhausted", "tracks": [Any](), "plans": [Any]()])
        coordinator.setContinuation(config(sessionId: "session"))
        coordinator.setAppInForeground(false)
        await settle()
        XCTAssertTrue(coordinator.refillPolicy.isTerminal)

        coordinator.setAppInForeground(true)
        coordinator.setContinuation(config(sessionId: "session"))

        XCTAssertTrue(coordinator.refillPolicy.isTerminal)
    }

    func testSameConfigurationKeepsBackoffAndInvalidatesOldWork() async throws {
        try playQueue(count: 4)
        coordinator.setContinuation(config(sessionId: "session"))
        coordinator.setAppInForeground(false)
        await settle()
        let generation = coordinator.refillPolicy.generation
        scheduler.advance(byMs: 5_000)

        coordinator.setAppInForeground(true)
        coordinator.setContinuation(config(sessionId: "session"))

        XCTAssertEqual(coordinator.refillPolicy.retryDelayMs(nowMs: clock.uptimeMs), 5_000)
        XCTAssertFalse(coordinator.refillPolicy.acceptsResult(generation))
    }

    func testSameConfigurationDoesNotRestartTheEndedDeadline() throws {
        try playQueue(count: 1)
        coordinator.setContinuation(config(sessionId: "session"))
        try XCTUnwrap(decks.last { $0.track?.id == "t1" }).end()
        scheduler.advance(byMs: 45_000)

        coordinator.setAppInForeground(true)
        coordinator.setContinuation(config(sessionId: "session"))

        XCTAssertEqual(coordinator.refillPolicy.remainingEndedWaitMs(nowMs: clock.uptimeMs), 15_000)
    }

    func testSameConfigurationKeepsTheBackgroundRetryScheduled() async throws {
        try playQueue(count: 4)
        coordinator.setAppInForeground(false)
        coordinator.setContinuation(config(sessionId: "session"))
        await settle()
        XCTAssertEqual(transport.sent.count, 1)

        transport.respond(200, continuationResponse(["n1"], sessionId: "session"))
        coordinator.setContinuation(config(sessionId: "session"))
        scheduler.advance(byMs: 10_000)
        await settle()

        XCTAssertEqual(transport.sent.count, 2)
    }

    func testChangedTokenSessionOrAuthoritativeCursorStartsAFreshPolicy() async throws {
        try playQueue(count: 1)
        coordinator.setContinuation(config(sessionId: "session"))
        try XCTUnwrap(decks.last { $0.track?.id == "t1" }).end()
        for next in [
            config(token: "new-token", sessionId: "session"),
            config(token: "new-token", sessionId: "new-session"),
            config(token: "new-token", sessionId: "new-session", authoritative: true),
        ] {
            transport.respond(200, ["status": "exhausted", "tracks": [Any](), "plans": [Any]()])
            coordinator.setAppInForeground(false)
            await settle()
            XCTAssertTrue(coordinator.refillPolicy.isTerminal)
            coordinator.setAppInForeground(true)
            scheduler.advance(byMs: 1_000)
            coordinator.play()

            coordinator.setContinuation(next)

            XCTAssertFalse(coordinator.refillPolicy.isTerminal)
            XCTAssertEqual(coordinator.refillPolicy.remainingEndedWaitMs(nowMs: clock.uptimeMs), 60_000)
        }
    }

    func testClearingConfigurationSettlesEndedPlayback() throws {
        try playQueue(count: 1)
        coordinator.setContinuation(config())
        try XCTUnwrap(decks.last { $0.track?.id == "t1" }).end()
        XCTAssertTrue(coordinator.playWhenReady)

        coordinator.setContinuation(nil)

        XCTAssertFalse(coordinator.playWhenReady)
        XCTAssertTrue(coordinator.ownsSession)
    }

    // MARK: - Contract fixtures

    func testSetContinuationFixturesParseAndGetAppendedTracksMatchesItsShape() async throws {
        let data = try Data(contentsOf: Self.fixturesURL)
        let fixtures = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let methods = try XCTUnwrap(fixtures["methods"] as? [String: Any])
        let setContinuation = try XCTUnwrap(methods["setContinuation"] as? [String: Any])
        let requests = try XCTUnwrap(setContinuation["requests"] as? [[String: Any]])
        XCTAssertNil(NativeContinuationConfig.fromJSON(requests[0]))
        let full = try XCTUnwrap(NativeContinuationConfig.fromJSON(requests[1]))
        XCTAssertEqual(full.apiBase, "https://api.example")
        XCTAssertEqual(full.expiresAtMs, 1_765_003_600_000)
        XCTAssertEqual(full.plannerVersion, "smart-mix-v3")
        XCTAssertEqual(full.sessionId, "session-1")
        XCTAssertEqual(full.batchIndex, 2)
        XCTAssertTrue(full.refill && full.authoritativeCursor && full.allowBassHandoff)

        let appendedFixture = try XCTUnwrap((methods["getAppendedTracks"] as? [String: Any])?["response"] as? [String: Any])
        try playQueue(count: 4)
        transport.respond(200, continuationResponse(["n1"], sessionId: "session-1"))
        coordinator.setContinuation(config(sessionId: "session-1"))
        coordinator.setAppInForeground(false)
        await settle()
        let appended = coordinator.appendedTracks(revision: "queue-rev-1", afterSequence: 0)
        XCTAssertEqual(Set(appended.keys), Set(appendedFixture.keys))
        let fixtureTrack = try XCTUnwrap((appendedFixture["tracks"] as? [[String: Any]])?.first)
        let track = try XCTUnwrap((appended["tracks"] as? [[String: Any]])?.first)
        XCTAssertEqual(Set(track.keys), Set(fixtureTrack.keys))
    }

    // MARK: - Helpers

    private var eventNames: [String] { events.map(\.name) }

    private func settle() async {
        for _ in 0..<3 {
            await coordinator.continuationTask?.value
            await Task.yield()
        }
    }

    private func playQueue(count: Int, authorization: String = "Bearer secret") throws {
        coordinator.setQueue(request(count: count, authorization: authorization))
        let active = try XCTUnwrap(decks.last { $0.track?.id == "t1" })
        active.becomeReady()
    }

    private func config(
        token: String = "crv_continuation",
        sessionId: String = "session-1",
        expiresAtMs: Int64? = nil,
        authoritative: Bool = false
    ) -> NativeContinuationConfig {
        NativeContinuationConfig(
            apiBase: "https://api.example/",
            token: token,
            expiresAtMs: expiresAtMs ?? clock.wallMs + 3_600_000,
            source: "radio",
            delivery: "balanced",
            refill: true,
            sessionId: sessionId,
            batchIndex: 2,
            authoritativeCursor: authoritative
        )
    }

    private func continuationResponse(_ ids: [String], batchIndex: Int = 2, sessionId: String = "session-1") -> [String: Any] {
        [
            "status": "ok",
            "sessionId": sessionId,
            "batchIndex": batchIndex,
            "plans": [Any](),
            "tracks": ids.map { id -> [String: Any] in
                [
                    "id": id,
                    "entityUid": "uid-\(id)",
                    "url": "/api/tracks/by-entity/uid-\(id)/stream",
                    "title": id,
                    "durationMs": 180_000,
                    "source": ["type": "radio", "sessionId": sessionId],
                ]
            },
        ]
    }

    private func request(count: Int, revision: String = "queue-rev-1", authorization: String = "Bearer secret") -> NativeSetQueueRequest {
        try! NativeSetQueueRequest(json: [
            "revision": revision,
            "tracks": (1...count).map { number -> [String: Any] in
                [
                    "id": "t\(number)",
                    "entityUid": "uid-\(number)",
                    "url": "https://api.example/api/tracks/\(number)/stream",
                    "authorization": authorization,
                    "title": "Track \(number)",
                    "durationMs": 180_000,
                ]
            },
            "currentIndex": 0,
            "autoplay": true,
            "repeat": "off",
        ])
    }

    private static func sessionBearer(expiresAtMs: Int64) -> String {
        func encode(_ text: String) -> String {
            Data(text.utf8).base64EncodedString()
                .replacingOccurrences(of: "+", with: "-")
                .replacingOccurrences(of: "/", with: "_")
                .replacingOccurrences(of: "=", with: "")
        }
        return "Bearer \(encode(#"{"alg":"HS256"}"#)).\(encode(#"{"exp":\#(expiresAtMs / 1000)}"#)).signature"
    }
}
