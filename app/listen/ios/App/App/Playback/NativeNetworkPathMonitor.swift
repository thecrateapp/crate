import Foundation
import Network

@MainActor
protocol NativeNetworkPathMonitoring: AnyObject {
    var onPathChange: ((Bool) -> Void)? { get set }
    var isSatisfied: Bool { get }
    func start()
    func stop()
}

/// Reports on the main actor whether a network path is available, so the coordinator can
/// re-prepare a deck as soon as the network comes back.
@MainActor
final class NativeNetworkPathMonitor: NativeNetworkPathMonitoring {
    var onPathChange: ((Bool) -> Void)?
    private(set) var isSatisfied = true
    private var monitor: NWPathMonitor?
    private let queue = DispatchQueue(label: "app.cratemusic.crate.network-path")

    func start() {
        guard monitor == nil else { return }
        let monitor = NWPathMonitor()
        monitor.pathUpdateHandler = { [weak self] path in
            let satisfied = path.status == .satisfied
            enqueueOnMainActor { self?.update(satisfied) }
        }
        monitor.start(queue: queue)
        self.monitor = monitor
    }

    func stop() {
        monitor?.cancel()
        monitor = nil
    }

    private func update(_ satisfied: Bool) {
        guard monitor != nil, satisfied != isSatisfied else { return }
        isSatisfied = satisfied
        onPathChange?(satisfied)
    }
}
