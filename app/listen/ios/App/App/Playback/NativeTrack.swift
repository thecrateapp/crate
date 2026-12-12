import Foundation

struct NativeTrack: Equatable, Sendable {
    static let eqBandCount = 10

    let id: String
    let entityUid: String
    let url: String
    let authorization: String
    let title: String
    let artist: String
    let album: String
    let artwork: String
    let artworkAuthorization: String
    let durationMs: Int64
    let eqGains: [Float]?

    init(
        id: String,
        entityUid: String = "",
        url: String = "",
        authorization: String = "",
        title: String = "",
        artist: String = "",
        album: String = "",
        artwork: String = "",
        artworkAuthorization: String = "",
        durationMs: Int64 = 0,
        eqGains: [Float]? = nil
    ) {
        self.id = id.isEmpty ? UUID().uuidString : id
        self.entityUid = entityUid
        self.url = url
        self.authorization = authorization
        self.title = title
        self.artist = artist
        self.album = album
        self.artwork = artwork
        self.artworkAuthorization = artworkAuthorization
        self.durationMs = max(0, durationMs)
        self.eqGains = eqGains
    }

    init(json value: Any?) throws {
        guard let json = value as? [String: Any] else { throw NativePayloadError.missingObject("track") }
        self.init(
            id: NativePayload.string(json["id"]),
            entityUid: NativePayload.string(json["entityUid"]),
            url: NativePayload.string(json["url"]),
            authorization: NativePayload.string(json["authorization"]),
            title: NativePayload.string(json["title"]),
            artist: NativePayload.string(json["artist"]),
            album: NativePayload.string(json["album"]),
            artwork: NativePayload.string(json["artwork"]),
            artworkAuthorization: NativePayload.string(json["artworkAuthorization"]),
            durationMs: NativePayload.roundedMs(json["durationMs"]),
            eqGains: try Self.parseGains(json["eqGains"] as? [Any])
        )
    }

    static func parseTracks(_ value: Any?) throws -> [NativeTrack] {
        guard let value, !(value is NSNull) else { return [] }
        guard let tracks = value as? [Any] else { throw NativePayloadError.invalidArray("tracks") }
        return try tracks.map { try NativeTrack(json: $0) }
    }

    static func parseGains(_ gains: [Any]?) throws -> [Float]? {
        guard let gains else { return nil }
        var parsed = [Float](repeating: 0, count: eqBandCount)
        for index in 0..<min(eqBandCount, gains.count) {
            guard let gain = NativePayload.number(gains[index]) else {
                throw NativePayloadError.invalidNumber("eqGains[\(index)]")
            }
            parsed[index] = Float(gain)
        }
        return parsed
    }

    init(checkpoint track: PlaybackCheckpointStore.SafeTrack) {
        self.init(
            id: track.id,
            entityUid: track.entityUid,
            title: track.title,
            artist: track.artist,
            album: track.album,
            artwork: track.artwork,
            durationMs: track.durationMs
        )
    }

    func with(authorization: String) -> NativeTrack {
        NativeTrack(
            id: id,
            entityUid: entityUid,
            url: url,
            authorization: authorization,
            title: title,
            artist: artist,
            album: album,
            artwork: artwork,
            artworkAuthorization: artworkAuthorization,
            durationMs: durationMs,
            eqGains: eqGains
        )
    }

    var safeCheckpointTrack: PlaybackCheckpointStore.SafeTrack {
        PlaybackCheckpointStore.SafeTrack(
            id: id,
            title: title,
            artist: artist,
            album: album,
            artwork: artwork,
            durationMs: durationMs,
            entityUid: entityUid
        )
    }

    var queueEntry: [String: Any] {
        [
            "id": id,
            "entityUid": entityUid,
            "title": title,
            "artist": artist,
            "album": album,
            "artwork": artwork,
            "durationMs": durationMs,
        ]
    }
}

extension NativeTrack: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var description: String { "NativeTrack(id: \(id), entityUid: \(entityUid))" }
    var debugDescription: String { description }
    var customMirror: Mirror {
        Mirror(self, children: ["id": id, "entityUid": entityUid, "durationMs": durationMs])
    }
}
