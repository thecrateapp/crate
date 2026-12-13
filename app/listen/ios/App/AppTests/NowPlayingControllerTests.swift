import MediaPlayer
import UIKit
import XCTest
@testable import App

@MainActor
final class NowPlayingControllerTests: XCTestCase {
    private var infoCenter: FakeInfoCenter!
    private var commands: FakeRemoteCommands!
    private var artwork: FakeArtworkLoader!
    private var controller: NowPlayingController!

    override func setUp() async throws {
        infoCenter = FakeInfoCenter()
        commands = FakeRemoteCommands()
        artwork = FakeArtworkLoader()
        controller = NowPlayingController(infoCenter: infoCenter, commands: commands, artworkLoader: artwork)
    }

    func testPublishesNothingUntilActivated() {
        controller.update(item())
        XCTAssertNil(infoCenter.nowPlayingInfo)
        XCTAssertFalse(commands.isRegistered)
    }

    func testTheInfoCarriesMediaTypeQueuePositionAndAZeroRateWhileBuffering() {
        let playing = NowPlayingController.info(for: item(), artwork: nil)
        XCTAssertEqual(playing[MPNowPlayingInfoPropertyPlaybackRate] as? Double, 1)
        XCTAssertEqual(playing[MPNowPlayingInfoPropertyDefaultPlaybackRate] as? Double, 1)
        XCTAssertEqual(playing[MPNowPlayingInfoPropertyElapsedPlaybackTime] as? Double, 12.5)
        XCTAssertEqual(playing[MPMediaItemPropertyPlaybackDuration] as? Double, 180)
        XCTAssertEqual(playing[MPNowPlayingInfoPropertyMediaType] as? UInt, MPNowPlayingInfoMediaType.audio.rawValue)
        XCTAssertEqual(playing[MPNowPlayingInfoPropertyPlaybackQueueIndex] as? Int, 2)
        XCTAssertEqual(playing[MPNowPlayingInfoPropertyPlaybackQueueCount] as? Int, 5)

        XCTAssertEqual(NowPlayingController.info(for: item(isBuffering: true), artwork: nil)[MPNowPlayingInfoPropertyPlaybackRate] as? Double, 0)
        XCTAssertEqual(NowPlayingController.info(for: item(isPlaying: false), artwork: nil)[MPNowPlayingInfoPropertyPlaybackRate] as? Double, 0)
    }

    func testLoadsArtworkWithItsAuthorizationOnceAndMergesIt() async throws {
        controller.activate { _ in true }
        controller.update(item())
        controller.update(item())

        XCTAssertEqual(artwork.requests.count, 1)
        XCTAssertEqual(artwork.requests.first?.value(forHTTPHeaderField: "Authorization"), "Bearer art")
        XCTAssertEqual(artwork.requests.first?.url?.absoluteString, "https://api.example/api/albums/1/cover")

        artwork.complete(with: Self.png())
        await drainMainQueue()

        XCTAssertNotNil(infoCenter.nowPlayingInfo?[MPMediaItemPropertyArtwork])
        controller.update(item(isPlaying: false))
        XCTAssertNotNil(infoCenter.nowPlayingInfo?[MPMediaItemPropertyArtwork], "the cached artwork is reused")
        XCTAssertEqual(artwork.requests.count, 1)
    }

    func testFailedArtworkIsNotRequestedAgainUntilItsUrlOrCredentialChanges() async {
        controller.activate { _ in true }
        controller.update(item())
        artwork.complete(with: nil)
        await drainMainQueue()

        controller.update(item(isPlaying: false))
        controller.update(item())
        XCTAssertEqual(artwork.requests.count, 1, "every state change republishes Now Playing")
        XCTAssertNotNil(infoCenter.nowPlayingInfo, "the rest of Now Playing still publishes")

        controller.update(item(authorization: "Bearer renewed"))
        XCTAssertEqual(artwork.requests.count, 2, "a renewed credential retries")
        controller.update(item(artwork: "https://api.example/api/albums/2/cover"))
        XCTAssertEqual(artwork.requests.count, 3)
    }

    func testUndecodableArtworkCountsAsFailed() async {
        controller.activate { _ in true }
        controller.update(item())
        artwork.complete(with: Data("<html>".utf8))
        await drainMainQueue()

        controller.update(item())
        XCTAssertEqual(artwork.requests.count, 1)
        XCTAssertNil(infoCenter.nowPlayingInfo?[MPMediaItemPropertyArtwork])
    }

    func testArtworkAuthorizationGoesOnlyToATrustedOrigin() {
        controller.activate { _ in true }
        controller.update(item(artwork: "http://api.example/api/albums/1/cover"))
        controller.update(item(artwork: "https://user:pass@api.example/api/albums/2/cover"))

        XCTAssertEqual(artwork.requests.count, 2)
        XCTAssertTrue(artwork.requests.allSatisfy { $0.value(forHTTPHeaderField: "Authorization") == nil })
    }

    func testTheArtworkLoaderKeepsTheAuthorizationOnASameOriginRedirect() async throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NowPlayingControllerTests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        try Self.png().write(to: directory.appendingPathComponent("cover.png"))
        let server = try SpikeHTTPServer(root: directory)
        try await server.start()
        defer { server.stop() }
        server.redirect("same", to: "/cover.png", status: "307 Temporary Redirect")

        let data = await load(URLSessionArtworkLoader(), "http://127.0.0.1:\(server.port)/same")

        XCTAssertNotNil(data)
        XCTAssertEqual(server.requests.map(\.path), ["same", "cover.png"])
        XCTAssertEqual(server.requests.map(\.authorized), [true, true])
    }

    func testTheArtworkLoaderDropsTheAuthorizationOnACrossOriginRedirect() async throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NowPlayingControllerTests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        try Self.png().write(to: directory.appendingPathComponent("cover.png"))
        let server = try SpikeHTTPServer(root: directory)
        try await server.start()
        defer { server.stop() }
        server.redirect("other", to: "http://localhost:\(server.port)/cover.png")

        let data = await load(URLSessionArtworkLoader(), "http://127.0.0.1:\(server.port)/other")

        XCTAssertNil(data)
        XCTAssertEqual(server.requests.map(\.path), ["other", "cover.png"])
        XCTAssertEqual(server.requests.map(\.authorized), [true, false])
    }

    func testDeactivatingClearsNowPlayingAndRemovesTheCommands() {
        var received: [NowPlayingCommand] = []
        controller.activate { command in
            received.append(command)
            return true
        }
        controller.update(item())
        XCTAssertTrue(commands.send(.togglePlayPause))

        controller.deactivate()

        XCTAssertEqual(received, [.togglePlayPause])
        XCTAssertNil(infoCenter.nowPlayingInfo)
        XCTAssertFalse(commands.isRegistered)
        controller.update(item())
        XCTAssertNil(infoCenter.nowPlayingInfo)
    }

    func testSystemCommandsEnableToggleAndRestoreThePreviousState() {
        let center = MPRemoteCommandCenter.shared()
        let toggleWasEnabled = center.togglePlayPauseCommand.isEnabled
        let skipWasEnabled = center.skipForwardCommand.isEnabled
        let commands = SystemRemoteCommands(center: center)

        commands.register { _ in true }
        XCTAssertTrue(center.togglePlayPauseCommand.isEnabled)
        XCTAssertTrue(center.changePlaybackPositionCommand.isEnabled)
        XCTAssertFalse(center.skipForwardCommand.isEnabled)

        commands.unregister()
        XCTAssertEqual(center.togglePlayPauseCommand.isEnabled, toggleWasEnabled)
        XCTAssertEqual(center.skipForwardCommand.isEnabled, skipWasEnabled)
    }

    // TEST_GAP: the AirPlay picker is system UI presented from a live window; opening it and
    // routing to a receiver are checked by hand on the device (D-07).
    func testOutputRouteTypesMatchTheMenuKinds() {
        XCTAssertEqual(NativeOutputPicker.routeType(.airPlay), "airplay")
        XCTAssertEqual(NativeOutputPicker.routeType(.bluetoothA2DP), "bluetooth")
        XCTAssertEqual(NativeOutputPicker.routeType(.builtInSpeaker), "speaker")
        XCTAssertEqual(NativeOutputPicker.routeType(.headphones), "wired")
        XCTAssertEqual(NativeOutputPicker.routeType(.carAudio), "car")
        XCTAssertEqual(NativeOutputPicker.routeType(nil), "system")
    }

    func testTheOutputPickerFindsTheSystemButton() {
        let host = UIView(frame: CGRect(x: 0, y: 0, width: 100, height: 100))
        _ = NativeOutputPicker.show(in: host, accessibilityLabel: "label")
        XCTAssertTrue(host.subviews.isEmpty)
    }

    private func load(_ loader: URLSessionArtworkLoader, _ url: String) async -> Data? {
        var request = URLRequest(url: URL(string: url)!)
        request.setValue(SpikeHTTPServer.authorization, forHTTPHeaderField: "Authorization")
        return await withCheckedContinuation { continuation in
            loader.load(request) { continuation.resume(returning: $0) }
        }
    }

    private func item(
        isPlaying: Bool = true,
        isBuffering: Bool = false,
        artwork: String = "https://api.example/api/albums/1/cover",
        authorization: String = "Bearer art"
    ) -> NowPlayingItem {
        NowPlayingItem(
            trackId: "t1",
            title: "Title",
            artist: "Artist",
            album: "Album",
            artwork: artwork,
            artworkAuthorization: authorization,
            durationMs: 180_000,
            positionMs: 12_500,
            isPlaying: isPlaying,
            isBuffering: isBuffering,
            queueIndex: 2,
            queueCount: 5
        )
    }

    private static func png() -> Data {
        UIGraphicsImageRenderer(size: CGSize(width: 4, height: 4)).pngData { context in
            UIColor.red.setFill()
            context.fill(CGRect(x: 0, y: 0, width: 4, height: 4))
        }
    }
}
