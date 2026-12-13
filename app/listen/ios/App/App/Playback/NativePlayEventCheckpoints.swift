import Foundation

struct NativePlayEventCheckpoints {
    struct Checkpoint: Equatable {
        let index: Int
        let trackId: String
        let positionMs: Int64
        let firstForTrack: Bool
    }

    let intervalMs: Int64
    private var lastIndex = -1
    private var lastTrackId = ""
    private var lastPositionMs: Int64 = 0

    init(intervalMs: Int64) {
        self.intervalMs = intervalMs
    }

    mutating func observe(index: Int, trackId: String, positionMs: Int64, playing: Bool) -> Checkpoint? {
        guard playing, index >= 0 else { return nil }
        let safePositionMs = max(0, positionMs)
        let trackChanged = index != lastIndex || trackId != lastTrackId
        let movedBackwards = safePositionMs < lastPositionMs
        let intervalElapsed = safePositionMs - lastPositionMs >= intervalMs
        guard trackChanged || movedBackwards || intervalElapsed else { return nil }
        lastIndex = index
        lastTrackId = trackId
        lastPositionMs = safePositionMs
        return Checkpoint(index: index, trackId: trackId, positionMs: safePositionMs, firstForTrack: trackChanged)
    }

    /// Item milliseconds until `observe` emits the next checkpoint at `positionMs`; 0 when due.
    func msUntilNext(positionMs: Int64) -> Int64 {
        guard lastIndex >= 0 else { return 0 }
        return max(0, lastPositionMs + intervalMs - max(0, positionMs))
    }

    mutating func reset() {
        lastIndex = -1
        lastTrackId = ""
        lastPositionMs = 0
    }
}
