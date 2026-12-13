import Foundation
import MediaPlayer
import UIKit

protocol NowPlayingInfoPublishing: AnyObject {
    var nowPlayingInfo: [String: Any]? { get set }
}

extension MPNowPlayingInfoCenter: NowPlayingInfoPublishing {}

enum NowPlayingCommand: Equatable, Sendable {
    case play
    case pause
    case togglePlayPause
    case next
    case previous
    case seek(positionMs: Int64)
}

@MainActor
protocol RemoteCommandRegistering: AnyObject {
    func register(_ handler: @escaping @MainActor (NowPlayingCommand) -> Bool)
    func unregister()
}

/// Adds targets to the shared remote command center and removes exactly those on unregister,
/// restoring each command's previous enabled state.
@MainActor
final class SystemRemoteCommands: RemoteCommandRegistering {
    private let center: MPRemoteCommandCenter
    private var targets: [(MPRemoteCommand, Any)] = []
    private var previouslyEnabled: [(MPRemoteCommand, Bool)] = []

    init(center: MPRemoteCommandCenter = .shared()) {
        self.center = center
    }

    func register(_ handler: @escaping @MainActor (NowPlayingCommand) -> Bool) {
        unregister()
        let mapped: [(MPRemoteCommand, (MPRemoteCommandEvent) -> NowPlayingCommand?)] = [
            (center.playCommand, { _ in .play }),
            (center.pauseCommand, { _ in .pause }),
            (center.togglePlayPauseCommand, { _ in .togglePlayPause }),
            (center.nextTrackCommand, { _ in .next }),
            (center.previousTrackCommand, { _ in .previous }),
            (center.changePlaybackPositionCommand, { event in
                (event as? MPChangePlaybackPositionCommandEvent).map {
                    .seek(positionMs: Int64(($0.positionTime * 1000).rounded()))
                }
            }),
        ]
        for (command, map) in mapped {
            previouslyEnabled.append((command, command.isEnabled))
            command.isEnabled = true
            let target = command.addTarget { event in
                guard let mappedCommand = map(event) else { return .commandFailed }
                let handled = MainActor.assumeIsolated { handler(mappedCommand) }
                return handled ? .success : .noActionableNowPlayingItem
            }
            targets.append((command, target))
        }
        for command in [center.skipForwardCommand, center.skipBackwardCommand, center.seekForwardCommand, center.seekBackwardCommand] {
            previouslyEnabled.append((command, command.isEnabled))
            command.isEnabled = false
        }
    }

    func unregister() {
        for (command, target) in targets {
            command.removeTarget(target)
        }
        targets.removeAll()
        for (command, enabled) in previouslyEnabled.reversed() {
            command.isEnabled = enabled
        }
        previouslyEnabled.removeAll()
    }
}

protocol NowPlayingArtworkLoading: AnyObject {
    func load(_ request: URLRequest, completion: @escaping @Sendable (Data?) -> Void)
}

/// Artwork requests carry the track's artwork authorization only in memory: ephemeral session,
/// no cache, no cookies, and the Authorization follows a redirect only within its trusted origin.
final class URLSessionArtworkLoader: NowPlayingArtworkLoading {
    private final class RedirectPolicy: NSObject, URLSessionTaskDelegate {
        func urlSession(
            _ session: URLSession,
            task: URLSessionTask,
            willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest,
            completionHandler: @escaping (URLRequest?) -> Void
        ) {
            guard let original = task.originalRequest else {
                completionHandler(nil)
                return
            }
            completionHandler(NativeTrustedOrigin.redirect(request, from: original))
        }
    }

    private let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        return URLSession(configuration: configuration, delegate: RedirectPolicy(), delegateQueue: nil)
    }()

    deinit {
        session.finishTasksAndInvalidate()
    }

    func load(_ request: URLRequest, completion: @escaping @Sendable (Data?) -> Void) {
        if request.url?.isFileURL == true, let url = request.url {
            DispatchQueue.global(qos: .utility).async { completion(try? Data(contentsOf: url)) }
            return
        }
        session.dataTask(with: request) { data, response, _ in
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            completion((200..<300).contains(status) ? data : nil)
        }.resume()
    }
}

struct NowPlayingItem: Equatable {
    let trackId: String
    let title: String
    let artist: String
    let album: String
    let artwork: String
    let artworkAuthorization: String
    let durationMs: Int64
    let positionMs: Int64
    let isPlaying: Bool
    let isBuffering: Bool
    let queueIndex: Int
    let queueCount: Int
    /// The deck's tempo: the system extrapolates the elapsed time with it.
    var rate: Float = 1
}

/// Publishes Now Playing and handles remote commands while native playback owns them.
/// Deactivated, it clears Now Playing and removes its command targets.
@MainActor
final class NowPlayingController {
    private let infoCenter: NowPlayingInfoPublishing
    private let commands: RemoteCommandRegistering
    private let artworkLoader: NowPlayingArtworkLoading
    private var artworkState: MediaSessionArtworkState
    private var cachedArtworkUrl: String?
    private var cachedArtwork: MPMediaItemArtwork?
    /// The last artwork that could not be loaded or decoded, with the credential it was asked
    /// with. Every state change republishes Now Playing; it is not requested again until the URL
    /// or the credential changes.
    private var failedArtwork: (url: String, authorization: String)?
    private var item: NowPlayingItem?
    private(set) var isActive = false

    init(
        infoCenter: NowPlayingInfoPublishing = MPNowPlayingInfoCenter.default(),
        commands: RemoteCommandRegistering,
        artworkLoader: NowPlayingArtworkLoading = URLSessionArtworkLoader(),
        artworkState: MediaSessionArtworkState = MediaSessionArtworkState()
    ) {
        self.infoCenter = infoCenter
        self.commands = commands
        self.artworkLoader = artworkLoader
        self.artworkState = artworkState
    }

    func activate(_ handler: @escaping @MainActor (NowPlayingCommand) -> Bool) {
        guard !isActive else { return }
        isActive = true
        commands.register(handler)
    }

    func deactivate() {
        guard isActive else { return }
        isActive = false
        commands.unregister()
        artworkState.stop()
        failedArtwork = nil
        item = nil
        infoCenter.nowPlayingInfo = nil
    }

    func update(_ item: NowPlayingItem?) {
        guard isActive else { return }
        guard let item else {
            self.item = nil
            artworkState.stop()
            infoCenter.nowPlayingInfo = nil
            return
        }
        self.item = item
        if item.artwork == cachedArtworkUrl, let cachedArtwork {
            artworkState.cancelPendingRequest()
            infoCenter.nowPlayingInfo = Self.info(for: item, artwork: cachedArtwork)
        } else {
            infoCenter.nowPlayingInfo = Self.info(for: item, artwork: nil)
            if let failedArtwork, failedArtwork.url == item.artwork, failedArtwork.authorization == item.artworkAuthorization {
                artworkState.cancelPendingRequest()
                return
            }
            loadArtwork(for: item)
        }
    }

    /// The system extrapolates the elapsed time from the rate, so the rate is 0 while
    /// buffering: otherwise the lock screen runs ahead of the audio.
    static func info(for item: NowPlayingItem, artwork: MPMediaItemArtwork?) -> [String: Any] {
        var info: [String: Any] = [
            MPMediaItemPropertyTitle: item.title,
            MPMediaItemPropertyArtist: item.artist,
            MPMediaItemPropertyAlbumTitle: item.album,
            MPNowPlayingInfoPropertyMediaType: MPNowPlayingInfoMediaType.audio.rawValue,
            MPNowPlayingInfoPropertyElapsedPlaybackTime: Double(max(0, item.positionMs)) / 1000,
            MPNowPlayingInfoPropertyPlaybackRate: item.isPlaying && !item.isBuffering ? Double(item.rate) : 0.0,
            MPNowPlayingInfoPropertyDefaultPlaybackRate: 1.0,
        ]
        if item.durationMs > 0 {
            info[MPMediaItemPropertyPlaybackDuration] = Double(item.durationMs) / 1000
        }
        if item.queueCount > 0, item.queueIndex >= 0 {
            info[MPNowPlayingInfoPropertyPlaybackQueueIndex] = item.queueIndex
            info[MPNowPlayingInfoPropertyPlaybackQueueCount] = item.queueCount
        }
        if let artwork {
            info[MPMediaItemPropertyArtwork] = artwork
        }
        return info
    }

    private func loadArtwork(for item: NowPlayingItem) {
        guard let request = artworkState.beginRequest(for: item.artwork) else { return }
        var urlRequest = URLRequest(url: request.url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        if !item.artworkAuthorization.isEmpty, NativeTrustedOrigin.isTrusted(request.url) {
            urlRequest.setValue(item.artworkAuthorization, forHTTPHeaderField: "Authorization")
        }
        let authorization = item.artworkAuthorization
        artworkLoader.load(urlRequest) { [weak self] data in
            let image = data.flatMap { ArtworkDownsampler.decode(data: $0) }.map(UIImage.init(cgImage:))
            enqueueOnMainActor {
                self?.artworkLoaded(image, request: request, authorization: authorization)
            }
        }
    }

    private func artworkLoaded(_ image: UIImage?, request: MediaSessionArtworkRequest, authorization: String) {
        guard isActive, artworkState.complete(request) else { return }
        guard let image else {
            failedArtwork = (request.urlString, authorization)
            return
        }
        failedArtwork = nil
        let artwork = MPMediaItemArtwork(boundsSize: image.size) { _ in image }
        cachedArtworkUrl = request.urlString
        cachedArtwork = artwork
        guard let item, item.artwork == request.urlString else { return }
        infoCenter.nowPlayingInfo = Self.info(for: item, artwork: artwork)
    }
}
