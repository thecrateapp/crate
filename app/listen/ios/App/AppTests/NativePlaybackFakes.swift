import AVFoundation
import Foundation
import XCTest
@testable import App

@MainActor
final class FakeDeck: NativePlaybackDeck {
    var onEvent: ((NativeDeckEvent) -> Void)?
    private(set) var track: NativeTrack?
    var status = NativeDeckStatus.empty
    var isBuffering = false
    var isPlaying = false
    var positionMs: Int64 = 0
    var durationMs: Int64 = 180_000
    private(set) var wantsPlay = false
    private(set) var loads: [String] = []
    private(set) var scheduledHostTime: CMTime?
    private(set) var cancelledSchedules = 0
    private(set) var playCalls = 0
    private(set) var seeks: [Int64] = []
    let hostOffsetSeconds: Double = 1000
    /// What the mix asked of the deck, in order: `envelope:<role>:<startMs>:<durationMs>:<dB>`,
    /// `clear-envelope`, `gain:<value>`, `speed:<rate>`, `unload`.
    private(set) var calls: [String] = []
    private(set) var envelopeRole: MixEnvelope.Role?
    private(set) var envelopeDjBlend = false
    private(set) var envelopeBassAt: Float = .nan
    private(set) var rate: Float = 1
    var baseRate: Float = 1 {
        didSet { calls.append("base:\(baseRate)") }
    }
    var envelopeProgress: Float = 0
    var gain: Float = 1 {
        didSet { calls.append("gain:\(gain)") }
    }

    func load(_ track: NativeTrack, startPositionMs: Int64) {
        self.track = track
        status = .loading
        positionMs = startPositionMs
        isPlaying = false
        wantsPlay = false
        scheduledHostTime = nil
        loads.append("\(track.id)@\(startPositionMs)")
    }

    var hasScheduledStart: Bool { scheduledHostTime != nil && !isPlaying }

    /// Like AVPlayer, playing now replaces a pending scheduled start.
    func play() {
        playCalls += 1
        wantsPlay = true
        scheduledHostTime = nil
        if status == .ready { isPlaying = true }
    }

    func pause() {
        wantsPlay = false
        isPlaying = false
    }

    func seek(toMs positionMs: Int64) {
        self.positionMs = positionMs
        seeks.append(positionMs)
    }

    var refuseSchedule = false

    func scheduleStart(atHostTime hostTime: CMTime) -> Bool {
        guard status == .ready, !refuseSchedule else { return false }
        wantsPlay = true
        scheduledHostTime = hostTime
        return true
    }

    func cancelScheduledStart() {
        scheduledHostTime = nil
        cancelledSchedules += 1
        wantsPlay = false
    }

    func hostTime(ofItemMs itemMs: Int64) -> CMTime? {
        guard isPlaying else { return nil }
        return CMTime(seconds: hostOffsetSeconds + Double(itemMs - positionMs) / 1000, preferredTimescale: 1_000_000_000)
    }

    func itemMs(atHostTime hostTime: CMTime) -> Int64? {
        guard isPlaying else { return nil }
        return positionMs + Int64(((hostTime.seconds - hostOffsetSeconds) * 1000).rounded())
    }

    func setRate(_ rate: Float) {
        self.rate = rate
        calls.append("speed:\(rate)")
    }

    func startEnvelope(
        role: MixEnvelope.Role,
        startItemMs: Int64,
        durationMs: Int64,
        stagingGainDb: Float,
        djBlend: Bool,
        bassHandoffAt: Float
    ) {
        calls.append("envelope:\(role):\(startItemMs):\(durationMs):\(stagingGainDb)")
        envelopeRole = role
        envelopeDjBlend = djBlend
        envelopeBassAt = bassHandoffAt
        envelopeProgress = 0
    }

    func clearEnvelope() {
        calls.append("clear-envelope")
        envelopeRole = nil
    }

    func unload() {
        calls.append("unload")
        rate = 1
        envelopeRole = nil
        track = nil
        status = .empty
        isPlaying = false
        isBuffering = false
        wantsPlay = false
        scheduledHostTime = nil
        positionMs = 0
    }

    func becomeReady() {
        status = .ready
        onEvent?(.ready)
        if wantsPlay {
            isPlaying = true
            onEvent?(.playingChanged(true))
        }
    }

    func startScheduledPlayback() {
        isPlaying = true
    }

    /// The deck stopped without reaching its end: a stall or a lost route.
    func stall() {
        isPlaying = false
        isBuffering = true
        onEvent?(.bufferingChanged(true))
        onEvent?(.playingChanged(false))
    }

    func resume() {
        isBuffering = false
        isPlaying = true
        onEvent?(.bufferingChanged(false))
        onEvent?(.playingChanged(true))
    }

    func end() {
        positionMs = durationMs
        isPlaying = false
        wantsPlay = false
        onEvent?(.ended)
    }

    func fail(_ failure: NativeDeckFailure) {
        status = .failed
        isPlaying = false
        onEvent?(.failed(failure))
    }

    func send(_ event: NativeDeckEvent) {
        onEvent?(event)
    }
}

final class TestClock: NativePlaybackClock, @unchecked Sendable {
    var uptimeMs: Int64 = 0
    var wallMs: Int64 = 1_765_000_000_000
}

@MainActor
final class ManualScheduler: NativePlaybackScheduling {
    private struct Task {
        let id: Int
        let fireAtMs: Int64
        let action: @MainActor () -> Void
    }

    let clock: TestClock
    private var tasks: [Task] = []
    private var nextId = 0

    init(clock: TestClock) {
        self.clock = clock
    }

    var pendingCount: Int { tasks.count }

    func schedule(after seconds: TimeInterval, _ action: @escaping @MainActor () -> Void) -> NativeCancellable {
        nextId += 1
        let id = nextId
        tasks.append(Task(id: id, fireAtMs: clock.uptimeMs + Int64((seconds * 1000).rounded()), action: action))
        return NativeCancellable { [weak self] in
            MainActor.assumeIsolated { self?.tasks.removeAll { $0.id == id } }
        }
    }

    func advance(byMs milliseconds: Int64) {
        let target = clock.uptimeMs + milliseconds
        while let next = tasks.filter({ $0.fireAtMs <= target }).min(by: { ($0.fireAtMs, $0.id) < ($1.fireAtMs, $1.id) }) {
            tasks.removeAll { $0.id == next.id }
            clock.uptimeMs = max(clock.uptimeMs, next.fireAtMs)
            next.action()
        }
        clock.uptimeMs = target
    }
}

final class FakeAudioSession: AudioSessionControlling {
    private(set) var configureCount = 0
    private(set) var activeCalls: [Bool] = []
    var failActivation = false

    func configureForLongFormPlayback() throws {
        configureCount += 1
    }

    func setActive(_ active: Bool) throws {
        activeCalls.append(active)
        if active, failActivation { throw NSError(domain: "test", code: 1) }
    }
}

@MainActor
final class FakeRemoteCommands: RemoteCommandRegistering {
    private var handler: (@MainActor (NowPlayingCommand) -> Bool)?
    private(set) var registrations = 0

    var isRegistered: Bool { handler != nil }

    func register(_ handler: @escaping @MainActor (NowPlayingCommand) -> Bool) {
        registrations += 1
        self.handler = handler
    }

    func unregister() {
        handler = nil
    }

    @discardableResult
    func send(_ command: NowPlayingCommand) -> Bool {
        handler?(command) ?? false
    }
}

final class FakeInfoCenter: NowPlayingInfoPublishing {
    var nowPlayingInfo: [String: Any]?
}

final class FakeArtworkLoader: NowPlayingArtworkLoading, @unchecked Sendable {
    private(set) var requests: [URLRequest] = []
    private var completions: [@Sendable (Data?) -> Void] = []

    func load(_ request: URLRequest, completion: @escaping @Sendable (Data?) -> Void) {
        requests.append(request)
        completions.append(completion)
    }

    func complete(with data: Data?) {
        completions.forEach { $0(data) }
        completions.removeAll()
    }
}

@MainActor
final class FakeNetworkMonitor: NativeNetworkPathMonitoring {
    var onPathChange: ((Bool) -> Void)?
    private(set) var isSatisfied = true
    private(set) var isStarted = false
    var isUnmetered = false

    func start() { isStarted = true }
    func stop() { isStarted = false }

    func change(_ satisfied: Bool) {
        isSatisfied = satisfied
        onPathChange?(satisfied)
    }
}

/// Lets the main queue run what notification observers enqueued.
func drainMainQueue() async {
    await withCheckedContinuation { continuation in
        DispatchQueue.main.async { continuation.resume() }
    }
}

final class FakeStreamPrefetcher: NativeStreamPrefetching {
    /// Each plan, as the track ids in its URLs' last path component.
    private(set) var plans: [[String]] = []
    private(set) var cancels = 0

    private(set) var revisions: [String] = []

    func prefetch(_ sources: [NativeStreamSource], revision: String) {
        revisions.append(revision)
        plans.append(sources.map(\.url.lastPathComponent))
    }

    func cancel() {
        cancels += 1
    }

    private(set) var invalidations = 0

    func invalidate() {
        invalidations += 1
    }
}
