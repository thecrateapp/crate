import Foundation

/// Play-relevant events kept on disk until JS acknowledges them, so plays emitted while the
/// WebView is suspended survive the process. Append-only JSON lines; acknowledging and trimming
/// rewrite the file atomically, and a torn last line is skipped on load.
@MainActor
final class NativeDurableEventLog {
    nonisolated static let trackChanged = "trackChanged"
    nonisolated static let playEventCheckpoint = "playEventCheckpoint"
    nonisolated static let fileName = "native_playback_events.jsonl"
    nonisolated static let credentialKeys: Set<String> = ["url", "authorization", "artworkAuthorization"]

    private nonisolated static let eventKey = "event"
    private nonisolated static let payloadKey = "payload"
    private nonisolated static let sequenceKey = "nativeSequence"

    private struct Entry {
        let sequence: Int64
        let eventName: String
        let payload: [String: Any]
        let line: Data
    }

    private let fileURL: URL
    private let maxEntries: Int
    private var entries: [Entry] = []

    init(fileURL: URL, maxEntries: Int) {
        self.fileURL = fileURL
        self.maxEntries = max(1, maxEntries)
        load()
    }

    static func standard(maxEntries: Int) throws -> NativeDurableEventLog {
        NativeDurableEventLog(
            fileURL: try NativePlaybackStorage.directory().appendingPathComponent(fileName),
            maxEntries: maxEntries
        )
    }

    nonisolated static func isDurable(_ eventName: String) -> Bool {
        eventName == trackChanged || eventName == playEventCheckpoint
    }

    nonisolated static func acknowledgedSequence(in request: [String: Any]) -> Int64 {
        NativePayload.int64(request["sequence"])
    }

    var count: Int { entries.count }

    var maxSequence: Int64 { entries.map(\.sequence).max() ?? 0 }

    var pendingEvents: [[String: Any]] {
        entries.map { [Self.eventKey: $0.eventName, Self.payloadKey: $0.payload] }
    }

    func append(_ eventName: String, payload: [String: Any]) {
        guard
            Self.isDurable(eventName),
            let line = Self.line(eventName: eventName, payload: Self.withoutCredentials(payload)),
            let entry = Self.entry(from: line)
        else { return }
        entries.append(entry)
        if trim() {
            rewrite()
        } else if !appendToFile(entry.line) {
            rewrite()
        }
    }

    func acknowledge(through sequence: Int64) {
        guard sequence > 0, !entries.isEmpty else { return }
        let before = entries.count
        entries.removeAll { $0.sequence <= sequence }
        if entries.count != before { rewrite() }
    }

    private func trim() -> Bool {
        guard entries.count > maxEntries else { return false }
        let target = maxEntries - maxEntries / 10
        while entries.count > target {
            let victim = entries.firstIndex { $0.eventName == Self.playEventCheckpoint } ?? 0
            entries.remove(at: victim)
        }
        return true
    }

    private func load() {
        guard FileManager.default.fileExists(atPath: fileURL.path) else { return }
        guard let data = try? Data(contentsOf: fileURL) else { return }
        var corrupt = false
        for rawLine in data.split(separator: UInt8(ascii: "\n"), omittingEmptySubsequences: true) {
            if rawLine.allSatisfy({ $0 == UInt8(ascii: " ") || $0 == UInt8(ascii: "\r") || $0 == UInt8(ascii: "\t") }) {
                continue
            }
            guard let entry = Self.entry(from: Data(rawLine) + Data([UInt8(ascii: "\n")])) else {
                corrupt = true
                continue
            }
            entries.append(entry)
        }
        if trim() || corrupt { rewrite() }
    }

    private func rewrite() {
        try? NativePlaybackStorage.writeAtomically(Data(entries.map(\.line).joined()), to: fileURL)
    }

    private func appendToFile(_ line: Data) -> Bool {
        guard FileManager.default.fileExists(atPath: fileURL.path) else { return false }
        do {
            let handle = try FileHandle(forWritingTo: fileURL)
            defer { try? handle.close() }
            try handle.seekToEnd()
            try handle.write(contentsOf: line)
            return true
        } catch {
            return false
        }
    }

    private nonisolated static func line(eventName: String, payload: [String: Any]) -> Data? {
        let object: [String: Any] = [eventKey: eventName, payloadKey: payload]
        guard
            JSONSerialization.isValidJSONObject(object),
            let json = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        else { return nil }
        return json + Data([UInt8(ascii: "\n")])
    }

    private nonisolated static func entry(from line: Data) -> Entry? {
        guard
            let json = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any],
            let eventName = json[eventKey] as? String,
            isDurable(eventName),
            let payload = json[payloadKey] as? [String: Any]
        else { return nil }
        let sequence = NativePayload.int64(payload[sequenceKey])
        guard sequence > 0 else { return nil }
        return Entry(sequence: sequence, eventName: eventName, payload: payload, line: line)
    }

    nonisolated static func withoutCredentials(_ payload: [String: Any]) -> [String: Any] {
        payload.reduce(into: [:]) { result, field in
            guard !credentialKeys.contains(field.key) else { return }
            result[field.key] = withoutCredentials(value: field.value)
        }
    }

    private nonisolated static func withoutCredentials(value: Any) -> Any {
        switch value {
        case let object as [String: Any]:
            return withoutCredentials(object)
        case let array as [Any]:
            return array.map(withoutCredentials(value:))
        default:
            return value
        }
    }
}
