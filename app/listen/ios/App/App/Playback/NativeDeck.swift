import AVFoundation
import Foundation

/// One AVPlayer with one AVPlayerItem and its tap. Two of them hand off at a host time for
/// gapless and transitions; `AVQueuePlayer` leaves a 272 ms gap between tapped items.
///
/// Durations are always precise (`AVURLAssetPreferPreciseDurationAndTimingKey`): estimated ones
/// open 34–60 ms gaps at the hand-off. Everything here runs on the main actor except the tap.
@MainActor
final class NativeDeck: NativePlaybackDeck {
    var onEvent: ((NativeDeckEvent) -> Void)?
    private(set) var track: NativeTrack?
    private(set) var status = NativeDeckStatus.empty
    private(set) var isBuffering = false
    private(set) var isPlaying = false
    private(set) var hasScheduledStart = false
    /// The start position the initial seek of a loading item is on its way to, if any.
    private(set) var pendingStartSeekMs: Int64?

    let algorithm: AVAudioTimePitchAlgorithm
    let approachingEndLeadMs: Int64
    private(set) var rate: Float = 1
    var baseRate: Float = 1 {
        didSet {
            if !(baseRate.isFinite && baseRate > 0) { baseRate = 1 }
            guard baseRate != oldValue else { return }
            applyEffectiveRate()
        }
    }
    /// What the player runs at: the mix tempo composed with the listener's rate.
    var effectiveRate: Float { rate * baseRate }

    private let retryPolicy: NativeLoadRetryPolicy
    private let credentials: NativeStreamCredentials?
    private let cache: NativeStreamCache?
    private let recorder: DeckTapRecorder?
    private let player = AVPlayer()
    private let tapParameters: DeckTapParameters
    private var item: AVPlayerItem?
    private var tap: DeckAudioTap?
    private var loader: NativeStreamLoader?
    private var loadTask: Task<Void, Never>?
    private var generation = 0
    private var startPositionMs: Int64 = 0
    private var wantsPlay = false
    private var isStalled = false
    private var streamFailure: NativeStreamError?
    private var itemObservations: [NSKeyValueObservation] = []
    private var notificationTokens: [NSObjectProtocol] = []
    private var boundaryObserver: Any?
    private var playerObservation: NSKeyValueObservation?

    init(
        algorithm: AVAudioTimePitchAlgorithm = NativeStartSchedule.stretchAlgorithm,
        approachingEndLeadMs: Int64 = 2000,
        retryPolicy: NativeLoadRetryPolicy = .standard,
        credentials: NativeStreamCredentials? = nil,
        recorder: DeckTapRecorder? = nil,
        eq: NativeEqParameters? = nil,
        cache: NativeStreamCache? = nil
    ) {
        tapParameters = DeckTapParameters(eq: eq)
        self.cache = cache
        self.credentials = credentials
        self.recorder = recorder
        self.algorithm = algorithm
        self.approachingEndLeadMs = approachingEndLeadMs
        self.retryPolicy = retryPolicy
        player.automaticallyWaitsToMinimizeStalling = true
        player.actionAtItemEnd = .pause
        playerObservation = player.observe(\.timeControlStatus, options: [.new]) { [weak self] _, _ in
            enqueueOnMainActor { self?.updatePlaybackFlags() }
        }
    }

    deinit {
        loader?.invalidate()
    }

    /// The EQ this deck's taps apply, shared with the other deck.
    var eqParameters: NativeEqParameters? { tapParameters.eq }

    var gain: Float {
        get { tapParameters.gain.load() }
        set { tapParameters.gain.store(max(0, newValue.isFinite ? newValue : 1)) }
    }

    var positionMs: Int64 {
        guard status == .ready else { return startPositionMs }
        let time = player.currentTime()
        guard time.isNumeric else { return startPositionMs }
        return max(0, Int64((time.seconds * 1000).rounded()))
    }

    var durationMs: Int64 {
        if let duration = item?.duration, duration.isNumeric, duration.seconds > 0 {
            return Int64((duration.seconds * 1000).rounded())
        }
        return track?.durationMs ?? 0
    }

    /// Item time of the last block the tap rendered, in seconds.
    var renderedItemTime: Double? {
        guard let time = tap?.renderedItemTime.load(), time.isFinite else { return nil }
        return time
    }

    var renderedFrames: UInt64 { tap?.renderedFrames.load() ?? 0 }

    func load(_ track: NativeTrack, startPositionMs: Int64) {
        unload()
        generation += 1
        let generation = generation
        self.track = track
        self.startPositionMs = max(0, startPositionMs)
        status = .loading
        guard let asset = makeAsset(for: track, generation: generation) else {
            fail(NativeDeckFailure(error: nil, streamError: .missingSource), generation: generation)
            return
        }
        loadTask = Task { [weak self] in
            do {
                let tracks = try await asset.loadTracks(withMediaType: .audio)
                guard let audioTrack = tracks.first else { throw NativeDeckError.noAudioTrack }
                self?.install(asset: asset, audioTrack: audioTrack, generation: generation)
            } catch {
                self?.failLoading(error, generation: generation)
            }
        }
    }

    func play() {
        wantsPlay = true
        hasScheduledStart = false
        guard status == .ready else { return }
        player.automaticallyWaitsToMinimizeStalling = true
        player.play()
    }

    func pause() {
        wantsPlay = false
        hasScheduledStart = false
        player.pause()
        updatePlaybackFlags()
    }

    func seek(toMs positionMs: Int64) {
        let target = max(0, positionMs)
        guard status == .ready else {
            startPositionMs = target
            return
        }
        let generation = generation
        player.seek(to: Self.time(ms: target), toleranceBefore: .zero, toleranceAfter: .zero) { [weak self] finished in
            enqueueOnMainActor {
                guard let self, finished, self.generation == generation else { return }
                self.onEvent?(.seekCompleted)
            }
        }
    }

    func scheduleStart(atHostTime hostTime: CMTime) -> Bool {
        guard status == .ready, player.status == .readyToPlay, let item, hostTime.isNumeric else { return false }
        wantsPlay = true
        hasScheduledStart = true
        player.automaticallyWaitsToMinimizeStalling = false
        let requested = NativeStartSchedule.requestedHostSeconds(
            target: hostTime.seconds,
            now: NativeStartSchedule.hostNow().seconds,
            rate: effectiveRate,
            algorithm: algorithm
        )
        player.setRate(effectiveRate, time: item.currentTime(), atHostTime: NativeStartSchedule.hostTime(seconds: requested))
        return true
    }

    /// `play()` starts at `defaultRate`, so both follow the tempo; a running item changes rate
    /// live. A pending scheduled start keeps the rate it was scheduled with.
    func setRate(_ requested: Float) {
        let value = requested.isFinite && requested > 0 ? requested : 1
        guard value != rate else { return }
        rate = value
        applyEffectiveRate()
    }

    private func applyEffectiveRate() {
        player.defaultRate = effectiveRate
        if player.rate != 0, !hasScheduledStart {
            player.rate = effectiveRate
        }
    }

    func cancelScheduledStart() {
        wantsPlay = false
        hasScheduledStart = false
        player.pause()
        player.automaticallyWaitsToMinimizeStalling = true
        guard status == .ready else { return }
        player.seek(to: Self.time(ms: startPositionMs), toleranceBefore: .zero, toleranceAfter: .zero)
    }

    /// Content time, not timebase time: the time-domain stretcher's content runs
    /// `NativeStartSchedule.contentLeadSeconds` ahead of the item timebase at rate ≠ 1.
    func hostTime(ofItemMs itemMs: Int64) -> CMTime? {
        guard let timebase = item?.timebase, CMTimebaseGetRate(timebase) != 0 else { return nil }
        let host = CMSyncConvertTime(Self.time(ms: itemMs), from: timebase, to: CMClockGetHostTimeClock())
        guard host.isNumeric else { return nil }
        return host - NativeStartSchedule.hostTime(seconds: contentLeadSeconds)
    }

    func itemMs(atHostTime hostTime: CMTime) -> Int64? {
        guard let timebase = item?.timebase, CMTimebaseGetRate(timebase) != 0, hostTime.isNumeric else { return nil }
        let shifted = hostTime + NativeStartSchedule.hostTime(seconds: contentLeadSeconds)
        let itemTime = CMSyncConvertTime(shifted, from: CMClockGetHostTimeClock(), to: timebase)
        return itemTime.isNumeric ? Int64((itemTime.seconds * 1000).rounded()) : nil
    }

    private var contentLeadSeconds: Double {
        guard let timebase = item?.timebase else { return 0 }
        return NativeStartSchedule.contentLeadSeconds(rate: Float(CMTimebaseGetRate(timebase)), algorithm: algorithm)
    }

    var envelopeProgress: Float { tapParameters.envelopeProgressValue }

    func startEnvelope(
        role: MixEnvelope.Role,
        startItemMs: Int64,
        durationMs: Int64,
        stagingGainDb: Float,
        djBlend: Bool,
        bassHandoffAt: Float
    ) {
        tapParameters.startEnvelope(
            role: role,
            startSeconds: Double(startItemMs) / 1000,
            durationSeconds: Double(max(1, durationMs)) / 1000,
            stagingGain: MixEnvelope.stagingGain(db: stagingGainDb),
            djBlend: djBlend,
            rate: Double(effectiveRate),
            bassHandoffAt: bassHandoffAt
        )
    }

    func clearEnvelope() {
        tapParameters.clearEnvelope()
    }

    /// Seconds between when item time `itemMs` actually sounds and `plannedHostTime`, read from
    /// the item timebase once playback has started.
    func startError(itemMs: Int64, plannedHostTime: CMTime) -> Double? {
        hostTime(ofItemMs: itemMs).map { ($0 - plannedHostTime).seconds }
    }

    func unload() {
        tapParameters.clearEnvelope()
        generation += 1
        loadTask?.cancel()
        loadTask = nil
        removeItemObservers()
        player.pause()
        player.replaceCurrentItem(with: nil)
        player.automaticallyWaitsToMinimizeStalling = true
        rate = 1
        player.defaultRate = effectiveRate
        loader?.invalidate()
        loader = nil
        item = nil
        tap = nil
        track = nil
        status = .empty
        wantsPlay = false
        hasScheduledStart = false
        pendingStartSeekMs = nil
        isStalled = false
        isBuffering = false
        isPlaying = false
        streamFailure = nil
        startPositionMs = 0
    }

    // MARK: - Loading

    private func makeAsset(for track: NativeTrack, generation: Int) -> AVURLAsset? {
        let options = [AVURLAssetPreferPreciseDurationAndTimingKey: true]
        guard let url = URL(string: track.url), let scheme = url.scheme?.lowercased() else { return nil }
        if scheme == "file" {
            return AVURLAsset(url: url, options: options)
        }
        guard let source = NativeStreamSource(track: track, credentials: credentials) else { return nil }
        let loader = NativeStreamLoader(source: source, retryPolicy: retryPolicy, cache: cache) { [weak self] error in
            enqueueOnMainActor { self?.streamFailed(error, generation: generation) }
        }
        let asset = AVURLAsset(url: loader.assetURL, options: options)
        asset.resourceLoader.setDelegate(loader, queue: loader.queue)
        self.loader = loader
        return asset
    }

    private func install(asset: AVURLAsset, audioTrack: AVAssetTrack, generation: Int) {
        guard generation == self.generation else { return }
        let tap = DeckAudioTap(parameters: tapParameters, recorder: recorder)
        let processingTap: MTAudioProcessingTap
        do {
            processingTap = try tap.makeProcessingTap()
        } catch {
            fail(NativeDeckFailure(error: error, streamError: nil), generation: generation)
            return
        }
        let parameters = AVMutableAudioMixInputParameters(track: audioTrack)
        parameters.audioTapProcessor = processingTap
        let mix = AVMutableAudioMix()
        mix.inputParameters = [parameters]
        let item = AVPlayerItem(asset: asset)
        item.audioTimePitchAlgorithm = algorithm
        item.audioMix = mix
        self.item = item
        self.tap = tap
        observe(item, generation: generation)
        player.replaceCurrentItem(with: item)
    }

    private func observe(_ item: AVPlayerItem, generation: Int) {
        itemObservations = [
            item.observe(\.status, options: [.new]) { [weak self] _, _ in
                enqueueOnMainActor { self?.itemStatusChanged(generation: generation) }
            },
            item.observe(\.isPlaybackLikelyToKeepUp, options: [.new]) { [weak self] _, _ in
                enqueueOnMainActor { self?.bufferChanged(generation: generation) }
            },
            item.observe(\.isPlaybackBufferEmpty, options: [.new]) { [weak self] _, _ in
                enqueueOnMainActor { self?.bufferChanged(generation: generation) }
            },
        ]
        let center = NotificationCenter.default
        notificationTokens = [
            center.addObserver(forName: AVPlayerItem.didPlayToEndTimeNotification, object: item, queue: nil) { [weak self] _ in
                enqueueOnMainActor { self?.itemEnded(generation: generation) }
            },
            center.addObserver(forName: AVPlayerItem.failedToPlayToEndTimeNotification, object: item, queue: nil) { [weak self] notification in
                let error = notification.userInfo?[AVPlayerItemFailedToPlayToEndTimeErrorKey] as? NSError
                enqueueOnMainActor { self?.failLoading(error, generation: generation) }
            },
            center.addObserver(forName: AVPlayerItem.playbackStalledNotification, object: item, queue: nil) { [weak self] _ in
                enqueueOnMainActor { self?.stalled(generation: generation) }
            },
        ]
    }

    private func removeItemObservers() {
        itemObservations.forEach { $0.invalidate() }
        itemObservations.removeAll()
        notificationTokens.forEach { NotificationCenter.default.removeObserver($0) }
        notificationTokens.removeAll()
        if let boundaryObserver {
            player.removeTimeObserver(boundaryObserver)
        }
        boundaryObserver = nil
    }

    private func itemStatusChanged(generation: Int) {
        guard generation == self.generation, let item, status == .loading else { return }
        switch item.status {
        case .readyToPlay:
            becomeReady(generation: generation)
        case .failed:
            failLoading(item.error, generation: generation)
        default:
            break
        }
    }

    /// Seeks to the start position before reporting ready, again if a seek arrived meanwhile.
    private func becomeReady(generation: Int, seekedMs: Int64 = 0) {
        let target = startPositionMs
        guard target != seekedMs else {
            pendingStartSeekMs = nil
            finishReady()
            return
        }
        pendingStartSeekMs = target
        player.seek(to: Self.time(ms: target), toleranceBefore: .zero, toleranceAfter: .zero) { [weak self] _ in
            enqueueOnMainActor {
                guard let self, self.generation == generation, self.status == .loading else { return }
                self.becomeReady(generation: generation, seekedMs: target)
            }
        }
    }

    private func finishReady() {
        status = .ready
        installBoundaryObserver()
        if wantsPlay {
            player.play()
        } else if player.rate == 0 {
            player.preroll(atRate: effectiveRate)
        }
        onEvent?(.ready)
        updatePlaybackFlags()
    }

    private func installBoundaryObserver() {
        let boundaryMs = max(0, durationMs - approachingEndLeadMs)
        guard durationMs > 0 else { return }
        let generation = generation
        boundaryObserver = player.addBoundaryTimeObserver(
            forTimes: [NSValue(time: Self.time(ms: boundaryMs))],
            queue: .main
        ) { [weak self] in
            enqueueOnMainActor {
                guard let self, self.generation == generation else { return }
                self.onEvent?(.approachingEnd)
            }
        }
    }

    private func bufferChanged(generation: Int) {
        guard generation == self.generation, let item else { return }
        if item.isPlaybackLikelyToKeepUp {
            isStalled = false
        }
        updatePlaybackFlags()
    }

    private func stalled(generation: Int) {
        guard generation == self.generation else { return }
        isStalled = true
        updatePlaybackFlags()
    }

    private func itemEnded(generation: Int) {
        guard generation == self.generation else { return }
        wantsPlay = false
        updatePlaybackFlags()
        onEvent?(.ended)
    }

    private func updatePlaybackFlags() {
        guard status == .ready else { return }
        let playing = player.timeControlStatus == .playing
        if playing {
            isStalled = false
            hasScheduledStart = false
            if !player.automaticallyWaitsToMinimizeStalling {
                player.automaticallyWaitsToMinimizeStalling = true
            }
        }
        let waiting = player.timeControlStatus == .waitingToPlayAtSpecifiedRate
            && player.reasonForWaitingToPlay != .noItemToPlay
        let buffering = wantsPlay && (isStalled || waiting) && !playing
        if buffering != isBuffering {
            isBuffering = buffering
            onEvent?(.bufferingChanged(buffering))
        }
        if playing != isPlaying {
            isPlaying = playing
            onEvent?(.playingChanged(playing))
        }
    }

    // MARK: - Failures

    private func streamFailed(_ error: NativeStreamError, generation: Int) {
        guard generation == self.generation else { return }
        streamFailure = error
        fail(NativeDeckFailure(error: nil, streamError: error), generation: generation)
    }

    private func failLoading(_ error: Error?, generation: Int) {
        guard generation == self.generation, !(error is CancellationError) else { return }
        let streamError = streamFailure ?? loader?.lastFailure
        fail(NativeDeckFailure(error: error, streamError: streamError), generation: generation)
    }

    private func fail(_ failure: NativeDeckFailure, generation: Int) {
        guard generation == self.generation, status != .failed else { return }
        status = .failed
        wantsPlay = false
        hasScheduledStart = false
        isBuffering = false
        isPlaying = false
        player.pause()
        enqueueOnMainActor { [weak self] in
            guard let self, self.generation == generation else { return }
            self.onEvent?(.failed(failure))
        }
    }

    private static func time(ms: Int64) -> CMTime {
        CMTime(value: ms, timescale: 1000)
    }
}
