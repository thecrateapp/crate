import Foundation

struct NativeQueueState: Sendable {
    static let nativeRevisionPrefix = "native:"

    private(set) var revision = ""
    private(set) var tracks: [NativeTrack] = []
    private var transitionPlans: [NativeTransitionPlan] = []

    var count: Int { tracks.count }
    var isEmpty: Bool { tracks.isEmpty }
    var isNativeOwned: Bool { Self.isNativeOwnedRevision(revision) }

    static func isNativeOwnedRevision(_ revision: String?) -> Bool {
        revision?.hasPrefix(nativeRevisionPrefix) ?? false
    }

    func track(at index: Int) -> NativeTrack? {
        tracks.indices.contains(index) ? tracks[index] : nil
    }

    func acceptsRevision(_ requestedRevision: String?) -> Bool {
        guard let requestedRevision, !requestedRevision.isEmpty else { return true }
        return requestedRevision == revision
    }

    private func matchesRevision(_ requestedRevision: String?) -> Bool {
        guard let requestedRevision, !requestedRevision.isEmpty else { return false }
        return requestedRevision == revision
    }

    mutating func replace(
        revision requestedRevision: String?,
        tracks replacement: [NativeTrack],
        transitionPlans replacementPlans: [NativeTransitionPlan] = []
    ) {
        if let requestedRevision, !requestedRevision.isEmpty {
            revision = requestedRevision
        } else {
            revision = UUID().uuidString
        }
        tracks = replacement
        transitionPlans = replacementPlans
    }

    mutating func replaceTransitionPlans(revision requestedRevision: String?, _ plans: [NativeTransitionPlan]) -> Bool {
        guard matchesRevision(requestedRevision) else { return false }
        transitionPlans = plans
        return true
    }

    mutating func mergeTransitionPlans(revision requestedRevision: String?, _ plans: [NativeTransitionPlan]) -> Bool {
        guard matchesRevision(requestedRevision) else { return false }
        for plan in plans {
            transitionPlans.removeAll {
                $0.outgoingTrackId == plan.outgoingTrackId && $0.incomingTrackId == plan.incomingTrackId
            }
            transitionPlans.append(plan)
        }
        return true
    }

    func serverPlannedEdgesAhead(from currentIndex: Int) -> Int {
        guard currentIndex >= 0 else { return 0 }
        var planned = 0
        var index = currentIndex
        while index + 1 < tracks.count {
            guard
                let plan = transitionPlan(from: tracks[index].id, to: tracks[index + 1].id),
                !plan.isClientFallback
            else { break }
            planned += 1
            index += 1
        }
        return planned
    }

    func transitionPlan(from outgoingTrackId: String, to incomingTrackId: String) -> NativeTransitionPlan? {
        guard
            let outgoingIndex = tracks.firstIndex(where: { $0.id == outgoingTrackId }),
            tracks.firstIndex(where: { $0.id == incomingTrackId }) == outgoingIndex + 1
        else { return nil }
        return transitionPlans.first {
            $0.outgoingTrackId == outgoingTrackId && $0.incomingTrackId == incomingTrackId
        }
    }

    mutating func append(revision requestedRevision: String?, _ additions: [NativeTrack]) -> Bool {
        guard acceptsRevision(requestedRevision) else { return false }
        tracks.append(contentsOf: additions)
        return true
    }

    mutating func insert(revision requestedRevision: String?, at index: Int, _ track: NativeTrack) -> Int? {
        guard acceptsRevision(requestedRevision) else { return nil }
        let safeIndex = max(0, min(index, tracks.count))
        tracks.insert(track, at: safeIndex)
        transitionPlans.removeAll()
        return safeIndex
    }

    mutating func remove(revision requestedRevision: String?, at index: Int) -> Bool {
        guard acceptsRevision(requestedRevision), tracks.indices.contains(index) else { return false }
        tracks.remove(at: index)
        transitionPlans.removeAll()
        return true
    }

    mutating func reorder(revision requestedRevision: String?, from fromIndex: Int, to toIndex: Int) -> Bool {
        guard
            acceptsRevision(requestedRevision),
            tracks.indices.contains(fromIndex),
            tracks.indices.contains(toIndex)
        else { return false }
        let moved = tracks.remove(at: fromIndex)
        tracks.insert(moved, at: toIndex)
        transitionPlans.removeAll()
        return true
    }

    func clampPlaybackIndex(_ requestedIndex: Int) -> Int {
        guard !tracks.isEmpty else { return 0 }
        return max(0, min(requestedIndex, tracks.count - 1))
    }
}
