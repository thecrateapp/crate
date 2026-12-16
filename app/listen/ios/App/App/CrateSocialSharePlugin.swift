import Capacitor
import UIKit

@objc(CrateSocialSharePlugin)
class CrateSocialSharePlugin: CAPPlugin, CAPBridgedPlugin {
    let identifier = "CrateSocialSharePlugin"
    let jsName = "CrateSocialShare"
    let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "canShareInstagramStory", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "shareInstagramStory", returnType: CAPPluginReturnPromise)
    ]

    @objc func canShareInstagramStory(_ call: CAPPluginCall) {
        performOnMain { call.resolve(["available": self.canOpenInstagramStories()]) }
    }

    @objc func shareInstagramStory(_ call: CAPPluginCall) {
        performOnMain { self.share(call) }
    }

    private func share(_ call: CAPPluginCall) {
        guard canOpenInstagramStories() else {
            call.reject("Instagram is not installed")
            return
        }
        guard let pasteboardItem = Self.storyPasteboardItem(
            imageDataUrl: call.getString("imageDataUrl"),
            contentUrl: call.getString("contentUrl")
        ) else {
            call.reject("Missing story image")
            return
        }
        UIPasteboard.general.setItems([pasteboardItem], options: Self.pasteboardOptions(now: Date()))

        guard let url = Self.storiesShareUrl(sourceApplication: Bundle.main.bundleIdentifier) else {
            call.reject("Invalid Instagram Stories URL")
            return
        }
        UIApplication.shared.open(url, options: [:]) { opened in
            if opened {
                call.resolve(["shared": true])
            } else {
                call.reject("Failed to open Instagram Stories")
            }
        }
    }

    private func canOpenInstagramStories() -> Bool {
        guard let url = URL(string: "instagram-stories://share") else { return false }
        return UIApplication.shared.canOpenURL(url)
    }

    /// The Stories hand-off URL. Like Android, the app identifies itself with its bundle id in
    /// `source_application` instead of a Meta app id.
    static func storiesShareUrl(sourceApplication: String?) -> URL? {
        guard var components = URLComponents(string: "instagram-stories://share") else { return nil }
        if let sourceApplication, !sourceApplication.isEmpty {
            components.queryItems = [URLQueryItem(name: "source_application", value: sourceApplication)]
        }
        return components.url
    }

    /// A 1080x1920 story card is a few MiB of PNG; anything far larger is not one.
    static let maxImageBytes = 12 * 1024 * 1024
    static let pasteboardLifetime: TimeInterval = 5 * 60

    /// The story stays on this device only and expires in five minutes, so Universal Clipboard
    /// never copies it to other devices and it does not outlive the hand-off to Instagram.
    static func pasteboardOptions(now: Date) -> [UIPasteboard.OptionsKey: Any] {
        [.localOnly: true, .expirationDate: now.addingTimeInterval(pasteboardLifetime)]
    }

    /// The pasteboard item for Instagram, or nil without a decodable image within the size cap.
    /// The sticker link is kept only for an https URL; another one is dropped and the image is
    /// still shared.
    static func storyPasteboardItem(imageDataUrl: String?, contentUrl: String?) -> [String: Any]? {
        guard let imageDataUrl, let imageData = decodeDataUrl(imageDataUrl) else { return nil }
        var item: [String: Any] = ["com.instagram.sharedSticker.backgroundImage": imageData]
        if let contentUrl = httpsContentUrl(contentUrl) {
            item["com.instagram.sharedSticker.contentURL"] = contentUrl
        }
        return item
    }

    static func httpsContentUrl(_ raw: String?) -> String? {
        guard let raw, let url = URL(string: raw), url.scheme?.lowercased() == "https",
              let host = url.host, !host.isEmpty else { return nil }
        return url.absoluteString
    }

    /// Checks the encoded length before decoding, so an oversized payload is never decoded.
    static func decodeDataUrl(_ dataUrl: String) -> Data? {
        let payload: Substring
        if let commaIndex = dataUrl.firstIndex(of: ",") {
            payload = dataUrl[dataUrl.index(after: commaIndex)...]
        } else {
            payload = Substring(dataUrl)
        }
        guard !payload.isEmpty, payload.utf8.count <= (maxImageBytes / 3 + 1) * 4 else { return nil }
        guard let data = Data(base64Encoded: String(payload)), data.count <= maxImageBytes else { return nil }
        return data
    }
}
