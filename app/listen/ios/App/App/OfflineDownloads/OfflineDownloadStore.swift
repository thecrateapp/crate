import Foundation

/// The download records, one JSON file in Application Support. It holds keys, sizes and
/// failures only: never URLs, headers or tokens.
struct OfflineDownloadStore {
    let url: URL

    static var live: OfflineDownloadStore {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return OfflineDownloadStore(url: support.appendingPathComponent("crate-offline-downloads.json"))
    }

    func load() -> [String: OfflineDownloadRecord] {
        guard let data = try? Data(contentsOf: url),
              let records = try? JSONDecoder().decode([OfflineDownloadRecord].self, from: data) else { return [:] }
        return Dictionary(records.map { ($0.key, $0) }, uniquingKeysWith: { _, last in last })
    }

    func save(_ records: [String: OfflineDownloadRecord]) {
        let sorted = records.values.sorted { $0.key < $1.key }
        guard let data = try? JSONEncoder().encode(sorted) else { return }
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}
