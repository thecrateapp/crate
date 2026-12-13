import Capacitor
import Foundation
import UIKit

/// The iOS side of the `CrateNativePlayback` contract (`src/lib/native-playback-contract.fixtures.json`).
///
/// Capacitor calls methods and listener bookkeeping on its bridge queue. Both hop to main first,
/// so the coordinator and Capacitor's listener table are only touched there.
///
/// An event reaches JS only when it listens to that name; otherwise it stays in the coordinator's
/// bounded buffer for `drainEvents` (or in the durable log for `getDurableEvents`). Capacitor never
/// retains or replays these events (`PluginEventRetention`).
///
/// `setContinuation` refills the queue natively while the app is in the background, as Android
/// does between `handleOnStop` and `handleOnStart`.
///
/// `setTransitionPlans` accepts the plans of the current revision: gapless, adaptive and
/// beatmatch (tempo, phase-aligned start and bass handoff). JS asks the planner for beatmatch
/// only with the server's `ios_beatmatch` capability. `setEq` ramps the EQ in both decks' taps.
/// Streams read through the stream cache the coordinator prefetches into. `getCapabilities`
/// reports exactly that.
@objc(CrateNativePlaybackPlugin)
class CrateNativePlaybackPlugin: CAPPlugin, CAPBridgedPlugin {
    nonisolated static let contractVersion = 1
    nonisolated static let defaultEqRampMs = 80

    let identifier = "CrateNativePlaybackPlugin"
    let jsName = "CrateNativePlayback"
    let pluginMethods: [CAPPluginMethod] = [
        "checkPermissions", "requestPermissions", "getCapabilities",
        "getState", "getQueue", "drainEvents", "getDurableEvents", "ackEvents",
        "setQueue", "setTransitionPlans", "setContinuation", "getAppendedTracks",
        "appendTracks", "insertTrack", "removeTrack", "reorderTrack",
        "play", "pause", "stop", "seekTo", "jumpTo", "next", "previous",
        "setRepeat", "setCrossfadeMs", "setVolume", "setPlaybackRate", "setEq",
        "showOutputPicker", "getCurrentRoute"
    ].map { CAPPluginMethod(name: $0, returnType: CAPPluginReturnPromise) }

    nonisolated static var capabilities: [String: Any] {
        capabilities(streamCacheAvailable: NativeStreamCache.shared != nil)
    }

    /// `streamCache` only when the cache directory could be opened; otherwise tracks stream.
    nonisolated static func capabilities(streamCacheAvailable: Bool) -> [String: Any] {
        [
            "platform": "ios",
            "contractVersion": contractVersion,
            "crossfade": true,
            "eq": true,
            "beatmatch": NativeTransitionPlan.engineSupportsBeatmatch,
            "bassHandoff": NativeTransitionPlan.engineSupportsBeatmatch,
            "streamCache": streamCacheAvailable,
            "nativePlayReporting": false,
        ]
    }

    private let makeCoordinator: @MainActor () throws -> NativePlaybackCoordinator
    @MainActor private(set) var coordinator: NativePlaybackCoordinator?
    private var lifecycleObservers: [NSObjectProtocol] = []
    private var protectedDataObserver: NSObjectProtocol?
    /// `coordinator` for `deinit`, which is not isolated to main; written once, on main.
    nonisolated(unsafe) private var startedCoordinator: NativePlaybackCoordinator?

    init(makeCoordinator: @escaping @MainActor () throws -> NativePlaybackCoordinator) {
        self.makeCoordinator = makeCoordinator
        super.init()
    }

    override convenience init() {
        self.init(makeCoordinator: { try NativePlaybackCoordinator.live() })
    }

    override func load() {
        super.load()
        performOnMain {
            MainActor.assumeIsolated {
                self.observeProtectedData()
                self.startCoordinator()
            }
        }
    }

    /// The engine's storage can be unreadable before the first unlock after a reboot, when the
    /// app may launch in the background. A failed start is retried when protected data becomes
    /// available and on the next method call, and emits `ready` once it succeeds.
    @MainActor
    @discardableResult
    func startCoordinator() -> NativePlaybackCoordinator? {
        if let coordinator { return coordinator }
        guard let coordinator = try? makeCoordinator() else { return nil }
        self.coordinator = coordinator
        startedCoordinator = coordinator
        observeLifecycle(coordinator)
        coordinator.restoreCheckpoint()
        coordinator.setEventSink { [weak self] name, payload in
            self?.deliver(name, payload) ?? false
        }
        emit("ready", coordinator.snapshot())
        return coordinator
    }

    @MainActor
    private func observeProtectedData() {
        guard protectedDataObserver == nil else { return }
        protectedDataObserver = NotificationCenter.default.addObserver(
            forName: UIApplication.protectedDataDidBecomeAvailableNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { _ = self?.startCoordinator() }
        }
    }

    @MainActor
    private func observeLifecycle(_ coordinator: NativePlaybackCoordinator) {
        let center = NotificationCenter.default
        lifecycleObservers = [
            center.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { [weak coordinator] _ in
                MainActor.assumeIsolated { coordinator?.setAppInForeground(false) }
            },
            center.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: .main) { [weak coordinator] _ in
                MainActor.assumeIsolated { coordinator?.setAppInForeground(true) }
            },
        ]
        if UIApplication.shared.applicationState == .background {
            coordinator.setAppInForeground(false)
        }
    }

    /// The plugin owns the engine: releasing it (the bridge going away) stops playback and
    /// releases the audio session, Now Playing and the prefetcher's session on main.
    deinit {
        lifecycleObservers.forEach(NotificationCenter.default.removeObserver)
        protectedDataObserver.map(NotificationCenter.default.removeObserver)
        guard let coordinator = startedCoordinator else { return }
        performOnMain { MainActor.assumeIsolated { coordinator.shutdown() } }
    }

    private func deliver(_ name: String, _ payload: [String: Any]) -> Bool {
        guard hasListeners(name) else { return false }
        emit(name, payload)
        return true
    }

    // MARK: - Listeners

    override func addListener(_ call: CAPPluginCall) {
        call.keepAlive = true
        performOnMain {
            super.addListener(call)
            MainActor.assumeIsolated { self.listenerAdded(call.getString("eventName") ?? "") }
        }
    }

    override func removeListener(_ call: CAPPluginCall) {
        performOnMain { super.removeListener(call) }
    }

    /// Capacitor's bridge calls this with no call when the WebView reloads.
    override func removeAllListeners(_ call: CAPPluginCall?) {
        performOnMain {
            self.eventListeners?.removeAllObjects()
            call?.resolve()
        }
    }

    /// A restored checkpoint has no URLs or credentials: like Android when its event sink
    /// attaches, ask JS to re-supply the queue as soon as it listens for the request.
    @MainActor
    private func listenerAdded(_ eventName: String) {
        guard eventName == "resumeAuthorizationRequired", getListeners(eventName)?.count == 1 else { return }
        coordinator?.announcePendingResumeAuthorization()
    }

    // MARK: - Permissions and capabilities

    /// iOS asks for no notification permission to play in the background.
    @objc override func checkPermissions(_ call: CAPPluginCall) {
        performOnMain { call.resolve(["notifications": "granted"]) }
    }

    @objc override func requestPermissions(_ call: CAPPluginCall) {
        performOnMain { call.resolve(["notifications": "granted"]) }
    }

    @objc func getCapabilities(_ call: CAPPluginCall) {
        performOnMain { call.resolve(Self.capabilities) }
    }

    // MARK: - State and events

    @objc func getState(_ call: CAPPluginCall) {
        run(call) { call, coordinator in call.resolve(coordinator.snapshot()) }
    }

    @objc func getQueue(_ call: CAPPluginCall) {
        run(call) { call, coordinator in call.resolve(coordinator.queueSnapshot()) }
    }

    @objc func drainEvents(_ call: CAPPluginCall) {
        run(call) { call, coordinator in call.resolve(["events": coordinator.drainEvents()]) }
    }

    @objc func getDurableEvents(_ call: CAPPluginCall) {
        run(call) { call, coordinator in call.resolve(["events": coordinator.durableEvents()]) }
    }

    @objc func ackEvents(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            let sequence = NativeDurableEventLog.acknowledgedSequence(in: Self.options(call))
            if sequence > 0 { coordinator.acknowledgeDurableEvents(through: sequence) }
            call.resolve()
        }
    }

    // MARK: - Queue

    @objc func setQueue(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            guard let request = try? NativeSetQueueRequest(json: Self.options(call)) else {
                call.reject("Invalid queue payload")
                return
            }
            coordinator.setQueue(request)
            call.resolve(coordinator.snapshot())
        }
    }

    @objc func setTransitionPlans(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            let options = Self.options(call)
            guard let plans = try? NativeSetQueueRequest.parseTransitionPlans(options["transitionPlans"]) else {
                call.reject("Invalid transition plans payload")
                return
            }
            call.resolve(["accepted": coordinator.setTransitionPlans(revision: NativePayload.string(options["revision"]), plans)])
        }
    }

    @objc func setContinuation(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            coordinator.setContinuation(NativeContinuationConfig.fromJSON(Self.options(call)))
            call.resolve()
        }
    }

    @objc func getAppendedTracks(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            let options = Self.options(call)
            call.resolve(coordinator.appendedTracks(
                revision: NativePayload.string(options["revision"]),
                afterSequence: NativePayload.int64(options["afterSequence"])
            ))
        }
    }

    @objc func appendTracks(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            let options = Self.options(call)
            guard let tracks = try? NativeTrack.parseTracks(options["tracks"]) else {
                call.reject("Invalid tracks payload")
                return
            }
            _ = coordinator.appendTracks(revision: NativePayload.string(options["revision"]), tracks)
            call.resolve(coordinator.snapshot())
        }
    }

    @objc func insertTrack(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            let options = Self.options(call)
            guard let track = try? NativeTrack(json: options["track"]) else {
                call.reject("Invalid track payload")
                return
            }
            _ = coordinator.insertTrack(
                revision: NativePayload.string(options["revision"]),
                at: NativePayload.int(options["index"]),
                track
            )
            call.resolve(coordinator.snapshot())
        }
    }

    @objc func removeTrack(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            let options = Self.options(call)
            _ = coordinator.removeTrack(
                revision: NativePayload.string(options["revision"]),
                at: NativePayload.int(options["index"], default: -1)
            )
            call.resolve(coordinator.snapshot())
        }
    }

    @objc func reorderTrack(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            let options = Self.options(call)
            _ = coordinator.reorderTrack(
                revision: NativePayload.string(options["revision"]),
                from: NativePayload.int(options["fromIndex"], default: -1),
                to: NativePayload.int(options["toIndex"], default: -1)
            )
            call.resolve(coordinator.snapshot())
        }
    }

    // MARK: - Transport

    @objc func play(_ call: CAPPluginCall) {
        transport(call) { $0.play() }
    }

    @objc func pause(_ call: CAPPluginCall) {
        transport(call) { $0.pause() }
    }

    @objc func stop(_ call: CAPPluginCall) {
        transport(call) { $0.stop() }
    }

    @objc func next(_ call: CAPPluginCall) {
        transport(call) { $0.next() }
    }

    @objc func previous(_ call: CAPPluginCall) {
        transport(call) { $0.previous() }
    }

    @objc func seekTo(_ call: CAPPluginCall) {
        let positionMs = NativePayload.roundedMs(Self.options(call)["positionMs"])
        transport(call) { $0.seekTo(positionMs) }
    }

    @objc func jumpTo(_ call: CAPPluginCall) {
        let options = Self.options(call)
        let index = NativePayload.int(options["index"])
        let autoplay = NativePayload.bool(options["autoplay"], default: true)
        transport(call) { $0.jumpTo(index, autoplay: autoplay) }
    }

    // MARK: - Settings

    @objc func setRepeat(_ call: CAPPluginCall) {
        let mode = NativePayload.string(Self.options(call)["repeat"], default: "off")
        transport(call) { $0.setRepeat(mode) }
    }

    @objc func setCrossfadeMs(_ call: CAPPluginCall) {
        let milliseconds = NativePayload.int(Self.options(call)["crossfadeMs"])
        transport(call) { $0.setCrossfadeMs(milliseconds) }
    }

    @objc func setVolume(_ call: CAPPluginCall) {
        let volume = Float(NativePayload.number(Self.options(call)["volume"]) ?? 1)
        transport(call) { $0.setVolume(volume) }
    }

    @objc func setPlaybackRate(_ call: CAPPluginCall) {
        let rate = Float(NativePayload.number(Self.options(call)["rate"]) ?? 1)
        transport(call) { $0.setPlaybackRate(rate) }
    }

    @objc func setEq(_ call: CAPPluginCall) {
        run(call) { call, coordinator in
            let options = Self.options(call)
            guard let gains = try? NativeTrack.parseGains(options["gains"] as? [Any]) ?? [] else {
                call.reject("Invalid EQ gains payload")
                return
            }
            coordinator.setEq(
                enabled: NativePayload.bool(options["enabled"], default: false),
                gains: gains,
                rampMs: NativePayload.int(options["rampMs"], default: Self.defaultEqRampMs)
            )
            call.resolve(coordinator.snapshot())
        }
    }

    // MARK: - Output

    /// The accessibility label arrives translated from JS; Swift adds no text of its own.
    @objc func showOutputPicker(_ call: CAPPluginCall) {
        let label = call.getString("accessibilityLabel")
        performOnMain {
            MainActor.assumeIsolated {
                guard let view = self.bridge?.viewController?.view else {
                    call.resolve(["shown": false])
                    return
                }
                call.resolve(["shown": NativeOutputPicker.show(in: view, accessibilityLabel: label)])
            }
        }
    }

    @objc func getCurrentRoute(_ call: CAPPluginCall) {
        performOnMain {
            MainActor.assumeIsolated {
                call.resolve(["route": NativeOutputPicker.currentRoute()])
            }
        }
    }

    // MARK: - Helpers

    private func run(
        _ call: CAPPluginCall,
        _ body: @escaping @MainActor (CAPPluginCall, NativePlaybackCoordinator) -> Void
    ) {
        performOnMain {
            MainActor.assumeIsolated {
                guard let coordinator = self.startCoordinator() else {
                    call.reject("Native playback is not ready")
                    return
                }
                body(call, coordinator)
            }
        }
    }

    private func transport(_ call: CAPPluginCall, _ action: @escaping @MainActor (NativePlaybackCoordinator) -> Void) {
        run(call) { call, coordinator in
            action(coordinator)
            call.resolve(coordinator.snapshot())
        }
    }

    private static func options(_ call: CAPPluginCall) -> [String: Any] {
        call.options as? [String: Any] ?? [:]
    }
}
