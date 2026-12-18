import AVFoundation
import XCTest
@testable import App

/// Phase 1 spike: measures option A (AVPlayer + MTAudioProcessingTap) against the simulator
/// thresholds of the design (§3). Plays in real time; results go to Fixtures/generated/results.
///
/// The tap runs after the time-pitch stage and its `timeRange` is the input range consumed, with
/// several milliseconds of jitter. Every timing below is therefore content based: clicks and sound
/// edges are found in the capture and placed in wall time through `SpikeAnalysis.outputFit`.
@MainActor
final class NativeDeckSpikeTests: XCTestCase {
    private static let fixtures = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .appendingPathComponent("Fixtures/generated")
    private static let formats = ["flac", "mp3", "m4a"]
    private static let thresholdMs = 10.0

    private var server: SpikeHTTPServer!
    private var loader: SpikeResourceLoader!

    override func setUp() async throws {
        guard FileManager.default.fileExists(atPath: Self.fixtures.appendingPathComponent("click-120.flac").path) else {
            throw XCTSkip("Run AppTests/Fixtures/make-click-tracks.py first")
        }
        try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        try AVAudioSession.sharedInstance().setActive(true)
        server = try SpikeHTTPServer(root: Self.fixtures)
        try await server.start()
        loader = SpikeResourceLoader()
    }

    override func tearDown() async throws {
        server?.stop()
    }

    // MARK: - Tap through the resource loader

    func testTheTapAppliesGainAndLowShelfOnEveryServedFormat() async throws {
        var report: [String: Any] = [:]
        for format in Self.formats {
            let state = SpikeTapState(seconds: 10)
            state.gain = 0.5
            state.shelfGainDb = -12
            state.shelfFrequency = 200
            let player = try await singleDeck("two-tone.\(format)", state: state, rate: nil)
            player.play()
            try await sleep(3.2)
            player.pause()
            try await sleep(0.2)

            let samples = state.capturedSamples
            let rate = state.sampleRate
            let start = Int(1.0 * rate), count = Int(1.5 * rate)
            var entry: [String: Any] = [
                "callbacks": state.callbacks,
                "float32NonInterleaved": state.isFloat && !state.interleaved,
                "sampleRate": rate,
                "maxFramesPerCallback": state.maxFrames,
                "framesPerCallback": state.capturedBlocks.dropFirst().first.map { Int($0.frames) } ?? 0,
            ]
            for frequency in [60.0, 1000.0] {
                let measured = SpikeAnalysis.amplitude(samples, start: start, count: count, frequency: frequency, sampleRate: rate)
                let expected = 0.25 * 0.5 * pow(10, SpikeTapState.shelfMagnitudeDb(
                    gainDb: -12, frequency: 200, at: frequency, sampleRate: rate
                ) / 20)
                let errorDb = SpikeAnalysis.decibels(measured / expected)
                entry["errorDb\(Int(frequency))Hz"] = errorDb
                XCTAssertLessThan(abs(errorDb), 0.5, "\(format) at \(frequency) Hz")
            }
            report[format] = entry
            XCTAssertTrue(state.isFloat && !state.interleaved, "\(format) tap format")
        }

        let requests = server.requests
        report["requests"] = requests.count
        report["rangeRequests"] = requests.filter { $0.range != nil }.count
        report["unauthorizedRequests"] = requests.filter { !$0.authorized }.count
        report["loaderFailures"] = loader.failures
        XCTAssertEqual(requests.filter { !$0.authorized }.count, 0)

        let direct = AVURLAsset(url: URL(string: "http://127.0.0.1:\(server.port)/two-tone.flac")!)
        let directFails: Bool
        do {
            _ = try await direct.loadTracks(withMediaType: .audio)
            directFails = false
        } catch {
            directFails = true
        }
        report["directHttpWithoutTokenFails"] = directFails
        XCTAssertTrue(directFails, "the server must reject a request without the bearer token")
        write("tap-formats", report)
    }

    // MARK: - Gapless

    func testGaplessWithAVQueuePlayer() async throws {
        var report: [String: Any] = [:]
        for format in Self.formats {
            let first = SpikeTapState(seconds: 9), second = SpikeTapState(seconds: 9)
            let itemA = try await SpikeDeck.makeItem(loader: loader, port: server.port, name: "tone-a.\(format)", state: first)
            let itemB = try await SpikeDeck.makeItem(loader: loader, port: server.port, name: "tone-b.\(format)", state: second)
            let player = AVQueuePlayer(items: [itemA, itemB])
            try await SpikeDeck.waitUntilReady(itemA)
            player.play()
            try await sleep(12.8)
            player.pause()
            try await sleep(0.2)
            report[format] = seamEntry(first: first, second: second)
            write("gapless-queue", report)
        }
        XCTExpectFailure("AVQueuePlayer leaves a ~270 ms gap between items that carry a tap; the engine hands off between two decks")
        assertSeams(report)
    }

    func testGaplessWithTwoDecksAndAHostTimeHandoff() async throws {
        var report: [String: Any] = [:]
        for format in Self.formats {
            let first = SpikeTapState(seconds: 9), second = SpikeTapState(seconds: 9)
            let (deckA, deckB) = try await twoDecks(("tone-a.\(format)", first, 1), ("tone-b.\(format)", second, 1))
            let duration = try await deckA.currentItem!.asset.load(.duration).seconds
            let t0 = SpikeDeck.hostNow() + seconds(0.5)
            deckA.setRate(1, time: .zero, atHostTime: t0)
            deckB.setRate(1, time: .zero, atHostTime: t0 + seconds(duration))
            try await sleep(12.8)
            deckA.pause()
            deckB.pause()
            try await sleep(0.2)
            var entry = seamEntry(first: first, second: second)
            entry["assetDurationA"] = duration
            report[format] = entry
            write("gapless-decks", report)
        }
        assertSeams(report)
    }

    private func seamEntry(first: SpikeTapState, second: SpikeTapState) -> [String: Any] {
        let a = DeckCapture(first), b = DeckCapture(second)
        guard let fitA = a.fit, let fitB = b.fit, let lastA = a.lastSound(), let firstB = b.firstSound() else {
            return ["error": "not enough audio", "framesA": a.samples.count, "framesB": b.samples.count]
        }
        let endA = fitA.host(Double(lastA + 1) / a.rate)
        let startB = fitB.host(Double(firstB) / b.rate)
        let soundA = Double(lastA - (a.firstSound() ?? 0) + 1) / a.rate
        return [
            "seamGapMs": (startB - endA) * 1000,
            "audibleDurationA": soundA,
            "silentLeadInBms": Double(firstB) / b.rate * 1000,
            "fitResidualStdMsA": fitA.residualStdMs,
            "fitResidualStdMsB": fitB.residualStdMs,
            "outputClockA": fitA.slope,
        ]
    }

    private func assertSeams(_ report: [String: Any]) {
        for format in Self.formats {
            let gap = (report[format] as? [String: Any])?["seamGapMs"] as? Double
            XCTAssertNotNil(gap, "\(format) seam not measured")
            if let gap {
                XCTAssertLessThanOrEqual(abs(gap), Self.thresholdMs, "\(format) seam gap")
            }
        }
    }

    // MARK: - Crossfade

    func testEqualPowerCrossfadeOfEightSeconds() async throws {
        let outgoing = SpikeTapState(seconds: 14), incoming = SpikeTapState(seconds: 14)
        outgoing.fade = .fadeOut
        outgoing.fadeStart = 2
        outgoing.fadeDuration = 8
        incoming.fade = .fadeIn
        incoming.fadeStart = 0
        incoming.fadeDuration = 8
        let (deckA, deckB) = try await twoDecks(("tone-long.flac", outgoing, 1), ("tone-long.flac", incoming, 1))
        let t0 = SpikeDeck.hostNow() + seconds(0.5)
        deckA.setRate(1, time: .zero, atHostTime: t0)
        deckB.setRate(1, time: .zero, atHostTime: t0 + seconds(2))
        try await sleep(11.5)
        deckA.pause()
        deckB.pause()
        try await sleep(0.2)

        let a = DeckCapture(outgoing), b = DeckCapture(incoming)
        guard let fitA = a.fit, let fitB = b.fit, let soundA = a.firstSound(), let soundB = b.firstSound(threshold: 0.0005)
        else { return XCTFail("not enough audio") }
        let startA = fitA.host(Double(soundA) / a.rate)
        let startB = fitB.host(Double(soundB) / b.rate)
        let startErrorMs = ((startB - startA) - 2) * 1000

        let reference = 0.25 / sqrt(2)
        let window = 0.1
        func gain(_ capture: DeckCapture, fit: SpikeAnalysis.Fit, atHost host: Double) -> Double {
            let center = Int(fit.x(host: host) * capture.rate)
            let half = Int(window / 2 * capture.rate)
            return SpikeAnalysis.rms(capture.samples, start: center - half, count: 2 * half) / reference
        }
        var worstPowerDb = 0.0, worstGainDbA = 0.0, worstGainDbB = 0.0
        for host in stride(from: startB + 0.3, to: startB + 7.7, by: 0.05) {
            let ga = gain(a, fit: fitA, atHost: host), gb = gain(b, fit: fitB, atHost: host)
            worstPowerDb = max(worstPowerDb, abs(10 * log10(ga * ga + gb * gb)))
            let expectedA = outgoing.envelope(at: host - startA)
            let expectedB = incoming.envelope(at: host - startB)
            if expectedA > 0.1 { worstGainDbA = max(worstGainDbA, abs(SpikeAnalysis.decibels(ga / expectedA))) }
            if expectedB > 0.1 { worstGainDbB = max(worstGainDbB, abs(SpikeAnalysis.decibels(gb / expectedB))) }
        }
        write("crossfade", [
            "startErrorMs": startErrorMs,
            "worstCombinedPowerDb": worstPowerDb,
            "worstGainErrorDbA": worstGainDbA,
            "worstGainErrorDbB": worstGainDbB,
            "fitResidualStdMsA": fitA.residualStdMs,
            "fitResidualStdMsB": fitB.residualStdMs,
        ])
        XCTAssertLessThanOrEqual(abs(startErrorMs), Self.thresholdMs)
        XCTAssertLessThan(worstPowerDb, 0.5)
    }

    // MARK: - Start latency by rate

    func testStartLatencyByRate() async throws {
        var report: [String: Any] = [:]
        for rate in [1.0, 0.952, 0.94, 1.06] {
            let state = SpikeTapState(seconds: 10)
            let player = try await singleDeck("click-120.flac", state: state, rate: Float(rate))
            let t0 = SpikeDeck.hostNow() + seconds(0.5)
            player.setRate(Float(rate), time: .zero, atHostTime: t0)
            try await sleep(2.5)
            var timebaseErrorMs = Double.nan
            if let timebase = player.currentItem?.timebase {
                let host = CMSyncConvertTime(CMTime(seconds: 2, preferredTimescale: 1_000_000), from: timebase, to: CMClockGetHostTimeClock())
                timebaseErrorMs = (host.seconds - (t0.seconds + 2 / rate)) * 1000
            }
            try await sleep(3)
            player.pause()
            try await sleep(0.2)
            var entry = DeckCapture(state).beatLatency(start: t0.seconds, rate: rate, period: 0.5)
            entry["timebaseErrorMs"] = timebaseErrorMs
            report[String(format: "rate%.3f", rate)] = entry
        }
        write("start-latency", report)
    }

    // MARK: - Asset duration

    func testPreciseDurationMatchesTheAudibleContent() async throws {
        var report: [String: Any] = [:]
        for format in Self.formats {
            var entry: [String: Any] = [:]
            for precise in [false, true] {
                let state = SpikeTapState(seconds: 1)
                let item = try await SpikeDeck.makeItem(
                    loader: loader, port: server.port, name: "tone-a.\(format)", state: state, precise: precise
                )
                let duration = try await item.asset.load(.duration).seconds
                entry[precise ? "precise" : "estimated"] = duration
            }
            report[format] = entry
            XCTAssertEqual(entry["precise"] as? Double ?? 0, 6, accuracy: 0.001, format)
        }
        write("asset-duration", report)
    }

    // MARK: - Scheduled start

    /// Deck latency against the plan when `setRate(_:time:atHostTime:)` is called `lead` seconds
    /// before the start, at several rates.
    func testScheduledStartLeadByRate() async throws {
        var report: [String: Any] = [:]
        let cases: [(Double, Double, Bool)] = [
            (1.0, 2.0, false), (0.952, 0.5, false), (0.952, 2.0, false), (1.06, 0.5, false), (1.06, 2.0, false),
            (0.952, 2.0, true), (1.06, 2.0, true), (0.94, 4.0, true),
        ]
        for (rate, lead, correct) in cases {
            let state = SpikeTapState(seconds: 10)
            let player = try await singleDeck("click-120.flac", state: state, rate: Float(rate))
            let start = SpikeDeck.hostNow() + seconds(lead)
            SpikeDeck.start(player, rate: Float(rate), atHostTime: start, correct: correct)
            try await sleep(lead + 4)
            var timebaseErrorMs = Double.nan
            if let timebase = player.currentItem?.timebase {
                let host = CMSyncConvertTime(CMTime(seconds: 0.5, preferredTimescale: 1_000_000), from: timebase, to: CMClockGetHostTimeClock())
                timebaseErrorMs = (host.seconds - (start.seconds + 0.5 / rate)) * 1000
            }
            player.pause()
            try await sleep(0.2)
            var entry = DeckCapture(state).beatLatency(start: start.seconds, rate: rate, period: 0.5)
            entry["timebaseErrorMs"] = timebaseErrorMs
            report[String(format: "rate%.3f-lead%.1f%@", rate, lead, correct ? "-corrected" : "")] = entry
        }
        write("scheduled-start", report)
    }

    // MARK: - Stretcher

    func testClickJitterByStretchAlgorithm() async throws {
        var report: [String: Any] = [:]
        for algorithm in [AVAudioTimePitchAlgorithm.timeDomain, .spectral] {
            for rate in [1.0, 0.952] {
                let state = SpikeTapState(seconds: 10)
                let item = try await SpikeDeck.makeItem(
                    loader: loader, port: server.port, name: "click-120.flac", state: state, algorithm: algorithm
                )
                let player = AVPlayer(playerItem: item)
                player.automaticallyWaitsToMinimizeStalling = false
                try await SpikeDeck.waitUntilReady(item)
                _ = await SpikeDeck.preroll(player, rate: Float(rate))
                let start = SpikeDeck.hostNow() + seconds(0.5)
                SpikeDeck.start(player, rate: Float(rate), atHostTime: start)
                try await sleep(4.6)
                player.pause()
                try await sleep(0.2)
                report["\(algorithm.rawValue)-\(rate)"] = DeckCapture(state).beatLatency(start: start.seconds, rate: rate, period: 0.5)
            }
        }
        write("stretcher", report)
    }

    // MARK: - Beatmatch

    func testBeatmatchedStartWithTempoRatioAndPhaseOffset() async throws {
        var report: [String: Any] = [:]
        for algorithm in [AVAudioTimePitchAlgorithm.timeDomain, .spectral] {
            let outgoing = SpikeTapState(seconds: 20), incoming = SpikeTapState(seconds: 20)
            let ratio = 120.0 / 126.0
            let phaseOffset = 0.040
            let (deckA, deckB) = try await twoDecks(
                ("click-120.flac", outgoing, 1),
                ("click-126.flac", incoming, Float(ratio)),
                algorithm: algorithm
            )
            let t0 = SpikeDeck.hostNow() + seconds(0.5)
            let startB = t0 + seconds(2 + phaseOffset)
            deckA.setRate(1, time: .zero, atHostTime: t0)
            SpikeDeck.start(deckB, rate: Float(ratio), atHostTime: startB)
            try await sleep(12.5)
            deckA.pause()
            deckB.pause()
            try await sleep(0.2)

            let a = DeckCapture(outgoing), b = DeckCapture(incoming)
            let clicksA = a.clicks(period: 0.5).map(\.wall)
            let errors = b.clicks(period: 60.0 / 126).dropFirst().compactMap { click -> Double? in
                clicksA.map { click.wall - $0 }.min { abs($0) < abs($1) }.map { ($0 - phaseOffset) * 1000 }
            }
            let median = SpikeAnalysis.median(errors)
            report[algorithm.rawValue] = [
                "phaseErrorMedianMs": median,
                "phaseErrorMaxMs": errors.map(abs).max() ?? .nan,
                "beats": errors.count,
                "deckA": a.beatLatency(start: t0.seconds, rate: 1, period: 0.5),
                "deckB": b.beatLatency(start: startB.seconds, rate: ratio, period: 60.0 / 126),
            ]
            write("beatmatch", report)
            XCTAssertLessThanOrEqual(abs(median), Self.thresholdMs, algorithm.rawValue)
        }
    }

    // MARK: - Rate drift

    func testThirtySecondMixAtRates094And106() async throws {
        let slow = SpikeTapState(seconds: 40), fast = SpikeTapState(seconds: 40)
        let (deckA, deckB) = try await twoDecks(("click-120.flac", slow, 0.94), ("click-126.flac", fast, 1.06))
        let t0 = SpikeDeck.hostNow() + seconds(0.5)
        SpikeDeck.start(deckA, rate: 0.94, atHostTime: t0)
        SpikeDeck.start(deckB, rate: 1.06, atHostTime: t0)
        try await sleep(31)
        deckA.pause()
        deckB.pause()
        try await sleep(0.2)

        var report: [String: Any] = [:]
        for (name, state, rate, period) in [("rate094", slow, 0.94, 0.5), ("rate106", fast, 1.06, 60.0 / 126)] {
            let entry = DeckCapture(state).beatLatency(start: t0.seconds, rate: rate, period: period)
            report[name] = entry
            let drift = try XCTUnwrap(entry["driftOver30sMs"] as? Double)
            XCTAssertLessThanOrEqual(abs(drift), Self.thresholdMs, name)
        }
        write("rate-drift", report)
    }

    // MARK: - Helpers

    private func singleDeck(
        _ name: String,
        state: SpikeTapState,
        rate: Float?,
        algorithm: AVAudioTimePitchAlgorithm = .timeDomain
    ) async throws -> AVPlayer {
        let item = try await SpikeDeck.makeItem(loader: loader, port: server.port, name: name, state: state, algorithm: algorithm)
        let player = AVPlayer(playerItem: item)
        try await SpikeDeck.waitUntilReady(item)
        if let rate {
            player.automaticallyWaitsToMinimizeStalling = false
            let prerolled = await SpikeDeck.preroll(player, rate: rate)
            XCTAssertTrue(prerolled, "preroll \(name)")
        }
        return player
    }

    private func twoDecks(
        _ first: (String, SpikeTapState, Float),
        _ second: (String, SpikeTapState, Float),
        algorithm: AVAudioTimePitchAlgorithm = .timeDomain
    ) async throws -> (AVPlayer, AVPlayer) {
        let deckA = try await singleDeck(first.0, state: first.1, rate: first.2, algorithm: algorithm)
        let deckB = try await singleDeck(second.0, state: second.1, rate: second.2, algorithm: algorithm)
        return (deckA, deckB)
    }

    private func seconds(_ value: Double) -> CMTime {
        CMTime(seconds: value, preferredTimescale: 1_000_000_000)
    }

    private func sleep(_ seconds: Double) async throws {
        try await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
    }

    private func write(_ name: String, _ report: [String: Any]) {
        let directory = Self.fixtures.appendingPathComponent("results")
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        guard let data = try? JSONSerialization.data(withJSONObject: sanitize(report), options: [.prettyPrinted, .sortedKeys]) else {
            return
        }
        try? data.write(to: directory.appendingPathComponent("\(name).json"))
        print("SPIKE \(name): \(String(decoding: data, as: UTF8.self))")
    }

    private func sanitize(_ value: Any) -> Any {
        switch value {
        case let dictionary as [String: Any]: return dictionary.mapValues(sanitize)
        case let array as [Any]: return array.map(sanitize)
        case let number as Double: return number.isFinite ? (number * 1000).rounded() / 1000 : "\(number)"
        default: return value
        }
    }
}

/// One deck's capture, placed in wall time through the output-clock fit.
private struct DeckCapture {
    let samples: [Float]
    let blocks: [SpikeBlock]
    let rate: Double
    let fit: SpikeAnalysis.Fit?

    init(_ state: SpikeTapState) {
        samples = state.capturedSamples
        blocks = state.capturedBlocks
        rate = state.sampleRate
        fit = SpikeAnalysis.outputFit(blocks, sampleRate: rate)
    }

    func firstSound(threshold: Float = 0.01) -> Int? {
        samples.firstIndex { abs($0) > threshold }
    }

    func lastSound(threshold: Float = 0.01) -> Int? {
        samples.lastIndex { abs($0) > threshold }
    }

    /// Clicks with their beat number (from the approximate item time) and wall time.
    func clicks(period: Double) -> [(beat: Int, wall: Double)] {
        guard let fit else { return [] }
        return SpikeAnalysis.clickPeaks(samples, sampleRate: rate).compactMap { index in
            guard let item = SpikeAnalysis.itemTime(ofSample: index, blocks: blocks, sampleRate: rate), item.isFinite else {
                return nil
            }
            return (Int(((item - 0.0025) / period).rounded()), fit.host(Double(index) / rate))
        }
    }

    /// Wall time of each click against the plan `start + beat time / rate`. A negative latency
    /// means the tap handled the click before its planned time, by the output latency.
    func beatLatency(start: Double, rate playbackRate: Double, period: Double) -> [String: Any] {
        let latencies = clicks(period: period).map { click in
            (wall: click.wall - start, latency: click.wall - (start + (Double(click.beat) * period + 0.0025) / playbackRate))
        }
        guard !latencies.isEmpty else { return ["error": "no clicks"] }
        let early = latencies.filter { $0.wall < 4 }.map(\.latency)
        let late = latencies.filter { $0.wall >= 26 }.map(\.latency)
        var entry: [String: Any] = [
            "clicks": latencies.count,
            "latencyMs": SpikeAnalysis.median(early) * 1000,
            "latencySpreadMs": ((early.max() ?? 0) - (early.min() ?? 0)) * 1000,
            "fitResidualStdMs": fit?.residualStdMs ?? .nan,
            "outputClock": fit?.slope ?? .nan,
        ]
        if !late.isEmpty {
            entry["driftOver30sMs"] = (SpikeAnalysis.median(late) - SpikeAnalysis.median(early)) * 1000
        }
        return entry
    }
}
