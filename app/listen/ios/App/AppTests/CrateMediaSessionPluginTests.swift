import AVFoundation
import Capacitor
import XCTest
@testable import App

/// Drives a loaded plugin the way the system does: Capacitor calls arrive on a background
/// queue and AVAudioSession notifications arrive on arbitrary threads.
final class CrateMediaSessionPluginTests: XCTestCase {
    private var plugin: CrateMediaSessionPlugin!

    override func setUp() {
        super.setUp()
        plugin = CrateMediaSessionPlugin()
        // What Capacitor's internal `load(on:)` does before calling `load()`.
        plugin.eventListeners = [:]
        plugin.retainedEventArguments = [:]
        plugin.load()
        drainMain()
    }

    override func tearDown() {
        stop()
        plugin = nil
        super.tearDown()
    }

    func testMethodsCalledFromTheBridgeQueueResolveOnTheMainThread() {
        for name in ["update", "getCurrentRoute", "getOutputCapabilities", "cancelPendingResume", "stop"] {
            XCTAssertTrue(invokeFromBackground(name, options: ["isPlaying": false]), name)
        }
    }

    func testAPausedUpdateDoesNotActivateTheSession() {
        _ = invokeFromBackground("update", options: ["isPlaying": false])

        XCTAssertFalse(plugin.isAudioSessionActive)
    }

    func testAPlayingUpdateActivatesTheSession() {
        _ = invokeFromBackground("update", options: ["isPlaying": true])

        XCTAssertTrue(plugin.isAudioSessionActive)
    }

    func testUpdatesDuringAnInterruptionDoNotReactivateTheSession() {
        _ = invokeFromBackground("update", options: ["isPlaying": true])
        let pause = listen("control")

        postInterruption(.began)
        wait(for: [pause.expectation], timeout: 5)
        _ = invokeFromBackground("update", options: ["isPlaying": true])
        _ = invokeFromBackground("update", options: ["isPlaying": false])

        XCTAssertEqual(pause.payload?["control"] as? String, "pause")
        XCTAssertEqual(pause.payload?["source"] as? String, "audio-interruption")
        XCTAssertTrue(pause.onMain)
        XCTAssertFalse(plugin.isAudioSessionActive)
        XCTAssertTrue(plugin.isAudioSessionInterrupted)
    }

    func testTheSystemResumeReactivatesAndAsksJsToPlayOnce() {
        _ = invokeFromBackground("update", options: ["isPlaying": true])
        let resume = listen("control") { $0["control"] as? String == "play" }
        postInterruption(.began)
        drainMain()

        postInterruption(.ended, options: .shouldResume)
        wait(for: [resume.expectation], timeout: 5)

        XCTAssertEqual(resume.payload?["control"] as? String, "play")
        XCTAssertEqual(resume.payload?["source"] as? String, "audio-interruption-resume")
        XCTAssertTrue(plugin.isAudioSessionActive)
        XCTAssertFalse(plugin.isAudioSessionInterrupted)
    }

    func testARouteChangeIsReportedOnTheMainThread() {
        let route = listen("routeChanged")

        DispatchQueue.global().async {
            NotificationCenter.default.post(
                name: AVAudioSession.routeChangeNotification,
                object: AVAudioSession.sharedInstance()
            )
        }
        wait(for: [route.expectation], timeout: 5)

        XCTAssertTrue(route.onMain)
        XCTAssertNotNil(route.payload?["route"])
    }

    func testACommandEmittedWithoutAListenerIsNotReplayedLater() {
        _ = invokeFromBackground("update", options: ["isPlaying": true])
        postInterruption(.began)
        drainMain()

        let control = listen("control")
        control.expectation.isInverted = true
        wait(for: [control.expectation], timeout: 0.5)

        XCTAssertNil(control.payload, "a stale command was replayed to a new listener")
    }

    // MARK: - Helpers

    private final class Listener {
        let expectation: XCTestExpectation
        let matches: ([String: Any]) -> Bool
        var payload: [String: Any]?
        var onMain = false

        init(_ expectation: XCTestExpectation, matches: @escaping ([String: Any]) -> Bool) {
            self.expectation = expectation
            self.matches = matches
        }
    }

    private func listen(
        _ event: String,
        matching matches: @escaping ([String: Any]) -> Bool = { _ in true }
    ) -> Listener {
        let listener = Listener(expectation(description: "\(event) emitted"), matches: matches)
        listener.expectation.assertForOverFulfill = false
        let call = CAPPluginCall(
            callbackId: "listener-\(event)-\(UUID().uuidString)",
            methodName: "addListener",
            options: ["eventName": event],
            success: { result, _ in
                guard listener.payload == nil,
                      let data = result?.data as? [String: Any],
                      listener.matches(data) else { return }
                listener.payload = data
                listener.onMain = Thread.isMainThread
                listener.expectation.fulfill()
            },
            error: { _ in }
        )!
        call.keepAlive = true
        plugin.addListener(call)
        return listener
    }

    private func postInterruption(
        _ type: AVAudioSession.InterruptionType,
        options: AVAudioSession.InterruptionOptions = []
    ) {
        var userInfo: [AnyHashable: Any] = [AVAudioSessionInterruptionTypeKey: type.rawValue]
        if type == .ended {
            userInfo[AVAudioSessionInterruptionOptionKey] = options.rawValue
        }
        DispatchQueue.global().async {
            NotificationCenter.default.post(
                name: AVAudioSession.interruptionNotification,
                object: AVAudioSession.sharedInstance(),
                userInfo: userInfo
            )
        }
    }

    @discardableResult
    private func invokeFromBackground(_ name: String, options: [String: Any]) -> Bool {
        let resolved = expectation(description: "\(name) resolves")
        var onMain = false
        let call = CAPPluginCall(
            callbackId: name,
            methodName: name,
            options: options,
            success: { _, _ in
                onMain = Thread.isMainThread
                resolved.fulfill()
            },
            error: { _ in resolved.fulfill() }
        )!
        let plugin = self.plugin!
        let selector = NSSelectorFromString("\(name):")
        DispatchQueue.global().async { _ = plugin.perform(selector, with: call) }
        wait(for: [resolved], timeout: 5)
        return onMain
    }

    private func stop() {
        guard plugin != nil else { return }
        invokeFromBackground("stop", options: [:])
    }

    private func drainMain() {
        let drained = expectation(description: "main queue drained")
        DispatchQueue.global().async { DispatchQueue.main.async { drained.fulfill() } }
        wait(for: [drained], timeout: 5)
    }
}
