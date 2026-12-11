import Foundation

/// Capacitor calls plugin methods on its serial "bridge" queue and system notifications
/// arrive on arbitrary threads. Plugins confine their state and UIKit/SDK work to main.
func performOnMain(_ body: @escaping () -> Void) {
    if Thread.isMainThread {
        body()
    } else {
        DispatchQueue.main.async(execute: body)
    }
}
