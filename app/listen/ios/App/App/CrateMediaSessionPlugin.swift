import AVFoundation
import AVKit
import Capacitor
import MediaPlayer
import UIKit

@objc(CrateMediaSessionPlugin)
class CrateMediaSessionPlugin: CAPPlugin, CAPBridgedPlugin {
    let identifier = "CrateMediaSessionPlugin"
    let jsName = "CrateMediaSession"
    let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "start", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "update", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "stop", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "cancelPendingResume", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "getOutputCapabilities", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "getCurrentRoute", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "presentRoutePicker", returnType: CAPPluginReturnPromise)
    ]

    private var remoteCommandTokens: [(MPRemoteCommand, Any)] = []
    private var artworkState = CrateMediaSessionArtworkState()
    private var cachedArtworkUrl: String?
    private var cachedArtwork: MPMediaItemArtwork?
    private var routePickerOverlay: UIView?
    private var routePickerDismissWorkItem: DispatchWorkItem?
    private var lastKnownIsPlaying = false
    private var interruptionState = CrateMediaSessionInterruptionState()
    private var activationState = CrateMediaSessionActivationState()

    var isAudioSessionActive: Bool { activationState.isActive }
    var isAudioSessionInterrupted: Bool { activationState.isInterrupted }

    override func load() {
        super.load()
        performOnMain {
            self.configureAudioSessionCategory()
            self.configureRemoteCommands()
        }
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleRouteChanged),
            name: AVAudioSession.routeChangeNotification,
            object: AVAudioSession.sharedInstance()
        )
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleAudioSessionInterruption(_:)),
            name: AVAudioSession.interruptionNotification,
            object: AVAudioSession.sharedInstance()
        )
    }

    deinit {
        NotificationCenter.default.removeObserver(self)
        for (command, token) in remoteCommandTokens {
            command.removeTarget(token)
        }
    }

    @objc func start(_ call: CAPPluginCall) {
        update(call)
    }

    @objc func update(_ call: CAPPluginCall) {
        performOnMain { self.applyUpdate(call) }
    }

    private func applyUpdate(_ call: CAPPluginCall) {
        let isPlaying = call.getBool("isPlaying", false)
        activateAudioSessionIfNeeded(isPlaying: isPlaying)
        disableIntervalCommands()

        let title = call.getString("title", "Crate")
        let artist = call.getString("artist", "")
        let album = call.getString("album", "")
        let artwork = call.getString("artwork", "")
        lastKnownIsPlaying = isPlaying
        let duration = max(0, call.getDouble("duration", 0))
        let position = max(0, min(call.getDouble("position", 0), duration > 0 ? duration : call.getDouble("position", 0)))

        var info: [String: Any] = [
            MPMediaItemPropertyTitle: title,
            MPMediaItemPropertyArtist: artist,
            MPMediaItemPropertyAlbumTitle: album,
            MPNowPlayingInfoPropertyElapsedPlaybackTime: position,
            MPNowPlayingInfoPropertyPlaybackRate: isPlaying ? 1.0 : 0.0
        ]

        if duration > 0 {
            info[MPMediaItemPropertyPlaybackDuration] = duration
        }

        if artwork == cachedArtworkUrl, let cachedArtwork {
            // update() is called roughly once per second while playing —
            // without this, we were re-downloading and re-decoding the same
            // album art over and over for the whole length of a track.
            artworkState.cancelPendingRequest()
            info[MPMediaItemPropertyArtwork] = cachedArtwork
            MPNowPlayingInfoCenter.default().nowPlayingInfo = info
        } else {
            MPNowPlayingInfoCenter.default().nowPlayingInfo = info
            loadArtwork(from: artwork)
        }
        call.resolve()
    }

    @objc func getOutputCapabilities(_ call: CAPPluginCall) {
        performOnMain { call.resolve([
            "platform": "ios",
            "canShowSystemOutputSwitcher": false,
            "canPresentRoutePicker": true,
            "canReportCurrentRoute": true,
            "routePickerKind": "ios-route-picker"
        ]) }
    }

    @objc func getCurrentRoute(_ call: CAPPluginCall) {
        performOnMain { call.resolve(["route": self.currentRoutePayload()]) }
    }

    @objc func presentRoutePicker(_ call: CAPPluginCall) {
        DispatchQueue.main.async { [weak self] in
            guard let self, let hostView = self.bridge?.viewController?.view else {
                call.resolve([
                    "shown": false,
                    "reason": "Could not open iOS route picker."
                ])
                return
            }

            self.dismissRoutePickerOverlay()

            let overlay = UIView(frame: hostView.bounds)
            overlay.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            overlay.backgroundColor = UIColor.black.withAlphaComponent(0.35)

            let panel = UIVisualEffectView(effect: UIBlurEffect(style: .systemChromeMaterialDark))
            panel.frame = CGRect(
                x: max(16, (hostView.bounds.width - 220) / 2),
                y: max(80, (hostView.bounds.height - 180) / 2),
                width: min(220, hostView.bounds.width - 32),
                height: 180
            )
            panel.autoresizingMask = [
                .flexibleLeftMargin,
                .flexibleRightMargin,
                .flexibleTopMargin,
                .flexibleBottomMargin
            ]
            panel.layer.cornerRadius = 18
            panel.layer.masksToBounds = true
            overlay.addSubview(panel)

            let title = UILabel(frame: CGRect(x: 16, y: 18, width: panel.bounds.width - 32, height: 24))
            title.autoresizingMask = [.flexibleWidth]
            title.text = "Choose output"
            title.textAlignment = .center
            title.textColor = .white
            title.font = .systemFont(ofSize: 16, weight: .semibold)
            panel.contentView.addSubview(title)

            let picker = AVRoutePickerView(frame: CGRect(x: (panel.bounds.width - 64) / 2, y: 58, width: 64, height: 64))
            picker.autoresizingMask = [.flexibleLeftMargin, .flexibleRightMargin]
            picker.prioritizesVideoDevices = false
            picker.tintColor = .white
            panel.contentView.addSubview(picker)

            let closeButton = UIButton(type: .system)
            closeButton.frame = CGRect(x: 16, y: 130, width: panel.bounds.width - 32, height: 34)
            closeButton.autoresizingMask = [.flexibleWidth]
            closeButton.setTitle("Close", for: .normal)
            closeButton.setTitleColor(.white, for: .normal)
            closeButton.addTarget(self, action: #selector(self.dismissRoutePickerOverlay), for: .touchUpInside)
            panel.contentView.addSubview(closeButton)

            hostView.addSubview(overlay)
            self.routePickerOverlay = overlay
            let dismissWorkItem = DispatchWorkItem { [weak self] in
                self?.dismissRoutePickerOverlay()
            }
            self.routePickerDismissWorkItem = dismissWorkItem
            DispatchQueue.main.asyncAfter(deadline: .now() + 15.0, execute: dismissWorkItem)
            call.resolve(["shown": true])
        }
    }

    @objc func stop(_ call: CAPPluginCall) {
        performOnMain {
            self.artworkState.stop()
            self.lastKnownIsPlaying = false
            self.interruptionState.stop()
            self.activationState.pausedByApp()
            MPNowPlayingInfoCenter.default().nowPlayingInfo = nil
            self.deactivateAudioSession()
            call.resolve()
        }
    }

    @objc func cancelPendingResume(_ call: CAPPluginCall) {
        performOnMain {
            self.interruptionState.pause()
            self.activationState.pausedByApp()
            self.lastKnownIsPlaying = false
            call.resolve()
        }
    }

    private func configureAudioSessionCategory() {
        do {
            try AVAudioSession.sharedInstance().setCategory(
                .playback,
                mode: .default,
                options: [.allowAirPlay, .allowBluetoothA2DP]
            )
        } catch {
            NSLog("CrateMediaSessionPlugin failed to set the AVAudioSession category: \(error.localizedDescription)")
        }
    }

    private func activateAudioSessionIfNeeded(isPlaying: Bool) {
        guard activationState.activate(forPlayback: isPlaying) else { return }
        setAudioSessionActive()
    }

    private func setAudioSessionActive() {
        do {
            try AVAudioSession.sharedInstance().setActive(true)
        } catch {
            activationState.activationFailed()
            NSLog("CrateMediaSessionPlugin failed to activate AVAudioSession: \(error.localizedDescription)")
        }
    }

    private func deactivateAudioSession() {
        guard activationState.deactivate() else { return }
        do {
            try AVAudioSession.sharedInstance().setActive(
                false,
                options: .notifyOthersOnDeactivation
            )
        } catch {
            activationState.deactivationFailed()
            NSLog("CrateMediaSessionPlugin failed to deactivate AVAudioSession: \(error.localizedDescription)")
        }
    }

    private func configureRemoteCommands() {
        let commandCenter = MPRemoteCommandCenter.shared()
        commandCenter.playCommand.isEnabled = true
        commandCenter.pauseCommand.isEnabled = true
        commandCenter.nextTrackCommand.isEnabled = true
        commandCenter.previousTrackCommand.isEnabled = true
        commandCenter.changePlaybackPositionCommand.isEnabled = true
        disableIntervalCommands(commandCenter)

        remoteCommandTokens.append((commandCenter.playCommand, commandCenter.playCommand.addTarget { [weak self] _ in
            self?.sendControl("play")
            return .success
        }))
        remoteCommandTokens.append((commandCenter.pauseCommand, commandCenter.pauseCommand.addTarget { [weak self] _ in
            self?.interruptionState.pause()
            self?.activationState.pausedByApp()
            self?.lastKnownIsPlaying = false
            self?.sendControl("pause")
            return .success
        }))
        remoteCommandTokens.append((commandCenter.nextTrackCommand, commandCenter.nextTrackCommand.addTarget { [weak self] _ in
            self?.sendControl("next")
            return .success
        }))
        remoteCommandTokens.append((commandCenter.previousTrackCommand, commandCenter.previousTrackCommand.addTarget { [weak self] _ in
            self?.sendControl("previous")
            return .success
        }))
        remoteCommandTokens.append((commandCenter.changePlaybackPositionCommand, commandCenter.changePlaybackPositionCommand.addTarget { [weak self] event in
            guard let event = event as? MPChangePlaybackPositionCommandEvent else { return .commandFailed }
            self?.sendControl("seekTo", position: event.positionTime)
            return .success
        }))
    }

    private func disableIntervalCommands(_ commandCenter: MPRemoteCommandCenter = .shared()) {
        commandCenter.skipForwardCommand.isEnabled = false
        commandCenter.skipBackwardCommand.isEnabled = false
        commandCenter.seekForwardCommand.isEnabled = false
        commandCenter.seekBackwardCommand.isEnabled = false
    }

    private func sendControl(
        _ control: String,
        position: Double? = nil,
        source: String? = nil
    ) {
        var payload: [String: Any] = ["control": control]
        if let position {
            payload["position"] = position
        }
        if let source {
            payload["source"] = source
        }
        emit("control", payload)
    }

    @objc private func handleRouteChanged() {
        performOnMain {
            self.dismissRoutePickerOverlay()
            self.emit("routeChanged", ["route": self.currentRoutePayload()])
        }
    }

    @objc private func handleAudioSessionInterruption(_ notification: Notification) {
        let userInfo = notification.userInfo
        performOnMain { self.applyInterruption(userInfo) }
    }

    private func applyInterruption(_ userInfo: [AnyHashable: Any]?) {
        // A phone call, Siri, or another app grabbing the audio session
        // stops our output without any route change and without ever
        // calling back into JS — without this, the lock screen (and JS's
        // own isPlaying state, which drives it) is left showing "playing"
        // indefinitely after the interruption ends.
        guard
            let info = userInfo,
            let typeValue = info[AVAudioSessionInterruptionTypeKey] as? UInt,
            let type = AVAudioSession.InterruptionType(rawValue: typeValue)
        else { return }

        switch type {
        case .began:
            // Capture our own state before we force a pause, since a
            // subsequent .ended callback can't tell the difference between
            // "we were playing and got interrupted" and "the user had
            // already paused before the interruption" — resuming in the
            // latter case would silently undo the user's own pause.
            interruptionState.begin(wasPlaying: lastKnownIsPlaying)
            activationState.interrupted(wasPlaying: lastKnownIsPlaying)
            sendControl("pause", source: "audio-interruption")
        case .ended:
            let optionsValue = info[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0
            let shouldResume = AVAudioSession.InterruptionOptions(rawValue: optionsValue).contains(.shouldResume)
            if interruptionState.end(systemAllowsResume: shouldResume) {
                if activationState.resumeAfterInterruption() {
                    setAudioSessionActive()
                }
                sendControl("play", source: "audio-interruption-resume")
            } else {
                activationState.interruptionEnded()
            }
        @unknown default:
            break
        }
    }

    @objc private func dismissRoutePickerOverlay() {
        routePickerDismissWorkItem?.cancel()
        routePickerDismissWorkItem = nil
        routePickerOverlay?.removeFromSuperview()
        routePickerOverlay = nil
    }

    private func currentRoutePayload() -> [String: Any] {
        let output = AVAudioSession.sharedInstance().currentRoute.outputs.first
        return [
            "id": output?.uid ?? "ios-system-output",
            "name": output?.portName ?? "System output",
            "type": routeType(output?.portType),
            "platform": "ios"
        ]
    }

    private func routeType(_ portType: AVAudioSession.Port?) -> String {
        guard let portType else { return "system" }
        switch portType {
        case .airPlay:
            return "airplay"
        case .bluetoothA2DP, .bluetoothLE, .bluetoothHFP:
            return "bluetooth"
        case .builtInReceiver, .builtInSpeaker:
            return "speaker"
        case .headphones, .lineOut:
            return "wired"
        case .carAudio:
            return "car"
        case .HDMI:
            return "hdmi"
        case .usbAudio:
            return "usb"
        default:
            return "system"
        }
    }

    private func loadArtwork(from artworkUrl: String) {
        guard let request = artworkState.beginRequest(for: artworkUrl) else { return }

        URLSession.shared.dataTask(with: request.url) { [weak self] data, _, _ in
            guard let self else { return }
            let decodedArtwork = data.flatMap {
                CrateArtworkDownsampler.decode(data: $0)
            }
            DispatchQueue.main.async {
                guard self.artworkState.complete(request), let decodedArtwork else { return }
                let image = UIImage(cgImage: decodedArtwork)
                let mediaArtwork = MPMediaItemArtwork(boundsSize: image.size) { _ in image }
                self.cachedArtworkUrl = artworkUrl
                self.cachedArtwork = mediaArtwork
                // Merge into whatever is *currently* published, not the
                // info snapshot captured when this download started —
                // update() fires roughly once per second, so a slow
                // download completing later would otherwise overwrite a
                // since-advanced position/playbackRate with stale values.
                // If nowPlayingInfo is nil, stop() cleared it in the
                // meantime; don't resurrect stale info over that.
                guard var nextInfo = MPNowPlayingInfoCenter.default().nowPlayingInfo else {
                    return
                }
                nextInfo[MPMediaItemPropertyArtwork] = mediaArtwork
                MPNowPlayingInfoCenter.default().nowPlayingInfo = nextInfo
            }
        }.resume()
    }
}
