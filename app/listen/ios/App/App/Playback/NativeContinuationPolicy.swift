import Foundation

/// When native asks the server to continue a queue in the background, as Android's
/// `NativeContinuationPolicy`: one request in flight, backoff on failure, and a stop on an
/// unauthorized or exhausted answer until a new configuration resets it.
struct NativeContinuationPolicy: Equatable, Sendable {
    static let minPlannedEdges = 3
    static let maxEdges = 32
    static let maxEndedWaitMs: Int64 = 60_000
    static let backoffMs: [Int64] = [10_000, 30_000, 60_000, 300_000]

    struct Window: Equatable, Sendable {
        let fromIndex: Int
        let edgeCount: Int
    }

    private var inFlight = false
    private var unauthorized = false
    private var exhausted = false
    private var failures = 0
    private var retryAtMs: Int64 = 0
    private(set) var generation: Int64 = 0
    private var endedAtMs: Int64 = -1

    func acceptsResult(_ requestGeneration: Int64) -> Bool {
        inFlight && requestGeneration == generation
    }

    var isTerminal: Bool { unauthorized || exhausted }

    mutating func invalidateInFlight() {
        generation += 1
        inFlight = false
    }

    mutating func onPlaybackEnded(nowMs: Int64) {
        if endedAtMs < 0 { endedAtMs = nowMs }
    }

    func endedDeadlineExpired(nowMs: Int64) -> Bool {
        endedAtMs >= 0 && nowMs - endedAtMs >= Self.maxEndedWaitMs
    }

    func remainingEndedWaitMs(nowMs: Int64) -> Int64 {
        guard endedAtMs >= 0 else { return -1 }
        return max(0, Self.maxEndedWaitMs - (nowMs - endedAtMs))
    }

    mutating func clearEndedDeadline() {
        endedAtMs = -1
    }

    func retryDelayMs(nowMs: Int64) -> Int64 {
        if unauthorized || exhausted || inFlight || retryAtMs == 0 { return -1 }
        return max(0, retryAtMs - nowMs)
    }

    mutating func nextRequest(
        foreground: Bool,
        configured: Bool,
        mixEnabled: Bool,
        currentIndex: Int,
        queueSize: Int,
        plannedEdgesAhead: Int,
        nowMs: Int64
    ) -> Window? {
        if foreground || !configured || !mixEnabled || unauthorized || inFlight { return nil }
        if nowMs < retryAtMs { return nil }
        let remainingEdges = queueSize - 1 - currentIndex
        if currentIndex < 0 || remainingEdges <= 0 { return nil }
        if plannedEdgesAhead >= min(Self.minPlannedEdges, remainingEdges) { return nil }
        inFlight = true
        return Window(fromIndex: currentIndex, edgeCount: min(Self.maxEdges, remainingEdges))
    }

    mutating func nextRefill(
        foreground: Bool,
        configured: Bool,
        currentIndex: Int,
        queueSize: Int,
        nowMs: Int64
    ) -> Bool {
        if foreground || !configured || unauthorized || exhausted || inFlight { return false }
        if nowMs < retryAtMs || currentIndex < 0 { return false }
        if queueSize - 1 - currentIndex > Self.minPlannedEdges { return false }
        inFlight = true
        return true
    }

    mutating func onExhausted() {
        inFlight = false
        exhausted = true
    }

    mutating func onSuccess() {
        inFlight = false
        failures = 0
        retryAtMs = 0
    }

    mutating func onFailure(nowMs: Int64) {
        inFlight = false
        retryAtMs = nowMs + Self.backoffMs[min(failures, Self.backoffMs.count - 1)]
        failures += 1
    }

    mutating func onUnauthorized() {
        inFlight = false
        unauthorized = true
    }

    mutating func reset() {
        invalidateInFlight()
        unauthorized = false
        exhausted = false
        failures = 0
        retryAtMs = 0
        clearEndedDeadline()
    }
}
