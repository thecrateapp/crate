import AVFoundation
import XCTest
@testable import App

/// Real AVPlayer decks against the loopback server of the phase 1 spike, with a short WAV
/// written at set-up. Each test plays at most about a second.
@MainActor
final class NativeDeckTests: XCTestCase {
    private var directory: URL!
    private var server: SpikeHTTPServer!
    private var deck: NativeDeck?
    private var events: [NativeDeckEvent] = []

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("NativeDeckTests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try Self.writeTone(to: directory.appendingPathComponent("tone.wav"), seconds: 1.5)
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        try AVAudioSession.sharedInstance().setActive(true)
        server = try SpikeHTTPServer(root: directory)
        try await server.start()
    }

    override func tearDown() async throws {
        deck?.unload()
        deck = nil
        server?.stop()
        try? FileManager.default.removeItem(at: directory)
    }

    func testLoadsThroughTheLoaderWithTheTrackAuthorizationAndRendersThroughTheTap() async throws {
        let deck = makeDeck()
        deck.gain = 0.5
        deck.load(track(), startPositionMs: 0)
        try await waitFor { deck.status == .ready }

        XCTAssertEqual(deck.durationMs, 1500)
        XCTAssertEqual(deck.gain, 0.5)
        deck.play()
        try await waitFor { deck.isPlaying && deck.renderedFrames > 0 }
        try await waitFor { (deck.renderedItemTime ?? 0) > 0.1 }
        deck.pause()

        XCTAssertTrue(events.contains(.ready))
        XCTAssertTrue(events.contains(.playingChanged(true)))
        let requests = server.requests
        XCTAssertFalse(requests.isEmpty)
        XCTAssertTrue(requests.allSatisfy { $0.authorized && $0.range != nil && $0.path == "tone.wav" })
    }

    func testASameOriginRedirectKeepsTheTrackAuthorization() async throws {
        server.redirect("stream", to: "/tone.wav", status: "307 Temporary Redirect")
        let deck = makeDeck()
        deck.load(track(name: "stream"), startPositionMs: 0)
        try await waitFor { deck.status == .ready }

        let requests = server.requests
        XCTAssertTrue(requests.contains { $0.path == "tone.wav" })
        XCTAssertTrue(requests.allSatisfy(\.authorized))
    }

    func testACrossOriginRedirectDropsTheTrackAuthorization() async throws {
        server.redirect("stream", to: "http://localhost:\(server.port)/tone.wav", status: "307 Temporary Redirect")
        let deck = makeDeck()
        deck.load(track(name: "stream"), startPositionMs: 0)
        try await waitFor { self.failureEvent() != nil }

        let followed = server.requests.filter { $0.path == "tone.wav" }
        XCTAssertFalse(followed.isEmpty)
        XCTAssertTrue(followed.allSatisfy { !$0.authorized })
    }

    func testAScheduledStartSoundsAtTheRequestedHostTime() async throws {
        let deck = makeDeck()
        deck.load(track(), startPositionMs: 0)
        try await waitFor { deck.status == .ready }

        let planned = NativeStartSchedule.hostTime(seconds: NativeStartSchedule.hostNow().seconds + 0.4)
        XCTAssertTrue(deck.scheduleStart(atHostTime: planned))
        try await waitFor { deck.isPlaying }
        try await Task.sleep(nanoseconds: 300_000_000)

        let error = try XCTUnwrap(deck.startError(itemMs: 0, plannedHostTime: planned))
        XCTAssertLessThan(abs(error), 0.02)
        let endHost = try XCTUnwrap(deck.hostTime(ofItemMs: deck.durationMs))
        XCTAssertEqual((endHost - planned).seconds, 1.5, accuracy: 0.02)
    }

    func testACancelledScheduledStartRewindsAndDoesNotPlay() async throws {
        let deck = makeDeck()
        deck.load(track(), startPositionMs: 0)
        try await waitFor { deck.status == .ready }

        XCTAssertTrue(deck.scheduleStart(atHostTime: NativeStartSchedule.hostTime(seconds: NativeStartSchedule.hostNow().seconds + 0.3)))
        deck.cancelScheduledStart()
        try await Task.sleep(nanoseconds: 500_000_000)

        XCTAssertFalse(deck.isPlaying)
        XCTAssertEqual(deck.positionMs, 0)
    }

    func testStartsAtTheRequestedPositionAndSeeks() async throws {
        let deck = makeDeck()
        deck.load(track(), startPositionMs: 700)
        try await waitFor { deck.status == .ready }
        XCTAssertEqual(deck.positionMs, 700)

        deck.seek(toMs: 200)
        try await waitFor { self.events.contains(.seekCompleted) }
        XCTAssertEqual(deck.positionMs, 200)
    }

    func testAnUnauthorizedStreamFailsWithItsStatusAndTheDeckRecoversWithValidCredentials() async throws {
        let deck = makeDeck()
        deck.load(track(authorization: "Bearer revoked"), startPositionMs: 0)
        try await waitFor { self.failureEvent() != nil }
        let failure = try XCTUnwrap(failureEvent())
        XCTAssertEqual(failure.httpStatus, 401)
        XCTAssertTrue(failure.isAuthorizationFailure)
        XCTAssertFalse(failure.isConnectivity)

        events.removeAll()
        deck.load(track(), startPositionMs: 0)
        try await waitFor { deck.status == .ready }
    }

    func testARevokedStreamIsNeverServedFromCacheWhenTheSameLoaderReloadsIt() async throws {
        let loader = NativeStreamLoader(source: try XCTUnwrap(NativeStreamSource(track: track())), retryPolicy: .none)
        defer { loader.invalidate() }
        let tracks = try await asset(from: loader).loadTracks(withMediaType: .audio)
        XCTAssertFalse(tracks.isEmpty)
        let served = server.requests.count

        server.revoke()
        do {
            _ = try await asset(from: loader).loadTracks(withMediaType: .audio)
            XCTFail("a revoked stream loaded")
        } catch {}

        XCTAssertEqual(loader.lastFailure, .httpStatus(401))
        XCTAssertGreaterThan(server.requests.count, served, "the reload asked the server again")
        let configuration = NativeStreamLoader.sessionConfiguration()
        XCTAssertNil(configuration.urlCache)
        XCTAssertEqual(configuration.requestCachePolicy, .reloadIgnoringLocalAndRemoteCacheData)
        XCTAssertNil(configuration.urlCredentialStorage)
        XCTAssertNil(configuration.httpCookieStorage)
    }

    func testEachStreamRequestResolvesTheCredentialAgain() async throws {
        let credentials = NativeStreamCredentials()
        let stale = NativeTrack(id: "tone.wav", url: track().url, authorization: "Bearer expired")
        credentials.update(tracks: [stale], continuation: nil)
        let loader = NativeStreamLoader(source: try XCTUnwrap(NativeStreamSource(track: stale, credentials: credentials)), retryPolicy: .none)
        defer { loader.invalidate() }
        do {
            _ = try await asset(from: loader).loadTracks(withMediaType: .audio)
            XCTFail("a stale credential loaded")
        } catch {}
        XCTAssertEqual(loader.lastFailure, .httpStatus(401))

        credentials.update(tracks: [track()], continuation: nil)
        let tracks = try await asset(from: loader).loadTracks(withMediaType: .audio)

        XCTAssertFalse(tracks.isEmpty)
        XCTAssertTrue(server.requests.last?.authorized ?? false)
    }

    func testASeekDuringTheInitialSeekIsWhereTheDeckStarts() async throws {
        try Self.writeTone(to: directory.appendingPathComponent("long.wav"), seconds: 3)
        let deck = makeDeck()
        var caught = false
        for _ in 0..<5 where !caught {
            deck.load(track(name: "long.wav"), startPositionMs: 600)
            let deadline = Date().addingTimeInterval(8)
            while deck.status == .loading, deck.pendingStartSeekMs == nil, Date() < deadline {
                await drainMainQueue()
            }
            guard deck.pendingStartSeekMs == 600 else { continue }
            caught = true
            deck.seek(toMs: 2000)
        }
        try XCTSkipUnless(caught, "the initial seek finished before the test could seek")

        try await waitFor { deck.status == .ready }
        XCTAssertEqual(deck.positionMs, 2000)
        XCTAssertNil(deck.pendingStartSeekMs)
    }

    func testAMissingFileFailsWithTheHttpStatus() async throws {
        let deck = makeDeck()
        deck.load(track(name: "missing.wav"), startPositionMs: 0)
        try await waitFor { self.failureEvent() != nil }
        XCTAssertEqual(try XCTUnwrap(failureEvent()).httpStatus, 404)
    }

    func testALostNetworkFailsAsConnectivityOnceRetriesRunOut() async throws {
        let port = server.port
        server.stop()
        let deck = makeDeck(retryPolicy: NativeLoadRetryPolicy(maxConnectivityRetries: 1, stepSeconds: 0.05, maxDelaySeconds: 0.05))
        deck.load(NativeTrack(id: "offline", url: "http://127.0.0.1:\(port)/tone.wav", authorization: SpikeHTTPServer.authorization), startPositionMs: 0)
        try await waitFor(timeout: 15) { self.failureEvent() != nil }

        let failure = try XCTUnwrap(failureEvent())
        XCTAssertTrue(failure.isConnectivity)
        XCTAssertNil(failure.httpStatus)
    }

    func testATrackWithoutAPlayableUrlFailsWithoutLoading() async throws {
        let deck = makeDeck()
        deck.load(NativeTrack(id: "restored"), startPositionMs: 0)
        try await waitFor { self.failureEvent() != nil }
        XCTAssertEqual(try XCTUnwrap(failureEvent()).streamError, .missingSource)
    }

    func testPlaysOfflineFilesWithoutTheLoader() async throws {
        let deck = makeDeck()
        deck.load(NativeTrack(id: "local", url: directory.appendingPathComponent("tone.wav").absoluteString), startPositionMs: 0)
        try await waitFor { deck.status == .ready }
        XCTAssertEqual(deck.durationMs, 1500)
        XCTAssertTrue(server.requests.isEmpty)
    }

    // MARK: - Loader helpers

    func testRangesResumeFromTheLastDeliveredByte() {
        XCTAssertEqual(NativeStreamLoader.range(offset: 0, requestedOffset: 0, requestedLength: 2, toEnd: false), "bytes=0-1")
        XCTAssertEqual(NativeStreamLoader.range(offset: 500, requestedOffset: 100, requestedLength: 1000, toEnd: false), "bytes=500-1099")
        XCTAssertEqual(NativeStreamLoader.range(offset: 4096, requestedOffset: 0, requestedLength: 0, toEnd: true), "bytes=4096-")
        XCTAssertEqual(NativeStreamLoader.range(for: nil), "bytes=0-1")
    }

    func testContentTypesComeFromTheMimeTypeThenTheExtension() {
        let stream = URL(string: "https://api.example/api/tracks/1/stream")!
        XCTAssertEqual(NativeStreamLoader.contentType(mimeType: "audio/flac", url: stream), "org.xiph.flac")
        XCTAssertEqual(NativeStreamLoader.contentType(mimeType: "audio/mpeg", url: stream), "public.mp3")
        XCTAssertEqual(NativeStreamLoader.contentType(mimeType: "audio/mp4", url: stream), "public.mpeg-4-audio")
        XCTAssertEqual(
            NativeStreamLoader.contentType(mimeType: "application/octet-stream", url: URL(string: "https://x/a.wav")!),
            "com.microsoft.waveform-audio"
        )
        XCTAssertEqual(NativeStreamLoader.contentType(mimeType: nil, url: stream), "public.audio")
    }

    func testRedirectsKeepTheAuthorizationOnlyWithinTheTrustedOrigin() {
        var original = URLRequest(url: URL(string: "https://api.example/api/catalog/tracks/1/stream")!)
        original.setValue("Bearer secret", forHTTPHeaderField: "Authorization")
        func authorization(after target: String, from original: URLRequest = original) -> String? {
            // URLSession has already stripped the header from the redirected request.
            NativeTrustedOrigin.redirect(URLRequest(url: URL(string: target)!), from: original, allowLoopbackHttp: false)
                .value(forHTTPHeaderField: "Authorization")
        }
        var leaked = URLRequest(url: URL(string: "https://cdn.example/abc")!)
        leaked.setValue("Bearer secret", forHTTPHeaderField: "Authorization")

        XCTAssertEqual(authorization(after: "https://api.example/api/stream/abc"), "Bearer secret")
        XCTAssertEqual(authorization(after: "https://API.example/x"), "Bearer secret")
        XCTAssertNil(authorization(after: "https://cdn.example/abc"))
        XCTAssertNil(authorization(after: "https://api.example:8443/abc"))
        XCTAssertNil(authorization(after: "http://api.example/abc"))
        XCTAssertNil(authorization(after: "https://api.example/abc", from: URLRequest(url: original.url!)))
        XCTAssertNil(NativeTrustedOrigin.redirect(leaked, from: original).value(forHTTPHeaderField: "Authorization"))
    }

    func testCredentialsGoOnlyToTrustedOriginsLikeAndroid() {
        func origin(_ url: String, loopback: Bool = false) -> String {
            NativeTrustedOrigin.of(URL(string: url), allowLoopbackHttp: loopback)
        }
        XCTAssertEqual(origin("https://api.example/api/tracks/1/stream"), "https://api.example")
        XCTAssertEqual(origin("https://api.example:8443/x"), "https://api.example:8443")
        XCTAssertEqual(origin("http://api.example/x", loopback: true), "")
        XCTAssertEqual(origin("http://127.0.0.1:8585/x", loopback: true), "http://127.0.0.1:8585")
        XCTAssertEqual(origin("http://localhost/x", loopback: true), "http://localhost")
        XCTAssertEqual(origin("http://127.0.0.1:8585/x"), "")
        XCTAssertEqual(origin("https://user:pass@api.example/x"), "")
        XCTAssertEqual(origin("https://user@api.example/x"), "")
        XCTAssertEqual(origin("file:///tmp/a.flac", loopback: true), "")
        XCTAssertEqual(origin("not a url"), "")

        let track = { (url: String) in NativeTrack(id: "t", url: url, authorization: "Bearer secret") }
        XCTAssertEqual(NativeStreamSource(track: track("https://api.example/x"), allowLoopbackHttp: false)?.headers, ["Authorization": "Bearer secret"])
        XCTAssertEqual(NativeStreamSource(track: track("http://api.example/x"), allowLoopbackHttp: true)?.headers, [:])
        XCTAssertEqual(NativeStreamSource(track: track("http://127.0.0.1:1/x"), allowLoopbackHttp: false)?.headers, [:])
        XCTAssertEqual(NativeStreamSource(track: track("http://127.0.0.1:1/x"), allowLoopbackHttp: true)?.headers, ["Authorization": "Bearer secret"])
        XCTAssertEqual(NativeStreamSource(track: track("https://u:p@api.example/x"), allowLoopbackHttp: true)?.headers, [:])
    }

    func testStreamSourcesNeverPrintTheirUrlOrCredentials() throws {
        let source = try XCTUnwrap(NativeStreamSource(track: NativeTrack(
            id: "t",
            url: "https://api.example/api/tracks/1/stream?media_ticket=secret",
            authorization: "Bearer secret"
        )))
        XCTAssertEqual(source.headers, ["Authorization": "Bearer secret"])
        for text in [String(describing: source), String(reflecting: source), "\(Mirror(reflecting: source).children.map(\.value))"] {
            XCTAssertFalse(text.contains("secret"), text)
        }
        let credentials = NativeStreamCredentials()
        credentials.update(tracks: [NativeTrack(id: "t", url: "https://api.example/a", authorization: "Bearer secret")], continuation: nil)
        let resolved = try XCTUnwrap(NativeStreamSource(track: NativeTrack(id: "n", url: "https://api.example/b"), credentials: credentials))
        XCTAssertEqual(resolved.headers, ["Authorization": "Bearer secret"])
        for text in [String(describing: resolved), String(reflecting: resolved), String(describing: credentials), "\(Mirror(reflecting: credentials).children.map(\.value))"] {
            XCTAssertFalse(text.contains("secret"), text)
        }
        XCTAssertEqual(NativeStreamSource(track: NativeTrack(id: "u", url: "http://api.example/b"), credentials: credentials, allowLoopbackHttp: false)?.headers, [:])
        XCTAssertNil(NativeStreamSource(track: NativeTrack(id: "f", url: "file:///tmp/a.flac")))
        XCTAssertTrue(NativeStreamSource(track: NativeTrack(id: "n", url: "https://api.example/x"))?.headers.isEmpty ?? false)
    }

    // MARK: - Helpers

    private func makeDeck(retryPolicy: NativeLoadRetryPolicy = .none) -> NativeDeck {
        let deck = NativeDeck(retryPolicy: retryPolicy)
        deck.onEvent = { [weak self] event in self?.events.append(event) }
        self.deck = deck
        return deck
    }

    private func track(name: String = "tone.wav", authorization: String = SpikeHTTPServer.authorization) -> NativeTrack {
        NativeTrack(id: name, url: "http://127.0.0.1:\(server.port)/\(name)", authorization: authorization)
    }

    private func asset(from loader: NativeStreamLoader) -> AVURLAsset {
        let asset = AVURLAsset(url: loader.assetURL, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        asset.resourceLoader.setDelegate(loader, queue: loader.queue)
        return asset
    }

    private func failureEvent() -> NativeDeckFailure? {
        for event in events {
            if case .failed(let failure) = event { return failure }
        }
        return nil
    }

    private func waitFor(timeout: TimeInterval = 8, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() {
            if Date() > deadline {
                XCTFail("condition not met after \(timeout) s; events: \(events)")
                throw XCTSkip("timed out")
            }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
    }

    static func writeTone(to url: URL, seconds: Double, frequency: Double = 440) throws {
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 44_100, channels: 1))
        let frames = AVAudioFrameCount(seconds * 44_100)
        let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames))
        buffer.frameLength = frames
        let samples = try XCTUnwrap(buffer.floatChannelData?[0])
        for index in 0..<Int(frames) {
            samples[index] = Float(0.5 * sin(2 * Double.pi * frequency * Double(index) / 44_100))
        }
        let file = try AVAudioFile(forWriting: url, settings: [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVSampleRateKey: 44_100,
            AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false,
            AVLinearPCMIsBigEndianKey: false,
        ])
        try file.write(from: buffer)
    }
}
