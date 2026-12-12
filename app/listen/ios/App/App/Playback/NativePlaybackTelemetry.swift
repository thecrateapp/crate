import Foundation

/// Events go straight to the sink while the WebView listens; otherwise they wait for
/// `drainEvents` in a bounded buffer.
@MainActor
final class NativePlaybackTelemetry {
    typealias EventSink = (String, [String: Any]) -> Void

    private struct BufferedEvent {
        let eventName: String
        let payload: [String: Any]
    }

    private let maxBufferedEvents: Int
    private var bufferedEvents: [BufferedEvent] = []
    private var eventSink: EventSink?

    init(maxBufferedEvents: Int) {
        self.maxBufferedEvents = max(1, maxBufferedEvents)
    }

    var hasEventSink: Bool { eventSink != nil }

    var bufferedEventCount: Int { bufferedEvents.count }

    var bufferedEventNames: [String] { bufferedEvents.map(\.eventName) }

    func setEventSink(_ sink: EventSink?) {
        eventSink = sink
    }

    func drain() -> [[String: Any]] {
        let events = bufferedEvents.map { ["event": $0.eventName, "payload": $0.payload] as [String: Any] }
        bufferedEvents.removeAll()
        return events
    }

    func emit(_ eventName: String, payload: [String: Any]) {
        if let eventSink {
            eventSink(eventName, payload)
            return
        }
        if eventName == "positionChanged" {
            bufferedEvents.removeAll { $0.eventName == "positionChanged" }
        }
        bufferedEvents.append(BufferedEvent(eventName: eventName, payload: payload))
        trim()
    }

    /// Without a WebView the buffer fills with play checkpoints. Dropping the oldest checkpoint
    /// first only loses listened seconds; dropping a trackChanged would merge two plays.
    private func trim() {
        while bufferedEvents.count > maxBufferedEvents {
            let checkpoint = bufferedEvents.firstIndex { $0.eventName == NativeDurableEventLog.playEventCheckpoint }
            bufferedEvents.remove(at: checkpoint ?? 0)
        }
    }
}
