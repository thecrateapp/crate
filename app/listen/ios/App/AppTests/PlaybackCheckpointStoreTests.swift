import XCTest
@testable import App

final class PlaybackCheckpointStoreTests: XCTestCase {
    private var directory: URL!

    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("PlaybackCheckpointStoreTests-\(UUID().uuidString)", isDirectory: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: directory)
    }

    func testSerializesOnlySafeResumptionMetadata() throws {
        let checkpoint = PlaybackCheckpointStore.Checkpoint(
            revision: "revision-1",
            tracks: [
                PlaybackCheckpointStore.SafeTrack(
                    id: "track-1",
                    title: "Track",
                    artist: "Artist",
                    album: "Album",
                    artwork: "https://api.example/artwork/1?token=secret",
                    durationMs: 180_000
                ),
            ],
            index: 0,
            positionMs: 12_500,
            repeatMode: "all",
            playWhenReady: true
        )

        let data = PlaybackCheckpointStore.serialize(checkpoint)
        let serialized = try XCTUnwrap(String(data: data, encoding: .utf8))

        XCTAssertFalse(serialized.contains("secret"))
        XCTAssertFalse(serialized.contains("authorization"))
        XCTAssertFalse(serialized.contains("/stream"))
        XCTAssertTrue(serialized.contains("track-1"))

        let restored = PlaybackCheckpointStore.deserialize(data)
        XCTAssertEqual(restored.revision, "revision-1")
        XCTAssertEqual(restored.positionMs, 12_500)
        XCTAssertEqual(restored.tracks[0].artwork, "https://api.example/artwork/1")
    }

    func testKeepsEntityUidsSoNativeQueuesCanBeRebuilt() {
        let track = NativeTrack(
            id: "t1",
            entityUid: "uid-1",
            url: "https://api.example/api/tracks/by-entity/uid-1/stream",
            title: "Song",
            artist: "Artist",
            album: "Album",
            durationMs: 1_000
        )
        let checkpoint = PlaybackCheckpointStore.Checkpoint(
            revision: "native:abc",
            tracks: [
                track.safeCheckpointTrack,
                PlaybackCheckpointStore.SafeTrack(id: "t2", title: "Old", artist: "", album: "", artwork: "", durationMs: 0),
            ],
            index: 1,
            positionMs: 0,
            repeatMode: "off",
            playWhenReady: false
        )

        let restored = PlaybackCheckpointStore.deserialize(PlaybackCheckpointStore.serialize(checkpoint))

        XCTAssertEqual(restored.tracks[0].entityUid, "uid-1")
        XCTAssertEqual(restored.tracks[1].entityUid, "")
        XCTAssertEqual(NativeTrack(checkpoint: restored.tracks[0]).entityUid, "uid-1")
        XCTAssertEqual(NativeTrack(checkpoint: restored.tracks[0]).url, "")
        XCTAssertFalse(restored.deviceRefill)
    }

    func testRemembersThatANativeRadioRefillsThroughTheDeviceToken() throws {
        let radio = PlaybackCheckpointStore.Checkpoint(
            revision: "native:radio",
            tracks: [PlaybackCheckpointStore.SafeTrack(id: "t1", title: "Song", artist: "", album: "", artwork: "", durationMs: 0, entityUid: "uid-1")],
            index: 0,
            positionMs: 5_000,
            repeatMode: "off",
            playWhenReady: true,
            deviceRefill: true
        )

        let data = PlaybackCheckpointStore.serialize(radio)
        let serialized = try XCTUnwrap(String(data: data, encoding: .utf8))
        let restored = PlaybackCheckpointStore.deserialize(data)

        XCTAssertTrue(restored.deviceRefill)
        XCTAssertFalse(serialized.contains("crv_"))
        XCTAssertFalse(serialized.contains("seed"))
        let album = PlaybackCheckpointStore.Checkpoint(
            revision: "native:album",
            tracks: radio.tracks,
            index: 0,
            positionMs: 0,
            repeatMode: "off",
            playWhenReady: true
        )
        XCTAssertFalse(PlaybackCheckpointStore.deserialize(PlaybackCheckpointStore.serialize(album)).deviceRefill)
    }

    func testSavesAtomicallyIntoABackupExcludedDirectoryAndClears() throws {
        let store = PlaybackCheckpointStore(fileURL: directory.appendingPathComponent(PlaybackCheckpointStore.fileName))
        let checkpoint = PlaybackCheckpointStore.Checkpoint(
            revision: "queue-rev-1",
            tracks: [PlaybackCheckpointStore.SafeTrack(id: "t1", title: "Song", artist: "", album: "", artwork: "", durationMs: 1_000)],
            index: 0,
            positionMs: 500,
            repeatMode: "one",
            playWhenReady: true
        )

        XCTAssertNil(store.load())
        try store.save(checkpoint)

        XCTAssertEqual(store.load(), checkpoint)
        XCTAssertEqual(try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
        let leftovers = try FileManager.default.contentsOfDirectory(atPath: directory.path)
        XCTAssertEqual(leftovers, [PlaybackCheckpointStore.fileName])

        try store.clear()
        XCTAssertNil(store.load())
        try store.clear()
    }

    func testACorruptFileRestoresAnEmptyCheckpointAndOutOfRangeValuesAreBounded() throws {
        let store = PlaybackCheckpointStore(fileURL: directory.appendingPathComponent(PlaybackCheckpointStore.fileName))
        try NativePlaybackStorage.writeAtomically(Data(#"{"revision":"queue-rev-1","tracks":[{"id":"t1"#.utf8), to: store.fileURL)

        XCTAssertEqual(store.load(), .empty)

        let bounded = PlaybackCheckpointStore.deserialize(
            Data(#"{"revision":"r","index":9,"positionMs":-5,"tracks":[{"id":"t1","durationMs":-1}]}"#.utf8)
        )
        XCTAssertEqual(bounded.index, 0)
        XCTAssertEqual(bounded.positionMs, 0)
        XCTAssertEqual(bounded.tracks[0].durationMs, 0)
        XCTAssertEqual(bounded.repeatMode, "off")
    }
}
