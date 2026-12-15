import MediaPlayer
import XCTest
@testable import App

/// Runs inside the host app, where the bridge has loaded CrateMediaSessionPlugin.
final class RemoteCommandConfigurationTests: XCTestCase {
    func testTrackCommandsAreEnabledAndIntervalSkipsAreDisabled() {
        let center = MPRemoteCommandCenter.shared()
        let configured = expectation(description: "remote commands configured by the plugin")
        let deadline = Date().addingTimeInterval(10)
        func poll() {
            if center.nextTrackCommand.isEnabled || Date() > deadline {
                configured.fulfill()
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.1, execute: poll)
            }
        }
        poll()
        wait(for: [configured], timeout: 11)

        XCTAssertTrue(center.nextTrackCommand.isEnabled)
        XCTAssertTrue(center.previousTrackCommand.isEnabled)
        XCTAssertFalse(center.skipForwardCommand.isEnabled)
        XCTAssertFalse(center.skipBackwardCommand.isEnabled)
    }
}
