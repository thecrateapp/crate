import CryptoKit
import Foundation

/// Cache keys for streamed tracks, as Android's `NativeStreamCacheKeys`: the stream URL without
/// the credentials that rotate between requests (media tickets, tokens, signatures), so a track
/// keeps one key across sessions. The path names the track and `delivery` the quality, so an
/// original and a transcoded copy never share bytes. On disk an entry is named by the key's
/// SHA-256, so no URL reaches the file system either.
enum NativeStreamCacheKeys {
    static let prefix = "crate-stream:v1:"
    static let volatileParameters: Set<String> = ["token", "media_ticket", "access_token", "exp", "expires", "signature", "sig"]

    static func key(for url: URL) -> String {
        guard
            let scheme = url.scheme?.lowercased(),
            scheme == "http" || scheme == "https",
            let components = URLComponents(url: url, resolvingAgainstBaseURL: false)
        else { return url.absoluteString }
        var key = prefix + scheme + "://" + authority(components) + components.percentEncodedPath
        let items = (components.queryItems ?? [])
            .enumerated()
            .filter { !volatileParameters.contains($0.element.name.lowercased()) }
            .sorted { $0.element.name == $1.element.name ? $0.offset < $1.offset : $0.element.name < $1.element.name }
        var separator = "?"
        for (_, item) in items {
            key += separator + encode(item.name) + "=" + encode(item.value ?? "")
            separator = "&"
        }
        return key
    }

    static func isNetworkStream(_ url: String) -> Bool {
        let lower = url.lowercased()
        return lower.hasPrefix("https://") || lower.hasPrefix("http://")
    }

    static func fileName(for key: String) -> String {
        SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private static func authority(_ components: URLComponents) -> String {
        var authority = ""
        if let user = components.percentEncodedUser {
            authority += user
            if let password = components.percentEncodedPassword { authority += ":" + password }
            authority += "@"
        }
        authority += components.percentEncodedHost ?? ""
        if let port = components.port { authority += ":\(port)" }
        return authority
    }

    /// Android's `Uri.encode`: everything but `A–Z a–z 0–9 _ - ! . ~ ' ( ) *` is escaped.
    private static let unreserved = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-!.~'()*")

    private static func encode(_ value: String) -> String {
        value.addingPercentEncoding(withAllowedCharacters: unreserved) ?? value
    }
}

/// Which queue entries to download into the stream cache, as Android's
/// `NativeStreamPrefetchPlan`: the current track and the next one always, and one more on an
/// unmetered network.
enum NativeStreamPrefetchPlan {
    static let always = 2
    static let unmeteredExtra = 1

    static func select<T>(_ queue: [T], currentIndex: Int, unmetered: Bool) -> [T] {
        guard currentIndex >= 0, currentIndex < queue.count else { return [] }
        let end = min(queue.count, currentIndex + always + (unmetered ? unmeteredExtra : 0))
        return Array(queue[currentIndex..<end])
    }
}

/// An on-disk LRU cache of whole streamed tracks, with Android's policy (`NativeStreamCache`):
/// 1 GiB in the Caches directory, written only by the prefetcher with complete tracks of at most
/// 250 MiB and stable bytes, so a dropped connection does not stop playback while the current or
/// next track is downloaded. Offline downloads are local files and never pass through here.
///
/// The directory is excluded from backup, and iOS may clear it when the device runs out of space.
/// Each entry is a data file and a small metadata file (length and content type), named by the
/// key's hash; recency is the data file's modification date, which every read refreshes.
///
/// Thread-safe: loaders read it on their queues and the prefetcher writes on its own.
final class NativeStreamCache: @unchecked Sendable {
    static let maxBytes: Int64 = 1024 * 1024 * 1024
    /// A track longer than this (a long DJ mix in FLAC) is streamed, not prefetched.
    static let maxPrefetchBytes: Int64 = 250 * 1024 * 1024
    static let directoryName = "crate-stream-cache"

    struct Entry: Equatable {
        let fileURL: URL
        let length: Int64
        let contentType: String
    }

    private struct Metadata: Codable {
        let length: Int64
        let contentType: String
    }

    let directory: URL
    let maxBytes: Int64
    private let lock = NSLock()
    private let fileManager = FileManager.default

    /// The process-wide cache in Caches; nil when it cannot be created, and playback then streams.
    static let shared: NativeStreamCache? = {
        guard let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first else { return nil }
        return try? NativeStreamCache(directory: caches.appendingPathComponent(directoryName, isDirectory: true))
    }()

    init(directory: URL, maxBytes: Int64 = NativeStreamCache.maxBytes) throws {
        self.directory = directory
        self.maxBytes = maxBytes
        try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)
        var url = directory
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try url.setResourceValues(values)
        sweep()
    }

    /// Drops what an interrupted run left behind: partial downloads (the app was killed during a
    /// prefetch) and data or metadata files without their pair. Then evicts down to the limit.
    private func sweep() {
        lock.lock()
        defer { lock.unlock() }
        let files = (try? fileManager.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)) ?? []
        let names = Set(files.map(\.lastPathComponent))
        for file in files {
            let base = file.deletingPathExtension().lastPathComponent
            let keep: Bool
            switch file.pathExtension {
            case "audio": keep = names.contains(base + ".json")
            case "json": keep = names.contains(base + ".audio")
            default: keep = false
            }
            if !keep { try? fileManager.removeItem(at: file) }
        }
        evictLocked(keeping: nil)
    }

    /// The complete entry for `key`, or nil. A data file whose size does not match its metadata
    /// is dropped.
    func entry(forKey key: String) -> Entry? {
        lock.lock()
        defer { lock.unlock() }
        let (data, meta) = urls(for: key)
        guard
            let metaData = try? Data(contentsOf: meta),
            let metadata = try? JSONDecoder().decode(Metadata.self, from: metaData)
        else { return nil }
        guard size(of: data) == metadata.length, metadata.length > 0 else {
            removeLocked(key)
            return nil
        }
        return Entry(fileURL: data, length: metadata.length, contentType: metadata.contentType)
    }

    /// Marks `key` as just used, so eviction takes it last.
    func touch(_ key: String) {
        lock.lock()
        defer { lock.unlock() }
        try? fileManager.setAttributes([.modificationDate: Date()], ofItemAtPath: urls(for: key).data.path)
    }

    /// Moves a complete download into the cache and evicts the least recently used entries
    /// beyond `maxBytes`. False when it could not be stored.
    @discardableResult
    func store(key: String, file: URL, contentType: String) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        let length = size(of: file)
        guard length > 0, length <= maxBytes else {
            try? fileManager.removeItem(at: file)
            return false
        }
        let (data, meta) = urls(for: key)
        removeLocked(key)
        do {
            try fileManager.moveItem(at: file, to: data)
            try JSONEncoder().encode(Metadata(length: length, contentType: contentType)).write(to: meta, options: .atomic)
            try fileManager.setAttributes([.modificationDate: Date()], ofItemAtPath: data.path)
        } catch {
            removeLocked(key)
            return false
        }
        evictLocked(keeping: data)
        return true
    }

    func remove(_ key: String) {
        lock.lock()
        defer { lock.unlock() }
        removeLocked(key)
    }

    /// Bytes of audio held, for tests and diagnostics.
    var totalBytes: Int64 {
        lock.lock()
        defer { lock.unlock() }
        return dataFiles().reduce(0) { $0 + $1.size }
    }

    /// A scratch file for a download in progress, next to the entries so the move is atomic.
    func temporaryFile() -> URL {
        directory.appendingPathComponent("download-\(UUID().uuidString).part")
    }

    // MARK: - Locked

    private func urls(for key: String) -> (data: URL, meta: URL) {
        let name = NativeStreamCacheKeys.fileName(for: key)
        return (directory.appendingPathComponent(name + ".audio"), directory.appendingPathComponent(name + ".json"))
    }

    private func removeLocked(_ key: String) {
        let (data, meta) = urls(for: key)
        try? fileManager.removeItem(at: data)
        try? fileManager.removeItem(at: meta)
    }

    private func size(of url: URL) -> Int64 {
        ((try? fileManager.attributesOfItem(atPath: url.path))?[.size] as? NSNumber)?.int64Value ?? -1
    }

    private func dataFiles() -> [(url: URL, size: Int64, used: Date)] {
        let keys: [URLResourceKey] = [.fileSizeKey, .contentModificationDateKey]
        let files = (try? fileManager.contentsOfDirectory(at: directory, includingPropertiesForKeys: keys)) ?? []
        return files.filter { $0.pathExtension == "audio" }.map { url in
            let values = try? url.resourceValues(forKeys: Set(keys))
            return (url, Int64(values?.fileSize ?? 0), values?.contentModificationDate ?? .distantPast)
        }
    }

    private func evictLocked(keeping kept: URL?) {
        var files = dataFiles().sorted { $0.used < $1.used }
        var total = files.reduce(0) { $0 + $1.size }
        while total > maxBytes, let oldest = files.first {
            files.removeFirst()
            guard oldest.url != kept else { continue }
            try? fileManager.removeItem(at: oldest.url)
            try? fileManager.removeItem(at: oldest.url.deletingPathExtension().appendingPathExtension("json"))
            total -= oldest.size
        }
    }
}
