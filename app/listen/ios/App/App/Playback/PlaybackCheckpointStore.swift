import Foundation

struct PlaybackCheckpointStore: Sendable {
    static let fileName = "safe_checkpoint_v1.json"
    static let maxTracks = 10_000

    struct SafeTrack: Codable, Equatable, Sendable {
        let id: String
        let title: String
        let artist: String
        let album: String
        let artwork: String
        let durationMs: Int64
        let entityUid: String

        init(
            id: String,
            title: String,
            artist: String,
            album: String,
            artwork: String,
            durationMs: Int64,
            entityUid: String = ""
        ) {
            self.id = id
            self.title = title
            self.artist = artist
            self.album = album
            self.artwork = PlaybackCheckpointStore.safeArtwork(artwork)
            self.durationMs = max(0, durationMs)
            self.entityUid = entityUid
        }

        init(from decoder: Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            self.init(
                id: container.lenient(String.self, .id) ?? "",
                title: container.lenient(String.self, .title) ?? "",
                artist: container.lenient(String.self, .artist) ?? "",
                album: container.lenient(String.self, .album) ?? "",
                artwork: container.lenient(String.self, .artwork) ?? "",
                durationMs: container.lenient(Int64.self, .durationMs) ?? 0,
                entityUid: container.lenient(String.self, .entityUid) ?? ""
            )
        }
    }

    struct Checkpoint: Codable, Equatable, Sendable {
        let revision: String
        let tracks: [SafeTrack]
        let index: Int
        let positionMs: Int64
        let repeatMode: String
        let playWhenReady: Bool
        let deviceRefill: Bool

        static let empty = Checkpoint(revision: "", tracks: [], index: 0, positionMs: 0, repeatMode: "off", playWhenReady: false)

        private enum CodingKeys: String, CodingKey {
            case revision, tracks, index, positionMs, playWhenReady, deviceRefill
            case repeatMode = "repeat"
        }

        init(
            revision: String,
            tracks: [SafeTrack],
            index: Int,
            positionMs: Int64,
            repeatMode: String,
            playWhenReady: Bool,
            deviceRefill: Bool = false
        ) {
            self.revision = revision
            self.tracks = tracks
            self.index = max(0, index)
            self.positionMs = max(0, positionMs)
            self.repeatMode = repeatMode
            self.playWhenReady = playWhenReady
            self.deviceRefill = deviceRefill
        }

        init(from decoder: Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            let tracks = Array((container.lenient([SafeTrack].self, .tracks) ?? []).prefix(PlaybackCheckpointStore.maxTracks))
            let index = container.lenient(Int.self, .index) ?? 0
            self.init(
                revision: container.lenient(String.self, .revision) ?? "",
                tracks: tracks,
                index: min(max(0, index), max(0, tracks.count - 1)),
                positionMs: container.lenient(Int64.self, .positionMs) ?? 0,
                repeatMode: container.lenient(String.self, .repeatMode) ?? "off",
                playWhenReady: container.lenient(Bool.self, .playWhenReady) ?? false,
                deviceRefill: container.lenient(Bool.self, .deviceRefill) ?? false
            )
        }
    }

    let fileURL: URL

    init(fileURL: URL) {
        self.fileURL = fileURL
    }

    static func standard() throws -> PlaybackCheckpointStore {
        PlaybackCheckpointStore(fileURL: try NativePlaybackStorage.directory().appendingPathComponent(fileName))
    }

    func save(_ checkpoint: Checkpoint) throws {
        try NativePlaybackStorage.writeAtomically(Self.serialize(checkpoint), to: fileURL)
    }

    func load() -> Checkpoint? {
        guard let data = try? Data(contentsOf: fileURL), !data.isEmpty else { return nil }
        return Self.deserialize(data)
    }

    func clear() throws {
        do {
            try FileManager.default.removeItem(at: fileURL)
        } catch CocoaError.fileNoSuchFile {
            return
        }
    }

    static func serialize(_ checkpoint: Checkpoint) -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return (try? encoder.encode(checkpoint)) ?? Data()
    }

    static func deserialize(_ data: Data) -> Checkpoint {
        (try? JSONDecoder().decode(Checkpoint.self, from: data)) ?? .empty
    }

    static func safeArtwork(_ artwork: String) -> String {
        guard !artwork.isEmpty else { return "" }
        guard var components = URLComponents(string: artwork) else { return "" }
        components.query = nil
        components.fragment = nil
        components.user = nil
        components.password = nil
        return components.string ?? ""
    }
}

private extension KeyedDecodingContainer {
    func lenient<T: Decodable>(_ type: T.Type, _ key: Key) -> T? {
        (try? decodeIfPresent(type, forKey: key)) ?? nil
    }
}
