import Capacitor
import XCTest
@testable import App

/// Drives the plugin as Capacitor does: every method and listener call arrives on a background
/// queue and must answer on main. The coordinator runs on fakes; the requests, responses and
/// events come from the shared contract fixtures.
@MainActor
final class CrateNativePlaybackPluginTests: XCTestCase {
    private static let fixturesURL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .appendingPathComponent("src/lib/native-playback-contract.fixtures.json")

    /// Contract events iOS does not emit yet: mixing and EQ (phase 5).
    private static let eventsNotEmittedYet: Set<String> = [
        "mixStateChanged", "transitionStarted", "transitionProgress", "transitionEnded",
        "transitionCancelled", "eqChanged",
    ]

    private struct Resolution {
        var data: [String: Any]?
        var rejected = false
        var onMain = false
    }

    private var fixtures: [String: Any] = [:]
    private var directory: URL!
    private var decks: [FakeDeck] = []
    private var plugin: CrateNativePlaybackPlugin!
    private var clock: TestClock!
    private var scheduler: ManualScheduler!
    private var received: [(name: String, payload: [String: Any])] = []
    private var transport: FakeContinuationTransport!

    override func setUp() async throws {
        let data = try Data(contentsOf: Self.fixturesURL)
        fixtures = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("CrateNativePlaybackPluginTests-\(UUID().uuidString)", isDirectory: true)
        plugin = makePlugin()
    }

    override func tearDown() async throws {
        plugin.coordinator?.shutdown()
        plugin = nil
        try? FileManager.default.removeItem(at: directory)
    }

    // MARK: - Methods

    func testThePluginExposesEveryContractMethodPlusTheOutputPicker() throws {
        let methods = try contractMethods()

        XCTAssertEqual(plugin.jsName, "CrateNativePlayback")
        let names = plugin.pluginMethods.compactMap(\.name)
        XCTAssertEqual(Set(names), Set(methods.keys))
        for name in names {
            XCTAssertTrue(plugin.responds(to: NSSelectorFromString("\(name):")), name)
        }
    }

    func testEveryFixtureRequestResolvesOnTheMainThreadWithTheContractShape() async throws {
        let methods = try contractMethods()
        let names = ["setQueue"] + methods.keys.filter { $0 != "setQueue" }.sorted()

        for name in names {
            let method = try XCTUnwrap(methods[name] as? [String: Any])
            let requests = try XCTUnwrap(method["requests"] as? [[String: Any]])
            for request in requests {
                let result = await invoke(name, request)
                XCTAssertTrue(result.onMain, "\(name) answered off the main thread")
                XCTAssertFalse(result.rejected, "\(name) rejected \(request)")
                guard let expected = method["response"] as? [String: Any] else { continue }
                let keys = Set(try XCTUnwrap(result.data, name).keys)
                if name == "getAppendedTracks" {
                    XCTAssertTrue(keys.isSubset(of: expected.keys), name)
                    XCTAssertTrue(keys.isSuperset(of: ["revision", "tracks"]), name)
                } else {
                    XCTAssertEqual(keys, Set(expected.keys), name)
                }
            }
        }
    }

    func testCapabilitiesReportOnlyWhatTheIosEngineSupports() async throws {
        let result = await invoke("getCapabilities")
        let expectedKeys = try XCTUnwrap((fixtures["methods"] as? [String: Any])?["getCapabilities"] as? [String: Any])["response"]
        let payload = try XCTUnwrap(result.data)

        XCTAssertEqual(Set(payload.keys), Set(try XCTUnwrap(expectedKeys as? [String: Any]).keys))
        XCTAssertEqual(payload["platform"] as? String, "ios")
        XCTAssertEqual(payload["contractVersion"] as? Int, fixtures["contractVersion"] as? Int)
        XCTAssertEqual(payload["crossfade"] as? Bool, true)
        XCTAssertEqual(payload["eq"] as? Bool, true)
        XCTAssertEqual(payload["streamCache"] as? Bool, true)
        XCTAssertEqual(payload["beatmatch"] as? Bool, true)
        XCTAssertEqual(payload["bassHandoff"] as? Bool, true)
        XCTAssertEqual(payload["nativePlayReporting"] as? Bool, false)
    }

    func testTransitionPlansAreAcceptedForTheCurrentRevisionOnlyAndContinuationKeepsNoState() async throws {
        _ = await invoke("setQueue", try request("setQueue"))

        let plans = await invoke("setTransitionPlans", try request("setTransitionPlans"))
        XCTAssertEqual(plans.data?["accepted"] as? Bool, true)
        let plan = try XCTUnwrap(plugin.coordinator?.queue.transitionPlan(from: "track-1", to: "track-2"))
        XCTAssertEqual(plan.mode, .beatmatch, "the engine beatmatches since phase 6")
        XCTAssertNil(plan.fallbackReason)
        var stale = try request("setTransitionPlans")
        stale["revision"] = "queue-rev-0"
        let rejected = await invoke("setTransitionPlans", stale)
        XCTAssertEqual(rejected.data?["accepted"] as? Bool, false)
        let invalidPlans = await invoke("setTransitionPlans", ["revision": "queue-rev-1", "transitionPlans": [1]])
        XCTAssertTrue(invalidPlans.rejected)

        let continuation = await invoke("setContinuation", try request("setContinuation", 1))
        XCTAssertFalse(continuation.rejected)
        let appended = await invoke("getAppendedTracks", try request("getAppendedTracks"))
        XCTAssertEqual(appended.data?["revision"] as? String, "queue-rev-1")
        XCTAssertEqual((appended.data?["tracks"] as? [Any])?.count, 0)
    }

    func testSetEqStoresTheStateWithoutClaimingItIsApplied() async throws {
        let result = await invoke("setEq", try request("setEq"))

        XCTAssertEqual(result.data?["eqEnabled"] as? Bool, true)
        XCTAssertEqual(plugin.coordinator?.eqGains, [2, 1.5, 1, 0.5, 0, 0, -0.5, -1, -1.5, -2])
        XCTAssertEqual(plugin.coordinator?.eqRampMs, 80)

        let invalid = await invoke("setEq", ["enabled": true, "gains": ["loud"]])
        XCTAssertTrue(invalid.rejected)
    }

    func testInvalidQueuePayloadsAreRejectedOnTheMainThread() async {
        let queue = await invoke("setQueue", ["revision": "r", "tracks": "nope"])
        XCTAssertTrue(queue.rejected)
        XCTAssertTrue(queue.onMain)

        let append = await invoke("appendTracks", ["revision": "r", "tracks": [1]])
        XCTAssertTrue(append.rejected)

        let insert = await invoke("insertTrack", ["revision": "r", "index": 0])
        XCTAssertTrue(insert.rejected)
    }

    func testMethodsRejectOnTheMainThreadWhenTheEngineCouldNotStart() async {
        plugin = CrateNativePlaybackPlugin(makeCoordinator: { throw CocoaError(.fileNoSuchFile) })
        plugin.eventListeners = NSMutableDictionary()
        plugin.startCoordinator()

        let state = await invoke("getState")
        XCTAssertTrue(state.rejected)
        XCTAssertTrue(state.onMain)
        let capabilities = await invoke("getCapabilities")
        XCTAssertEqual(capabilities.data?["platform"] as? String, "ios")
    }

    func testAnEngineThatCouldNotStartIsRetriedOnTheNextCallAndAnnouncesReady() async throws {
        var failures = 1
        let working = makePlugin(start: false)
        plugin = CrateNativePlaybackPlugin(makeCoordinator: { [unowned working] in
            if failures > 0 {
                failures -= 1
                throw CocoaError(.fileReadNoPermission)
            }
            return try XCTUnwrap(working.startCoordinator())
        })
        plugin.eventListeners = NSMutableDictionary()
        XCTAssertNil(plugin.startCoordinator(), "protected data is not available yet")
        await listen("ready")

        let state = await invoke("getState")

        XCTAssertFalse(state.rejected)
        XCTAssertEqual(state.data?["playbackState"] as? String, "idle")
        XCTAssertNotNil(plugin.coordinator)
        XCTAssertEqual(received.filter { $0.name == "ready" }.count, 1)
    }

    func testProtectedDataBecomingAvailableStartsAnEngineThatFailed() async throws {
        var failures = 1
        let working = makePlugin(start: false)
        plugin = CrateNativePlaybackPlugin(makeCoordinator: { [unowned working] in
            if failures > 0 {
                failures -= 1
                throw CocoaError(.fileReadNoPermission)
            }
            return try XCTUnwrap(working.startCoordinator())
        })
        plugin.eventListeners = NSMutableDictionary()
        plugin.load()
        await drainMainQueue()
        XCTAssertNil(plugin.coordinator)

        NotificationCenter.default.post(name: UIApplication.protectedDataDidBecomeAvailableNotification, object: nil)
        await drainMainQueue()

        XCTAssertNotNil(plugin.coordinator)
    }

    func testTheOutputPickerResolvesWithoutAHostView() async {
        let result = await invoke("showOutputPicker", ["accessibilityLabel": "label"])

        XCTAssertTrue(result.onMain)
        XCTAssertEqual(result.data?["shown"] as? Bool, false)
        XCTAssertNil(result.data?["reason"])
    }

    func testTheCurrentRouteDescribesTheSessionOutputOnTheMainThread() async throws {
        let result = await invoke("getCurrentRoute")

        XCTAssertTrue(result.onMain)
        let route = try XCTUnwrap(result.data?["route"] as? [String: Any])
        XCTAssertEqual(Set(route.keys), ["id", "name", "type", "platform"])
        XCTAssertEqual(route["platform"] as? String, "ios")
    }

    // MARK: - Events

    func testEventsReachOnlyTheNamesJsListensToAndTheRestWaitForDrain() async throws {
        await listen("stateChanged")

        _ = await invoke("setQueue", try request("setQueue"))

        XCTAssertTrue(received.contains { $0.name == "stateChanged" })
        XCTAssertFalse(received.contains { $0.name == "bufferingChanged" })
        let drained = await invoke("drainEvents")
        let names = (drained.data?["events"] as? [[String: Any]])?.compactMap { $0["event"] as? String } ?? []
        XCTAssertTrue(names.contains("bufferingChanged"))
        XCTAssertFalse(names.contains("stateChanged"))

        let replayed = received.count
        await listen("bufferingChanged")
        XCTAssertEqual(received.count, replayed, "a late listener gets no replay")
    }

    func testEmittedEventsMatchTheContractFixtures() async throws {
        let events = try XCTUnwrap(fixtures["events"] as? [String: Any])
        plugin = makePlugin(start: false)
        for name in events.keys { await listen(name) }
        plugin.startCoordinator()

        _ = await invoke("setQueue", try request("setQueue"))
        try XCTUnwrap(decks.first { $0.track?.id == "track-1" }).becomeReady()
        _ = await invoke("setCrossfadeMs", try request("setCrossfadeMs"))
        _ = await invoke("next")
        let second = try XCTUnwrap(decks.first { $0.track?.id == "track-2" })
        second.becomeReady()
        second.fail(NativeDeckFailure(error: URLError(.badServerResponse), streamError: nil))
        _ = await invoke("setQueue", try queueRequest(count: 4))
        let fourth = try XCTUnwrap(decks.last { $0.track?.id == "q1" })
        fourth.becomeReady()
        _ = await invoke("setContinuation", ["token": "crv_expired", "apiBase": "https://api.example", "expiresAtMs": 1, "refill": true])
        _ = await invoke("jumpTo", ["index": 3, "autoplay": true])
        let last = try XCTUnwrap(decks.last { $0.track?.id == "q4" })
        last.becomeReady()
        last.positionMs = 1000
        scheduler.advance(byMs: 1000)
        last.end()

        let emitted = Set(received.map(\.name))
        XCTAssertEqual(
            emitted.union(Self.eventsNotEmittedYet).union(["resumeAuthorizationRequired"]),
            Set(events.keys)
        )
        for event in received {
            let expected = try XCTUnwrap(events[event.name] as? [String: Any], event.name)
            XCTAssertTrue(Set(event.payload.keys).isSubset(of: expected.keys), "\(event.name): \(event.payload.keys)")
            XCTAssertTrue(
                Set(expected.keys).subtracting(["httpStatus", "mixState"]).isSubset(of: event.payload.keys),
                "\(event.name) misses contract keys"
            )
        }
    }

    func testARestoredQueueAsksJsForAuthorizationOnceItListens() async throws {
        _ = await invoke("setQueue", try request("setQueue"))
        _ = await invoke("pause")
        plugin.coordinator?.shutdown()

        plugin = makePlugin()
        received.removeAll()
        let state = await invoke("getState")
        XCTAssertEqual(state.data?["revision"] as? String, "queue-rev-1")
        XCTAssertEqual(state.data?["playbackState"] as? String, "idle")

        await listen("resumeAuthorizationRequired")
        await listen("resumeAuthorizationRequired")

        let requests = received.filter { $0.name == "resumeAuthorizationRequired" }
        XCTAssertEqual(requests.count, 1, "only the first listener triggers the request")
        let expected = try XCTUnwrap((fixtures["events"] as? [String: Any])?["resumeAuthorizationRequired"] as? [String: Any])
        XCTAssertEqual(Set(try XCTUnwrap(requests.first).payload.keys), Set(expected.keys))
        XCTAssertEqual(requests.first?.payload["index"] as? Int, 0)
        XCTAssertEqual(requests.first?.payload["playWhenReady"] as? Bool, false)
    }

    func testRemovingEveryListenerSendsEventsBackToTheBuffer() async throws {
        await listen("stateChanged")
        let removed = expectation(description: "removeAllListeners resolves")
        let call = CAPPluginCall(callbackId: "remove", methodName: "removeAllListeners", options: [:], success: { _, _ in
            removed.fulfill()
        }, error: { _ in })!
        nonisolated(unsafe) let plugin = self.plugin!
        DispatchQueue.global().async { plugin.removeAllListeners(call) }
        await fulfillment(of: [removed], timeout: 5)
        received.removeAll()

        _ = await invoke("setQueue", try request("setQueue"))

        XCTAssertTrue(received.isEmpty)
        let drained = await invoke("drainEvents")
        XCTAssertFalse((drained.data?["events"] as? [Any] ?? []).isEmpty)
    }

    // MARK: - Continuation

    func testSetContinuationRefillsInTheBackgroundAndGetAppendedTracksReturnsTheAdditions() async throws {
        _ = await invoke("setQueue", try queueRequest(count: 4))
        try XCTUnwrap(decks.last { $0.track?.id == "q1" }).becomeReady()
        transport.respond(200, [
            "status": "ok",
            "sessionId": "session-1",
            "batchIndex": 2,
            "tracks": [["id": "n1", "entityUid": "uid-n1", "url": "/api/tracks/by-entity/uid-n1/stream", "source": ["type": "radio"]]],
        ])

        _ = await invoke("setContinuation", try request("setContinuation", 1))
        XCTAssertNotNil(plugin.coordinator?.continuationConfig)
        XCTAssertTrue(transport.sent.isEmpty)
        NotificationCenter.default.post(name: UIApplication.didEnterBackgroundNotification, object: nil)
        await drainMainQueue()
        await plugin.coordinator?.continuationTask?.value
        await drainMainQueue()

        XCTAssertEqual(transport.sent.first?.token, "fixture-continuation-token")
        let appended = await invoke("getAppendedTracks", ["revision": "queue-rev-2", "afterSequence": 0])
        XCTAssertEqual((appended.data?["tracks"] as? [[String: Any]])?.compactMap { $0["id"] as? String }, ["n1"])
        XCTAssertEqual(appended.data?["continuationSessionId"] as? String, "session-1")
        let none = await invoke("getAppendedTracks", ["revision": "queue-rev-2", "afterSequence": 1])
        XCTAssertEqual((none.data?["tracks"] as? [Any])?.count, 0)

        NotificationCenter.default.post(name: UIApplication.willEnterForegroundNotification, object: nil)
        await drainMainQueue()
        XCTAssertEqual(plugin.coordinator?.appInForeground, true)
        _ = await invoke("setContinuation", try request("setContinuation", 0))
        XCTAssertNil(plugin.coordinator?.continuationConfig)
    }

    // MARK: - Helpers

    private func makePlugin(start: Bool = true) -> CrateNativePlaybackPlugin {
        let transport = FakeContinuationTransport()
        self.transport = transport
        let clock = TestClock()
        let scheduler = ManualScheduler(clock: clock)
        self.clock = clock
        self.scheduler = scheduler
        let checkpointURL = directory.appendingPathComponent("checkpoint.json")
        let logURL = directory.appendingPathComponent("events.jsonl")
        let plugin = CrateNativePlaybackPlugin(makeCoordinator: { [unowned self] in
            NativePlaybackCoordinator(
                deckFactory: { [unowned self] in
                    let deck = FakeDeck()
                    self.decks.append(deck)
                    return deck
                },
                checkpointStore: PlaybackCheckpointStore(fileURL: checkpointURL),
                durableLog: NativeDurableEventLog(fileURL: logURL, maxEntries: 100),
                audioSession: AudioSessionCoordinator(session: FakeAudioSession(), notificationCenter: NotificationCenter()),
                nowPlaying: NowPlayingController(
                    infoCenter: FakeInfoCenter(),
                    commands: FakeRemoteCommands(),
                    artworkLoader: FakeArtworkLoader()
                ),
                networkMonitor: FakeNetworkMonitor(),
                clock: clock,
                scheduler: scheduler,
                continuationTransport: transport
            )
        })
        plugin.eventListeners = NSMutableDictionary()
        if start { plugin.startCoordinator() }
        return plugin
    }

    private func invoke(_ name: String, _ options: [String: Any] = [:]) async -> Resolution {
        let resolved = expectation(description: "\(name) answers")
        var resolution = Resolution()
        let call = CAPPluginCall(
            callbackId: name,
            methodName: name,
            options: options,
            success: { result, _ in
                resolution.data = result?.data as? [String: Any] ?? [:]
                resolution.onMain = Thread.isMainThread
                resolved.fulfill()
            },
            error: { _ in
                resolution.rejected = true
                resolution.onMain = Thread.isMainThread
                resolved.fulfill()
            }
        )!
        nonisolated(unsafe) let plugin = self.plugin!
        let selector = NSSelectorFromString("\(name):")
        DispatchQueue.global().async { _ = plugin.perform(selector, with: call) }
        await fulfillment(of: [resolved], timeout: 5)
        return resolution
    }

    private func listen(_ eventName: String) async {
        let call = CAPPluginCall(
            callbackId: "listener-\(eventName)-\(UUID().uuidString)",
            methodName: "addListener",
            options: ["eventName": eventName],
            success: { [unowned self] result, _ in
                MainActor.assumeIsolated {
                    self.received.append((eventName, result?.data as? [String: Any] ?? [:]))
                }
            },
            error: { _ in }
        )!
        nonisolated(unsafe) let plugin = self.plugin!
        // Wait for the bridge-queue call to return before draining the main queue it hops to;
        // on a slow runner the global queue may not have run yet after two drains.
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            DispatchQueue.global().async {
                plugin.addListener(call)
                done.resume()
            }
        }
        await drainMainQueue()
        await drainMainQueue()
        XCTAssertTrue(call.keepAlive)
    }

    /// The shared methods plus the iOS-only ones (`iosMethods`).
    private func contractMethods() throws -> [String: Any] {
        let shared = try XCTUnwrap(fixtures["methods"] as? [String: Any])
        let iosOnly = try XCTUnwrap(fixtures["iosMethods"] as? [String: Any])
        return shared.merging(iosOnly) { current, _ in current }
    }

    private func request(_ name: String, _ index: Int = 0) throws -> [String: Any] {
        let methods = try XCTUnwrap(fixtures["methods"] as? [String: Any])
        let method = try XCTUnwrap(methods[name] as? [String: Any], "missing fixture \(name)")
        let requests = try XCTUnwrap(method["requests"] as? [Any])
        return try XCTUnwrap(requests[index] as? [String: Any])
    }

    private func queueRequest(count: Int) throws -> [String: Any] {
        var json = try request("setQueue")
        json["revision"] = "queue-rev-2"
        json["transitionPlans"] = []
        json["tracks"] = (1...count).map { number -> [String: Any] in
            ["id": "q\(number)", "url": "https://api.example/api/tracks/\(number)/stream", "title": "Q\(number)", "durationMs": 180_000]
        }
        return json
    }
}
