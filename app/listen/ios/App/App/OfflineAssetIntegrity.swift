import Foundation

enum OfflineAssetIntegrity {
    /// A 0-byte file is never a valid asset, even when we have no expected
    /// size to compare against — it means a download that started and
    /// produced an empty file, not one that legitimately has no content.
    static func isValid(size: Int64, expected: Int64) -> Bool {
        size > 0 && (expected <= 0 || size == expected)
    }

    static func excludeFromBackup(url: URL) throws {
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var mutableUrl = url
        try mutableUrl.setResourceValues(values)
    }

    /// True when `url` stays inside `root` once symlinks are resolved. Paths with `..` are
    /// rejected outright: collapsing them lexically before resolving a symlink would judge a
    /// different path than the one the kernel opens.
    static func isContained(_ url: URL, in root: URL) -> Bool {
        guard !url.pathComponents.contains("..") else { return false }
        let rootPath = canonicalPath(root)
        let path = canonicalPath(url)
        return path.hasPrefix(rootPath.hasSuffix("/") ? rootPath : rootPath + "/")
    }

    /// Resolves symlinks in the deepest existing ancestor, then appends the missing components:
    /// `resolvingSymlinksInPath()` leaves a path untouched when its last component is missing.
    static func canonicalPath(_ url: URL) -> String {
        var existing = url.standardizedFileURL
        var missing: [String] = []
        while !FileManager.default.fileExists(atPath: existing.path), existing.pathComponents.count > 1 {
            missing.insert(existing.lastPathComponent, at: 0)
            existing.deleteLastPathComponent()
        }
        var resolved = existing.resolvingSymlinksInPath()
        for component in missing {
            resolved.appendPathComponent(component)
        }
        return resolved.standardizedFileURL.path
    }
}
