import XCTest
@testable import App

/// Parses the shared JS↔native contract fixtures (`src/lib/native-playback-contract.fixtures.json`)
/// with the Swift parsers and encoders, so iOS reads and emits what JS and Android do.
@MainActor
final class NativePlaybackContractFixturesTests: XCTestCase {
    private static let fixturesURL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .appendingPathComponent("src/lib/native-playback-contract.fixtures.json")

    private var fixtures: [String: Any] = [:]
    private var directory: URL!

    override func setUp() async throws {
        let data = try Data(contentsOf: Self.fixturesURL)
        fixtures = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativePlaybackContractFixturesTests-\(UUID().uuidString)", isDirectory: true)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: directory)
    }

    func testSetQueueRequestsParseWithTheQueueParser() throws {
        let request = try NativeSetQueueRequest(json: self.request("setQueue"))

        XCTAssertEqual(request.revision, "queue-rev-1")
        XCTAssertEqual(request.tracks.count, 2)
        let first = request.tracks[0]
        XCTAssertEqual(first.id, "track-1")
        XCTAssertEqual(first.entityUid, "uid-track-1")
        XCTAssertEqual(first.url, "https://api.example/api/tracks/1/stream")
        XCTAssertEqual(first.authorization, "Bearer fixture-token")
        XCTAssertEqual(first.artworkAuthorization, "Bearer fixture-token")
        XCTAssertEqual(first.album, "Album")
        XCTAssertEqual(first.durationMs, 180_000)
        XCTAssertEqual(first.eqGains, [1, 0.5, 0, 0, 0, 0, 0, 0, -0.5, -1])
        let offline = request.tracks[1]
        XCTAssertEqual(offline.url, "file:///data/offline/track-2.flac")
        XCTAssertEqual(offline.entityUid, "")
        XCTAssertNil(offline.eqGains)

        XCTAssertEqual(request.currentIndex, 0)
        XCTAssertEqual(request.positionMs, 1500)
        XCTAssertTrue(request.autoplay)
        XCTAssertEqual(request.repeatMode, "off")
        XCTAssertEqual(request.crossfadeMs, 6000)
        XCTAssertEqual(request.volume, 0.8, accuracy: 0.0001)
        XCTAssertEqual(request.transitionPlans.count, 1)
        XCTAssertEqual(request.transitionPlans[0]["outgoingTrackId"] as? String, "track-1")
    }

    func testTransitionPlanFixturesParseIntoPlansThisEngineCanPlay() throws {
        let setQueue = try NativeSetQueueRequest(json: request("setQueue"))
        let queued = NativeTransitionPlan.resolve(setQueue.transitionPlans, tracks: setQueue.tracks, fallbackDurationMs: Int64(setQueue.crossfadeMs))
        XCTAssertEqual(queued.count, 1)
        XCTAssertEqual(queued[0].mode, .adaptive)
        XCTAssertEqual(queued[0].durationMs, 6000)
        XCTAssertEqual(queued[0].outgoingCueMs, 170_000)
        XCTAssertEqual(queued[0].incomingGainDb, -1.5)
        XCTAssertNil(queued[0].fallbackReason)

        let replacement = try request("setTransitionPlans")
        let plans = NativeTransitionPlan.resolve(
            try NativeSetQueueRequest.parseTransitionPlans(replacement["transitionPlans"]),
            tracks: setQueue.tracks,
            fallbackDurationMs: 0
        )
        XCTAssertEqual(plans.count, 1)
        XCTAssertEqual(plans[0].mode, .adaptive, "beatmatch plays as a crossfade until phase 6")
        XCTAssertEqual(plans[0].fallbackReason, NativeTransitionPlan.beatmatchUnsupportedReason)
        XCTAssertEqual(plans[0].incomingTempoRatio, 1)
        XCTAssertFalse(plans[0].hasBassHandoff)
        XCTAssertEqual(plans[0].incomingCueMs, 1200)

        var state = NativeQueueState()
        state.replace(revision: setQueue.revision, tracks: setQueue.tracks)
        XCTAssertTrue(state.replaceTransitionPlans(revision: NativePayload.string(replacement["revision"]), plans))
        XCTAssertFalse(state.replaceTransitionPlans(revision: "queue-rev-0", plans))
    }

    func testTheMixStateFixtureMatchesTheEncodedState() throws {
        let events = try XCTUnwrap(fixtures["events"] as? [String: Any])
        let expected = try XCTUnwrap((events["mixStateChanged"] as? [String: Any])?["mixState"] as? [String: Any])
        let state = NativeMixState.mixing(
            revision: "queue-rev-1",
            executionId: 7,
            plan: NativeTransitionPlan.safeFallback(outgoingTrackId: "track-1", incomingTrackId: "track-2", durationMs: 6000, reason: nil)
        )

        XCTAssertEqual(NSDictionary(dictionary: state.json), NSDictionary(dictionary: expected))
    }

    func testQueueEditsParseAndAreValidatedAgainstTheQueueRevision() throws {
        let setQueue = try NativeSetQueueRequest(json: request("setQueue"))
        var state = NativeQueueState()
        state.replace(revision: setQueue.revision, tracks: setQueue.tracks)

        let append = try request("appendTracks")
        let appended = try NativeTrack.parseTracks(append["tracks"])
        XCTAssertEqual(appended.first?.id, "track-3")
        XCTAssertTrue(state.append(revision: NativePayload.string(append["revision"]), appended))

        let insert = try request("insertTrack")
        let inserted = try NativeTrack(json: insert["track"])
        XCTAssertEqual(inserted.id, "track-4")
        XCTAssertEqual(
            state.insert(revision: NativePayload.string(insert["revision"]), at: NativePayload.int(insert["index"]), inserted),
            1
        )

        let remove = try request("removeTrack")
        XCTAssertTrue(state.remove(revision: NativePayload.string(remove["revision"]), at: NativePayload.int(remove["index"], default: -1)))

        let reorder = try request("reorderTrack")
        XCTAssertTrue(
            state.reorder(
                revision: NativePayload.string(reorder["revision"]),
                from: NativePayload.int(reorder["fromIndex"], default: -1),
                to: NativePayload.int(reorder["toIndex"], default: -1)
            )
        )
        XCTAssertEqual(state.tracks.map(\.id), ["track-1", "track-3", "track-2"])

        XCTAssertFalse(state.append(revision: "queue-rev-0", appended))
        XCTAssertEqual(NativePayload.int64(try request("getAppendedTracks")["afterSequence"]), 2)
    }

    func testQueueEntriesAndCheckpointTracksMatchTheGetQueueShape() throws {
        let response = try XCTUnwrap(method("getQueue")["response"] as? [String: Any])
        let expected = try XCTUnwrap(response["tracks"] as? [[String: Any]])

        for entry in expected {
            let track = try NativeTrack(json: entry)
            XCTAssertEqual(NSDictionary(dictionary: track.queueEntry), NSDictionary(dictionary: entry))

            let restored = NativeTrack(checkpoint: track.safeCheckpointTrack)
            XCTAssertEqual(NSDictionary(dictionary: restored.queueEntry), NSDictionary(dictionary: entry))
        }
    }

    func testCheckpointsFromSetQueueTracksKeepNoCredentials() throws {
        let setQueue = try NativeSetQueueRequest(json: request("setQueue"))
        let checkpoint = PlaybackCheckpointStore.Checkpoint(
            revision: setQueue.revision,
            tracks: setQueue.tracks.map(\.safeCheckpointTrack),
            index: setQueue.currentIndex,
            positionMs: setQueue.positionMs,
            repeatMode: setQueue.repeatMode,
            playWhenReady: setQueue.autoplay
        )

        let data = PlaybackCheckpointStore.serialize(checkpoint)
        let serialized = try XCTUnwrap(String(data: data, encoding: .utf8))

        XCTAssertFalse(serialized.contains("fixture-token"))
        XCTAssertFalse(serialized.contains("/stream"))
        XCTAssertFalse(serialized.contains("file://"))
        let restored = PlaybackCheckpointStore.deserialize(data)
        XCTAssertEqual(restored, checkpoint)
        XCTAssertEqual(restored.tracks.map(\.id), ["track-1", "track-2"])
        XCTAssertEqual(restored.tracks[0].artwork, "https://api.example/api/albums/1/cover")
    }

    func testDurableEventsReplayTheFixtureEnvelopesAndAckDrainsThem() throws {
        let log = NativeDurableEventLog(fileURL: directory.appendingPathComponent("events.jsonl"), maxEntries: 10)
        let response = try XCTUnwrap(method("getDurableEvents")["response"] as? [String: Any])
        let expected = try XCTUnwrap(response["events"] as? [[String: Any]])

        for envelope in expected {
            log.append(try XCTUnwrap(envelope["event"] as? String), payload: try XCTUnwrap(envelope["payload"] as? [String: Any]))
        }

        let replayed = NativeDurableEventLog(fileURL: directory.appendingPathComponent("events.jsonl"), maxEntries: 10)
        XCTAssertEqual(replayed.pendingEvents.map { NSDictionary(dictionary: $0) }, expected.map { NSDictionary(dictionary: $0) })

        let sequence = NativeDurableEventLog.acknowledgedSequence(in: try request("ackEvents"))
        XCTAssertEqual(sequence, 44)
        replayed.acknowledge(through: sequence)
        XCTAssertEqual(replayed.count, 0)
    }

    func testEveryDurableEventFixtureIsAcceptedAsIs() throws {
        let events = try XCTUnwrap(fixtures["events"] as? [String: Any])
        let log = NativeDurableEventLog(fileURL: directory.appendingPathComponent("events.jsonl"), maxEntries: 10)

        for (name, value) in events {
            log.append(name, payload: try XCTUnwrap(value as? [String: Any]))
        }

        let durable = events.keys.filter(NativeDurableEventLog.isDurable).sorted()
        XCTAssertEqual(durable, ["playEventCheckpoint", "trackChanged"])
        let pending = log.pendingEvents
        XCTAssertEqual(pending.count, durable.count)
        for envelope in pending {
            XCTAssertEqual(Set(envelope.keys), ["event", "payload"])
            let name = try XCTUnwrap(envelope["event"] as? String)
            let payload = try XCTUnwrap(envelope["payload"] as? [String: Any])
            XCTAssertEqual(NSDictionary(dictionary: payload), NSDictionary(dictionary: try XCTUnwrap(events[name] as? [String: Any])))
        }
    }

    private func method(_ name: String) throws -> [String: Any] {
        let methods = try XCTUnwrap(fixtures["methods"] as? [String: Any])
        return try XCTUnwrap(methods[name] as? [String: Any], "missing fixture \(name)")
    }

    private func request(_ name: String, _ index: Int = 0) throws -> [String: Any] {
        let requests = try XCTUnwrap(method(name)["requests"] as? [Any])
        return try XCTUnwrap(requests[index] as? [String: Any])
    }
}
