import Foundation

/// The download records, one JSON file in Application Support. It holds keys, sizes and
/// failures only: never URLs, headers or tokens.
struct OfflineDownloadStore {
    let url: URL

    static var live: OfflineDownloadStore {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return OfflineDownloadStore(url: support.appendingPathComponent("crate-offline-downloads.json"))
    }

    /// Empty when there is no store yet, nil when it exists but cannot be read (corrupt, or still
    /// protected before the first unlock after a reboot). The caller must not overwrite or clean
    /// up from an unreadable store.
    func load() -> [String: OfflineDownloadRecord]? {
        guard FileManager.default.fileExists(atPath: url.path) else { return [:] }
        guard let data = try? Data(contentsOf: url),
              let records = try? JSONDecoder().decode([OfflineDownloadRecord].self, from: data) else { return nil }
        return Dictionary(records.map { ($0.key, $0) }, uniquingKeysWith: { _, last in last })
    }

    func save(_ records: [String: OfflineDownloadRecord]) {
        let sorted = records.values.sorted { $0.key < $1.key }
        guard let data = try? JSONEncoder().encode(sorted) else { return }
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}
