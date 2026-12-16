import Foundation

/// Where a restored queue resumes once JS supplies fresh stream URLs and credentials.
struct ResumeAuthorizationIntent: Equatable {
    let index: Int
    let positionMs: Int64
    let playWhenReady: Bool
    private let queueSize: Int

    init(index: Int, positionMs: Int64, playWhenReady: Bool, queueSize: Int) {
        self.queueSize = max(0, queueSize)
        self.index = self.queueSize <= 0 ? 0 : max(0, min(index, self.queueSize - 1))
        self.positionMs = max(0, positionMs)
        self.playWhenReady = playWhenReady
    }

    func withPlayWhenReady(_ playWhenReady: Bool) -> ResumeAuthorizationIntent {
        ResumeAuthorizationIntent(index: index, positionMs: positionMs, playWhenReady: playWhenReady, queueSize: queueSize)
    }

    func seekTo(_ positionMs: Int64) -> ResumeAuthorizationIntent {
        ResumeAuthorizationIntent(index: index, positionMs: positionMs, playWhenReady: playWhenReady, queueSize: queueSize)
    }

    func jumpTo(_ index: Int, autoplay: Bool) -> ResumeAuthorizationIntent {
        ResumeAuthorizationIntent(index: index, positionMs: 0, playWhenReady: autoplay, queueSize: queueSize)
    }

    func next() -> ResumeAuthorizationIntent {
        ResumeAuthorizationIntent(index: index + 1, positionMs: 0, playWhenReady: playWhenReady, queueSize: queueSize)
    }

    func previous() -> ResumeAuthorizationIntent {
        ResumeAuthorizationIntent(index: index - 1, positionMs: 0, playWhenReady: playWhenReady, queueSize: queueSize)
    }
}
