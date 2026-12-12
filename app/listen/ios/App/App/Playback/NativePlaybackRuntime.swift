import Foundation

/// Runs `body` on the main actor in a later turn of the main queue, never inline, so callbacks
/// from AVFoundation, KVO or notifications cannot re-enter the coordinator mid-operation.
func enqueueOnMainActor(_ body: @escaping @MainActor () -> Void) {
    DispatchQueue.main.async {
        MainActor.assumeIsolated(body)
    }
}

protocol NativePlaybackClock {
    var wallMs: Int64 { get }
    var uptimeMs: Int64 { get }
}

/// `uptimeMs` is monotonic and keeps counting while the device sleeps, like Android's
/// `elapsedRealtime`, so backoffs and deadlines span a locked, sleeping phone. Audio scheduling
/// stays on host time (`NativeDeck.hostTime(ofItemMs:)`).
struct SystemPlaybackClock: NativePlaybackClock {
    var wallMs: Int64 { Int64((Date().timeIntervalSince1970 * 1000).rounded()) }
    var uptimeMs: Int64 { Int64(clock_gettime_nsec_np(CLOCK_MONOTONIC) / 1_000_000) }
}

@MainActor
final class NativeCancellable {
    private var onCancel: (() -> Void)?

    init(_ onCancel: @escaping () -> Void) {
        self.onCancel = onCancel
    }

    func cancel() {
        onCancel?()
        onCancel = nil
    }
}

@MainActor
protocol NativePlaybackScheduling: AnyObject {
    func schedule(after seconds: TimeInterval, _ action: @escaping @MainActor () -> Void) -> NativeCancellable
}

@MainActor
final class MainQueuePlaybackScheduler: NativePlaybackScheduling {
    func schedule(after seconds: TimeInterval, _ action: @escaping @MainActor () -> Void) -> NativeCancellable {
        let work = DispatchWorkItem {
            MainActor.assumeIsolated(action)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + max(0, seconds), execute: work)
        return NativeCancellable { work.cancel() }
    }
}
