import Capacitor
import XCTest
@testable import App

/// Runs in the host app, where AppDelegate configured the shared Cast context and no
/// Cast session exists. Methods are invoked from a background queue, as Capacitor's
/// bridge queue does, and must answer on the main thread without hanging.
///
/// The test bundle links its own copy of the static Google Cast SDK (`-ObjC`), so these
/// tests never call GCK directly: they go through the plugin, which uses the app's copy.
final class CrateCastPluginTests: XCTestCase {
    private var plugin: CrateCastPlugin!

    override func setUp() {
        super.setUp()
        plugin = CrateCastPlugin()
    }

    override func tearDown() {
        plugin = nil
        super.tearDown()
    }

    func testTheSharedCastContextIsConfiguredAtLaunch() {
        XCTAssertTrue(CrateCastPlugin.isSharedCastContextConfigured)
    }

    func testEveryMethodWithoutASessionResolvesOnTheMainThread() {
        let methods: [(String, [String: Any], (CrateCastPlugin) -> (CAPPluginCall) -> Void)] = [
            ("play", [:], { $0.play }),
            ("pause", [:], { $0.pause }),
            ("seek", ["currentTime": 10], { $0.seek }),
            ("setVolume", ["volume": 0.5], { $0.setVolume }),
            ("stop", [:], { $0.stop }),
            ("getQueueSnapshot", [:], { $0.getQueueSnapshot }),
            ("queueInsert", ["items": []], { $0.queueInsert }),
            ("queueRemove", ["itemIds": [1]], { $0.queueRemove }),
            ("queueReorder", ["itemIds": [1]], { $0.queueReorder }),
            ("queueSetRepeatMode", ["repeatMode": "all"], { $0.queueSetRepeatMode }),
            ("queueNext", [:], { $0.queueNext }),
            ("queuePrevious", [:], { $0.queuePrevious }),
            ("queueJumpTo", ["index": 0], { $0.queueJumpTo }),
            ("endSession", [:], { $0.endSession }),
            ("getCapabilities", [:], { $0.getCapabilities })
        ]

        for (name, options, method) in methods {
            let result = invokeFromBackground(name, options: options, method: method)
            XCTAssertTrue(result.onMain, "\(name) resolved off the main thread")
            XCTAssertNotNil(result.payload, "\(name) did not resolve")
        }
    }

    func testQueueMutationsWithoutTheirArgumentsResolveInsteadOfHanging() {
        let cases: [(String, (CrateCastPlugin) -> (CAPPluginCall) -> Void)] = [
            ("queueInsert", { $0.queueInsert }),
            ("queueRemove", { $0.queueRemove }),
            ("queueReorder", { $0.queueReorder })
        ]

        for (name, method) in cases {
            let result = invokeFromBackground(name, options: [:], method: method)
            XCTAssertEqual(result.payload?["ok"] as? Bool, false, name)
            XCTAssertTrue(result.onMain, name)
        }
    }

    func testEndingWithoutASessionSucceeds() {
        let result = invokeFromBackground("endSession", options: [:]) { $0.endSession }

        XCTAssertEqual(result.payload?["ok"] as? Bool, true)
    }

    func testQueueItemIDsRejectsMissingOrNonNumericValues() {
        XCTAssertNil(CrateCastPlugin.queueItemIDs(nil))
        XCTAssertNil(CrateCastPlugin.queueItemIDs([1, "2"]))
        XCTAssertEqual(CrateCastPlugin.queueItemIDs([1, 2]), [1, 2])
        XCTAssertEqual(CrateCastPlugin.queueItemIDs([]), [])
    }

    func testReceiverApplicationIDFallsBackToTheDefaultReceiver() {
        XCTAssertEqual(
            CrateCastPlugin.receiverApplicationID(bundle: Bundle(for: Self.self)),
            "CC1AD845"
        )
    }

    func testClosingTheCastDialogWithoutAReceiverResolvesTheRequestAtOnce() {
        let resolved = expectation(description: "requestSession resolves")
        var payload: [String: Any]?
        let call = pendingCall("requestSession") { payload = $0; resolved.fulfill() }
        var presented = false

        plugin.awaitSessionFromDialog(call) { presented = true }
        NotificationCenter.default.post(name: CrateCastPlugin.castDialogDidHideNotification, object: nil)
        wait(for: [resolved], timeout: CrateCastPlugin.dialogDismissGraceSeconds + 2)

        XCTAssertTrue(presented)
        XCTAssertEqual(payload?["ok"] as? Bool, false)
        XCTAssertEqual(payload?["message"] as? String, "Cast session was not started.")
    }

    func testARequestWaitsWhileTheDialogIsOpen() {
        let resolved = expectation(description: "requestSession resolves")
        resolved.isInverted = true
        let call = pendingCall("requestSession") { _ in resolved.fulfill() }

        plugin.awaitSessionFromDialog(call) {}
        wait(for: [resolved], timeout: CrateCastPlugin.dialogDismissGraceSeconds + 1)
    }

    func testOnlyADisconnectedSessionManagerCountsAsNoReceiverPicked() {
        XCTAssertTrue(CrateCastPlugin.isSessionIdle(.disconnected))
        XCTAssertFalse(CrateCastPlugin.isSessionIdle(.connecting))
        XCTAssertFalse(CrateCastPlugin.isSessionIdle(.connected))
    }

    func testAPluginReleasedOffTheMainThreadStopsObservingTheDialog() {
        var released: CrateCastPlugin? = CrateCastPlugin()
        released?.awaitSessionFromDialog(pendingCall("requestSession") { _ in }) {}
        plugin = nil
        let gone = expectation(description: "released off main")
        DispatchQueue.global().async {
            released = nil
            gone.fulfill()
        }
        wait(for: [gone], timeout: 5)

        NotificationCenter.default.post(name: CrateCastPlugin.castDialogDidHideNotification, object: nil)
        XCTAssertNil(released)
    }

    private func pendingCall(_ name: String, resolved: @escaping ([String: Any]?) -> Void) -> CAPPluginCall {
        CAPPluginCall(
            callbackId: name,
            methodName: name,
            options: [:],
            success: { result, _ in resolved(result?.data as? [String: Any]) },
            error: { _ in resolved(nil) }
        )!
    }

    private func invokeFromBackground(
        _ name: String,
        options: [String: Any],
        method: @escaping (CrateCastPlugin) -> (CAPPluginCall) -> Void
    ) -> (payload: [String: Any]?, onMain: Bool) {
        let resolved = expectation(description: "\(name) resolves")
        var payload: [String: Any]?
        var onMain = false
        let call = CAPPluginCall(
            callbackId: name,
            methodName: name,
            options: options,
            success: { result, _ in
                payload = result?.data as? [String: Any]
                onMain = Thread.isMainThread
                resolved.fulfill()
            },
            error: { _ in
                onMain = Thread.isMainThread
                resolved.fulfill()
            }
        )!
        // The background block holds the plugin weakly and drops its temporary strong reference
        // before signalling, so the plugin is never deallocated off the main thread: Google
        // Cast asserts that its listener removal in deinit runs on main.
        let returned = expectation(description: "\(name) returns")
        let plugin = self.plugin!
        DispatchQueue.global().async { [weak plugin] in
            if let plugin { method(plugin)(call) }
            returned.fulfill()
        }
        wait(for: [resolved, returned], timeout: 5)
        return (payload, onMain)
    }
}
