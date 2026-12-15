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
            return OfflineAssetIntegrity.isContained(url, in: offlineRoot)
        default:
            return false
        }
    }
}
