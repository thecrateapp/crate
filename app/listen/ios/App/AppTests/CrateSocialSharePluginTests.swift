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

    func testTheStoriesUrlIdentifiesTheAppByItsBundleId() {
        XCTAssertEqual(
            CrateSocialSharePlugin.storiesShareUrl(sourceApplication: "app.cratemusic.crate")?.absoluteString,
            "instagram-stories://share?source_application=app.cratemusic.crate"
        )
        XCTAssertEqual(
            CrateSocialSharePlugin.storiesShareUrl(sourceApplication: nil)?.absoluteString,
            "instagram-stories://share"
        )
    }

    func testThePasteboardItemStaysOnTheDeviceAndExpires() {
        let now = Date(timeIntervalSince1970: 1_000)
        let options = CrateSocialSharePlugin.pasteboardOptions(now: now)

        XCTAssertEqual(options[.localOnly] as? Bool, true)
        XCTAssertEqual(options[.expirationDate] as? Date, now.addingTimeInterval(300))
    }

    func testOnlyAnHttpsContentUrlBecomesTheStickerLink() {
        let image = "data:image/png;base64,AA=="
        let https = CrateSocialSharePlugin.storyPasteboardItem(imageDataUrl: image, contentUrl: "https://listen.example/album/1")
        let http = CrateSocialSharePlugin.storyPasteboardItem(imageDataUrl: image, contentUrl: "http://192.168.1.2/album/1")
        let script = CrateSocialSharePlugin.storyPasteboardItem(imageDataUrl: image, contentUrl: "javascript:alert(1)")

        XCTAssertEqual(https?["com.instagram.sharedSticker.contentURL"] as? String, "https://listen.example/album/1")
        XCTAssertNil(http?["com.instagram.sharedSticker.contentURL"])
        XCTAssertNil(script?["com.instagram.sharedSticker.contentURL"])
        XCTAssertEqual(http?["com.instagram.sharedSticker.backgroundImage"] as? Data, Data([0]))
    }

    func testAnImageOverTheCapOrUndecodableIsRefused() {
        let cap = CrateSocialSharePlugin.maxImageBytes
        let atCap = Data(count: cap).base64EncodedString()
        let overCap = Data(count: cap + 1).base64EncodedString()

        XCTAssertEqual(CrateSocialSharePlugin.decodeDataUrl("data:image/png;base64,\(atCap)")?.count, cap)
        XCTAssertNil(CrateSocialSharePlugin.decodeDataUrl("data:image/png;base64,\(overCap)"))
        XCTAssertNil(CrateSocialSharePlugin.decodeDataUrl("data:image/png;base64,not base64"))
        XCTAssertNil(CrateSocialSharePlugin.storyPasteboardItem(imageDataUrl: nil, contentUrl: nil))
    }
}
