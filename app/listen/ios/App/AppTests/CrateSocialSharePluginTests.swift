import Capacitor
import XCTest
@testable import App

final class CrateSocialSharePluginTests: XCTestCase {
    func testAvailabilityIsResolvedOnTheMainThreadWhenCalledFromTheBridgeQueue() {
        let plugin = CrateSocialSharePlugin()
        let resolved = expectation(description: "availability resolves")
        var onMain = false
        var available: Bool?
        let call = CAPPluginCall(
            callbackId: "canShareInstagramStory",
            methodName: "canShareInstagramStory",
            options: [:],
            success: { result, _ in
                onMain = Thread.isMainThread
                available = result?.data?["available"] as? Bool
                resolved.fulfill()
            },
            error: { _ in resolved.fulfill() }
        )!

        DispatchQueue.global().async { plugin.canShareInstagramStory(call) }
        wait(for: [resolved], timeout: 5)

        XCTAssertTrue(onMain)
        XCTAssertEqual(available, false, "Instagram is not installed in the simulator")
    }

    func testSharingWithoutInstagramRejectsOnTheMainThread() {
        let plugin = CrateSocialSharePlugin()
        let rejected = expectation(description: "share rejects")
        var onMain = false
        let call = CAPPluginCall(
            callbackId: "shareInstagramStory",
            methodName: "shareInstagramStory",
            options: ["imageDataUrl": "data:image/png;base64,AA=="],
            success: { _, _ in rejected.fulfill() },
            error: { _ in
                onMain = Thread.isMainThread
                rejected.fulfill()
            }
        )!

        DispatchQueue.global().async { plugin.shareInstagramStory(call) }
        wait(for: [rejected], timeout: 5)

        XCTAssertTrue(onMain)
    }
}
