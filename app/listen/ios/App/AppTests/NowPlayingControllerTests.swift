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
    func testTheOutputPickerFindsTheSystemButton() {
        let host = UIView(frame: CGRect(x: 0, y: 0, width: 100, height: 100))
        _ = NativeOutputPicker.show(in: host, accessibilityLabel: "label")
        XCTAssertTrue(host.subviews.isEmpty)
    }

    private func item(isPlaying: Bool = true, isBuffering: Bool = false) -> NowPlayingItem {
        NowPlayingItem(
            trackId: "t1",
            title: "Title",
            artist: "Artist",
            album: "Album",
            artwork: "https://api.example/api/albums/1/cover",
            artworkAuthorization: "Bearer art",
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
