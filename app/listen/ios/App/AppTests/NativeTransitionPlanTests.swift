import XCTest
@testable import App

/// Port of Android's `NativeTransitionPlanTest`, plus the iOS-only reduction of beatmatch plans
/// and the edge resolution Android's service does in `resolveTransitionPlans`.
final class NativeTransitionPlanTests: XCTestCase {
    private static let sharedPlannerFixture = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .appendingPathComponent("tests/fixtures/smart_mix/transition_plans_v2.json")

    func testParsesVersionedAdjacentPlan() throws {
        let plan = try parse(planJSON("outgoing", "incoming"))

        XCTAssertEqual(plan.mode, .adaptive)
        XCTAssertEqual(plan.durationMs, 4200)
        XCTAssertEqual(plan.handoffProgress, 0.5, accuracy: 0.0001)
        XCTAssertEqual(plan.curve, "equal-power")
    }

    func testParsesTheDjBlendCurve() throws {
        var json = planJSON("outgoing", "incoming")
        json["curve"] = "dj-blend"

        let plan = try parse(json)

        XCTAssertEqual(plan.curve, "dj-blend")
        XCTAssertTrue(plan.isDjBlend)
    }

    func testAcceptsAV3LongBlendWithExtraFields() throws {
        var json = planJSON("outgoing", "incoming")
        json["mode"] = "beatmatch"
        json["durationMs"] = 32000
        json["curve"] = "dj-blend"
        json["structureUsed"] = true
        json["stemsUsed"] = true

        let plan = try parse(json)

        XCTAssertEqual(plan.mode, .beatmatch)
        XCTAssertEqual(plan.durationMs, 32000)
        XCTAssertTrue(plan.isDjBlend)
    }

    func testRejectsAnUnknownCurve() {
        var json = planJSON("outgoing", "incoming")
        json["curve"] = "linear"

        XCTAssertThrowsError(try parse(json))
    }

    func testParsesEverySharedPlannerFixtureWithoutChangingIt() throws {
        let data = try Data(contentsOf: Self.sharedPlannerFixture)
        let fixture = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(fixture["plannerVersion"] as? Int, NativeTransitionPlan.supportedPlannerVersion)
        let cases = try XCTUnwrap(fixture["cases"] as? [[String: Any]])
        XCTAssertFalse(cases.isEmpty)

        for testCase in cases {
            var payload = try XCTUnwrap(testCase["expected"] as? [String: Any])
            let expected = payload
            payload["outgoingTrackId"] = "outgoing"
            payload["incomingTrackId"] = "incoming"

            let plan = try parse(payload)

            XCTAssertEqual(plan.durationMs, NativePayload.int64(expected["durationMs"]))
            XCTAssertEqual(plan.outgoingCueMs, NativePayload.int64(expected["outgoingCueMs"]))
            XCTAssertEqual(plan.incomingCueMs, NativePayload.int64(expected["incomingCueMs"]))
            XCTAssertEqual(plan.mode.rawValue, expected["mode"] as? String)
            XCTAssertEqual(Double(plan.incomingTempoRatio), try XCTUnwrap(NativePayload.number(expected["incomingTempoRatio"])), accuracy: 0.000001)
            XCTAssertEqual(plan.fallbackReason, expected["fallbackReason"] as? String)
        }
    }

    func testMissingPlanProducesExplicitSafeFallback() throws {
        let plan = try NativeTransitionPlan.parse(nil, expectedOutgoing: "outgoing", expectedIncoming: "incoming", fallbackDurationMs: 3500)

        XCTAssertEqual(plan.mode, .adaptive)
        XCTAssertEqual(plan.durationMs, 3500)
        XCTAssertEqual(plan.fallbackReason, "missing_plan")
        XCTAssertEqual(plan.outgoingTrackId, "outgoing")
        XCTAssertEqual(plan.incomingTrackId, "incoming")
    }

    func testRejectsInvalidOrNonAdjacentPlans() {
        XCTAssertThrowsError(try parse(planJSON("other", "incoming")))

        var negativeDuration = planJSON("outgoing", "incoming")
        negativeDuration["durationMs"] = -1
        XCTAssertThrowsError(try parse(negativeDuration))

        var unsupportedRatio = planJSON("outgoing", "incoming")
        unsupportedRatio["incomingTempoRatio"] = 1.2
        XCTAssertThrowsError(try parse(unsupportedRatio))

        var staleVersion = planJSON("outgoing", "incoming")
        staleVersion["plannerVersion"] = 1
        XCTAssertThrowsError(try parse(staleVersion))

        var unitOutOfRange = planJSON("outgoing", "incoming")
        unitOutOfRange["handoffProgress"] = 1.5
        XCTAssertThrowsError(try parse(unitOutOfRange))

        var unknownMode = planJSON("outgoing", "incoming")
        unknownMode["mode"] = "scratch"
        XCTAssertThrowsError(try parse(unknownMode))
    }

    // MARK: - iOS engine

    func testAnEngineWithoutBeatmatchPlaysItAsTheAdaptiveCrossfadeOfTheSameWindow() throws {
        var json = planJSON("outgoing", "incoming")
        json["mode"] = "beatmatch"
        json["incomingCueMs"] = 8000
        json["incomingTempoRatio"] = 1.04
        json["beatPhaseOffsetMs"] = 100
        json["bassHandoff"] = "balanced"
        json["curve"] = "dj-blend"
        json["outgoingGainDb"] = -2

        let plan = try parse(json).forCurrentEngine(supportsBeatmatch: false)

        XCTAssertEqual(plan.mode, .adaptive)
        XCTAssertEqual(plan.fallbackReason, NativeTransitionPlan.beatmatchUnsupportedReason)
        XCTAssertFalse(plan.isClientFallback, "the server planned this edge; only the technique changed")
        XCTAssertEqual(plan.incomingTempoRatio, 1)
        XCTAssertEqual(plan.beatPhaseOffsetMs, 0)
        XCTAssertFalse(plan.hasBassHandoff)
        XCTAssertEqual(plan.durationMs, 4200)
        XCTAssertEqual(plan.outgoingCueMs, 170_000)
        XCTAssertEqual(plan.incomingCueMs, 8000)
        XCTAssertEqual(plan.outgoingGainDb, -2)
    }

    func testTheIosEngineKeepsBeatmatchPlans() throws {
        var json = planJSON("outgoing", "incoming")
        json["mode"] = "beatmatch"
        json["incomingTempoRatio"] = 1.04
        json["bassHandoff"] = "balanced"
        let plan = try parse(json)

        XCTAssertTrue(NativeTransitionPlan.engineSupportsBeatmatch)
        XCTAssertEqual(plan.forCurrentEngine(), plan)
    }

    // MARK: - Beatmatch cues (NativeMixLifecycleTest)

    func testBeatmatchPreparesAPrerollBeforeThePhaseAlignedCue() throws {
        XCTAssertEqual(try beatmatch().startIncomingCueMs, 8104)
        XCTAssertEqual(try beatmatch().prepareIncomingCueMs, 8104 - 1040)
        let adaptive = NativeTransitionPlan.safeFallback(outgoingTrackId: "outgoing", incomingTrackId: "incoming", durationMs: 4000, reason: "test")
        XCTAssertEqual(adaptive.startIncomingCueMs, 0)
        XCTAssertEqual(adaptive.prepareIncomingCueMs, 0)
    }

    func testAPlanWithoutPrerollRoomIsShiftedLaterKeepingItsPhase() throws {
        let early = try beatmatch().withTiming(outgoingCueMs: 170_000, incomingCueMs: 0, durationMs: 4000)

        let shifted = early.withPrerollRoom(outgoingDurationMs: 240_000)

        let roomMs = Int64((104.0 / Double(Float(1.04))).rounded())
        let shiftMs = NativeMixController.prerollLeadMs - roomMs
        XCTAssertEqual(shifted.outgoingCueMs, 170_000 + shiftMs)
        XCTAssertEqual(shifted.incomingCueMs, Int64((Double(shiftMs) * Double(Float(1.04))).rounded()))
        let roomy = try beatmatch()
        XCTAssertEqual(roomy.withPrerollRoom(outgoingDurationMs: 240_000), roomy)
        XCTAssertEqual(early.withPrerollRoom(outgoingDurationMs: 174_000).outgoingCueMs, 170_000)
    }

    private func beatmatch() throws -> NativeTransitionPlan {
        var json = planJSON("outgoing", "incoming")
        json["mode"] = "beatmatch"
        json["durationMs"] = 4000
        json["incomingCueMs"] = 8000
        json["incomingTempoRatio"] = 1.04
        json["beatPhaseOffsetMs"] = 100
        return try parse(json)
    }

    func testGaplessAndAdaptivePlansAreKeptAsTheyAre() throws {
        let adaptive = try parse(planJSON("outgoing", "incoming"))
        var gaplessJSON = planJSON("outgoing", "incoming")
        gaplessJSON["mode"] = "gapless"
        gaplessJSON["durationMs"] = 0
        let gapless = try parse(gaplessJSON)

        XCTAssertEqual(adaptive.forCurrentEngine(), adaptive)
        XCTAssertEqual(gapless.forCurrentEngine(), gapless)
    }

    func testResolveKeepsOnlyValidPlansOfAdjacentEdges() {
        let tracks = ["one", "two", "three"].map { NativeTrack(id: $0, url: "https://example.test/\($0)") }
        var beatmatch = planJSON("two", "three")
        beatmatch["mode"] = "beatmatch"
        var invalid = planJSON("one", "two")
        invalid["curve"] = "linear"

        let plans = NativeTransitionPlan.resolve(
            [planJSON("one", "three"), invalid, beatmatch, planJSON("three", "one")],
            tracks: tracks,
            fallbackDurationMs: 4000
        )

        XCTAssertEqual(plans.map(\.outgoingTrackId), ["two"])
        XCTAssertEqual(plans.first?.mode, .beatmatch)
        XCTAssertEqual(NativeTransitionPlan.resolve([planJSON("one", "two")], tracks: [], fallbackDurationMs: 0), [])
    }

    func testWithTimingBoundsTheWindowWithoutNegativeValues() throws {
        let plan = try parse(planJSON("outgoing", "incoming")).withTiming(outgoingCueMs: -5, incomingCueMs: 900, durationMs: 3000)

        XCTAssertEqual(plan.outgoingCueMs, 0)
        XCTAssertEqual(plan.incomingCueMs, 900)
        XCTAssertEqual(plan.durationMs, 3000)
        XCTAssertEqual(plan.confidence, 0.8, accuracy: 0.0001)
    }

    private func parse(_ json: [String: Any]) throws -> NativeTransitionPlan {
        try NativeTransitionPlan.parse(json, expectedOutgoing: "outgoing", expectedIncoming: "incoming", fallbackDurationMs: 3000)
    }

    private func planJSON(_ outgoing: String, _ incoming: String) -> [String: Any] {
        [
            "plannerVersion": 2,
            "outgoingTrackId": outgoing,
            "incomingTrackId": incoming,
            "mode": "adaptive",
            "durationMs": 4200,
            "outgoingCueMs": 170_000,
            "incomingCueMs": 0,
            "incomingTempoRatio": 1.0,
            "beatPhaseOffsetMs": 0,
            "handoffProgress": 0.5,
            "outgoingGainDb": 0.0,
            "incomingGainDb": 0.0,
            "curve": "equal-power",
            "bassHandoff": "none",
            "confidence": 0.8,
        ]
    }
}
