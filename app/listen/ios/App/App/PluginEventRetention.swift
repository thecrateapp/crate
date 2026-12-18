import Capacitor

/// Capacitor keeps every event emitted with `retainUntilConsumed` in an unbounded list while
/// no listener is attached and replays all of them to the first one. Only low-frequency state
/// that JS cannot read on demand is retained. Commands are never replayed: a stale lock-screen
/// "play" or interruption resume must not start playback later.
enum PluginEventRetention {
    static func retains(_ event: String) -> Bool {
        switch event {
        case "sessionChanged":
            return true
        default:
            return false
        }
    }
}

extension CAPPlugin {
    func emit(_ event: String, _ data: [String: Any]) {
        notifyListeners(event, data: data, retainUntilConsumed: PluginEventRetention.retains(event))
    }
}
