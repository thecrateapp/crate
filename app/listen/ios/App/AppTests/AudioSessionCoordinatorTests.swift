import AVFoundation
import XCTest
@testable import App

@MainActor
final class AudioSessionCoordinatorTests: XCTestCase {
    private final class Delegate: AudioSessionCoordinatorDelegate {
        var calls: [String] = []
        func audioSessionRequestsPause(_ reason: AudioSessionPauseReason) { calls.append("pause:\(reason)") }
        func audioSessionRequestsResume() { calls.append("resume") }
        func audioSessionMediaServicesWereReset() { calls.append("reset") }
    }

    private var session: FakeAudioSession!
    private var notifications: NotificationCenter!
    private var delegate: Delegate!
    private var coordinator: AudioSessionCoordinator!

    override func setUp() async throws {
        session = FakeAudioSession()
        notifications = NotificationCenter()
        delegate = Delegate()
        coordinator = AudioSessionCoordinator(session: session, notificationCenter: notifications)
        coordinator.delegate = delegate
    }

    func testIgnoresEverythingUntilClaimed() async {
        coordinator.playbackChanged(isPlaying: true)
        post(.began)
        await drainMainQueue()

        XCTAssertEqual(session.configureCount, 0)
        XCTAssertTrue(session.activeCalls.isEmpty)
        XCTAssertTrue(delegate.calls.isEmpty)
    }

    func testConfiguresOnceAndActivatesOnlyWhenPlaybackStarts() {
        coordinator.claim()
        coordinator.claim()
        coordinator.playbackChanged(isPlaying: false)
        XCTAssertEqual(session.configureCount, 1)
        XCTAssertTrue(session.activeCalls.isEmpty)

        coordinator.playbackChanged(isPlaying: true)
        coordinator.playbackChanged(isPlaying: true)
        XCTAssertEqual(session.activeCalls, [true])
        XCTAssertTrue(coordinator.isActive)

        coordinator.release()
        XCTAssertEqual(session.activeCalls, [true, false])
        XCTAssertFalse(coordinator.isClaimed)
    }

    func testALatePlayingUpdateDuringAnInterruptionDoesNotActivate() async {
        coordinator.claim()
        coordinator.playbackChanged(isPlaying: true)
        post(.began)
        await drainMainQueue()

        coordinator.playbackChanged(isPlaying: true)
        XCTAssertEqual(session.activeCalls, [true])
        XCTAssertEqual(delegate.calls, ["pause:interruption"])

        coordinator.playbackChanged(isPlaying: false)
        coordinator.playbackChanged(isPlaying: true)
        XCTAssertEqual(session.activeCalls, [true, true], "after the pause, playing is a user resume")
    }

    func testResumesOnceWhenTheSystemEndsTheInterruptionWithShouldResume() async {
        coordinator.claim()
        coordinator.playbackChanged(isPlaying: true)
        post(.began)
        await drainMainQueue()

        post(.ended, shouldResume: true)
        post(.ended, shouldResume: true)
        await drainMainQueue()

        XCTAssertEqual(delegate.calls, ["pause:interruption", "resume"])
        XCTAssertEqual(session.activeCalls, [true, true])
    }

    func testAFailedActivationCanBeRetried() {
        session.failActivation = true
        coordinator.claim()
        coordinator.playbackChanged(isPlaying: true)
        XCTAssertFalse(coordinator.isActive)

        session.failActivation = false
        coordinator.playbackChanged(isPlaying: true)
        XCTAssertTrue(coordinator.isActive)
    }

    func testAMediaServicesResetReconfiguresAndAsksForNewDecks() async {
        coordinator.claim()
        coordinator.playbackChanged(isPlaying: true)

        notifications.post(name: AVAudioSession.mediaServicesWereResetNotification, object: nil)
        await drainMainQueue()

        XCTAssertEqual(session.configureCount, 2)
        XCTAssertEqual(delegate.calls, ["reset"])
        XCTAssertFalse(coordinator.isActive)
        coordinator.playbackChanged(isPlaying: true)
        XCTAssertEqual(session.activeCalls, [true, true])
    }

    func testReleasingStopsObservingNotifications() async {
        coordinator.claim()
        coordinator.release()
        post(.began)
        await drainMainQueue()
        XCTAssertTrue(delegate.calls.isEmpty)
    }

    func testOnlyALostExternalOutputPauses() {
        XCTAssertTrue(NativeRouteChangePolicy.shouldPause(reason: .oldDeviceUnavailable, previousOutputs: [.headphones]))
        XCTAssertTrue(NativeRouteChangePolicy.shouldPause(reason: .oldDeviceUnavailable, previousOutputs: [.bluetoothA2DP]))
        XCTAssertTrue(NativeRouteChangePolicy.shouldPause(reason: .oldDeviceUnavailable, previousOutputs: [.airPlay]))
        XCTAssertFalse(NativeRouteChangePolicy.shouldPause(reason: .oldDeviceUnavailable, previousOutputs: [.builtInSpeaker]))
        XCTAssertFalse(NativeRouteChangePolicy.shouldPause(reason: .oldDeviceUnavailable, previousOutputs: []))
        XCTAssertFalse(NativeRouteChangePolicy.shouldPause(reason: .newDeviceAvailable, previousOutputs: [.headphones]))
        XCTAssertFalse(NativeRouteChangePolicy.shouldPause(reason: .categoryChange, previousOutputs: [.headphones]))
    }

    func testARouteChangeWithoutALostDeviceDoesNotPause() async {
        coordinator.claim()
        notifications.post(name: AVAudioSession.routeChangeNotification, object: nil, userInfo: [
            AVAudioSessionRouteChangeReasonKey: AVAudioSession.RouteChangeReason.newDeviceAvailable.rawValue,
        ])
        await drainMainQueue()
        XCTAssertTrue(delegate.calls.isEmpty)
    }

    // TEST_GAP: AVAudioSessionRouteDescription has no public initializer, so the unplugged
    // headphones notification is covered by NativeRouteChangePolicy and the coordinator's pause
    // path; the real notification is checked on the device (D-04).

    // TEST_GAP: whether `.longFormAudio` is accepted with the `.playback` category and the
    // route sharing with AirPlay only show on a device (D-07).
    func testTheSystemSessionAcceptsTheLongFormPolicyOnTheSimulator() throws {
        XCTAssertNoThrow(try SystemAudioSession().configureForLongFormPlayback())
        XCTAssertEqual(AVAudioSession.sharedInstance().routeSharingPolicy, .longFormAudio)
        XCTAssertEqual(AVAudioSession.sharedInstance().category, .playback)
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default, policy: .default, options: [])
    }

    private func post(_ type: AVAudioSession.InterruptionType, shouldResume: Bool = false) {
        var info: [AnyHashable: Any] = [AVAudioSessionInterruptionTypeKey: type.rawValue]
        if type == .ended {
            info[AVAudioSessionInterruptionOptionKey] = shouldResume ? AVAudioSession.InterruptionOptions.shouldResume.rawValue : 0
        }
        notifications.post(name: AVAudioSession.interruptionNotification, object: nil, userInfo: info)
    }
}
