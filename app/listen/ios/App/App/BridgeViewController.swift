import Capacitor
import UIKit
import WebKit

class BridgeViewController: CAPBridgeViewController, UIGestureRecognizerDelegate {
    /// Minimum horizontal travel or speed for an edge swipe to count as "back".
    private static let backSwipeMinimumDistance: CGFloat = 60
    private static let backSwipeMinimumVelocity: CGFloat = 500

    override func capacitorDidLoad() {
        super.capacitorDidLoad()
        bridge?.registerPluginInstance(CrateCastPlugin())
        bridge?.registerPluginInstance(CrateSocialSharePlugin())
        bridge?.registerPluginInstance(CrateSecureSessionPlugin())
        bridge?.registerPluginInstance(CrateOfflineIntegrityPlugin())
        bridge?.registerPluginInstance(CrateOfflineDownloadsPlugin())
        bridge?.registerPluginInstance(CrateNativePlaybackPlugin())
        installBackSwipe()
    }

    /// Back swipe from the left edge, routed through the web app.
    ///
    /// WebKit's own gesture (`allowsBackForwardNavigationGestures`) is not used:
    /// it completes the history traversal natively, and the resulting
    /// `popstate` cannot be cancelled, so the open player or its sheets could not
    /// close first, and the page would slide back over a snapshot of the previous
    /// entry. Instead the swipe dispatches the same request as Android's back
    /// button; the web app decides whether it closes an overlay, goes back in its
    /// own history or does nothing.
    private func installBackSwipe() {
        guard let webView = webView else { return }
        webView.allowsBackForwardNavigationGestures = false
        let swipe = UIScreenEdgePanGestureRecognizer(
            target: self,
            action: #selector(handleBackSwipe(_:))
        )
        swipe.edges = .left
        swipe.delegate = self
        webView.addGestureRecognizer(swipe)
    }

    @objc private func handleBackSwipe(_ recognizer: UIScreenEdgePanGestureRecognizer) {
        guard recognizer.state == .ended, let webView = webView else { return }
        let distance = recognizer.translation(in: webView).x
        let velocity = recognizer.velocity(in: webView).x
        guard distance >= Self.backSwipeMinimumDistance
            || velocity >= Self.backSwipeMinimumVelocity else { return }
        let canGoBack = webView.canGoBack ? "true" : "false"
        webView.evaluateJavaScript(
            "window.dispatchEvent(new CustomEvent('crate:native-back-gesture', "
                + "{ detail: { canGoBack: \(canGoBack) } }))"
        )
    }

    func gestureRecognizer(
        _ gestureRecognizer: UIGestureRecognizer,
        shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer
    ) -> Bool {
        true
    }
}
