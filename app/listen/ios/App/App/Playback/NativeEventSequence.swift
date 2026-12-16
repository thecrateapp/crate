import Foundation

/// Process-wide event sequence, so events replayed from the durable log stay older than
/// anything this process emits.
@MainActor
final class NativeEventSequence {
    private static var value: Int64 = 0

    func next() -> Int64 {
        Self.value += 1
        return Self.value
    }

    static func advanceTo(_ floor: Int64) {
        value = max(value, floor)
    }

    static var current: Int64 { value }
}
