import AVFoundation
import Foundation

/// The single owner of native playback state: the queue, the active and standby decks, gapless
/// hand-offs, Smart Mix transitions, checkpoints, durable events, the audio session and Now
/// Playing.
///
/// Gapless: once the active deck is ready the next track preloads on the standby deck, and when
/// the active item approaches its end the standby is scheduled with `setRate(_:time:atHostTime:)`
/// at the host time the active item ends. Manual next, seek and pause cancel that schedule; they
/// never become a planned transition.
///
/// Smart Mix (`crossfadeMs > 0`): a mix ticker evaluates the plan of the current edge as
/// Android's service does (`NativeMixTrigger`), cues the standby at the plan's incoming cue and
/// hands the transition to `NativeMixController`, which starts the incoming deck at a host time
/// `mixStartLeadMs` ahead. An album in order, repeat one and an edge that fell back stay
/// gapless; manual next, seek, pause and stop cancel a running mix.
///
/// Beatmatch: before a beatmatch plan's cue the standby waits at the plan's prepare cue; from
/// `NativeMixController.prerollMs` before the cue it prerolls muted at the tempo ratio, the ticker
/// runs every 20 ms to measure the phase, and the mix engages the beatmatch only when the phase
/// is within the controller's limit. After the mix the new track ramps back to rate 1 over
/// `tempoRestoreMs`, as Android's service does.
///
/// It owns the audio session, Now Playing and the remote commands only while native playback is
/// in use (from a non-empty `setQueue` or `play` until `stop`, an empty queue or `shutdown`).
@MainActor
final class NativePlaybackCoordinator {
    nonisolated static let playEventCheckpointMs: Int64 = 5000
    nonisolated static let maxBufferedEvents = 1000
    nonisolated static let maxDurableEvents = 1500
    nonisolated static let networkRecoveryWindowMs: Int64 = 15 * 60_000
    nonisolated static let networkRecoveryIntervalMs: Int64 = 5000
    nonisolated static let minimumScheduleLeadMs: Int64 = 30
    nonisolated static let endToleranceMs: Int64 = 30
    nonisolated static let checkpointPersistIntervalMs: Int64 = 30_000
    nonisolated static let refillBatch = 10
    nonisolated static let maxAppendedLog = 200
    nonisolated static let mixStartLeadMs: Int64 = 500
    nonisolated static let mixProgressEventIntervalMs: Int64 = 250
    nonisolated static let tempoRestoreMs: Int64 = 4000
    nonisolated static let tempoRestoreStepMs: Int64 = 500
    /// The position ticker in the background: no `positionChanged` reaches the suspended
    /// WebView, so it only feeds the play-event checkpoints, at most this far apart.
    nonisolated static let backgroundPositionTickMs: Int64 = 5000
    nonisolated static let standbyRetryBaseMs: Int64 = 2000
    nonisolated static let standbyRetryMaxMs: Int64 = 30_000
    nonisolated static let standbyRetryMaxAttempts = 6

    private let deckFactory: () -> NativePlaybackDeck
    private let checkpointStore: PlaybackCheckpointStore
    private let durableLog: NativeDurableEventLog
    private let audioSession: AudioSessionCoordinator
    private let nowPlaying: NowPlayingController
    private let networkMonitor: NativeNetworkPathMonitoring
    private let clock: NativePlaybackClock
    private let scheduler: NativePlaybackScheduling
    private let telemetry: NativePlaybackTelemetry
    private let continuationClient: NativeContinuationClient
    let streamCredentials: NativeStreamCredentials
    /// The EQ both decks' taps apply; see `applyEqForCurrentTrack`.
    let eqParameters: NativeEqParameters
    /// Downloads the current and next tracks into the stream cache; nil without a cache.
    private let streamPrefetcher: NativeStreamPrefetching?
    private let sequence = NativeEventSequence()
    let mixController = NativeMixController()

    private(set) var queue = NativeQueueState()
    private(set) var currentIndex = -1
    private(set) var playWhenReady = false
    private(set) var repeatMode = "off"
    private(set) var crossfadeMs = 0
    private(set) var volume: Float = 1
    private(set) var playbackRate: Float = 1
    private(set) var eqEnabled = false
    private(set) var eqGains = [Float](repeating: 0, count: NativeTrack.eqBandCount)
    private(set) var eqRampMs = NativeEqState.defaultRampMs
    private(set) var ownsSession = false
    private(set) var resumeAuthorizationPending = false

    private var active: NativePlaybackDeck
    private var standby: NativePlaybackDeck
    private var standbyIndex: Int?
    private(set) var isHandoffScheduled = false
    private var hasEnded = false
    private var hasFailed = false
    private var lastKnownPositionMs: Int64 = 0
    private var resumeIntent: ResumeAuthorizationIntent?
    private var playEventCheckpoints = NativePlayEventCheckpoints(intervalMs: playEventCheckpointMs)
    private var networkRecovery = NativeNetworkRecoveryPolicy(
        windowMs: networkRecoveryWindowMs,
        minIntervalMs: networkRecoveryIntervalMs
    )
    private var recoveryTask: NativeCancellable?
    private var positionTicker: NativeCancellable?
    private var publishedState: PublishedState?
    private var publishedBuffering = false
    private var lastPersistUptimeMs: Int64 = 0

    private(set) var continuationConfig: NativeContinuationConfig?
    private(set) var refillPolicy = NativeContinuationPolicy()
    private(set) var appInForeground = true
    private(set) var continuationTask: Task<Void, Never>?
    private var refillRetry: NativeCancellable?
    private var endedPlaybackTimeout: NativeCancellable?
    private var refillSessionId = ""
    private var refillBatchIndex = 0
    private var appendSequence: Int64 = 0
    private var appendedLog: [[String: Any]] = []
    private var appendedLogRevision = ""

    private var mixTicker: NativeCancellable?
    private var standbyRetry: NativeCancellable?
    /// The next track whose standby load failed, and how many retries it has had.
    private var standbyFailure: (trackId: String, attempts: Int)?
    private var tempoRestore: NativeCancellable?
    private var fallenBackEdge = ""
    /// Item time the standby deck is (or is seeking to) at; 0 is where a gapless start needs it.
    private(set) var standbyCueMs: Int64 = 0
    private var standbySeekPending = false
    private var mixIncomingStarted = false
    /// The running transition with the timing it actually started with.
    private(set) var activeTransitionPlan: NativeTransitionPlan?
    /// The host clock mixes are scheduled on; tests replace it to match their fake decks.
    var hostNow: () -> CMTime = { NativeStartSchedule.hostNow() }
    private var transitionOutgoingIndex = -1
    private var transitionStartedWallMs: Int64 = 0
    private var lastTransitionProgressEventMs: Int64 = 0
    private var suppressMixRefresh = false
    private var publishedMixState: (revision: String, state: NativeMixState?)?

    private struct PublishedState: Equatable {
        let revision: String
        let playbackState: String
        let isPlaying: Bool
        let index: Int
        let queueSize: Int
    }

    init(
        deckFactory: @escaping () -> NativePlaybackDeck,
        checkpointStore: PlaybackCheckpointStore,
        durableLog: NativeDurableEventLog,
        audioSession: AudioSessionCoordinator,
        nowPlaying: NowPlayingController,
        networkMonitor: NativeNetworkPathMonitoring,
        clock: NativePlaybackClock = SystemPlaybackClock(),
        scheduler: NativePlaybackScheduling,
        continuationTransport: NativeContinuationTransport = URLSessionContinuationTransport(),
        streamCredentials: NativeStreamCredentials = NativeStreamCredentials(),
        eqParameters: NativeEqParameters = NativeEqParameters(),
        streamPrefetcher: NativeStreamPrefetching? = nil,
        maxBufferedEvents: Int = maxBufferedEvents
    ) {
        self.streamCredentials = streamCredentials
        self.eqParameters = eqParameters
        self.streamPrefetcher = streamPrefetcher
        self.deckFactory = deckFactory
        self.checkpointStore = checkpointStore
        self.durableLog = durableLog
        self.audioSession = audioSession
        self.nowPlaying = nowPlaying
        self.networkMonitor = networkMonitor
        self.clock = clock
        self.scheduler = scheduler
        telemetry = NativePlaybackTelemetry(maxBufferedEvents: maxBufferedEvents)
        continuationClient = NativeContinuationClient(transport: continuationTransport)
        active = deckFactory()
        standby = deckFactory()
        NativeEventSequence.advanceTo(durableLog.maxSequence)
        audioSession.delegate = self
        mixController.listener = self
        networkMonitor.onPathChange = { [weak self] satisfied in
            guard satisfied else { return }
            self?.attemptNetworkRecovery()
            self?.retryStandbyNow()
        }
        wire(active)
        wire(standby)
    }

    static func live() throws -> NativePlaybackCoordinator {
        let credentials = NativeStreamCredentials()
        let eq = NativeEqParameters()
        let cache = NativeStreamCache.shared
        return NativePlaybackCoordinator(
            deckFactory: { NativeDeck(credentials: credentials, eq: eq, cache: cache) },
            checkpointStore: try PlaybackCheckpointStore.standard(),
            durableLog: try NativeDurableEventLog.standard(maxEntries: maxDurableEvents),
            audioSession: AudioSessionCoordinator(),
            nowPlaying: NowPlayingController(commands: SystemRemoteCommands()),
            networkMonitor: NativeNetworkPathMonitor(),
            scheduler: MainQueuePlaybackScheduler(),
            streamCredentials: credentials,
            eqParameters: eq,
            streamPrefetcher: cache.map { NativeStreamPrefetcher(cache: $0) }
        )
    }

    // MARK: - Events

    var hasEventSink: Bool { telemetry.hasEventSink }

    func setEventSink(_ sink: NativePlaybackTelemetry.EventSink?) {
        telemetry.setEventSink(sink)
        syncPositionTicker()
    }

    func drainEvents() -> [[String: Any]] {
        telemetry.drain()
    }

    func durableEvents() -> [[String: Any]] {
        durableLog.pendingEvents
    }

    func acknowledgeDurableEvents(through sequence: Int64) {
        durableLog.acknowledge(through: sequence)
    }

    // MARK: - State

    var isBuffering: Bool {
        guard hasPlayableCursor else { return false }
        switch active.status {
        case .loading:
            return true
        case .ready:
            return playWhenReady && active.isBuffering
        case .empty, .failed:
            return false
        }
    }

    var isPlaying: Bool {
        hasPlayableCursor && playWhenReady && !hasEnded && active.status == .ready && !active.isBuffering
    }

    var playbackState: String {
        guard hasPlayableCursor else { return "idle" }
        if hasEnded { return "ended" }
        if isBuffering { return "buffering" }
        switch active.status {
        case .ready:
            return playWhenReady ? "playing" : "paused"
        case .loading:
            return "buffering"
        case .empty, .failed:
            return "idle"
        }
    }

    var positionMs: Int64 {
        if resumeAuthorizationPending, let resumeIntent { return resumeIntent.positionMs }
        switch active.status {
        case .ready, .loading:
            return active.positionMs
        case .empty, .failed:
            return lastKnownPositionMs
        }
    }

    var durationMs: Int64 {
        guard currentIndex >= 0 else { return 0 }
        if active.status == .ready || active.status == .loading { return active.durationMs }
        return queue.track(at: currentIndex)?.durationMs ?? 0
    }

    var currentTrack: NativeTrack? { queue.track(at: currentIndex) }

    private var hasPlayableCursor: Bool {
        currentIndex >= 0 && !queue.isEmpty && !resumeAuthorizationPending && !hasFailed
    }

    private var reportedIndex: Int {
        if resumeAuthorizationPending, let resumeIntent { return resumeIntent.index }
        return currentIndex
    }

    func snapshot() -> [String: Any] {
        var payload = basePayload()
        payload["isPlaying"] = isPlaying
        payload["playbackState"] = playbackState
        payload["index"] = reportedIndex
        payload["positionMs"] = positionMs
        payload["durationMs"] = durationMs
        payload["queueSize"] = queue.count
        payload["crossfadeMs"] = crossfadeMs
        payload["eqEnabled"] = eqEnabled
        payload["mixState"] = captureMixState()?.json ?? NSNull()
        return payload
    }

    /// The snapshot plus, for a queue native started itself, its tracks without URLs or
    /// credentials.
    func queueSnapshot() -> [String: Any] {
        var payload = snapshot()
        payload["tracks"] = queue.isNativeOwned ? queue.tracks.map(\.queueEntry) : []
        payload["appendedSequence"] = queue.revision == appendedLogRevision ? appendSequence : 0
        return payload
    }

    // MARK: - Restore

    /// Restores the last checkpoint. It has no URLs or credentials, so the queue waits for JS
    /// (`resumeAuthorizationRequired`) before it can play.
    func restoreCheckpoint() {
        guard let checkpoint = checkpointStore.load(), !checkpoint.tracks.isEmpty else { return }
        queue.replace(revision: checkpoint.revision, tracks: checkpoint.tracks.map(NativeTrack.init(checkpoint:)))
        currentIndex = queue.clampPlaybackIndex(checkpoint.index)
        repeatMode = Self.normalizedRepeat(checkpoint.repeatMode)
        lastKnownPositionMs = checkpoint.positionMs
        resumeAuthorizationPending = true
        resumeIntent = ResumeAuthorizationIntent(
            index: currentIndex,
            positionMs: checkpoint.positionMs,
            playWhenReady: checkpoint.playWhenReady,
            queueSize: queue.count
        )
    }

    /// Asks JS to re-supply a restored queue it did not start itself.
    func announcePendingResumeAuthorization() {
        guard resumeAuthorizationPending, !queue.isNativeOwned else { return }
        requestResumeAuthorization(currentResumeIntent())
    }

    // MARK: - Queue

    /// Like Android's `setMediaItems`, a new queue is a `playlist` track change, and so is
    /// emptying a queue that had tracks.
    func setQueue(_ request: NativeSetQueueRequest) {
        let hadTracks = !queue.isEmpty
        cancelContinuationRequests()
        continuationConfig = nil
        refillSessionId = ""
        refillBatchIndex = 0
        cancelTransition("queue_replaced", refreshStandby: false)
        cancelHandoff()
        disarmNetworkRecovery()
        resumeAuthorizationPending = false
        resumeIntent = nil
        playEventCheckpoints.reset()
        crossfadeMs = max(0, request.crossfadeMs)
        volume = Self.clampVolume(request.volume)
        mixController.setOutputVolume(volume)
        repeatMode = Self.normalizedRepeat(request.repeatMode)
        var playable: [NativeTrack] = []
        var startIndex = 0
        for (index, track) in request.tracks.enumerated() where !track.url.isEmpty {
            if index < request.currentIndex { startIndex += 1 }
            playable.append(track)
        }
        queue.replace(
            revision: request.revision,
            tracks: playable,
            transitionPlans: NativeTransitionPlan.resolve(
                request.transitionPlans,
                tracks: playable,
                fallbackDurationMs: Int64(crossfadeMs)
            )
        )
        fallenBackEdge = ""
        refreshStreamCredentials()
        resetDecks()
        if playable.isEmpty {
            currentIndex = -1
            playWhenReady = false
            lastKnownPositionMs = 0
            releaseSession()
            if hadTracks {
                emitTrackChanged(reason: "playlist", forceState: true)
            } else {
                persistCheckpoint()
                publishState(force: true)
            }
            return
        }
        currentIndex = queue.clampPlaybackIndex(startIndex)
        playWhenReady = request.autoplay
        claimSession()
        if playWhenReady { audioSession.playbackChanged(isPlaying: true) }
        loadActive(at: currentIndex, positionMs: request.positionMs)
        emitTrackChanged(reason: "playlist", forceState: true)
    }

    /// Accepts the plans of the current revision only, as Android; a stale revision is refused.
    func setTransitionPlans(revision: String, _ payloads: [[String: Any]]) -> Bool {
        let accepted = queue.replaceTransitionPlans(
            revision: revision,
            NativeTransitionPlan.resolve(payloads, tracks: queue.tracks, fallbackDurationMs: Int64(crossfadeMs))
        )
        if accepted {
            cancelPrerollIfPlanChanged()
            publishMixState()
            syncMixTicker()
        }
        return accepted
    }

    func appendTracks(revision: String?, _ tracks: [NativeTrack]) -> Bool {
        guard queue.append(revision: revision, tracks) else { return false }
        queueChanged()
        return true
    }

    func insertTrack(revision: String?, at index: Int, _ track: NativeTrack) -> Bool {
        guard let inserted = queue.insert(revision: revision, at: index, track) else { return false }
        if currentIndex >= 0, inserted <= currentIndex { currentIndex += 1 }
        if transitionOutgoingIndex >= 0, inserted <= transitionOutgoingIndex { transitionOutgoingIndex += 1 }
        cancelTransitionUnlessEdgeKept()
        queueChanged()
        return true
    }

    func removeTrack(revision: String?, at index: Int) -> Bool {
        let wasCurrent = index == currentIndex
        guard queue.remove(revision: revision, at: index) else { return false }
        if index < transitionOutgoingIndex { transitionOutgoingIndex -= 1 }
        cancelTransitionUnlessEdgeKept()
        if queue.isEmpty {
            currentIndex = -1
            playWhenReady = false
            resetDecks()
            releaseSession()
        } else if wasCurrent {
            currentIndex = min(index, queue.count - 1)
            loadActive(at: currentIndex, positionMs: 0)
            emitTrackChanged(reason: "playlist")
        } else if index < currentIndex {
            currentIndex -= 1
        }
        queueChanged()
        return true
    }

    func reorderTrack(revision: String?, from fromIndex: Int, to toIndex: Int) -> Bool {
        guard queue.reorder(revision: revision, from: fromIndex, to: toIndex) else { return false }
        transitionOutgoingIndex = Self.reorderedIndex(transitionOutgoingIndex, from: fromIndex, to: toIndex)
        cancelTransitionUnlessEdgeKept()
        if fromIndex == currentIndex {
            currentIndex = toIndex
        } else if fromIndex < currentIndex, toIndex >= currentIndex {
            currentIndex -= 1
        } else if fromIndex > currentIndex, toIndex <= currentIndex {
            currentIndex += 1
        }
        queueChanged()
        return true
    }

    private func queueChanged() {
        refreshStreamCredentials()
        refreshStandby()
        persistCheckpoint()
        publishState(force: true)
    }

    // MARK: - Transport

    func play() {
        if resumeAuthorizationPending {
            requestResumeAuthorization(currentResumeIntent().withPlayWhenReady(true))
            return
        }
        guard currentIndex >= 0, !queue.isEmpty else { return }
        claimSession()
        playWhenReady = true
        audioSession.playbackChanged(isPlaying: true)
        if !hasEnded {
            if hasFailed || active.status == .empty {
                loadActive(at: currentIndex, positionMs: lastKnownPositionMs)
            } else {
                active.play()
            }
        }
        persistCheckpoint()
        publishState()
    }

    func pause() {
        pause(userInitiated: true)
    }

    func stop() {
        if resumeAuthorizationPending {
            resumeIntent = currentResumeIntent().withPlayWhenReady(false)
            persistCheckpoint()
            return
        }
        cancelContinuationRequests()
        cancelTransition("stop", refreshStandby: false)
        lastKnownPositionMs = positionMs
        playWhenReady = false
        disarmNetworkRecovery()
        audioSession.userPaused()
        resetDecks()
        leaveEndedState()
        hasFailed = false
        persistCheckpoint()
        publishState()
        releaseSession()
    }

    func seekTo(_ requestedMs: Int64) {
        if resumeAuthorizationPending {
            requestResumeAuthorization(currentResumeIntent().seekTo(requestedMs))
            return
        }
        guard currentIndex >= 0 else { return }
        cancelTransition("seek")
        cancelHandoff()
        let duration = durationMs
        let target = max(0, duration > 0 ? min(requestedMs, duration) : requestedMs)
        lastKnownPositionMs = target
        playEventCheckpoints.reset()
        if hasEnded {
            leaveEndedState()
            if playWhenReady { active.play() }
        }
        if active.status == .ready || active.status == .loading {
            active.seek(toMs: target)
        }
        emitPosition()
        persistCheckpoint()
        publishState()
    }

    func jumpTo(_ index: Int, autoplay: Bool) {
        if resumeAuthorizationPending {
            requestResumeAuthorization(currentResumeIntent().jumpTo(index, autoplay: autoplay))
            return
        }
        guard queue.track(at: index) != nil else { return }
        if autoplay {
            playWhenReady = true
            claimSession()
            audioSession.playbackChanged(isPlaying: true)
        }
        skip(to: index)
    }

    func next() {
        if resumeAuthorizationPending {
            requestResumeAuthorization(currentResumeIntent().next())
            return
        }
        guard currentIndex >= 0 else { return }
        if currentIndex + 1 < queue.count {
            skip(to: currentIndex + 1)
        } else if repeatMode == "all", !queue.isEmpty {
            skip(to: 0)
        }
    }

    func previous() {
        if resumeAuthorizationPending {
            requestResumeAuthorization(currentResumeIntent().previous())
            return
        }
        guard currentIndex >= 0 else { return }
        if currentIndex > 0 {
            skip(to: currentIndex - 1)
        } else if repeatMode == "all", !queue.isEmpty {
            skip(to: queue.count - 1)
        }
    }

    private func skip(to index: Int) {
        cancelTransition("skip")
        cancelHandoff()
        let changed = index != currentIndex
        currentIndex = index
        loadActive(at: index, positionMs: 0)
        if changed {
            emitTrackChanged(reason: "seek")
        } else {
            emitPosition()
            persistCheckpoint()
            publishState()
        }
    }

    private func pause(userInitiated: Bool) {
        cancelContinuationRequests()
        if resumeAuthorizationPending {
            resumeIntent = currentResumeIntent().withPlayWhenReady(false)
            persistCheckpoint()
            return
        }
        playWhenReady = false
        if userInitiated { audioSession.userPaused() }
        audioSession.playbackChanged(isPlaying: false)
        disarmNetworkRecovery()
        cancelTransition("pause")
        cancelHandoff()
        active.pause()
        if active.status == .ready { lastKnownPositionMs = active.positionMs }
        emitPosition()
        persistCheckpoint()
        publishState()
    }

    // MARK: - Settings

    /// A repeat that gives an ended queue somewhere to go: a queue still meant to play (waiting
    /// for its refill) plays it; a stopped one waits there, paused.
    func setRepeat(_ mode: String) {
        refillRetry?.cancel()
        refillPolicy.invalidateInFlight()
        repeatMode = Self.normalizedRepeat(mode)
        if repeatMode == "one" { cancelTransition("repeat_one") }
        if hasEnded, let next = nextIndex() {
            if playWhenReady {
                skip(to: next)
            } else {
                leaveEndedState()
            }
        }
        settleEndedPlayback()
        refreshStandby()
        persistCheckpoint()
        publishState()
    }

    func setCrossfadeMs(_ milliseconds: Int) {
        crossfadeMs = max(0, milliseconds)
        if crossfadeMs == 0 { cancelTransition("disabled") }
        var payload = basePayload()
        payload["crossfadeMs"] = crossfadeMs
        emit("crossfadeChanged", payload)
        publishMixState()
        syncMixTicker()
    }

    /// A prerolling standby stays muted: the mix controller gives it `volume` when the preroll
    /// becomes the mix or is cancelled.
    func setVolume(_ requested: Float) {
        volume = Self.clampVolume(requested)
        active.gain = volume
        if !mixController.isPrerolling { standby.gain = volume }
        mixController.setOutputVolume(volume)
    }

    /// The listener's rate (Jam's drift correction), composed by both decks with the mix tempo
    /// (`NativePlaybackDeck.baseRate`). Both decks share it so a beatmatch keeps its ratio; while
    /// a preroll or a mix runs it waits for its end, so the measured phase and the envelopes keep
    /// the timing they started with. The contract's snapshot carries no rate.
    func setPlaybackRate(_ rate: Float) {
        playbackRate = rate.isFinite ? max(0.25, min(4, rate)) : 1
        applyPlaybackRate()
    }

    private func applyPlaybackRate() {
        guard !mixController.isTransitionActive, !mixController.isPrerolling else { return }
        if active.baseRate != playbackRate { active.baseRate = playbackRate }
        if standby.baseRate != playbackRate { standby.baseRate = playbackRate }
        syncNowPlaying()
    }

    func setEq(enabled: Bool, gains: [Float], rampMs: Int) {
        eqEnabled = enabled
        eqRampMs = max(0, rampMs)
        eqGains = NativeEqState.padded(gains)
        applyEqForCurrentTrack()
    }

    /// Ramps both decks to the current track's gains (its own, else the global ones; flat when
    /// the EQ is off) and emits `eqChanged`, as Android does on `setEq`, `setQueue` and every
    /// track change. iOS has no audio session id, so it reports 0 (Android's unset id).
    private func applyEqForCurrentTrack() {
        guard let track = currentTrack else { return }
        let resolution = NativeEqState.resolve(enabled: eqEnabled, globalGains: eqGains, trackGains: track.eqGains)
        eqParameters.publish(gains: resolution.targetGains, rampMs: eqRampMs)
        var payload = basePayload()
        payload["enabled"] = eqEnabled
        payload["applied"] = resolution.isApplied
        payload["trackId"] = track.id
        payload["source"] = resolution.source
        payload["audioSessionId"] = 0
        payload["gains"] = resolution.gains.map(Double.init)
        emit("eqChanged", payload)
    }

    func shutdown() {
        cancelTransition("service_destroyed", refreshStandby: false)
        mixTicker?.cancel()
        mixTicker = nil
        cancelContinuationRequests()
        continuationTask?.cancel()
        recoveryTask?.cancel()
        positionTicker?.cancel()
        standbyRetry?.cancel()
        streamPrefetcher?.invalidate()
        resetDecks()
        releaseSession()
        telemetry.setEventSink(nil)
    }

    // MARK: - Decks

    private func wire(_ deck: NativePlaybackDeck) {
        deck.onEvent = { [weak self, weak deck] event in
            guard let self, let deck else { return }
            self.handle(event, from: deck)
        }
    }

    private func resetDecks() {
        cancelTransition("queue_replaced", refreshStandby: false)
        cancelHandoff()
        active.unload()
        standby.unload()
        standbyIndex = nil
        standbyCueMs = 0
        standbySeekPending = false
        leaveEndedState()
        hasFailed = false
    }

    private func loadActive(at index: Int, positionMs: Int64) {
        guard let track = queue.track(at: index) else { return }
        stopTempoRestore()
        cancelTransition("skip")
        cancelHandoff()
        leaveEndedState()
        hasFailed = false
        lastKnownPositionMs = max(0, positionMs)
        if positionMs <= 0, standbyIndex == index, standby.track?.id == track.id,
           standby.status == .ready || standby.status == .loading {
            let cued = standbyCueMs != 0
            swapDecks()
            standby.unload()
            if cued { active.seek(toMs: 0) }
            active.gain = volume
            if playWhenReady { active.play() }
            preloadNextIfNeeded()
            return
        }
        active.unload()
        active.gain = volume
        active.load(track, startPositionMs: max(0, positionMs))
        if playWhenReady { active.play() }
    }

    /// Leaving the ended state (Android: any state but `STATE_ENDED`) ends its refill wait.
    private func leaveEndedState() {
        hasEnded = false
        endedPlaybackTimeout?.cancel()
        endedPlaybackTimeout = nil
        refillPolicy.clearEndedDeadline()
    }

    private func swapDecks() {
        swap(&active, &standby)
        standbyIndex = nil
        standbyCueMs = 0
        standbySeekPending = false
        isHandoffScheduled = false
    }

    private func nextIndex() -> Int? {
        guard currentIndex >= 0, !queue.isEmpty else { return nil }
        if repeatMode == "one" { return currentIndex }
        if currentIndex + 1 < queue.count { return currentIndex + 1 }
        return repeatMode == "all" ? 0 : nil
    }

    private func preloadNextIfNeeded() {
        guard !mixController.isTransitionActive else { return }
        guard hasPlayableCursor, active.status == .ready, let next = nextIndex(), let track = queue.track(at: next) else {
            return
        }
        if standbyIndex == next, standby.track?.id == track.id, standby.status != .failed, standby.status != .empty {
            return
        }
        if standbyFailure?.trackId != track.id { clearStandbyRetry() }
        cancelHandoff()
        standby.unload()
        standby.gain = volume
        standby.load(track, startPositionMs: 0)
        standbyIndex = next
        standbyCueMs = 0
        standbySeekPending = false
    }

    /// A standby that failed to load (no network, a server error) is loaded again after
    /// `standbyRetryBaseMs`, doubling up to `standbyRetryMaxMs`, at most `standbyRetryMaxAttempts`
    /// times for the same track; a network that comes back retries at once. Without it the next
    /// track would only load at the end of the current one, with a gap and no mix.
    private func scheduleStandbyRetry(trackId: String?) {
        standbyRetry?.cancel()
        standbyRetry = nil
        guard let trackId else { return }
        let attempts = standbyFailure?.trackId == trackId ? standbyFailure!.attempts + 1 : 1
        standbyFailure = (trackId, attempts)
        guard attempts <= Self.standbyRetryMaxAttempts else { return }
        let delayMs = min(Self.standbyRetryMaxMs, Self.standbyRetryBaseMs << Int64(attempts - 1))
        standbyRetry = scheduler.schedule(after: Double(delayMs) / 1000) { [weak self] in
            self?.standbyRetry = nil
            self?.preloadNextIfNeeded()
        }
    }

    private func retryStandbyNow() {
        guard standbyRetry != nil else { return }
        standbyRetry?.cancel()
        standbyRetry = nil
        preloadNextIfNeeded()
    }

    private func clearStandbyRetry() {
        standbyRetry?.cancel()
        standbyRetry = nil
        standbyFailure = nil
    }

    private func refreshStandby() {
        guard !mixController.isTransitionActive else { return }
        let next = nextIndex()
        let expected = next.flatMap { queue.track(at: $0) }
        if standbyIndex != next || standby.track?.id != expected?.id {
            cancelPreroll(refreshStandby: false)
            cancelHandoff()
            standby.unload()
            standbyIndex = nil
            standbyCueMs = 0
            standbySeekPending = false
        }
        preloadNextIfNeeded()
    }

    private func cancelHandoff() {
        guard isHandoffScheduled else { return }
        isHandoffScheduled = false
        standby.cancelScheduledStart()
    }

    /// Schedules the standby to start exactly when the active item ends. While a mix is still
    /// planned for this edge the trigger owns the standby: it cues it, and when it falls back it
    /// rewinds it to 0 and arms this hand-off.
    private func armHandoffIfNeeded() {
        guard !mixController.isTransitionActive, !standbySeekPending, pendingMixPlan() == nil else { return }
        guard
            !isHandoffScheduled,
            playWhenReady,
            hasPlayableCursor,
            !hasEnded,
            active.status == .ready,
            active.isPlaying,
            let next = nextIndex(),
            standbyIndex == next,
            standby.status == .ready
        else { return }
        let duration = active.durationMs
        let remaining = duration - active.positionMs
        guard
            duration > 0,
            remaining > Self.minimumScheduleLeadMs,
            remaining <= approachingEndLeadMs
        else { return }
        guard standbyCueMs == 0 else {
            cueStandby(at: 0)
            return
        }
        guard let endHostTime = active.hostTime(ofItemMs: duration) else { return }
        isHandoffScheduled = standby.scheduleStart(atHostTime: endHostTime)
    }

    /// A deck that stops at its end is ending, not stalling: its scheduled hand-off stands.
    private var activeReachedEnd: Bool {
        let duration = active.durationMs
        return duration > 0 && active.positionMs >= duration - Self.endToleranceMs
    }

    private var approachingEndLeadMs: Int64 {
        (active as? NativeDeck)?.approachingEndLeadMs ?? 2000
    }

    private func handle(_ event: NativeDeckEvent, from deck: NativePlaybackDeck) {
        if mixController.isTransitionActive, deck === mixController.outgoingDeck || deck === mixController.incomingDeck {
            guard handleMixDeck(event, from: deck) else { return }
        }
        if deck === active {
            handleActive(event)
        } else if deck === standby {
            handleStandby(event)
        }
    }

    private func handleActive(_ event: NativeDeckEvent) {
        switch event {
        case .ready:
            hasFailed = false
            if networkRecovery.isArmed { disarmNetworkRecovery() }
            preloadNextIfNeeded()
            schedulePrefetch()
            publishState()
        case .bufferingChanged, .playingChanged:
            if isHandoffScheduled, !active.isPlaying, !activeReachedEnd {
                cancelHandoff()
            } else {
                armHandoffIfNeeded()
            }
            publishState()
        case .approachingEnd:
            armHandoffIfNeeded()
        case .seekCompleted:
            armHandoffIfNeeded()
            emitPosition()
            syncNowPlaying()
        case .ended:
            advanceAfterEnd()
        case .failed(let failure):
            activeFailed(failure)
        }
    }

    private func handleStandby(_ event: NativeDeckEvent) {
        switch event {
        case .ready:
            clearStandbyRetry()
            armHandoffIfNeeded()
            syncMixTicker()
        case .seekCompleted:
            standbySeekPending = false
            armHandoffIfNeeded()
            syncMixTicker()
        case .failed:
            let failedTrackId = standby.track?.id
            mixController.cancelPreroll()
            isHandoffScheduled = false
            standby.unload()
            standbyIndex = nil
            standbyCueMs = 0
            standbySeekPending = false
            scheduleStandbyRetry(trackId: failedTrackId)
            syncMixTicker()
        case .bufferingChanged, .playingChanged, .approachingEnd, .ended:
            break
        }
    }

    /// Events of the two decks of a running mix. Returns whether the regular active or standby
    /// handling should still run.
    private func handleMixDeck(_ event: NativeDeckEvent, from deck: NativePlaybackDeck) -> Bool {
        let isIncoming = deck === mixController.incomingDeck
        switch event {
        case .failed:
            let handled = mixController.onDeckError(deck)
            preloadNextIfNeeded()
            return !handled && deck === active
        case .ended:
            if isIncoming {
                mixController.onDeckEnded(mixController.outgoingDeck ?? deck)
                return deck === active
            }
            mixController.onDeckEnded(deck)
            return false
        case .playingChanged(let playing):
            if isIncoming, playing { mixIncomingStarted = true }
            return deck === active
        case .bufferingChanged(let buffering):
            if buffering, !isIncoming || mixIncomingStarted {
                mixController.onDeckStarved(deck)
                preloadNextIfNeeded()
            }
            return deck === active
        case .ready, .approachingEnd, .seekCompleted:
            return deck === active
        }
    }

    private func advanceAfterEnd() {
        cancelPreroll(refreshStandby: false)
        lastKnownPositionMs = active.durationMs
        guard let next = nextIndex(), playWhenReady else {
            finishQueue()
            return
        }
        let reason = repeatMode == "one" ? "repeat" : "auto"
        let standbyUsable = standbyIndex == next && (standby.status == .ready || standby.status == .loading)
        if standbyUsable {
            swapDecks()
            standby.unload()
            if !active.isPlaying, !active.hasScheduledStart { active.play() }
        } else {
            cancelHandoff()
            standby.unload()
            standbyIndex = nil
            if let track = queue.track(at: next) {
                active.unload()
                active.gain = volume
                active.load(track, startPositionMs: 0)
                active.play()
            }
        }
        currentIndex = next
        lastKnownPositionMs = 0
        emitTrackChanged(reason: reason)
        preloadNextIfNeeded()
    }

    /// Like Android's `STATE_ENDED`: with a refill configured, the play intent survives the end
    /// for up to `NativeContinuationPolicy.maxEndedWaitMs` so the appended tracks resume it.
    private func finishQueue() {
        cancelHandoff()
        hasEnded = true
        refillPolicy.onPlaybackEnded(nowMs: clock.uptimeMs)
        maybeRefillQueue()
        settleEndedPlayback()
        endedPlaybackTimeout?.cancel()
        endedPlaybackTimeout = nil
        let waitMs = refillPolicy.remainingEndedWaitMs(nowMs: clock.uptimeMs)
        if waitMs > 0, canContinuePlayback { scheduleEndedPlaybackTimeout(afterMs: waitMs) }
        persistCheckpoint()
        publishState()
        emit("queueEnded", basePayload())
    }

    private func activeFailed(_ failure: NativeDeckFailure) {
        if active.status != .empty { lastKnownPositionMs = max(lastKnownPositionMs, active.positionMs) }
        cancelPreroll(refreshStandby: false)
        cancelHandoff()
        hasFailed = true
        var payload = basePayload()
        payload["code"] = Self.errorCode(for: failure)
        payload["networkRecoverable"] = failure.isConnectivity
        payload["message"] = failure.message
        payload["trackId"] = currentTrack?.id ?? ""
        payload["index"] = currentIndex
        payload["url"] = Self.redactedURL(currentTrack?.url ?? "")
        payload["cause"] = "\(failure.domain)(\(failure.code))"
        payload["causeMessage"] = failure.message
        if let status = failure.httpStatus { payload["httpStatus"] = status }
        emit("error", payload)
        if failure.isConnectivity { armNetworkRecovery() }
        persistCheckpoint()
        publishState()
    }

    // MARK: - Smart Mix

    /// Cancels a running mix, leaving one audible deck; `refreshStandby` preloads the next track
    /// again unless the caller replaces the decks right after.
    private func cancelTransition(_ reason: String, refreshStandby: Bool = true) {
        cancelPreroll(refreshStandby: refreshStandby)
        guard mixController.isTransitionActive else { return }
        suppressMixRefresh = !refreshStandby
        mixController.cancel(reason)
        suppressMixRefresh = false
    }

    /// Stops a beatmatch preroll: the standby is released and, unless the caller replaces the
    /// decks right after, prepared again from 0.
    private func cancelPreroll(refreshStandby: Bool = true) {
        guard mixController.cancelPreroll() else { return }
        applyPlaybackRate()
        standbyIndex = nil
        standbyCueMs = 0
        standbySeekPending = false
        if refreshStandby { preloadNextIfNeeded() }
    }

    /// A queue edit keeps a running mix only while its edge stays adjacent, as Android's
    /// `updateQueue`.
    private func cancelTransitionUnlessEdgeKept() {
        guard mixController.isTransitionActive, !mixController.keepsMixedEdge(queue.tracks) else { return }
        cancelTransition("queue_updated")
    }

    private func edgeKey(_ outgoingId: String, _ incomingId: String) -> String {
        "\(queue.revision):\(outgoingId)>\(incomingId)"
    }

    /// Android's rule: the next track of the same album and artist is the album playing in order,
    /// which stays gapless.
    private var hasMixableAdjacentTrack: Bool {
        guard let outgoing = queue.track(at: currentIndex), let incoming = queue.track(at: currentIndex + 1) else {
            return false
        }
        let sameAlbum = !outgoing.album.isEmpty && outgoing.album == incoming.album && outgoing.artist == incoming.artist
        return !sameAlbum
    }

    /// The plan of the edge after the current track when Smart Mix may mix it: the server's or
    /// a conservative crossfade of `crossfadeMs`, never for an edge that already fell back.
    private func pendingMixPlan() -> NativeTransitionPlan? {
        guard
            crossfadeMs > 0,
            repeatMode != "one",
            hasPlayableCursor,
            !hasEnded,
            hasMixableAdjacentTrack,
            let outgoing = queue.track(at: currentIndex),
            let incoming = queue.track(at: currentIndex + 1),
            fallenBackEdge != edgeKey(outgoing.id, incoming.id)
        else { return nil }
        let plan = queue.transitionPlan(from: outgoing.id, to: incoming.id)
            ?? NativeTransitionPlan.safeFallback(
                outgoingTrackId: outgoing.id,
                incomingTrackId: incoming.id,
                durationMs: Int64(crossfadeMs),
                reason: "missing_plan"
            )
        return plan.withPrerollRoom(outgoingDurationMs: active.durationMs)
    }

    /// Where the standby must be for `plan`: the start cue once prerolling, the prepare cue of a
    /// beatmatch before it, the incoming cue otherwise (Android's `readinessCueMs`).
    private func readinessCueMs(_ plan: NativeTransitionPlan) -> Int64 {
        mixController.isPrerolling ? plan.startIncomingCueMs : plan.prepareIncomingCueMs
    }

    /// A prerolling standby runs on its own; otherwise it must be still at the cue.
    private func isStandbyReady(for plan: NativeTransitionPlan) -> Bool {
        if mixController.isPrerolling {
            return mixController.isPrerolling(for: plan) && standbyIndex == currentIndex + 1
        }
        return isStandbyReady(at: readinessCueMs(plan))
    }

    private func isStandbyReady(at cueMs: Int64) -> Bool {
        standbyIndex == currentIndex + 1
            && standby.status == .ready
            && !standbySeekPending
            && standbyCueMs == cueMs
            && !standby.isPlaying
            && !standby.hasScheduledStart
    }

    private func mixDecision(_ plan: NativeTransitionPlan) -> NativeMixTrigger.Decision {
        let standbyReady = isStandbyReady(for: plan)
        return NativeMixTrigger.evaluate(
            isPlaying: playWhenReady && active.isPlaying,
            positionMs: active.positionMs + Self.mixStartLeadMs,
            outgoingDurationMs: active.durationMs,
            plan: plan,
            standbyReady: standbyReady,
            standbyPreparing: isStandbyPreparing,
            maxIdleCheckMs: standbyReady && !appInForeground ? NativeMixTrigger.backgroundIdleCheckMs : NativeMixTrigger.idleCheckMs
        )
    }

    /// The standby holds the next track and is still loading, seeking or prerolling.
    private var isStandbyPreparing: Bool {
        standbyIndex == currentIndex + 1 && (standby.status == .loading || standby.status == .ready)
    }

    /// Moves a prepared standby to `cueMs`; it reports ready for a mix or a gapless start once
    /// its seek completes.
    private func cueStandby(at cueMs: Int64) {
        guard
            !mixController.isPrerolling,
            standby.status == .ready,
            standbyCueMs != cueMs,
            !standby.isPlaying,
            !isHandoffScheduled
        else { return }
        standbyCueMs = cueMs
        standbySeekPending = true
        standby.seek(toMs: cueMs)
    }

    private func syncMixTicker() {
        mixTicker?.cancel()
        mixTicker = nil
        let delayMs: Int64
        if mixController.isTransitionActive || mixController.isPrerolling {
            delayMs = NativeMixTrigger.activeCheckMs
        } else if let plan = pendingMixPlan(), playWhenReady, active.isPlaying {
            // The trigger counts item time; a deck faster than 1 reaches the cue sooner.
            let itemDelayMs = prerollAwareDelayMs(plan, mixDecision(plan).nextCheckDelayMs)
            let rate = Double(max(1, active.rate * active.baseRate))
            delayMs = max(NativeMixTrigger.activeCheckMs, Int64(Double(itemDelayMs) / rate))
        } else {
            return
        }
        mixTicker = scheduler.schedule(after: Double(delayMs) / 1000) { [weak self] in
            self?.evaluateMix()
            self?.syncMixTicker()
        }
    }

    /// One tick of the mix: progress of a running transition, or the trigger of the next one.
    func evaluateMix() {
        if mixController.isTransitionActive {
            let progress = mixController.transitionProgress
            let now = clock.uptimeMs
            if progress >= 1 || now - lastTransitionProgressEventMs >= Self.mixProgressEventIntervalMs {
                lastTransitionProgressEventMs = now
                emit("transitionProgress", transitionPayload(progress: progress))
            }
            if mixController.isBeatmatching { mixController.measurePhase(now: hostNow()) }
            mixController.observeProgress(executionId: mixController.executionId, progress: progress, nowMs: now)
            return
        }
        cancelPrerollIfPlanChanged()
        guard let plan = pendingMixPlan(), playWhenReady, active.isPlaying else { return }
        if mixController.isPrerolling {
            mixController.measurePhase(now: hostNow())
        } else if standbyIndex == currentIndex + 1 {
            cueStandby(at: readinessCueMs(plan))
        }
        maybeBeginPreroll(plan)
        let decision = mixDecision(plan)
        switch decision.action {
        case .wait:
            return
        case .fallBack:
            fallenBackEdge = edgeKey(plan.outgoingTrackId, plan.incomingTrackId)
            cancelPreroll()
            cueStandby(at: 0)
            publishMixState()
            armHandoffIfNeeded()
        case .start:
            guard !isHandoffScheduled else {
                fallenBackEdge = edgeKey(plan.outgoingTrackId, plan.incomingTrackId)
                publishMixState()
                return
            }
            beginTransition(plan, durationMs: decision.durationMs)
        }
    }

    /// The idle ticker sleeps up to a second, but a preroll has only about a second in which it
    /// can still start: a beatmatch plan also gets a check where its preroll window opens.
    private func prerollAwareDelayMs(_ plan: NativeTransitionPlan, _ delayMs: Int64) -> Int64 {
        guard plan.isBeatmatch, !mixController.isPrerolling else { return delayMs }
        let cueMs = NativeMixTrigger.effectiveCueMs(plan, outgoingDurationMs: active.durationMs)
        let opensInMs = cueMs - NativeMixController.prerollMs - max(0, active.positionMs)
        guard opensInMs > 0 else { return delayMs }
        return max(NativeMixTrigger.activeCheckMs, min(delayMs, opensInMs))
    }

    /// A preroll belongs to the exact plan it was built from: a refill or `setTransitionPlans`
    /// that changes the edge's plan cancels it, and the new plan starts over.
    private func cancelPrerollIfPlanChanged() {
        guard let preroll = mixController.prerollPlan, pendingMixPlan() != preroll else { return }
        cancelPreroll()
    }

    /// A tempo ramp left by the previous mix ends at rate 1 before anything that assumes it:
    /// a new track, a preroll (whose phase and lead read the outgoing deck at rate 1) or a mix.
    private func stopTempoRestore() {
        tempoRestore?.cancel()
        tempoRestore = nil
        if active.rate != 1 { active.setRate(1) }
    }

    /// Android's `maybeBeginPreroll`: a beatmatch preroll starts once the outgoing deck is within
    /// `prerollMs` of the cue and the standby waits at the prepare cue.
    private func maybeBeginPreroll(_ plan: NativeTransitionPlan) {
        guard plan.isBeatmatch, !mixController.isPrerolling, active.isPlaying else { return }
        let cueMs = NativeMixTrigger.effectiveCueMs(plan, outgoingDurationMs: active.durationMs)
        let positionMs = max(0, active.positionMs)
        guard
            positionMs >= cueMs - NativeMixController.prerollMs,
            positionMs < cueMs - NativeMixTrigger.startSafetyLeadMs,
            isStandbyReady(at: plan.prepareIncomingCueMs)
        else { return }
        stopTempoRestore()
        _ = mixController.beginPreroll(plan, outgoing: active, incoming: standby, now: hostNow())
    }

    private func beginTransition(_ plan: NativeTransitionPlan, durationMs: Int64) {
        stopTempoRestore()
        let startHostTime = hostNow()
            + CMTime(value: Self.mixStartLeadMs, timescale: 1000)
        let outgoingStartMs = active.itemMs(atHostTime: startHostTime) ?? active.positionMs + Self.mixStartLeadMs
        let incomingCueMs = mixController.isPrerolling(for: plan) ? plan.startIncomingCueMs : standbyCueMs
        let bounded = plan.withTiming(outgoingCueMs: outgoingStartMs, incomingCueMs: incomingCueMs, durationMs: durationMs)
        transitionOutgoingIndex = currentIndex
        mixIncomingStarted = false
        guard mixController.beginTransition(
            bounded,
            outgoing: active,
            incoming: standby,
            outgoingStartItemMs: outgoingStartMs,
            startHostTime: startHostTime
        ) else { return }
        activeTransitionPlan = bounded
        transitionStartedWallMs = clock.wallMs
        lastTransitionProgressEventMs = clock.uptimeMs
        publishMixState()
        emit("transitionStarted", transitionPayload(progress: 0))
    }

    private func transitionPayload(progress: Float) -> [String: Any] {
        var payload = basePayload()
        let plan = activeTransitionPlan
        payload["type"] = "crossfade"
        payload["executionId"] = mixController.executionId
        payload["outgoingTrackId"] = plan?.outgoingTrackId ?? ""
        payload["incomingTrackId"] = plan?.incomingTrackId ?? ""
        payload["outgoingIndex"] = transitionOutgoingIndex
        payload["incomingIndex"] = transitionOutgoingIndex + 1
        payload["durationMs"] = plan?.durationMs ?? 0
        payload["startedAtNativeMs"] = transitionStartedWallMs
        payload["progress"] = progress
        payload["outgoingVolume"] = MixEnvelope.equalPowerOutgoing(progress)
        payload["incomingVolume"] = MixEnvelope.equalPowerIncoming(progress)
        return payload
    }

    private func captureMixState() -> NativeMixState? {
        guard !resumeAuthorizationPending else { return nil }
        if let state = mixController.activeMixState(revision: queue.revision) { return state }
        guard let outgoing = queue.track(at: currentIndex), let incoming = queue.track(at: currentIndex + 1) else {
            return nil
        }
        return NativeMixState.confirmedGapless(
            revision: queue.revision,
            executionId: mixController.executionId,
            outgoingTrackId: outgoing.id,
            incomingTrackId: incoming.id,
            crossfadeMs: crossfadeMs,
            mixableAdjacent: hasMixableAdjacentTrack,
            repeatOne: repeatMode == "one",
            gaplessPlan: queue.transitionPlan(from: outgoing.id, to: incoming.id)?.mode == .gapless,
            fellBack: fallenBackEdge == edgeKey(outgoing.id, incoming.id)
        )
    }

    /// `mixStateChanged` on semantic changes only, as Android's `NativeMixStateReporter`.
    private func publishMixState() {
        let state = captureMixState()
        if let published = publishedMixState, published.revision == queue.revision, published.state == state { return }
        publishedMixState = (queue.revision, state)
        var payload = basePayload()
        payload["mixState"] = state?.json ?? NSNull()
        emit("mixStateChanged", payload)
    }

    // MARK: - Network recovery

    private func armNetworkRecovery() {
        networkRecovery.arm(nowMs: clock.uptimeMs)
        scheduleRecoveryAttempt()
    }

    private func disarmNetworkRecovery() {
        networkRecovery.disarm()
        recoveryTask?.cancel()
        recoveryTask = nil
    }

    private func scheduleRecoveryAttempt() {
        recoveryTask?.cancel()
        let now = clock.uptimeMs
        guard networkRecovery.isArmed else { return }
        guard !networkRecovery.isExpired(nowMs: now) else {
            disarmNetworkRecovery()
            return
        }
        let delayMs = max(networkRecovery.delayUntilNextAttemptMs(nowMs: now), Self.networkRecoveryIntervalMs)
        recoveryTask = scheduler.schedule(after: Double(delayMs) / 1000) { [weak self] in
            self?.attemptNetworkRecovery()
        }
    }

    private func attemptNetworkRecovery() {
        guard networkRecovery.isArmed, hasFailed, currentIndex >= 0, playWhenReady else { return }
        let now = clock.uptimeMs
        if networkRecovery.isExpired(nowMs: now) {
            disarmNetworkRecovery()
            return
        }
        guard networkRecovery.shouldAttempt(nowMs: now) else {
            scheduleRecoveryAttempt()
            return
        }
        networkRecovery.markAttempt(nowMs: now)
        loadActive(at: currentIndex, positionMs: lastKnownPositionMs)
        publishState()
        scheduleRecoveryAttempt()
    }

    // MARK: - Resume authorization

    private func currentResumeIntent() -> ResumeAuthorizationIntent {
        resumeIntent ?? ResumeAuthorizationIntent(
            index: currentIndex,
            positionMs: lastKnownPositionMs,
            playWhenReady: playWhenReady,
            queueSize: queue.count
        )
    }

    private func requestResumeAuthorization(_ intent: ResumeAuthorizationIntent) {
        resumeIntent = intent
        var payload = basePayload()
        payload["index"] = intent.index
        payload["positionMs"] = intent.positionMs
        payload["playWhenReady"] = intent.playWhenReady
        emit("resumeAuthorizationRequired", payload)
        persistCheckpoint()
    }

    // MARK: - Publishing

    private func basePayload() -> [String: Any] {
        [
            "revision": queue.revision,
            "nativeSequence": sequence.next(),
            "nativeTimeMs": clock.wallMs,
        ]
    }

    private func emit(_ eventName: String, _ payload: [String: Any]) {
        durableLog.append(eventName, payload: payload)
        telemetry.emit(eventName, payload: payload)
    }

    private func emitTrackChanged(reason: String, forceState: Bool = false) {
        playEventCheckpoints.reset()
        emitPosition()
        persistCheckpoint()
        var payload = basePayload()
        payload["index"] = max(0, currentIndex)
        payload["reason"] = reason
        payload["trackId"] = currentTrack?.id ?? ""
        payload["positionMs"] = positionMs
        payload["durationMs"] = durationMs
        payload["isPlaying"] = isPlaying
        emit("trackChanged", payload)
        applyEqForCurrentTrack()
        maybeRefillQueue()
        emitNearQueueEndIfNeeded()
        publishState(force: forceState)
    }

    private func emitNearQueueEndIfNeeded() {
        guard queue.count >= 4, currentIndex >= 0 else { return }
        let remaining = queue.count - currentIndex - 1
        guard remaining <= 3 else { return }
        var payload = basePayload()
        payload["remainingTracks"] = remaining
        emit("nearQueueEnd", payload)
    }

    private func emitPosition() {
        guard hasPlayableCursor else { return }
        if active.status == .ready { lastKnownPositionMs = active.positionMs }
        var payload = basePayload()
        payload["index"] = currentIndex
        payload["trackId"] = currentTrack?.id ?? ""
        payload["positionMs"] = positionMs
        payload["durationMs"] = durationMs
        payload["isPlaying"] = isPlaying
        emit("positionChanged", payload)
    }

    private func emitPlayEventCheckpointIfNeeded() {
        guard isPlaying, let track = currentTrack else { return }
        guard let checkpoint = playEventCheckpoints.observe(
            index: currentIndex,
            trackId: track.id,
            positionMs: positionMs,
            playing: true
        ) else { return }
        var payload = basePayload()
        payload["index"] = checkpoint.index
        payload["trackId"] = checkpoint.trackId
        payload["positionMs"] = checkpoint.positionMs
        payload["durationMs"] = durationMs
        payload["isPlaying"] = true
        payload["checkpointMs"] = Self.playEventCheckpointMs
        emit(NativeDurableEventLog.playEventCheckpoint, payload)
        if clock.uptimeMs - lastPersistUptimeMs >= Self.checkpointPersistIntervalMs {
            persistCheckpoint()
        }
    }

    /// Emits `bufferingChanged` and `stateChanged` when they changed, and keeps Now Playing and
    /// the position ticker in step with the state.
    private func publishState(force: Bool = false) {
        let buffering = isBuffering
        if buffering != publishedBuffering {
            publishedBuffering = buffering
            var payload = basePayload()
            payload["isBuffering"] = buffering
            emit("bufferingChanged", payload)
        }
        let state = PublishedState(
            revision: queue.revision,
            playbackState: playbackState,
            isPlaying: isPlaying,
            index: reportedIndex,
            queueSize: queue.count
        )
        if force || state != publishedState {
            let startedPlaying = state.isPlaying && publishedState?.isPlaying != true
            publishedState = state
            if startedPlaying { maybeRefillQueue() }
            emit("stateChanged", snapshot())
        }
        syncNowPlaying()
        syncPositionTicker()
        publishMixState()
        syncMixTicker()
    }

    /// In the foreground `positionChanged` reaches JS twice a second (Android's
    /// `NativePositionTickerPolicy`). In the background the WebView cannot use it, and every
    /// event delivered there costs a JavaScript evaluation, so the ticker only reads the position
    /// and emits the play-event checkpoints, waking when the next one is due and at least every
    /// `backgroundPositionTickMs`. Now Playing extrapolates from its rate between updates.
    private func syncPositionTicker() {
        positionTicker?.cancel()
        positionTicker = nil
        guard isPlaying else { return }
        positionTicker = scheduler.schedule(after: Double(positionTickDelayMs()) / 1000) { [weak self] in
            guard let self else { return }
            if self.appInForeground {
                self.emitPosition()
            } else if self.active.status == .ready {
                self.lastKnownPositionMs = self.active.positionMs
            }
            self.emitPlayEventCheckpointIfNeeded()
            self.syncPositionTicker()
        }
    }

    func positionTickDelayMs() -> Int64 {
        guard !appInForeground else { return telemetry.hasEventSink ? 500 : 1000 }
        let rate = Double(max(0.25, active.rate * active.baseRate))
        let untilCheckpointMs = playEventCheckpoints.msUntilNext(positionMs: positionMs)
        let wallMs = Int64((Double(untilCheckpointMs) / rate).rounded(.up)) + 20
        return max(1000, min(Self.backgroundPositionTickMs, wallMs))
    }

    private func syncNowPlaying() {
        guard ownsSession else { return }
        guard let track = currentTrack, currentIndex >= 0 else {
            nowPlaying.update(nil)
            return
        }
        nowPlaying.update(NowPlayingItem(
            trackId: track.id,
            title: track.title,
            artist: track.artist,
            album: track.album,
            artwork: track.artwork,
            artworkAuthorization: authorization(forOrigin: track.artwork, artwork: true),
            durationMs: durationMs,
            positionMs: positionMs,
            isPlaying: playWhenReady && !hasEnded && !hasFailed,
            isBuffering: isBuffering,
            queueIndex: currentIndex,
            queueCount: queue.count,
            rate: active.rate * active.baseRate
        ))
    }

    private func persistCheckpoint() {
        lastPersistUptimeMs = clock.uptimeMs
        schedulePrefetch()
        guard !queue.isEmpty else {
            try? checkpointStore.clear()
            return
        }
        let intent = resumeAuthorizationPending ? currentResumeIntent() : nil
        let checkpoint = PlaybackCheckpointStore.Checkpoint(
            revision: queue.revision,
            tracks: queue.tracks.map(\.safeCheckpointTrack),
            index: intent?.index ?? max(0, currentIndex),
            positionMs: intent?.positionMs ?? positionMs,
            repeatMode: repeatMode,
            playWhenReady: intent?.playWhenReady ?? (playWhenReady && !hasEnded)
        )
        try? checkpointStore.save(checkpoint)
    }

    /// Downloads the current track, the next one and, on an unmetered network, one more into the
    /// stream cache, as Android's `schedulePrefetch`. Every queue and cursor change checkpoints,
    /// so the plan follows the same moments, and a deck becoming ready retries what a lost
    /// network failed. A restored checkpoint has no stream URLs until JS re-supplies the queue.
    /// Credentials resolve per request, like the decks'.
    private func schedulePrefetch() {
        guard let streamPrefetcher else { return }
        guard !resumeAuthorizationPending else {
            streamPrefetcher.cancel()
            return
        }
        let planned = NativeStreamPrefetchPlan.select(queue.tracks, currentIndex: currentIndex, unmetered: networkMonitor.isUnmetered)
        streamPrefetcher.prefetch(planned.compactMap { NativeStreamSource(track: $0, credentials: streamCredentials) }, revision: queue.revision)
    }

    // MARK: - Continuation

    /// JS's continuation for the queue it loaded (`setContinuation`), as Android's
    /// `setContinuationConfig`. Native refills only in the background; in the foreground JS does.
    func setContinuation(_ config: NativeContinuationConfig?) {
        let changed: Bool
        if let current = continuationConfig, let config {
            changed = current.token != config.token || current.sessionId != config.sessionId || config.authoritativeCursor
        } else {
            changed = (continuationConfig == nil) != (config == nil)
        }
        if changed {
            cancelContinuationRequests()
        } else {
            refillRetry?.cancel()
            refillPolicy.invalidateInFlight()
        }
        if let config {
            refillBatchIndex = config.nextBatchIndex(previousSessionId: refillSessionId, previousBatchIndex: refillBatchIndex)
            refillSessionId = config.sessionId
        }
        continuationConfig = config
        refreshStreamCredentials()
        settleEndedPlayback()
        if hasEnded, canContinuePlayback {
            refillPolicy.onPlaybackEnded(nowMs: clock.uptimeMs)
            scheduleEndedPlaybackTimeout(afterMs: refillPolicy.remainingEndedWaitMs(nowMs: clock.uptimeMs))
        }
        scheduleRefillRetry()
        maybeRefillQueue()
    }

    func setAppInForeground(_ foreground: Bool) {
        let changed = appInForeground != foreground
        appInForeground = foreground
        if changed {
            if foreground { emitPosition() }
            syncPositionTicker()
            syncMixTicker()
        }
        refillRetry?.cancel()
        refillPolicy.invalidateInFlight()
        guard !foreground else { return }
        scheduleRefillRetry()
        maybeRefillQueue()
    }

    /// The tracks native appended to `revision` after `afterSequence`, without URLs or credentials.
    func appendedTracks(revision: String, afterSequence: Int64) -> [String: Any] {
        let tracks = revision == appendedLogRevision
            ? appendedLog.filter { NativePayload.int64($0["sequence"]) > afterSequence }
            : []
        let current = revision == queue.revision
        var result: [String: Any] = ["revision": current ? revision : appendedLogRevision, "tracks": tracks]
        if current, !refillSessionId.isEmpty {
            result["continuationSessionId"] = refillSessionId
            result["continuationBatchIndex"] = refillBatchIndex
        }
        return result
    }

    private var canContinuePlayback: Bool {
        guard let config = continuationConfig else { return false }
        return playWhenReady
            && repeatMode == "off"
            && !refillPolicy.isTerminal
            && !refillPolicy.endedDeadlineExpired(nowMs: clock.uptimeMs)
            && config.refill
            && config.isUsable(nowWallMs: clock.wallMs)
    }

    private func cancelContinuationRequests() {
        refillRetry?.cancel()
        refillRetry = nil
        endedPlaybackTimeout?.cancel()
        endedPlaybackTimeout = nil
        refillPolicy.reset()
    }

    private func scheduleRefillRetry() {
        refillRetry?.cancel()
        refillRetry = nil
        let delayMs = refillPolicy.retryDelayMs(nowMs: clock.uptimeMs)
        guard delayMs >= 0, !appInForeground, playWhenReady else { return }
        refillRetry = scheduler.schedule(after: Double(delayMs) / 1000) { [weak self] in
            self?.maybeRefillQueue()
        }
    }

    private func scheduleEndedPlaybackTimeout(afterMs delayMs: Int64) {
        endedPlaybackTimeout?.cancel()
        endedPlaybackTimeout = scheduler.schedule(after: Double(max(0, delayMs)) / 1000) { [weak self] in
            self?.settleEndedPlayback()
        }
    }

    /// An ended queue that cannot continue (or waited too long) gives up its play intent.
    private func settleEndedPlayback() {
        guard hasEnded else { return }
        if canContinuePlayback { return }
        endedPlaybackTimeout?.cancel()
        endedPlaybackTimeout = nil
        refillRetry?.cancel()
        refillRetry = nil
        refillPolicy.invalidateInFlight()
        guard playWhenReady else { return }
        playWhenReady = false
        audioSession.playbackChanged(isPlaying: false)
        persistCheckpoint()
        publishState()
    }

    private func invalidateContinuationAuthorization() {
        cancelContinuationRequests()
        continuationConfig = nil
        refreshStreamCredentials()
        refillPolicy.onUnauthorized()
        settleEndedPlayback()
        emit("continuationAuthorizationRequired", basePayload())
    }

    private func maybeRefillQueue() {
        if let config = continuationConfig, config.refill, !config.isUsable(nowWallMs: clock.wallMs) {
            invalidateContinuationAuthorization()
            return
        }
        guard canContinuePlayback, let config = continuationConfig, currentIndex >= 0 else { return }
        guard refillPolicy.nextRefill(
            foreground: appInForeground,
            configured: true,
            currentIndex: currentIndex,
            queueSize: queue.count,
            nowMs: clock.uptimeMs
        ) else { return }
        let revision = queue.revision
        let ahead = Array(queue.tracks[min(currentIndex, queue.count)...])
        let generation = refillPolicy.generation
        let batchIndex = refillBatchIndex
        let client = continuationClient
        continuationTask = Task { [weak self] in
            let result = await client.fetchContinuation(config, queue: ahead, limit: Self.refillBatch, batchIndex: batchIndex)
            self?.applyRefill(revision: revision, generation: generation, batchIndex: batchIndex, result: result)
        }
    }

    private func applyRefill(revision: String, generation: Int64, batchIndex: Int, result: NativeContinuation) {
        settleEndedPlayback()
        guard revision == queue.revision, refillPolicy.acceptsResult(generation) else { return }
        switch result.outcome {
        case .unauthorized:
            invalidateContinuationAuthorization()
            return
        case .failed:
            refillPolicy.onFailure(nowMs: clock.uptimeMs)
            scheduleRefillRetry()
            return
        case .planned:
            break
        }
        refillBatchIndex = result.batchIndex >= 0 || result.status == "retryable_empty"
            ? result.batchIndex + 1
            : batchIndex + 1
        guard !result.tracks.isEmpty else {
            if result.exhausted {
                refillPolicy.onExhausted()
                settleEndedPlayback()
            } else {
                refillPolicy.onFailure(nowMs: clock.uptimeMs)
                scheduleRefillRetry()
            }
            return
        }
        refillPolicy.onSuccess()
        let before = queue.count
        let resume = hasEnded && canContinuePlayback
        guard appendTracks(revision: revision, result.tracks), queue.count > before else { return }
        recordAppended(revision: revision, result)
        _ = queue.mergeTransitionPlans(
            revision: revision,
            NativeTransitionPlan.resolve(result.plans, tracks: queue.tracks, fallbackDurationMs: Int64(crossfadeMs))
        )
        guard resume else { return }
        endedPlaybackTimeout?.cancel()
        endedPlaybackTimeout = nil
        refillPolicy.clearEndedDeadline()
        currentIndex = before
        loadActive(at: before, positionMs: 0)
        emitTrackChanged(reason: "seek")
    }

    private func recordAppended(revision: String, _ result: NativeContinuation) {
        if revision != appendedLogRevision {
            appendedLog.removeAll()
            appendedLogRevision = revision
        }
        for (index, track) in result.tracks.enumerated() {
            appendSequence += 1
            appendedLog.append([
                "sequence": appendSequence,
                "id": track.id,
                "entityUid": track.entityUid,
                "durationMs": track.durationMs,
                "source": index < result.sources.count ? result.sources[index] : [String: Any](),
            ])
        }
        if appendedLog.count > Self.maxAppendedLog {
            appendedLog.removeFirst(appendedLog.count - Self.maxAppendedLog)
        }
    }

    private func refreshStreamCredentials() {
        streamCredentials.update(tracks: queue.tracks, continuation: continuationConfig)
    }

    /// The last non-empty credential the queue carries for the origin of `url`, as Android's
    /// `streamAuthorizationByOrigin` and `artworkAuthorizationByOrigin`.
    private func authorization(forOrigin url: String, artwork: Bool) -> String {
        let origin = NativeTrustedOrigin.of(URL(string: url))
        guard !origin.isEmpty else { return "" }
        for track in queue.tracks.reversed() {
            let value = artwork ? track.artworkAuthorization : track.authorization
            let trackURL = artwork ? track.artwork : track.url
            if !value.isEmpty, NativeTrustedOrigin.of(URL(string: trackURL)) == origin { return value }
        }
        return ""
    }

    // MARK: - Session ownership

    private func claimSession() {
        guard !ownsSession else { return }
        ownsSession = true
        audioSession.claim()
        nowPlaying.activate { [weak self] command in
            self?.handleRemote(command) ?? false
        }
        networkMonitor.start()
    }

    private func releaseSession() {
        guard ownsSession else { return }
        ownsSession = false
        audioSession.release()
        nowPlaying.deactivate()
        networkMonitor.stop()
    }

    private func handleRemote(_ command: NowPlayingCommand) -> Bool {
        guard !queue.isEmpty else { return false }
        switch command {
        case .play:
            play()
        case .pause:
            pause()
        case .togglePlayPause:
            if playWhenReady { pause() } else { play() }
        case .next:
            next()
        case .previous:
            previous()
        case .seek(let positionMs):
            seekTo(positionMs)
        }
        return true
    }

    // MARK: - Helpers

    /// Where the entry at `index` ends up after moving the one at `fromIndex` to `toIndex`.
    static func reorderedIndex(_ index: Int, from fromIndex: Int, to toIndex: Int) -> Int {
        guard index >= 0 else { return index }
        if fromIndex == index { return toIndex }
        if fromIndex < index, toIndex >= index { return index - 1 }
        if fromIndex > index, toIndex <= index { return index + 1 }
        return index
    }

    static func normalizedRepeat(_ mode: String) -> String {
        switch mode {
        case "one", "all":
            return mode
        default:
            return "off"
        }
    }

    static func clampVolume(_ volume: Float) -> Float {
        guard volume.isFinite else { return 1 }
        return max(0, min(1, volume))
    }

    /// Android's codes, so JS treats both engines alike: connection failed or timed out, bad
    /// HTTP status, unsupported container, unspecified.
    static func errorCode(for failure: NativeDeckFailure) -> Int {
        if failure.httpStatus != nil { return 2004 }
        if failure.isConnectivity {
            return failure.code == URLError.timedOut.rawValue ? 2002 : 2001
        }
        if failure.streamError == .missingSource { return 2005 }
        if failure.domain == AVFoundationErrorDomain {
            switch AVError.Code(rawValue: failure.code) {
            case .fileFormatNotRecognized, .decoderNotFound, .decoderTemporarilyUnavailable, .failedToParse:
                return 3003
            default:
                break
            }
        }
        return 1000
    }

    /// Drops the query and fragment, where signed URLs carry their tickets and tokens.
    static func redactedURL(_ url: String) -> String {
        guard !url.isEmpty, var components = URLComponents(string: url) else { return "" }
        components.query = nil
        components.fragment = nil
        components.user = nil
        components.password = nil
        return components.string ?? ""
    }
}

extension NativePlaybackCoordinator: AudioSessionCoordinatorDelegate {
    func audioSessionRequestsPause(_ reason: AudioSessionPauseReason) {
        pause(userInitiated: reason == .outputDeviceUnavailable)
    }

    func audioSessionRequestsResume() {
        play()
    }

    /// The media server reset invalidated both players, so their positions are gone: rebuild the
    /// decks and resume from the last position the ticker read.
    func audioSessionMediaServicesWereReset() {
        cancelTransition("media_services_reset", refreshStandby: false)
        let position = lastKnownPositionMs
        active.onEvent = nil
        standby.onEvent = nil
        active.unload()
        standby.unload()
        active = deckFactory()
        standby = deckFactory()
        wire(active)
        wire(standby)
        applyPlaybackRate()
        standbyIndex = nil
        standbyCueMs = 0
        standbySeekPending = false
        isHandoffScheduled = false
        guard currentIndex >= 0, !queue.isEmpty, !resumeAuthorizationPending else { return }
        if playWhenReady { audioSession.playbackChanged(isPlaying: true) }
        loadActive(at: currentIndex, positionMs: position)
        publishState()
    }
}

extension NativePlaybackCoordinator {
    /// Android's `startTempoRestore`: the deck a beatmatch left at its ratio returns to rate 1
    /// linearly over `tempoRestoreMs`, in `tempoRestoreStepMs` steps. It stops if that deck stops
    /// being the active one for this track (iOS reuses deck objects).
    func startTempoRestore() {
        let from = mixController.pendingTempoRestoreSpeed
        guard from != 1 else { return }
        mixController.clearPendingTempoRestore()
        tempoRestore?.cancel()
        let deck = active
        let trackId = deck.track?.id
        let startedAtMs = clock.uptimeMs
        func step() {
            guard deck === active, deck.track?.id == trackId, trackId != nil else {
                tempoRestore = nil
                return
            }
            let progress = min(1, Float(clock.uptimeMs - startedAtMs) / Float(Self.tempoRestoreMs))
            deck.setRate(from + (1 - from) * progress)
            syncNowPlaying()
            guard progress < 1 else {
                tempoRestore = nil
                return
            }
            tempoRestore = scheduler.schedule(after: Double(Self.tempoRestoreStepMs) / 1000) { step() }
        }
        step()
    }
}

extension NativePlaybackCoordinator: NativeMixControllerListener {
    /// The incoming deck is now the audible one: it becomes the active deck and the queue
    /// advances once, as an automatic track change.
    func mixHandedOff(executionId: Int64) {
        swapDecks()
        currentIndex += 1
        lastKnownPositionMs = active.positionMs
        emitTrackChanged(reason: "auto")
    }

    func mixCompleted(executionId: Int64) {
        applyPlaybackRate()
        startTempoRestore()
        standbyIndex = nil
        mixIncomingStarted = false
        var payload = transitionPayload(progress: 1)
        payload["executionId"] = executionId
        payload["finalIndex"] = currentIndex
        activeTransitionPlan = nil
        emit("transitionEnded", payload)
        preloadNextIfNeeded()
        publishState()
    }

    func mixCancelled(executionId: Int64, reason: String, afterHandoff: Bool) {
        applyPlaybackRate()
        startTempoRestore()
        standbyIndex = nil
        standbyCueMs = 0
        standbySeekPending = false
        mixIncomingStarted = false
        activeTransitionPlan = nil
        var payload = basePayload()
        payload["executionId"] = executionId
        payload["reason"] = reason
        payload["afterHandoff"] = afterHandoff
        emit("transitionCancelled", payload)
        guard !suppressMixRefresh else { return }
        preloadNextIfNeeded()
        publishState()
    }
}
