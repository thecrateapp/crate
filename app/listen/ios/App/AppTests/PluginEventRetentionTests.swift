import XCTest
@testable import App

final class PluginEventRetentionTests: XCTestCase {
    func testOnlyTheCastSessionStateIsRetained() {
        XCTAssertTrue(PluginEventRetention.retains("sessionChanged"))
    }

    func testCommandsAndHighFrequencyStateAreNotRetained() {
        for event in ["control", "routeChanged", "playbackState", "protocolMessage"] {
            XCTAssertFalse(PluginEventRetention.retains(event), event)
        }
    }
}
