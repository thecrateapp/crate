import Foundation

struct CrateMediaSessionArtworkRequest {
    let id: Int
    let url: URL
    let urlString: String
}

struct CrateMediaSessionArtworkState {
    /// Offline artwork lives under Capacitor's `Directory.Data` (Documents) in `offline-media/`.
    static let defaultOfflineRoot = FileManager.default
        .urls(for: .documentDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("offline-media", isDirectory: true)

    private var requestId = 0
    private(set) var pendingUrl: String?
    private let offlineRoot: URL

    init(offlineRoot: URL = defaultOfflineRoot) {
        self.offlineRoot = offlineRoot
    }

    mutating func beginRequest(for artworkUrl: String) -> CrateMediaSessionArtworkRequest? {
        if pendingUrl == artworkUrl {
            return nil
        }
        requestId += 1
        pendingUrl = nil
        guard !artworkUrl.isEmpty, let url = URL(string: artworkUrl), isAllowed(url) else {
            return nil
        }
        pendingUrl = artworkUrl
        return CrateMediaSessionArtworkRequest(
            id: requestId,
            url: url,
            urlString: artworkUrl
        )
    }

    func isCurrent(_ id: Int) -> Bool {
        id == requestId
    }

    mutating func complete(_ request: CrateMediaSessionArtworkRequest) -> Bool {
        guard isCurrent(request.id), pendingUrl == request.urlString else {
            return false
        }
        pendingUrl = nil
        return true
    }

    mutating func cancelPendingRequest() {
        guard pendingUrl != nil else { return }
        requestId += 1
        pendingUrl = nil
    }

    mutating func stop() {
        requestId += 1
        pendingUrl = nil
    }

    private func isAllowed(_ url: URL) -> Bool {
        switch url.scheme?.lowercased() {
        case "http", "https":
            return url.host != nil
        case "file":
            let root = Self.canonicalPath(offlineRoot)
            let path = Self.canonicalPath(url)
            return path.hasPrefix(root.hasSuffix("/") ? root : root + "/")
        default:
            return false
        }
    }

    /// Resolves symlinks in the deepest existing ancestor, then appends the missing components:
    /// `resolvingSymlinksInPath()` leaves a path untouched when its last component is missing.
    private static func canonicalPath(_ url: URL) -> String {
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
