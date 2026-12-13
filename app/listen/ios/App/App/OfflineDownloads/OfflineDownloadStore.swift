import Foundation
import UIKit

/// The download records, one JSON file in Application Support. It holds keys, sizes and
/// failures only: never URLs, headers or tokens.
struct OfflineDownloadStore {
    enum Loaded: Equatable {
        /// The records that decoded; one that does not decode is dropped, the rest survive.
        case records([String: OfflineDownloadRecord])
        /// The file exists but cannot be read yet: still protected before the first unlock
        /// after a reboot. It must not be overwritten or cleaned up from.
        case protected
        /// The file is readable but not a list of records: set aside, start empty.
        case corrupt
    }

    let url: URL
    /// Whether file protection lets the app read its data now. A read that fails while it does
    /// is corruption; while it does not, the file is only locked.
    let protectedDataAvailable: () -> Bool

    init(url: URL, protectedDataAvailable: @escaping () -> Bool = { true }) {
        self.url = url
        self.protectedDataAvailable = protectedDataAvailable
    }

    @MainActor
    static var live: OfflineDownloadStore {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return OfflineDownloadStore(
            url: support.appendingPathComponent("crate-offline-downloads.json"),
            protectedDataAvailable: { MainActor.assumeIsolated { UIApplication.shared.isProtectedDataAvailable } }
        )
    }

    /// Where a corrupt store is moved, for a later look; the next one replaces it.
    var quarantineURL: URL { url.appendingPathExtension("corrupt") }

    /// Decodes record by record, like `PlaybackCheckpointStore`: one bad record does not cost
    /// the others.
    func load() -> Loaded {
        guard FileManager.default.fileExists(atPath: url.path) else { return .records([:]) }
        let data: Data
        do {
            data = try Data(contentsOf: url)
        } catch {
            return protectedDataAvailable() ? .corrupt : .protected
        }
        guard let rows = try? JSONDecoder().decode([LenientRecord].self, from: data) else { return .corrupt }
        let records = rows.compactMap(\.record)
        return .records(Dictionary(records.map { ($0.key, $0) }, uniquingKeysWith: { _, last in last }))
    }

    /// Moves a corrupt store aside so the manager can start a new one.
    func quarantine() {
        try? FileManager.default.removeItem(at: quarantineURL)
        if (try? FileManager.default.moveItem(at: url, to: quarantineURL)) == nil {
            try? FileManager.default.removeItem(at: url)
        }
    }

    func save(_ records: [String: OfflineDownloadRecord]) {
        let sorted = records.values.sorted { $0.key < $1.key }
        guard let data = try? JSONEncoder().encode(sorted) else { return }
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    private struct LenientRecord: Decodable {
        let record: OfflineDownloadRecord?

        init(from decoder: Decoder) throws {
            record = try? OfflineDownloadRecord(from: decoder)
        }
    }
}
