import AVFoundation
import Foundation
import MediaToolbox

struct SpikeBlock {
    var hostTicks: UInt64
    var itemTime: Double
    var itemDuration: Double
    var frames: Int32
    var sampleIndex: Int32
}

/// Per-item tap state. Parameters are written on main before playback starts and only read in
/// the tap; production needs atomics here. The recorder buffers are preallocated so the tap never
/// allocates.
final class SpikeTapState: @unchecked Sendable {
    enum Fade { case none, fadeIn, fadeOut }

    var fade = Fade.none
    var fadeStart = 0.0
    var fadeDuration = 1.0
    var gain = 1.0
    var shelfGainDb = 0.0
    var shelfFrequency = 200.0

    private(set) var sampleRate = 44_100.0
    private(set) var channels = 0
    private(set) var interleaved = false
    private(set) var isFloat = false
    private(set) var maxFrames = 0
    private(set) var callbacks = 0

    private var b0 = 1.0, b1 = 0.0, b2 = 0.0, a1 = 0.0, a2 = 0.0
    private let filterState = UnsafeMutablePointer<Double>.allocate(capacity: 16)

    let capacity: Int
    let samples: UnsafeMutablePointer<Float>
    private(set) var sampleCount = 0
    let blockCapacity = 16_384
    let blocks: UnsafeMutablePointer<SpikeBlock>
    private(set) var blockCount = 0

    init(seconds: Double) {
        capacity = Int(seconds * 48_000)
        samples = .allocate(capacity: capacity)
        blocks = .allocate(capacity: blockCapacity)
        filterState.initialize(repeating: 0, count: 16)
    }

    deinit {
        samples.deallocate()
        blocks.deallocate()
        filterState.deallocate()
    }

    func prepare(format: AudioStreamBasicDescription, maxFrames: Int) {
        sampleRate = format.mSampleRate
        channels = Int(format.mChannelsPerFrame)
        interleaved = format.mFormatFlags & kAudioFormatFlagIsNonInterleaved == 0
        isFloat = format.mFormatFlags & kAudioFormatFlagIsFloat != 0 && format.mBitsPerChannel == 32
        self.maxFrames = maxFrames
        let coefficients = Self.lowShelf(gainDb: shelfGainDb, frequency: shelfFrequency, sampleRate: sampleRate)
        (b0, b1, b2, a1, a2) = coefficients
        filterState.update(repeating: 0, count: 16)
    }

    /// The tap runs after the time-pitch stage: `frames` are output frames and `duration` is the
    /// item time they cover, so one frame advances the item by `duration / frames`.
    func process(_ list: UnsafeMutablePointer<AudioBufferList>, frames: Int, start: Double, duration: Double, hostTicks: UInt64) {
        callbacks += 1
        guard isFloat, !interleaved, frames > 0 else { return }
        let buffers = UnsafeMutableAudioBufferListPointer(list)
        let filtering = shelfGainDb != 0
        let step = frames > 0 && duration > 0 ? duration / Double(frames) : 1 / sampleRate
        for channel in 0..<min(buffers.count, 8) {
            guard let data = buffers[channel].mData?.assumingMemoryBound(to: Float.self) else { continue }
            let z = filterState + channel * 2
            for i in 0..<frames {
                var x = Double(data[i])
                if filtering {
                    let y = b0 * x + z[0]
                    z[0] = b1 * x - a1 * y + z[1]
                    z[1] = b2 * x - a2 * y
                    x = y
                }
                data[i] = Float(x * envelope(at: start + Double(i) * step))
            }
        }
        if blockCount < blockCapacity {
            blocks[blockCount] = SpikeBlock(
                hostTicks: hostTicks,
                itemTime: start,
                itemDuration: duration,
                frames: Int32(frames),
                sampleIndex: Int32(sampleCount)
            )
            blockCount += 1
        }
        if let first = buffers.first?.mData?.assumingMemoryBound(to: Float.self) {
            let count = min(frames, capacity - sampleCount)
            if count > 0 {
                (samples + sampleCount).update(from: first, count: count)
                sampleCount += count
            }
        }
    }

    @inline(__always)
    func envelope(at time: Double) -> Double {
        switch fade {
        case .none:
            return gain
        case .fadeIn, .fadeOut:
            let progress = min(1, max(0, (time - fadeStart) / fadeDuration))
            let angle = progress * .pi / 2
            return gain * (fade == .fadeIn ? sin(angle) : cos(angle))
        }
    }

    var capturedSamples: [Float] { Array(UnsafeBufferPointer(start: samples, count: sampleCount)) }
    var capturedBlocks: [SpikeBlock] { Array(UnsafeBufferPointer(start: blocks, count: blockCount)) }

    /// RBJ cookbook low shelf with S = 1, normalised by a0.
    static func lowShelf(gainDb: Double, frequency: Double, sampleRate: Double)
        -> (Double, Double, Double, Double, Double)
    {
        guard gainDb != 0 else { return (1, 0, 0, 0, 0) }
        let a = pow(10, gainDb / 40)
        let w0 = 2 * Double.pi * frequency / sampleRate
        let cosine = cos(w0)
        let alpha = sin(w0) / 2 * sqrt(2.0)
        let root = 2 * sqrt(a) * alpha
        let a0 = (a + 1) + (a - 1) * cosine + root
        return (
            a * ((a + 1) - (a - 1) * cosine + root) / a0,
            2 * a * ((a - 1) - (a + 1) * cosine) / a0,
            a * ((a + 1) - (a - 1) * cosine - root) / a0,
            -2 * ((a - 1) + (a + 1) * cosine) / a0,
            ((a + 1) + (a - 1) * cosine - root) / a0
        )
    }

    static func shelfMagnitudeDb(gainDb: Double, frequency: Double, at probe: Double, sampleRate: Double) -> Double {
        let (b0, b1, b2, a1, a2) = lowShelf(gainDb: gainDb, frequency: frequency, sampleRate: sampleRate)
        let w = 2 * Double.pi * probe / sampleRate
        let numeratorRe = b0 + b1 * cos(w) + b2 * cos(2 * w)
        let numeratorIm = -(b1 * sin(w) + b2 * sin(2 * w))
        let denominatorRe = 1 + a1 * cos(w) + a2 * cos(2 * w)
        let denominatorIm = -(a1 * sin(w) + a2 * sin(2 * w))
        let magnitude = sqrt(numeratorRe * numeratorRe + numeratorIm * numeratorIm)
            / sqrt(denominatorRe * denominatorRe + denominatorIm * denominatorIm)
        return 20 * log10(magnitude)
    }
}

// MTAudioProcessingTapCreate returns the tap as `MTAudioProcessingTap?` in newer SDKs and as a
// +1 `Unmanaged<MTAudioProcessingTap>?` in the iOS 18 SDK. Overload resolution picks whichever
// signature the SDK declares, so the same call compiles on both.
private func spikeCreateProcessingTap(
    _ create: (UnsafeMutablePointer<MTAudioProcessingTap?>) -> OSStatus
) -> (OSStatus, MTAudioProcessingTap?) {
    var tap: MTAudioProcessingTap?
    let status = create(&tap)
    return (status, tap)
}

private func spikeCreateProcessingTap(
    _ create: (UnsafeMutablePointer<Unmanaged<MTAudioProcessingTap>?>) -> OSStatus
) -> (OSStatus, MTAudioProcessingTap?) {
    var tap: Unmanaged<MTAudioProcessingTap>?
    let status = create(&tap)
    return (status, tap?.takeRetainedValue())
}

private let tapInit: MTAudioProcessingTapInitCallback = { _, clientInfo, storageOut in
    storageOut.pointee = clientInfo
}

private let tapFinalize: MTAudioProcessingTapFinalizeCallback = { tap in
    Unmanaged<SpikeTapState>.fromOpaque(MTAudioProcessingTapGetStorage(tap)).release()
}

private let tapPrepare: MTAudioProcessingTapPrepareCallback = { tap, maxFrames, format in
    Unmanaged<SpikeTapState>.fromOpaque(MTAudioProcessingTapGetStorage(tap)).takeUnretainedValue()
        .prepare(format: format.pointee, maxFrames: Int(maxFrames))
}

private let tapUnprepare: MTAudioProcessingTapUnprepareCallback = { _ in }

private let tapProcess: MTAudioProcessingTapProcessCallback = { tap, frames, _, bufferList, framesOut, flagsOut in
    let hostTicks = mach_absolute_time()
    var range = CMTimeRange()
    guard MTAudioProcessingTapGetSourceAudio(tap, frames, bufferList, flagsOut, &range, framesOut) == noErr else {
        return
    }
    let state = Unmanaged<SpikeTapState>.fromOpaque(MTAudioProcessingTapGetStorage(tap)).takeUnretainedValue()
    let valid = range.start.isNumeric && range.duration.isNumeric
    let start = valid ? Double(range.start.value) / Double(range.start.timescale) : .nan
    let duration = valid ? Double(range.duration.value) / Double(range.duration.timescale) : 0
    state.process(bufferList, frames: Int(framesOut.pointee), start: start, duration: duration, hostTicks: hostTicks)
}

enum SpikeTapError: Error {
    case create(OSStatus)
    case noAudioTrack
    case failed(String)
}

@MainActor
enum SpikeDeck {
    static func makeItem(
        loader: SpikeResourceLoader,
        port: UInt16,
        name: String,
        state: SpikeTapState,
        precise: Bool = true,
        algorithm: AVAudioTimePitchAlgorithm = .timeDomain
    ) async throws -> AVPlayerItem {
        let asset = AVURLAsset(
            url: loader.assetURL(port: port, name: name),
            options: [AVURLAssetPreferPreciseDurationAndTimingKey: precise]
        )
        asset.resourceLoader.setDelegate(loader, queue: loader.queue)
        guard let track = try await asset.loadTracks(withMediaType: .audio).first else {
            throw SpikeTapError.noAudioTrack
        }
        var callbacks = MTAudioProcessingTapCallbacks(
            version: kMTAudioProcessingTapCallbacksVersion_0,
            clientInfo: Unmanaged.passRetained(state).toOpaque(),
            init: tapInit,
            finalize: tapFinalize,
            prepare: tapPrepare,
            unprepare: tapUnprepare,
            process: tapProcess
        )
        let (status, tap) = spikeCreateProcessingTap {
            MTAudioProcessingTapCreate(
                kCFAllocatorDefault,
                &callbacks,
                kMTAudioProcessingTapCreationFlag_PostEffects,
                $0
            )
        }
        guard status == noErr, let tap else { throw SpikeTapError.create(status) }
        let parameters = AVMutableAudioMixInputParameters(track: track)
        parameters.audioTapProcessor = tap
        let mix = AVMutableAudioMix()
        mix.inputParameters = [parameters]
        let item = AVPlayerItem(asset: asset)
        item.audioTimePitchAlgorithm = algorithm
        item.audioMix = mix
        return item
    }

    static func waitUntilReady(_ item: AVPlayerItem, timeout: Double = 10) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while item.status != .readyToPlay {
            if item.status == .failed {
                throw SpikeTapError.failed(item.error?.localizedDescription ?? "item failed")
            }
            if Date() > deadline { throw SpikeTapError.failed("item not ready after \(timeout) s") }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
    }

    static func preroll(_ player: AVPlayer, rate: Float) async -> Bool {
        await withCheckedContinuation { continuation in
            player.preroll(atRate: rate) { finished in continuation.resume(returning: finished) }
        }
    }

    /// Extra delay of the time-domain stretcher when rate != 1, measured in the spike. The spectral
    /// stretcher also runs at rate 1, so it adds no difference between decks.
    static let stretchLatency = 0.008

    /// Error of the item timebase: when it maps `itemTime` against the planned host time.
    static func timebaseError(_ player: AVPlayer, itemTime: Double, plannedHost: CMTime) -> Double? {
        guard let timebase = player.currentItem?.timebase else { return nil }
        let host = CMSyncConvertTime(
            CMTime(seconds: itemTime, preferredTimescale: 1_000_000_000),
            from: timebase,
            to: CMClockGetHostTimeClock()
        )
        return host.isNumeric ? (host - plannedHost).seconds : nil
    }

    /// Delay after `setRate(_:time:atHostTime:)` from which AVPlayer runs the wait at the item
    /// rate, measured in the spike (0.238–0.243 s on the simulator).
    static let anchorDelay = 0.24

    /// Starts `player` so item time 0 sounds at `hostTime`. At rate != 1 AVPlayer starts at
    /// `now + anchorDelay + (requested - now - anchorDelay) / rate` instead of `requested`, so the
    /// request is pre-distorted by the inverse, plus the stretcher latency.
    static func start(_ player: AVPlayer, rate: Float, atHostTime hostTime: CMTime, correct: Bool = true) {
        let stretchLatency = player.currentItem?.audioTimePitchAlgorithm == .timeDomain ? stretchLatency : 0
        guard rate != 1, correct else {
            player.setRate(rate, time: .zero, atHostTime: hostTime)
            return
        }
        let now = hostNow().seconds
        let target = hostTime.seconds + stretchLatency
        let requested = now + anchorDelay + Double(rate) * (target - now - anchorDelay)
        player.setRate(rate, time: .zero, atHostTime: CMTime(seconds: requested, preferredTimescale: 1_000_000_000))
    }

    nonisolated static func hostNow() -> CMTime {
        CMClockGetTime(CMClockGetHostTimeClock())
    }

    nonisolated static func seconds(ticks: UInt64) -> Double {
        CMClockMakeHostTimeFromSystemUnits(ticks).seconds
    }
}
