import AVFoundation
import XCTest
@testable import App

/// The stream cache. The key, stable-response and plan cases are Android's
/// `NativeStreamCacheTest`; the rest cover the iOS store, the prefetcher and the loader against
/// the loopback server of the phase 1 spike: LRU eviction at the size limit, no credentials on
/// disk, backup exclusion, and that a revoked track (401/403) never plays from cache while an
/// unreachable server still lets a cached one play.
@MainActor
final class NativeStreamCacheTests: XCTestCase {
    private static let api = "https://api.example.test"

    private var directory: URL!
    private var server: SpikeHTTPServer!
    private var loaders: [NativeStreamLoader] = []

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativeStreamCacheTests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory.appendingPathComponent("www"), withIntermediateDirectories: true)
        try NativeDeckTests.writeTone(to: directory.appendingPathComponent("www/tone.wav"), seconds: 1.5)
        try NativeDeckTests.writeTone(to: directory.appendingPathComponent("www/other.wav"), seconds: 1, frequency: 660)
        server = try SpikeHTTPServer(root: directory.appendingPathComponent("www"))
        try await server.start()
    }

    override func tearDown() async throws {
        loaders.forEach { $0.invalidate() }
        server?.stop()
        try? FileManager.default.removeItem(at: directory)
    }

    // MARK: - Keys (NativeStreamCacheTest)

    private static func key(_ url: String) -> String {
        NativeStreamCacheKeys.key(for: URL(string: url)!)
    }

    func testTheKeyIgnoresRotatingCredentials() {
        XCTAssertEqual(
            Self.key(Self.api + "/api/tracks/by-entity/abc/stream?media_ticket=one"),
            Self.key(Self.api + "/api/tracks/by-entity/abc/stream?media_ticket=two&token=x")
        )
        let key = Self.key(Self.api + "/api/stream/a?token=secret&signature=s1&Sig=s2&exp=1&expires=2&access_token=t")
        for secret in ["secret", "s1", "s2", "token", "signature", "access_token"] {
            XCTAssertFalse(key.contains(secret), key)
        }
    }

    func testTheKeyKeepsTheQualityAndTheTrack() {
        let original = Self.key(Self.api + "/api/tracks/by-entity/abc/stream")
        let balanced = Self.key(Self.api + "/api/tracks/by-entity/abc/stream?delivery=balanced")
        let other = Self.key(Self.api + "/api/tracks/by-entity/def/stream")

        XCTAssertNotEqual(original, balanced)
        XCTAssertNotEqual(original, other)
        XCTAssertEqual(
            Self.key(Self.api + "/api/stream/a?delivery=balanced&x=1"),
            Self.key(Self.api + "/api/stream/a?x=1&delivery=balanced&media_ticket=t")
        )
        XCTAssertEqual(original, "crate-stream:v1:https://api.example.test/api/tracks/by-entity/abc/stream")
    }

    func testOnlyNetworkStreamsArePrefetched() {
        XCTAssertTrue(NativeStreamCacheKeys.isNetworkStream(Self.api + "/api/tracks/1/stream"))
        XCTAssertTrue(NativeStreamCacheKeys.isNetworkStream("http://10.0.2.2:8585/api/tracks/1/stream"))
        XCTAssertFalse(NativeStreamCacheKeys.isNetworkStream("file:///data/offline/a.flac"))
        XCTAssertFalse(NativeStreamCacheKeys.isNetworkStream("content://media/1"))
        XCTAssertFalse(NativeStreamCacheKeys.isNetworkStream(""))
    }

    // MARK: - Stable responses (NativeStreamCacheTest)

    func testReadyVariantsAndPlainFilesAreStable() {
        XCTAssertTrue(NativeStableStreamResponse.isStable(variantStatus: nil))
        XCTAssertTrue(NativeStableStreamResponse.isStable(variantStatus: ""))
        XCTAssertTrue(NativeStableStreamResponse.isStable(variantStatus: "ready"))
    }

    func testAVariantStillPreparingIsNotStable() {
        XCTAssertFalse(NativeStableStreamResponse.isStable(variantStatus: "preparing"))
        XCTAssertFalse(NativeStableStreamResponse.isStable(variantStatus: "running"))
    }

    func testRefusesToCacheATransientResponse() async throws {
        server.setHeaders("tone.wav", [NativeStableStreamResponse.variantStatusHeader: "preparing"])
        let (cache, prefetcher) = try makePrefetcher()

        try await prefetch(prefetcher, ["tone.wav"])

        XCTAssertNil(cache.entry(forKey: key("tone.wav")))
        XCTAssertEqual(cache.totalBytes, 0)
        XCTAssertEqual(try leftoverDownloads(cache), [], "nothing of it is written")
    }

    func testPassesAStableResponseThrough() async throws {
        server.setHeaders("tone.wav", [NativeStableStreamResponse.variantStatusHeader: "ready"])
        let (cache, prefetcher) = try makePrefetcher()

        try await prefetch(prefetcher, ["tone.wav"])

        let entry = try XCTUnwrap(cache.entry(forKey: key("tone.wav")))
        XCTAssertEqual(try Data(contentsOf: entry.fileURL), try Data(contentsOf: directory.appendingPathComponent("www/tone.wav")))
        XCTAssertEqual(entry.contentType, "com.microsoft.waveform-audio")
        XCTAssertTrue(server.requests.allSatisfy(\.authorized))
    }

    /// Android drops a cached copy whose length differs from a complete response. On iOS the
    /// loader's authorization check sees the length first and drops the copy before playing.
    func testDropsACachedCopyOfDifferentBytes() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["tone.wav"])
        try NativeDeckTests.writeTone(to: directory.appendingPathComponent("www/tone.wav"), seconds: 1)

        let duration = try await load("tone.wav", cache: cache)

        XCTAssertEqual(duration, 1.0, accuracy: 0.001, "the new bytes, from the network")
        XCTAssertNil(cache.entry(forKey: key("tone.wav")))
    }

    // MARK: - Prefetch plan (NativeStreamCacheTest)

    func testPrefetchesTheCurrentAndNextTrack() {
        let urls = ["a", "b", "c", "d"]

        XCTAssertEqual(NativeStreamPrefetchPlan.select(urls, currentIndex: 1, unmetered: false), ["b", "c"])
        XCTAssertEqual(NativeStreamPrefetchPlan.select(urls, currentIndex: 1, unmetered: true), ["b", "c", "d"])
    }

    func testThePlanStopsAtTheEndOfTheQueue() {
        let urls = ["a", "b"]

        XCTAssertEqual(NativeStreamPrefetchPlan.select(urls, currentIndex: 1, unmetered: true), ["b"])
        XCTAssertTrue(NativeStreamPrefetchPlan.select(urls, currentIndex: 5, unmetered: true).isEmpty)
        XCTAssertTrue(NativeStreamPrefetchPlan.select(urls, currentIndex: -1, unmetered: true).isEmpty)
    }

    // MARK: - Store (iOS)

    func testEvictsTheLeastRecentlyUsedEntriesAtTheSizeLimit() throws {
        let cache = try NativeStreamCache(directory: directory.appendingPathComponent("cache"), maxBytes: 250)
        try store(cache, "a", bytes: 100)
        try store(cache, "b", bytes: 100)
        cache.touch("a")
        try store(cache, "c", bytes: 100)

        XCTAssertNotNil(cache.entry(forKey: "a"), "used most recently before c")
        XCTAssertNil(cache.entry(forKey: "b"), "the least recently used goes first")
        XCTAssertNotNil(cache.entry(forKey: "c"))
        XCTAssertEqual(cache.totalBytes, 200)

        try store(cache, "d", bytes: 240)

        XCTAssertNil(cache.entry(forKey: "a"))
        XCTAssertNil(cache.entry(forKey: "c"))
        XCTAssertEqual(cache.entry(forKey: "d")?.length, 240)
        XCTAssertLessThanOrEqual(cache.totalBytes, 250)
    }

    func testTheDefaultCacheIsOneGibibyteInCachesExcludedFromBackup() throws {
        XCTAssertEqual(NativeStreamCache.maxBytes, 1 << 30)
        XCTAssertEqual(NativeStreamCache.maxPrefetchBytes, 250 << 20)
        let shared = try XCTUnwrap(NativeStreamCache.shared)
        XCTAssertEqual(shared.maxBytes, 1 << 30)
        let caches = try XCTUnwrap(FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first)
        XCTAssertEqual(shared.directory.standardizedFileURL, caches.appendingPathComponent("crate-stream-cache").standardizedFileURL)
        XCTAssertEqual(try shared.directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    }

    func testNoTokenOrUrlReachesTheDisk() async throws {
        let (cache, prefetcher) = try makePrefetcher()

        try await prefetch(prefetcher, ["tone.wav?media_ticket=secret-ticket&delivery=original"])

        XCTAssertNotNil(cache.entry(forKey: key("tone.wav?delivery=original")))
        for file in try FileManager.default.contentsOfDirectory(atPath: cache.directory.path) {
            XCTAssertFalse(file.contains("tone"), file)
            let contents = try String(decoding: Data(contentsOf: cache.directory.appendingPathComponent(file)), as: UTF8.self)
            for secret in ["secret-ticket", "spike-token", "127.0.0.1", "tone.wav"] {
                XCTAssertFalse(contents.contains(secret), "\(file) holds \(secret)")
            }
        }
    }

    func testAPrefetchOverTheSizeCapIsNotKept() async throws {
        let (cache, prefetcher) = try makePrefetcher(maxPrefetchBytes: 10_000)

        try await prefetch(prefetcher, ["tone.wav"])

        XCTAssertNil(cache.entry(forKey: key("tone.wav")))
        XCTAssertEqual(try leftoverDownloads(cache), [])
    }

    // MARK: - Loader (iOS)

    func testTheLoaderServesACachedTrackOnceTheServerAuthorizesIt() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["tone.wav"])
        let before = server.requests.count

        let duration = try await load("tone.wav", cache: cache)

        XCTAssertEqual(duration, 1.5, accuracy: 0.001)
        let probes = server.requests.dropFirst(before)
        XCTAssertEqual(probes.map(\.range), ["bytes=0-1"], "one authorized check, the audio comes from disk")
        XCTAssertTrue(probes.allSatisfy(\.authorized))
    }

    func testARevokedTrackNeverPlaysFromCache() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["tone.wav"])
        server.revoke()
        let loader = makeLoader("tone.wav", cache: cache)

        do {
            _ = try await asset(loader).loadTracks(withMediaType: .audio)
            XCTFail("a revoked track played from cache")
        } catch {}

        XCTAssertEqual(loader.lastFailure, .httpStatus(401))
        XCTAssertNil(cache.entry(forKey: key("tone.wav")), "the revoked copy is dropped")
    }

    /// Invariant 7 of the design: what is already downloaded keeps playing without network.
    func testACachedTrackPlaysWhenTheServerCannotBeReached() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["tone.wav"])
        let port = server.port
        server.stop()

        let duration = try await load("tone.wav", cache: cache, port: port)

        XCTAssertEqual(duration, 1.5, accuracy: 0.001)
    }

    func testAnUncachedTrackStreamsAsBefore() async throws {
        let cache = try NativeStreamCache(directory: directory.appendingPathComponent("cache"))

        let duration = try await load("tone.wav", cache: cache)

        XCTAssertEqual(duration, 1.5, accuracy: 0.001)
        XCTAssertNil(cache.entry(forKey: key("tone.wav")), "the player never writes the cache")
        XCTAssertTrue(server.requests.allSatisfy(\.authorized))
    }

    func testARealDeckPlaysACachedTrackOffline() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["tone.wav"])
        let url = "http://127.0.0.1:\(server.port)/tone.wav"
        server.stop()
        let deck = NativeDeck(retryPolicy: .none, cache: cache)
        defer { deck.unload() }
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        try AVAudioSession.sharedInstance().setActive(true)
        deck.gain = 0

        deck.load(NativeTrack(id: "tone", url: url, authorization: SpikeHTTPServer.authorization), startPositionMs: 0)
        try await waitFor { deck.status == .ready }
        deck.play()
        try await waitFor { (deck.renderedItemTime ?? 0) > 0.3 }

        XCTAssertEqual(deck.durationMs, 1500)
    }

    /// The cached file is served in 256 KiB chunks at the offsets AVFoundation asks for: a deck
    /// that starts 4 s into a track whose second half is 880 Hz plays 880 Hz, not the start.
    func testACachedTrackIsServedAtTheRequestedOffsets() async throws {
        let rate = 44_100.0
        let samples = (0..<Int(6 * rate)).map { index -> Float in
            let frequency = index < Int(3 * rate) ? 440.0 : 880.0
            return Float(0.5 * sin(2 * Double.pi * frequency * Double(index) / rate))
        }
        try NativeEqIntegrationTests.writeFloatWav(samples, to: directory.appendingPathComponent("www/halves.wav"))
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["halves.wav"])
        XCTAssertGreaterThan(try XCTUnwrap(cache.entry(forKey: key("halves.wav"))).length, Int64(4 * NativeStreamLoader.cacheChunkBytes))
        let url = "http://127.0.0.1:\(server.port)/halves.wav"
        server.stop()
        let recorder = DeckTapRecorder(seconds: 3, sampleRate: rate)
        let deck = NativeDeck(retryPolicy: .none, recorder: recorder, cache: cache)
        defer { deck.unload() }
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        try AVAudioSession.sharedInstance().setActive(true)
        deck.gain = 0.05

        deck.load(NativeTrack(id: "halves", url: url, authorization: SpikeHTTPServer.authorization), startPositionMs: 4000)
        try await waitFor { deck.status == .ready }
        deck.play()
        try await waitFor { (deck.renderedItemTime ?? 0) > 4.6 }
        deck.pause()

        let block = try XCTUnwrap(recorder.blocks.first { $0.itemTime.isFinite && $0.itemTime >= 4.1 && $0.frames > 0 })
        let start = Int(block.sampleIndex)
        let count = 8192
        let recorded = recorder.samples
        XCTAssertGreaterThan(SpikeAnalysis.amplitude(recorded, start: start, count: count, frequency: 880, sampleRate: rate), 0.02)
        XCTAssertLessThan(SpikeAnalysis.amplitude(recorded, start: start, count: count, frequency: 440, sampleRate: rate), 0.002)
    }

    // MARK: - Review of phase 5

    /// What a retry cannot fix (here a 401) is not asked again for the same queue. A new
    /// revision forgets it.
    func testRefusedTracksAreNotRetriedUntilTheQueueChanges() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        server.revoke()
        try await prefetch(prefetcher, ["tone.wav", "other.wav"])
        let asked = server.requests.count
        XCTAssertEqual(asked, 2)

        try await prefetch(prefetcher, ["tone.wav", "other.wav", "third.wav"])
        XCTAssertEqual(Array(server.requests.map(\.path).dropFirst(asked)), ["third.wav"], "refused tracks are skipped")

        try await prefetch(prefetcher, ["tone.wav", "other.wav"], revision: "rev-2")
        XCTAssertEqual(server.requests.count, asked + 3, "a new queue revision asks again")
        XCTAssertNil(cache.entry(forKey: key("other.wav")))
    }

    /// A response without a known total length could be a truncated one: never cached.
    func testAResponseOfUnknownLengthIsNotCached() async throws {
        server.setBehavior("tone.wav", .closeDelimited)
        let (cache, prefetcher) = try makePrefetcher()

        try await prefetch(prefetcher, ["tone.wav"])
        try await prefetch(prefetcher, ["tone.wav"])

        XCTAssertNil(cache.entry(forKey: key("tone.wav")))
        XCTAssertEqual(try leftoverDownloads(cache), [])
        XCTAssertEqual(server.requests.count, 1, "and not asked again for the same queue")
    }

    func testAVariantStillPreparingIsRetriedWithABackoff() async throws {
        server.setHeaders("tone.wav", [NativeStableStreamResponse.variantStatusHeader: "preparing"])
        let clock = TestUptime()
        let (cache, prefetcher) = try makePrefetcher(now: { clock.value })
        try await prefetch(prefetcher, ["tone.wav"])
        clock.value += 59
        try await prefetch(prefetcher, ["tone.wav", "other.wav"])
        XCTAssertEqual(server.requests.filter { $0.path == "tone.wav" }.count, 1, "within the first 60 s")

        server.setHeaders("tone.wav", [:])
        clock.value += 2
        try await prefetch(prefetcher, ["tone.wav"])

        XCTAssertEqual(server.requests.filter { $0.path == "tone.wav" }.count, 2)
        XCTAssertNotNil(cache.entry(forKey: key("tone.wav")))
    }

    /// A download cut short (here the body ends before its announced length) is not fetched again
    /// by every plan that follows: it waits 30 s, then doubles.
    func testADownloadThatWasNotStoredIsRetriedWithABackoff() async throws {
        server.setBehavior("tone.wav", .truncateOnce(bytes: 100))
        let clock = TestUptime()
        let (cache, prefetcher) = try makePrefetcher(now: { clock.value })
        try await prefetch(prefetcher, ["tone.wav"])
        XCTAssertNil(cache.entry(forKey: key("tone.wav")))

        clock.value += 29
        try await prefetch(prefetcher, ["tone.wav", "other.wav"])
        XCTAssertEqual(server.requests.filter { $0.path == "tone.wav" }.count, 1, "within the first 30 s")

        clock.value += 2
        try await prefetch(prefetcher, ["tone.wav"])

        XCTAssertEqual(server.requests.filter { $0.path == "tone.wav" }.count, 2)
        XCTAssertNotNil(cache.entry(forKey: key("tone.wav")))
        XCTAssertEqual(try leftoverDownloads(cache), [])
    }

    /// An invalidated prefetcher ignores later plans instead of using its ended session.
    func testAnInvalidatedPrefetcherIgnoresLaterPlans() async throws {
        let (_, prefetcher) = try makePrefetcher()
        prefetcher.invalidate()
        let idle = expectation(description: "no plan runs")
        idle.isInverted = true
        prefetcher.onIdle = { idle.fulfill() }

        prefetcher.prefetch([source("tone.wav")], revision: "rev-1")

        await fulfillment(of: [idle], timeout: 1)
        XCTAssertEqual(server.requests.count, 0)
    }

    /// The check must give a total length; `bytes 0-1/*` cannot vouch for the cached bytes.
    func testACheckWithoutATotalLengthDropsTheCachedCopy() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["tone.wav"])
        server.setBehavior("tone.wav", .unknownTotal)

        _ = try? await load("tone.wav", cache: cache)

        XCTAssertNil(cache.entry(forKey: key("tone.wav")))
    }

    /// A server that takes the connection and never answers lets the cached copy play once
    /// the check times out.
    func testACheckThatNeverAnswersTimesOutAndPlaysTheCachedCopy() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["tone.wav"])
        server.setBehavior("tone.wav", .hang)
        let started = Date()

        let asset = asset(makeLoader("tone.wav", cache: cache, checkTimeout: 0.5))
        _ = try await asset.loadTracks(withMediaType: .audio)
        let duration = try await asset.load(.duration).seconds

        XCTAssertEqual(duration, 1.5, accuracy: 0.001)
        XCTAssertLessThan(Date().timeIntervalSince(started), 3, "the check's own timeout, not the request's")
    }

    /// Once checked, a loader keeps reading the file it opened, even if the entry goes away.
    func testACheckedLoaderKeepsItsOpenedFile() async throws {
        let (cache, prefetcher) = try makePrefetcher()
        try await prefetch(prefetcher, ["tone.wav"])
        let loader = makeLoader("tone.wav", cache: cache)
        _ = try await asset(loader).loadTracks(withMediaType: .audio)
        server.stop()
        cache.remove(key("tone.wav"))

        let again = asset(loader)
        _ = try await again.loadTracks(withMediaType: .audio)

        let duration = try await again.load(.duration).seconds
        XCTAssertEqual(duration, 1.5, accuracy: 0.001)
    }

    func testOpeningTheCacheSweepsWhatAnInterruptedRunLeft() throws {
        let folder = directory.appendingPathComponent("cache")
        let cache = try NativeStreamCache(directory: folder)
        try store(cache, "kept", bytes: 10)
        let name = NativeStreamCacheKeys.fileName(for: "kept")
        for orphan in ["download-1.part", "aa.json", "bb.audio"] {
            try Data([1, 2, 3]).write(to: folder.appendingPathComponent(orphan))
        }

        let reopened = try NativeStreamCache(directory: folder)

        XCTAssertEqual(Set(try FileManager.default.contentsOfDirectory(atPath: folder.path)), [name + ".audio", name + ".json"])
        XCTAssertNotNil(reopened.entry(forKey: "kept"))
    }

    func testStreamCacheIsReportedOnlyWhenTheCacheOpened() {
        XCTAssertEqual(CrateNativePlaybackPlugin.capabilities(streamCacheAvailable: true)["streamCache"] as? Bool, true)
        XCTAssertEqual(CrateNativePlaybackPlugin.capabilities(streamCacheAvailable: false)["streamCache"] as? Bool, false)
    }

    // MARK: - Coordinator (schedulePrefetch)

    func testTheCoordinatorPrefetchesTheCurrentAndNextNetworkTracks() throws {
        let prefetcher = FakeStreamPrefetcher()
        let monitor = FakeNetworkMonitor()
        let harness = try NativeEqTests.CoordinatorHarness(prefetcher: prefetcher, networkMonitor: monitor)
        defer { harness.close() }

        harness.coordinator.setQueue(try NativeSetQueueRequest(json: harness.request(count: 4, urls: [2: "file:///offline/t3.flac"])))
        XCTAssertEqual(prefetcher.plans.last, ["t1", "t2"])

        monitor.isUnmetered = true
        harness.coordinator.next()
        XCTAssertEqual(prefetcher.plans.last, ["t2", "t4"], "one more on an unmetered network; offline files are never prefetched")

        harness.coordinator.shutdown()
        XCTAssertEqual(prefetcher.invalidations, 1, "shutting down ends the prefetcher's session")
    }

    func testARestoredQueueWaitingForAuthorizationPrefetchesNothing() throws {
        let harness = try NativeEqTests.CoordinatorHarness()
        harness.coordinator.setQueue(try NativeSetQueueRequest(json: harness.request()))
        let checkpoint = harness.directory.appendingPathComponent("checkpoint.json")
        let prefetcher = FakeStreamPrefetcher()
        let restored = try NativeEqTests.CoordinatorHarness(prefetcher: prefetcher)
        defer {
            restored.close()
            harness.close()
        }
        try FileManager.default.createDirectory(at: restored.directory, withIntermediateDirectories: true)
        try FileManager.default.copyItem(at: checkpoint, to: restored.directory.appendingPathComponent("checkpoint.json"))

        restored.coordinator.restoreCheckpoint()
        restored.coordinator.setRepeat("all")

        XCTAssertTrue(restored.coordinator.resumeAuthorizationPending)
        XCTAssertTrue(prefetcher.plans.allSatisfy(\.isEmpty), "\(prefetcher.plans)")
        XCTAssertGreaterThan(prefetcher.cancels, 0)
    }

    // MARK: - Helpers

    private func key(_ name: String) -> String {
        NativeStreamCacheKeys.key(for: URL(string: "http://127.0.0.1:\(server.port)/\(name)")!)
    }

    private func source(_ name: String, port: UInt16? = nil) -> NativeStreamSource {
        NativeStreamSource(track: NativeTrack(
            id: name,
            url: "http://127.0.0.1:\(port ?? server.port)/\(name)",
            authorization: SpikeHTTPServer.authorization
        ))!
    }

    private func makePrefetcher(
        maxPrefetchBytes: Int64 = NativeStreamCache.maxPrefetchBytes,
        now: @escaping @Sendable () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }
    ) throws -> (NativeStreamCache, NativeStreamPrefetcher) {
        let cache = try NativeStreamCache(directory: directory.appendingPathComponent("cache"))
        let prefetcher = NativeStreamPrefetcher(cache: cache, maxBytes: maxPrefetchBytes, now: now)
        addTeardownBlock { prefetcher.invalidate() }
        return (cache, prefetcher)
    }

    private func prefetch(_ prefetcher: NativeStreamPrefetcher, _ names: [String], revision: String = "rev-1") async throws {
        let idle = expectation(description: "prefetch plan done")
        prefetcher.onIdle = { idle.fulfill() }
        prefetcher.prefetch(names.map { source($0) }, revision: revision)
        await fulfillment(of: [idle], timeout: 10)
        prefetcher.onIdle = nil
    }

    private func store(_ cache: NativeStreamCache, _ key: String, bytes: Int) throws {
        let file = cache.temporaryFile()
        try Data(repeating: 7, count: bytes).write(to: file)
        XCTAssertTrue(cache.store(key: key, file: file, contentType: "public.audio"))
    }

    private func leftoverDownloads(_ cache: NativeStreamCache) throws -> [String] {
        try FileManager.default.contentsOfDirectory(atPath: cache.directory.path).filter { $0.hasSuffix(".part") }
    }

    private func makeLoader(_ name: String, cache: NativeStreamCache, port: UInt16? = nil, checkTimeout: TimeInterval = 5) -> NativeStreamLoader {
        let loader = NativeStreamLoader(source: source(name, port: port), retryPolicy: .none, cache: cache, authorizationCheckTimeout: checkTimeout)
        loaders.append(loader)
        return loader
    }

    private func asset(_ loader: NativeStreamLoader) -> AVURLAsset {
        let asset = AVURLAsset(url: loader.assetURL, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        asset.resourceLoader.setDelegate(loader, queue: loader.queue)
        return asset
    }

    /// Loads the asset through the loader, as a deck does, and returns its precise duration.
    private func load(_ name: String, cache: NativeStreamCache, port: UInt16? = nil) async throws -> Double {
        let asset = asset(makeLoader(name, cache: cache, port: port))
        let tracks = try await asset.loadTracks(withMediaType: .audio)
        XCTAssertFalse(tracks.isEmpty)
        return try await asset.load(.duration).seconds
    }

    private func waitFor(timeout: TimeInterval = 8, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() {
            if Date() > deadline {
                XCTFail("condition not met after \(timeout) s")
                throw XCTSkip("timed out")
            }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
    }
}

private final class TestUptime: @unchecked Sendable {
    var value: TimeInterval = 1000
}
