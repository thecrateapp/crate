import XCTest
@testable import App

final class NativeQueueStateTests: XCTestCase {
    func testClampsIndexesAndRejectsStaleMutations() {
        var state = NativeQueueState()
        state.replace(revision: "revision-1", tracks: [track("first")])

        XCTAssertEqual(state.clampPlaybackIndex(-10), 0)
        XCTAssertEqual(state.clampPlaybackIndex(10), 0)
        XCTAssertFalse(state.append(revision: "stale-revision", [track("second")]))
        XCTAssertEqual(state.count, 1)
    }

    func testAppliesAppendInsertRemoveAndReorderAgainstCurrentRevision() {
        var state = NativeQueueState()
        state.replace(revision: "revision-1", tracks: [track("first")])

        XCTAssertTrue(state.append(revision: "revision-1", [track("second")]))
        XCTAssertEqual(state.insert(revision: "revision-1", at: 99, track("third")), 2)
        XCTAssertEqual(state.track(at: 2)?.id, "third")
        XCTAssertTrue(state.reorder(revision: "revision-1", from: 2, to: 0))
        XCTAssertEqual(state.track(at: 0)?.id, "third")
        XCTAssertTrue(state.remove(revision: "revision-1", at: 1))
        XCTAssertEqual(state.count, 2)
    }

    func testRecoversOnlyPlansForCurrentAdjacentEdges() {
        var state = NativeQueueState()
        let firstToSecond = plan("first", "second", 3000, "test")
        let secondToThird = plan("second", "third", 3000, "test")
        state.replace(
            revision: "revision-1",
            tracks: [track("first"), track("second"), track("third")],
            transitionPlans: [firstToSecond, secondToThird]
        )

        XCTAssertEqual(state.transitionPlan(from: "first", to: "second"), firstToSecond)
        XCTAssertEqual(state.transitionPlan(from: "second", to: "third"), secondToThird)
        XCTAssertNil(state.transitionPlan(from: "first", to: "third"))

        XCTAssertEqual(state.insert(revision: "revision-1", at: 1, track("inserted")), 1)
        XCTAssertNil(state.transitionPlan(from: "first", to: "second"))
        XCTAssertNil(state.transitionPlan(from: "second", to: "third"))

        state.replace(revision: "revision-2", tracks: [track("first"), track("second")], transitionPlans: [])
        XCTAssertNil(state.transitionPlan(from: "first", to: "second"))
    }

    func testInstallsLatePlansOnlyForTheCurrentRevision() {
        var state = NativeQueueState()
        state.replace(revision: "revision-1", tracks: [track("first"), track("second")])
        let latePlan = plan("first", "second", 3000, "test")

        XCTAssertFalse(state.replaceTransitionPlans(revision: "stale", [latePlan]))
        XCTAssertFalse(state.replaceTransitionPlans(revision: "", [latePlan]))
        XCTAssertNil(state.transitionPlan(from: "first", to: "second"))

        XCTAssertTrue(state.replaceTransitionPlans(revision: "revision-1", [latePlan]))
        XCTAssertEqual(state.transitionPlan(from: "first", to: "second"), latePlan)

        XCTAssertTrue(state.replaceTransitionPlans(revision: "revision-1", []))
        XCTAssertNil(state.transitionPlan(from: "first", to: "second"))
    }

    func testCheckpointProjectionNeverContainsPlaybackCredentials() throws {
        let credentialed = NativeTrack(
            id: "track-1",
            url: "https://api.example/tracks/1/stream?media_ticket=secret",
            authorization: "Bearer secret",
            title: "Track",
            artist: "Artist",
            album: "Album",
            artwork: "https://api.example/artwork?token=secret",
            durationMs: 1234
        )
        let checkpoint = PlaybackCheckpointStore.Checkpoint(
            revision: "revision-1",
            tracks: [credentialed.safeCheckpointTrack],
            index: 0,
            positionMs: 0,
            repeatMode: "off",
            playWhenReady: false
        )

        let serialized = try XCTUnwrap(String(data: PlaybackCheckpointStore.serialize(checkpoint), encoding: .utf8))

        XCTAssertFalse(serialized.contains("Bearer secret"))
        XCTAssertFalse(serialized.contains("media_ticket"))
        XCTAssertFalse(serialized.contains("token=secret"))
    }

    func testMergingPlansReplacesTheSameEdgeAndKeepsTheRest() {
        var state = NativeQueueState()
        state.replace(
            revision: "revision-1",
            tracks: [track("one"), track("two"), track("three")],
            transitionPlans: [plan("one", "two", 4000, "planner_timeout"), plan("two", "three", 4000, "low_confidence")]
        )

        XCTAssertFalse(state.mergeTransitionPlans(revision: "stale", [plan("one", "two", 4000, "x")]))
        XCTAssertTrue(state.mergeTransitionPlans(revision: "revision-1", [plan("one", "two", 4000, "low_confidence")]))

        XCTAssertEqual(state.transitionPlan(from: "one", to: "two")?.fallbackReason, "low_confidence")
        XCTAssertEqual(state.transitionPlan(from: "two", to: "three")?.fallbackReason, "low_confidence")
    }

    func testCountsOnlyServerPlannedEdgesAheadOfTheCurrentTrack() {
        var state = NativeQueueState()
        state.replace(
            revision: "revision-1",
            tracks: [track("one"), track("two"), track("three"), track("four")],
            transitionPlans: [
                plan("one", "two", 4000, "low_confidence"),
                plan("two", "three", 4000, nil),
                plan("three", "four", 4000, "planner_timeout"),
            ]
        )

        XCTAssertEqual(state.serverPlannedEdgesAhead(from: 0), 2)
        XCTAssertEqual(state.serverPlannedEdgesAhead(from: 1), 1)
        XCTAssertEqual(state.serverPlannedEdgesAhead(from: 2), 0)
        XCTAssertEqual(state.serverPlannedEdgesAhead(from: 3), 0)
    }

    func testOnlyNativePrefixedRevisionsAreNativeOwned() {
        var state = NativeQueueState()
        state.replace(revision: "native:car-1", tracks: [track("one")])
        XCTAssertTrue(state.isNativeOwned)

        state.replace(revision: "queue-rev-1", tracks: [track("one")])
        XCTAssertFalse(state.isNativeOwned)

        state.replace(revision: nil, tracks: [track("one")])
        XCTAssertFalse(state.revision.isEmpty)
        XCTAssertFalse(state.isNativeOwned)
    }

    func testTrackDescriptionsNeverExposeCredentials() {
        let credentialed = NativeTrack(
            id: "track-1",
            url: "https://api.example/tracks/1/stream?media_ticket=secret",
            authorization: "Bearer secret",
            artworkAuthorization: "Bearer artwork-secret"
        )
        var dumped = ""
        dump(credentialed, to: &dumped)

        for rendered in [String(describing: credentialed), String(reflecting: credentialed), dumped] {
            XCTAssertFalse(rendered.contains("secret"), rendered)
            XCTAssertTrue(rendered.contains("track-1"), rendered)
        }
    }

    private func track(_ id: String) -> NativeTrack {
        NativeTrack(
            id: id,
            url: "https://api.example/tracks/\(id)/stream",
            title: id,
            artist: "Artist",
            album: "Album",
            durationMs: 1000
        )
    }

    private func plan(_ outgoing: String, _ incoming: String, _ durationMs: Int64, _ reason: String?) -> NativeTransitionPlan {
        NativeTransitionPlan.safeFallback(
            outgoingTrackId: outgoing,
            incomingTrackId: incoming,
            durationMs: durationMs,
            reason: reason
        )
    }
}
