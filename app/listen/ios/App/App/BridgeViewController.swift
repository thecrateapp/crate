import Capacitor

class BridgeViewController: CAPBridgeViewController {
    override func capacitorDidLoad() {
        super.capacitorDidLoad()
        bridge?.registerPluginInstance(CrateCastPlugin())
        bridge?.registerPluginInstance(CrateSocialSharePlugin())
        bridge?.registerPluginInstance(CrateSecureSessionPlugin())
        bridge?.registerPluginInstance(CrateOfflineIntegrityPlugin())
        bridge?.registerPluginInstance(CrateOfflineDownloadsPlugin())
        bridge?.registerPluginInstance(CrateNativePlaybackPlugin())
    }
}
