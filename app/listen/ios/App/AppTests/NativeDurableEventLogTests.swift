import XCTest
@testable import App

@MainActor
final class NativeDurableEventLogTests: XCTestCase {
    private var directory: URL!

    private var logFile: URL { directory.appendingPathComponent("events.jsonl") }

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativeDurableEventLogTests-\(UUID().uuidString)", isDirectory: true)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: directory)
    }

    func testKeepsOnlyPlayRelevantEvents() {
        let log = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)

        log.append("trackChanged", payload: payload(1, 1))
        log.append("playEventCheckpoint", payload: payload(2, 1))
        log.append("positionChanged", payload: payload(3, 1))
        log.append("stateChanged", payload: payload(4, 1))

        XCTAssertEqual(log.count, 2)
        XCTAssertTrue(NativeDurableEventLog.isDurable("trackChanged"))
        XCTAssertFalse(NativeDurableEventLog.isDurable("positionChanged"))
    }

    func testSurvivesAProcessRestartInOrder() {
        let first = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        first.append("playEventCheckpoint", payload: payload(7, 0))
        first.append("trackChanged", payload: payload(8, 1))

        let restarted = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        let events = restarted.pendingEvents

        XCTAssertEqual(events.count, 2)
        XCTAssertEqual(events[0]["event"] as? String, "playEventCheckpoint")
        XCTAssertEqual(events[1]["event"] as? String, "trackChanged")
        XCTAssertEqual((events[1]["payload"] as? [String: Any])?["index"] as? Int, 1)
        XCTAssertEqual(restarted.maxSequence, 8)
    }

    func testAcknowledgedEventsAreNotReplayedAfterRestart() {
        let log = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        log.append("trackChanged", payload: payload(1, 1))
        log.append("playEventCheckpoint", payload: payload(2, 1))
        log.append("trackChanged", payload: payload(3, 2))

        log.acknowledge(through: 2)

        let restarted = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        XCTAssertEqual(restarted.count, 1)
        XCTAssertEqual((restarted.pendingEvents[0]["payload"] as? [String: Any])?["nativeSequence"] as? Int64, 3)
    }

    func testDropsCheckpointsBeforeTrackChangesWhenFull() {
        let log = NativeDurableEventLog(fileURL: logFile, maxEntries: 3)
        log.append("trackChanged", payload: payload(1, 1))
        log.append("playEventCheckpoint", payload: payload(2, 1))
        log.append("trackChanged", payload: payload(3, 2))
        log.append("trackChanged", payload: payload(4, 3))

        let events = NativeDurableEventLog(fileURL: logFile, maxEntries: 3).pendingEvents

        XCTAssertEqual(events.count, 3)
        for event in events {
            XCTAssertEqual(event["event"] as? String, "trackChanged")
        }
    }

    func testSkipsATornLastLine() throws {
        let log = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        log.append("trackChanged", payload: payload(1, 1))
        try appendRaw(#"{"event":"trackChanged","payload":{"nativeSeq"#)

        let restarted = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        XCTAssertEqual(restarted.count, 1)

        restarted.append("trackChanged", payload: payload(2, 2))
        XCTAssertEqual(NativeDurableEventLog(fileURL: logFile, maxEntries: 10).count, 2)
    }

    func testIgnoresEventsWithoutASequence() {
        let log = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        var unsequenced = payload(1, 1)
        unsequenced.removeValue(forKey: "nativeSequence")

        log.append("trackChanged", payload: unsequenced)

        XCTAssertEqual(log.count, 0)
    }

    func testNeverPersistsStreamUrlsOrCredentials() throws {
        let log = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        var credentialed = payload(1, 1)
        credentialed["url"] = "https://api.example/tracks/1/stream?media_ticket=secret"
        credentialed["authorization"] = "Bearer secret"
        credentialed["track"] = ["id": "track-1", "artworkAuthorization": "Bearer secret"]

        log.append("trackChanged", payload: credentialed)

        let persisted = try String(contentsOf: logFile, encoding: .utf8)
        XCTAssertFalse(persisted.contains("secret"))
        XCTAssertFalse(persisted.contains("media_ticket"))
        XCTAssertTrue(persisted.contains("track-1"))
        let replayed = NativeDurableEventLog(fileURL: logFile, maxEntries: 10).pendingEvents
        XCTAssertFalse(String(describing: replayed).contains("secret"))
        XCTAssertEqual(replayed.count, 1)
    }

    func testPersistsIntoABackupExcludedDirectory() throws {
        let log = NativeDurableEventLog(fileURL: logFile, maxEntries: 10)
        log.append("trackChanged", payload: payload(1, 1))

        XCTAssertEqual(try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    }

    private func payload(_ sequence: Int64, _ index: Int) -> [String: Any] {
        [
            "revision": "queue-a",
            "nativeSequence": sequence,
            "index": index,
            "trackId": "track-\(index)",
            "positionMs": 5000,
        ]
    }

    private func appendRaw(_ text: String) throws {
        let handle = try FileHandle(forWritingTo: logFile)
        defer { try? handle.close() }
        try handle.seekToEnd()
        try handle.write(contentsOf: Data(text.utf8))
    }
}
