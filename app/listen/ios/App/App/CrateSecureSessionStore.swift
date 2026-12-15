import Foundation
import Security

final class CrateSecureSessionStore {
    private static let keyPattern = try! NSRegularExpression(
        pattern: #"^crate\.(session|oauth)\.[A-Za-z0-9._~-]+$"#
    )
    private static let validPrefixes = Set(["crate.session.", "crate.oauth."])

    private let service: String

    init(service: String = "app.cratemusic.crate") {
        self.service = service
    }

    func get(key: String) throws -> String? {
        try validate(key: key)
        let query = baseQuery(key: key).merging([
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]) { _, new in new }
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound {
            return nil
        }
        guard status == errSecSuccess,
              let data = result as? Data,
              let value = String(data: data, encoding: .utf8) else {
            throw StoreError.keychain
        }
        return value
    }

    func set(key: String, value: String) throws {
        try validate(key: key)
        try validate(value: value)

        let attributes: [String: Any] = [
            kSecValueData as String: Data(value.utf8),
            kSecAttrAccessible as String:
                kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        ]
        let insert = baseQuery(key: key).merging(attributes) { _, new in new }
        let status = SecItemAdd(insert as CFDictionary, nil)
        if status == errSecDuplicateItem {
            guard SecItemUpdate(
                baseQuery(key: key) as CFDictionary,
                attributes as CFDictionary
            ) == errSecSuccess else {
                throw StoreError.keychain
            }
            return
        }
        guard status == errSecSuccess else {
            throw StoreError.keychain
        }
    }

    func remove(key: String) throws {
        try validate(key: key)
        let status = SecItemDelete(baseQuery(key: key) as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw StoreError.keychain
        }
    }

    func listKeys(prefix: String) throws -> [String] {
        try validate(prefix: prefix)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecReturnAttributes as String: true,
            kSecMatchLimit as String: kSecMatchLimitAll
        ]
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound {
            return []
        }
        guard status == errSecSuccess else {
            throw StoreError.keychain
        }

        let rows: [[String: Any]]
        if let multiple = result as? [[String: Any]] {
            rows = multiple
        } else if let single = result as? [String: Any] {
            rows = [single]
        } else {
            rows = []
        }

        return rows.compactMap { $0[kSecAttrAccount as String] as? String }
            .filter { $0.hasPrefix(prefix) && Self.isValidKey($0) }
            .sorted()
    }

    @discardableResult
    func clearPrefix(_ prefix: String) throws -> Int {
        let matching = try listKeys(prefix: prefix)
        for key in matching {
            try remove(key: key)
        }
        return matching.count
    }

    private func baseQuery(key: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: key
        ]
    }

    private func validate(key: String) throws {
        guard Self.isValidKey(key) else {
            throw StoreError.invalidKey
        }
    }

    private func validate(prefix: String) throws {
        guard Self.validPrefixes.contains(prefix) else {
            throw StoreError.invalidPrefix
        }
    }

    private func validate(value: String) throws {
        guard !value.isEmpty,
              value.utf8.count <= 65_536,
              let data = value.data(using: .utf8),
              (try? JSONSerialization.jsonObject(with: data)) != nil else {
            throw StoreError.invalidValue
        }
    }

    private static func isValidKey(_ key: String) -> Bool {
        let range = NSRange(key.startIndex..<key.endIndex, in: key)
        return keyPattern.firstMatch(in: key, range: range) != nil
    }

    private enum StoreError: Error {
        case invalidKey
        case invalidPrefix
        case invalidValue
        case keychain
    }
}

/// Clears a session the Keychain kept across an uninstall.
///
/// Keychain items outlive the app, so a reinstall would silently resume the previous owner's
/// `crate.session.*` and `crate.oauth.*` entries. UserDefaults live in the app container and go
/// with it, so a marker there tells a fresh install from a running one.
///
/// Builds released before this marker existed have no marker either, and an update must keep
/// their session. Those installs are recognised by data only a launched app leaves in its own
/// container: WebKit's website data (`Library/WebKit`, `Library/Caches/WebKit`), which holds
/// Listen's `localStorage`, and the offline media under `Documents/offline-media`. A fresh
/// container has none of them when `application(_:didFinishLaunchingWithOptions:)` runs, because
/// the WebView is created only after it returns. Any of them adopts the install without clearing.
///
/// UserDefaults read as empty before the first unlock after a reboot (a background relaunch), so
/// the caller runs this only while protected data is available. The marker is written only after
/// the Keychain was cleared, so a failed clear is retried on the next launch.
struct CrateSessionInstallGuard {
    static let markerKey = "app.cratemusic.crate.install-marker.v1"
    static let sessionPrefixes = ["crate.session.", "crate.oauth."]

    enum Outcome: Equatable {
        case alreadyMarked
        case adoptedExistingInstall
        case clearedOrphanedSession(removed: Int)
        case failed
    }

    let defaults: UserDefaults
    let store: CrateSecureSessionStore
    let hasPriorInstallData: () -> Bool

    static var live: CrateSessionInstallGuard {
        CrateSessionInstallGuard(
            defaults: .standard,
            store: CrateSecureSessionStore(),
            hasPriorInstallData: { priorInstallData(in: containerDirectories()) }
        )
    }

    @discardableResult
    func run() -> Outcome {
        if defaults.bool(forKey: Self.markerKey) { return .alreadyMarked }
        if hasPriorInstallData() {
            defaults.set(true, forKey: Self.markerKey)
            return .adoptedExistingInstall
        }
        do {
            var removed = 0
            for prefix in Self.sessionPrefixes {
                removed += try store.clearPrefix(prefix)
            }
            defaults.set(true, forKey: Self.markerKey)
            return .clearedOrphanedSession(removed: removed)
        } catch {
            return .failed
        }
    }

    /// The directories whose presence proves an earlier launch of this install.
    static func containerDirectories(fileManager: FileManager = .default) -> [URL] {
        let library = fileManager.urls(for: .libraryDirectory, in: .userDomainMask)[0]
        let documents = fileManager.urls(for: .documentDirectory, in: .userDomainMask)[0]
        return [
            library.appendingPathComponent("WebKit", isDirectory: true),
            library.appendingPathComponent("Caches/WebKit", isDirectory: true),
            documents.appendingPathComponent("offline-media", isDirectory: true),
        ]
    }

    static func priorInstallData(in directories: [URL], fileManager: FileManager = .default) -> Bool {
        directories.contains { fileManager.fileExists(atPath: $0.path) }
    }
}
