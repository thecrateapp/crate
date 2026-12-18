import Capacitor
import Foundation
import GoogleCast
import UIKit

/// The Cast SDK must be used from the main thread. Every entry point hops to main first
/// (`performOnMain`), so the plugin state and every GCK call live on one thread.
@objc(CrateCastPlugin)
class CrateCastPlugin: CAPPlugin, CAPBridgedPlugin {
    private static let protocolNamespace = "urn:x-cast:app.cratemusic.crate.v1"

    private struct PendingCastOperation {
        let call: CAPPluginCall
        let failureMessage: String
        let successMessage: String?
        let activatesSession: Bool
    }

    private var pendingRequestCall: CAPPluginCall?
    private var dialogHideObserver: NSObjectProtocol?
    private var observedSession: GCKCastSession?
    private var observedClient: GCKRemoteMediaClient?
    private var pendingOperations: [GCKRequestID: PendingCastOperation] = [:]
    private lazy var protocolChannel: GCKGenericChannel = {
        let channel = GCKGenericChannel(namespace: Self.protocolNamespace)
        channel.delegate = self
        return channel
    }()

    let identifier = "CrateCastPlugin"
    let jsName = "CrateCast"
    let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "getCapabilities", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "requestSession", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "play", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "pause", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "seek", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "setVolume", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "stop", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "getQueueSnapshot", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "queueInsert", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "queueRemove", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "queueReorder", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "queueSetRepeatMode", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "queueNext", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "queuePrevious", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "queueJumpTo", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "endSession", returnType: CAPPluginReturnPromise)
    ]

    /// Called from `AppDelegate.application(_:didFinishLaunchingWithOptions:)`, before
    /// any plugin loads, as the Cast SDK requires.
    static func configureSharedCastContext(bundle: Bundle = .main) {
        let criteria = GCKDiscoveryCriteria(
            applicationID: receiverApplicationID(bundle: bundle)
        )
        GCKCastContext.setSharedInstanceWith(GCKCastOptions(discoveryCriteria: criteria))
    }

    static var isSharedCastContextConfigured: Bool {
        GCKCastContext.isSharedInstanceInitialized()
    }

    static func receiverApplicationID(bundle: Bundle = .main) -> String {
        let configuredID = bundle.object(
            forInfoDictionaryKey: "CrateCastReceiverApplicationID"
        ) as? String
        guard let configuredID,
              configuredID.range(of: "^[A-Za-z0-9]{8}$", options: .regularExpression) != nil
        else {
            return kGCKDefaultMediaReceiverApplicationID
        }
        return configuredID
    }

    override func load() {
        super.load()
        performOnMain {
            let sessionManager = GCKCastContext.sharedInstance().sessionManager
            sessionManager.add(self)
            self.bindSession(sessionManager.currentCastSession)
        }
    }

    /// The session manager and the media client hold their listeners weakly, so a released
    /// plugin needs no removal from them. The channel is detached on main, where the SDK runs,
    /// whichever thread releases the plugin; the closure captures the session and the channel,
    /// never `self`.
    deinit {
        if let dialogHideObserver {
            NotificationCenter.default.removeObserver(dialogHideObserver)
        }
        guard let session = observedSession else { return }
        let channel = protocolChannel
        performOnMain { _ = session.remove(channel) }
    }

    @objc func getCapabilities(_ call: CAPPluginCall) {
        performOnMain {
            let context = GCKCastContext.sharedInstance()
            let session = context.sessionManager.currentCastSession
            let active = session != nil
            // The SDK discovers receivers only once the Cast dialog is opened, so
            // "no devices yet" must not disable the target that opens it.
            var payload: [String: Any] = [
                "platform": "native",
                "visible": true,
                "available": true,
                "devicesKnown": active || context.castState != .noDevicesAvailable,
                "activeSession": active,
                "targetName": session?.device.friendlyName as Any,
                "receiverApplicationId": Self.receiverApplicationID()
            ]
            if let session {
                self.bindSession(session)
                self.addSessionMetadata(to: &payload, from: session)
            }
            call.resolve(payload)
            // `playbackState` is not retained, so a listener attached after the session was
            // bound gets the current state here.
            if session != nil {
                self.publishPlaybackState()
            }
        }
    }

    @objc func requestSession(_ call: CAPPluginCall) {
        performOnMain {
            if let session = GCKCastContext.sharedInstance().sessionManager.currentCastSession {
                self.loadMedia(call, session: session)
                return
            }
            self.awaitSessionFromDialog(call) {
                GCKCastContext.sharedInstance().presentCastDialog()
            }
        }
    }

    /// `kGCKUICastDialogDidHideNotification`, for tests that cannot link the SDK.
    static var castDialogDidHideNotification: Notification.Name {
        .gckuiCastDialogDidHide
    }

    /// How long a dismissed dialog waits for the session the user may have picked to connect.
    static let dialogDismissGraceSeconds: TimeInterval = 1.5

    /// Holds `call` until the user picks a receiver in the dialog. Closing the dialog without one
    /// resolves it at once instead of after the 60 s timeout. The dialog also hides when a device
    /// is picked, so the call is resolved there only if no session is connecting a moment later;
    /// otherwise the session listener resolves it.
    func awaitSessionFromDialog(_ call: CAPPluginCall, present: () -> Void) {
        dispatchPrecondition(condition: .onQueue(.main))
        replacePendingCall(with: call)
        observeDialogHide()
        present()
        schedulePendingTimeout(call)
    }

    private func observeDialogHide() {
        guard dialogHideObserver == nil else { return }
        dialogHideObserver = NotificationCenter.default.addObserver(
            forName: Self.castDialogDidHideNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.castDialogDidHide()
        }
    }

    private func castDialogDidHide() {
        guard let call = pendingRequestCall else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.dialogDismissGraceSeconds) { [weak self, weak call] in
            guard let self, let call, self.pendingRequestCall === call else { return }
            guard Self.isSessionIdle(self.currentConnectionState()) else { return }
            self.resolvePending(false, "Cast session was not started.")
        }
    }

    private func currentConnectionState() -> GCKConnectionState {
        GCKCastContext.isSharedInstanceInitialized()
            ? GCKCastContext.sharedInstance().sessionManager.connectionState
            : .disconnected
    }

    static func isSessionIdle(_ state: GCKConnectionState) -> Bool {
        state == .disconnected
    }

    @objc func play(_ call: CAPPluginCall) {
        withClient(call) { client in
            self.track(client.play(), call: call, failureMessage: "Could not resume Cast playback.")
        }
    }

    @objc func pause(_ call: CAPPluginCall) {
        withClient(call) { client in
            self.track(client.pause(), call: call, failureMessage: "Could not pause Cast playback.")
        }
    }

    @objc func seek(_ call: CAPPluginCall) {
        let position = max(0, call.getDouble("currentTime", 0))
        withClient(call) { client in
            let options = GCKMediaSeekOptions()
            options.interval = position
            self.track(
                client.seek(with: options),
                call: call,
                failureMessage: "Could not seek Cast playback."
            )
        }
    }

    @objc func setVolume(_ call: CAPPluginCall) {
        let volume = Float(max(0, min(1, call.getDouble("volume", 1))))
        performOnMain {
            guard let session = GCKCastContext.sharedInstance().sessionManager.currentCastSession else {
                call.resolve(Self.result(false, "No active Cast media session."))
                return
            }
            self.track(
                session.setDeviceVolume(volume),
                call: call,
                failureMessage: "Could not set Cast volume."
            )
        }
    }

    @objc func stop(_ call: CAPPluginCall) {
        withClient(call) { client in
            self.track(client.stop(), call: call, failureMessage: "Could not stop Cast playback.")
        }
    }

    @objc func getQueueSnapshot(_ call: CAPPluginCall) {
        withClient(call) { client in
            guard let status = client.mediaStatus else {
                call.resolve(["available": false, "items": []])
                return
            }
            var items: [[String: Any]] = []
            for index in 0..<status.queueItemCount {
                guard let item = status.queueItem(at: index),
                      let stableID = self.stableItemID(item) else { continue }
                items.append(["stableId": stableID, "itemId": item.itemID])
            }
            call.resolve(["available": true, "items": items])
        }
    }

    @objc func queueInsert(_ call: CAPPluginCall) {
        guard let rawItems = call.getArray("items") else {
            resolveOnMain(call, Self.result(false, "Invalid Cast queue items."))
            return
        }
        let insertBefore = UInt(
            max(0, call.getInt("insertBefore", Int(kGCKMediaQueueInvalidItemID)))
        )
        withClient(call) { client in
            let items = self.buildQueueItems(rawItems)
            guard !items.isEmpty else {
                call.resolve(Self.result(false, "Invalid Cast queue items."))
                return
            }
            self.track(
                client.queueInsert(items, beforeItemWithID: insertBefore),
                call: call,
                failureMessage: "Could not insert Cast queue items."
            )
        }
    }

    @objc func queueRemove(_ call: CAPPluginCall) {
        guard let itemIDs = Self.queueItemIDs(call.getArray("itemIds")) else {
            resolveOnMain(call, Self.result(false, "Invalid Cast queue item IDs."))
            return
        }
        withClient(call) { client in
            self.track(
                client.queueRemoveItems(withIDs: itemIDs),
                call: call,
                failureMessage: "Could not remove Cast queue items."
            )
        }
    }

    @objc func queueReorder(_ call: CAPPluginCall) {
        guard let itemIDs = Self.queueItemIDs(call.getArray("itemIds")) else {
            resolveOnMain(call, Self.result(false, "Invalid Cast queue item IDs."))
            return
        }
        withClient(call) { client in
            self.track(
                client.queueReorderItems(
                    withIDs: itemIDs,
                    insertBeforeItemWithID: kGCKMediaQueueInvalidItemID
                ),
                call: call,
                failureMessage: "Could not reorder Cast queue items."
            )
        }
    }

    @objc func queueSetRepeatMode(_ call: CAPPluginCall) {
        let mode = Self.repeatMode(call.getString("repeatMode", "off"))
        withClient(call) { client in
            self.track(
                client.queueSetRepeatMode(mode),
                call: call,
                failureMessage: "Could not update Cast repeat mode."
            )
        }
    }

    @objc func queueNext(_ call: CAPPluginCall) {
        withClient(call) { client in
            self.track(client.queueNextItem(), call: call, failureMessage: "Could not skip Cast item.")
        }
    }

    @objc func queuePrevious(_ call: CAPPluginCall) {
        withClient(call) { client in
            self.track(
                client.queuePreviousItem(),
                call: call,
                failureMessage: "Could not return to the previous Cast item."
            )
        }
    }

    @objc func queueJumpTo(_ call: CAPPluginCall) {
        let index = max(0, call.getInt("index", 0))
        withClient(call) { client in
            guard let status = client.mediaStatus,
                  index < status.queueItemCount,
                  let item = status.queueItem(at: UInt(index)) else {
                call.resolve(Self.result(false, "Cast queue item is unavailable."))
                return
            }
            self.track(
                client.queueJumpToItem(withID: item.itemID),
                call: call,
                failureMessage: "Could not select Cast queue item."
            )
        }
    }

    @objc func endSession(_ call: CAPPluginCall) {
        let stopCasting = call.getBool("stopCasting", true)
        performOnMain {
            let sessionManager = GCKCastContext.sharedInstance().sessionManager
            guard sessionManager.currentCastSession != nil else {
                call.resolve(Self.result(true, nil))
                return
            }
            guard sessionManager.endSessionAndStopCasting(stopCasting) else {
                call.resolve(Self.result(false, "Could not end Cast session."))
                return
            }
            // Stop observing now so no `playbackState` claims an active session while the
            // SDK ends it; `sessionManager(_:didEnd:withError:)` emits `sessionChanged`.
            self.unbindSession()
            call.resolve(Self.result(true, nil))
        }
    }

    // MARK: - Pure helpers

    static func result(_ ok: Bool, _ message: String?) -> [String: Any] {
        var payload: [String: Any] = ["ok": ok]
        if let message {
            payload["message"] = message
        }
        return payload
    }

    /// Returns nil when the argument is missing or holds anything other than numbers.
    static func queueItemIDs(_ raw: [Any]?) -> [NSNumber]? {
        guard let raw else { return nil }
        let ids = raw.compactMap { $0 as? NSNumber }
        return ids.count == raw.count ? ids : nil
    }

    static func repeatMode(_ value: String) -> GCKMediaRepeatMode {
        switch value {
        case "all": return .all
        case "one": return .single
        default: return .off
        }
    }

    // MARK: - Threading

    private func resolveOnMain(_ call: CAPPluginCall, _ payload: [String: Any]) {
        performOnMain { call.resolve(payload) }
    }

    private func withClient(_ call: CAPPluginCall, _ body: @escaping (GCKRemoteMediaClient) -> Void) {
        performOnMain {
            let session = GCKCastContext.sharedInstance().sessionManager.currentCastSession
            guard let client = session?.remoteMediaClient else {
                call.resolve(Self.result(false, "No active Cast media session."))
                return
            }
            self.bindSession(session)
            body(client)
        }
    }

    // MARK: - Requests

    private func track(
        _ request: GCKRequest,
        call: CAPPluginCall,
        failureMessage: String,
        successMessage: String? = nil,
        activatesSession: Bool = false
    ) {
        dispatchPrecondition(condition: .onQueue(.main))
        pendingOperations[request.requestID] = PendingCastOperation(
            call: call,
            failureMessage: failureMessage,
            successMessage: successMessage,
            activatesSession: activatesSession
        )
        request.delegate = self
    }

    private func replacePendingCall(with call: CAPPluginCall) {
        resolvePending(false, "Another Cast request replaced this one.")
        pendingRequestCall = call
    }

    private func schedulePendingTimeout(_ call: CAPPluginCall) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 60.0) { [weak self, weak call] in
            guard let self, let call, self.pendingRequestCall === call else { return }
            self.resolvePending(false, "Cast session was not started.")
        }
    }

    private func loadPendingMedia(_ session: GCKSession) {
        guard let call = pendingRequestCall else { return }
        guard let castSession = session as? GCKCastSession else {
            resolvePending(false, "Cast receiver is not ready.")
            return
        }
        pendingRequestCall = nil
        stopObservingDialogHide()
        loadMedia(call, session: castSession)
    }

    private func resolvePending(_ ok: Bool, _ message: String) {
        pendingRequestCall?.resolve(Self.result(ok, message))
        pendingRequestCall = nil
        stopObservingDialogHide()
    }

    private func stopObservingDialogHide() {
        guard let dialogHideObserver else { return }
        NotificationCenter.default.removeObserver(dialogHideObserver)
        self.dialogHideObserver = nil
    }

    private func loadMedia(_ call: CAPPluginCall, session: GCKCastSession) {
        guard let client = session.remoteMediaClient else {
            call.resolve(Self.result(false, "Cast receiver is not ready."))
            return
        }
        bindSession(session)

        if let rawItems = call.getArray("items") {
            let queueItems = buildQueueItems(rawItems)
            guard !queueItems.isEmpty else {
                call.resolve(Self.result(false, "Cast queue is empty."))
                return
            }
            let startIndex = UInt(
                max(0, min(call.getInt("currentIndex", 0), queueItems.count - 1))
            )
            let customData: [String: Any] = [
                "crateCast": [
                    "protocolVersion": call.getInt("protocolVersion", 1),
                    "sessionId": call.getString("sessionId", ""),
                    "bootstrapUrl": call.getString("bootstrapUrl", "")
                ]
            ]
            let queueData = GCKMediaQueueDataBuilder(queueType: .generic)
            queueData.items = queueItems
            queueData.startIndex = startIndex
            queueData.repeatMode = Self.repeatMode(call.getString("repeatMode", "off"))
            let request = GCKMediaLoadRequestDataBuilder()
            request.queueData = queueData.build()
            request.autoplay = true
            request.startTime = max(0, call.getDouble("currentTime", 0))
            request.customData = customData
            track(
                client.loadMedia(with: request.build()),
                call: call,
                failureMessage: "Could not load Cast queue.",
                successMessage: "Casting started.",
                activatesSession: true
            )
            return
        }

        let payload: [String: Any] = [
            "streamUrl": call.getString("streamUrl", ""),
            "contentType": call.getString("contentType", "audio/mpeg"),
            "title": call.getString("title", "Crate"),
            "artist": call.getString("artist", ""),
            "album": call.getString("album", ""),
            "artworkUrl": call.getString("artworkUrl", ""),
            "metadataUrl": call.getString("metadataUrl", ""),
            "duration": call.getDouble("duration", 0)
        ]
        guard let mediaInformation = buildMediaInformation(payload) else {
            call.resolve(Self.result(false, "Invalid Cast stream URL."))
            return
        }

        let request = GCKMediaLoadRequestDataBuilder()
        request.mediaInformation = mediaInformation
        request.autoplay = true
        request.startTime = max(0, call.getDouble("currentTime", 0))
        track(
            client.loadMedia(with: request.build()),
            call: call,
            failureMessage: "Could not load Cast media.",
            successMessage: "Casting started.",
            activatesSession: true
        )
    }

    private func buildQueueItems(_ payload: [Any]) -> [GCKMediaQueueItem] {
        payload.compactMap { raw in
            guard let value = raw as? [String: Any],
                  let mediaInformation = buildMediaInformation(value) else { return nil }
            let builder = GCKMediaQueueItemBuilder()
            builder.mediaInformation = mediaInformation
            builder.autoplay = true
            builder.customData = value["customData"]
            return builder.build()
        }
    }

    private func buildMediaInformation(_ payload: [String: Any]) -> GCKMediaInformation? {
        guard let streamURL = payload["streamUrl"] as? String,
              !streamURL.isEmpty,
              let url = URL(string: streamURL) else { return nil }

        let metadata = GCKMediaMetadata(metadataType: .musicTrack)
        metadata.setString(payload["title"] as? String ?? "Crate", forKey: kGCKMetadataKeyTitle)
        metadata.setString(payload["artist"] as? String ?? "", forKey: kGCKMetadataKeyArtist)
        metadata.setString(payload["album"] as? String ?? "", forKey: kGCKMetadataKeyAlbumTitle)
        if let artwork = payload["artworkUrl"] as? String,
           let artworkUrl = URL(string: artwork) {
            metadata.addImage(GCKImage(url: artworkUrl, width: 512, height: 512))
        }

        let mediaInfoBuilder = GCKMediaInformationBuilder(contentURL: url)
        mediaInfoBuilder.contentType = payload["contentType"] as? String ?? "audio/mpeg"
        mediaInfoBuilder.streamType = .buffered
        mediaInfoBuilder.metadata = metadata
        let duration = (payload["duration"] as? NSNumber)?.doubleValue ?? 0
        if duration > 0 {
            mediaInfoBuilder.streamDuration = duration
        }
        if let customData = payload["customData"] as? [String: Any] {
            mediaInfoBuilder.customData = customData
        } else if let metadataUrl = payload["metadataUrl"] as? String,
                  !metadataUrl.isEmpty {
            mediaInfoBuilder.customData = ["metadataUrl": metadataUrl]
        }
        return mediaInfoBuilder.build()
    }

    // MARK: - Session observation

    private func bindSession(_ session: GCKCastSession?) {
        if observedSession === session { return }
        unbindSession()
        guard let session else { return }
        observedSession = session
        observedClient = session.remoteMediaClient
        observedClient?.add(self)
        _ = session.add(protocolChannel)
        publishPlaybackState()
    }

    private func unbindSession() {
        observedClient?.remove(self)
        if let observedSession {
            _ = observedSession.remove(protocolChannel)
        }
        observedClient = nil
        observedSession = nil
    }

    private func stableItemID(_ item: GCKMediaQueueItem) -> String? {
        let customData = item.mediaInformation.customData as? [String: Any]
            ?? item.customData as? [String: Any]
        let crateCast = customData?["crateCast"] as? [String: Any]
        return crateCast?["itemId"] as? String
    }

    private func addSessionMetadata(to payload: inout [String: Any], from session: GCKCastSession) {
        let customData = session.remoteMediaClient?
            .mediaStatus?
            .mediaInformation?
            .customData as? [String: Any]
        let crateCast = customData?["crateCast"] as? [String: Any]
        if let sessionID = crateCast?["sessionId"] as? String, !sessionID.isEmpty {
            payload["sessionId"] = sessionID
        }
        if let bootstrapURL = crateCast?["bootstrapUrl"] as? String, !bootstrapURL.isEmpty {
            payload["bootstrapUrl"] = bootstrapURL
        }
    }

    private func sessionPayload(_ session: GCKCastSession?) -> [String: Any] {
        guard let session else { return ["active": false] }
        var payload: [String: Any] = [
            "active": true,
            "targetName": session.device.friendlyName ?? "Cast device"
        ]
        addSessionMetadata(to: &payload, from: session)
        return payload
    }

    private func publishPlaybackState() {
        let status = observedClient?.mediaStatus
        let duration = max(0, status?.mediaInformation?.streamDuration ?? 0)
        let position = max(0, observedClient?.approximateStreamPosition() ?? 0)
        var payload: [String: Any] = [
            "active": observedSession != nil,
            "currentTime": min(position, duration > 0 ? duration : position),
            "duration": duration,
            "isBuffering": status?.playerState == .buffering
                || status?.playerState == .loading,
            "isPlaying": status?.playerState == .playing
        ]
        if let status {
            let index = status.queueIndex(forItemID: status.currentItemID)
            if index >= 0 { payload["currentIndex"] = index }
            payload["volume"] = max(0, min(1, status.volume))
        }
        emit("playbackState", payload)
    }
}

extension CrateCastPlugin: GCKSessionManagerListener {
    func sessionManager(_ sessionManager: GCKSessionManager, didStart session: GCKSession) {
        loadPendingMedia(session)
        let castSession = session as? GCKCastSession
        bindSession(castSession)
        emit("sessionChanged", sessionPayload(castSession))
    }

    func sessionManager(_ sessionManager: GCKSessionManager, didResume session: GCKSession) {
        loadPendingMedia(session)
        let castSession = session as? GCKCastSession
        bindSession(castSession)
        emit("sessionChanged", sessionPayload(castSession))
    }

    func sessionManager(_ sessionManager: GCKSessionManager, didEnd session: GCKSession, withError error: Error?) {
        resolvePending(false, "Cast session ended before playback started.")
        unbindSession()
        emit("sessionChanged", ["active": false])
    }

    func sessionManager(_ sessionManager: GCKSessionManager, didFailToStart session: GCKSession, withError error: Error) {
        resolvePending(false, "Could not start Cast session.")
    }

    func sessionManager(
        _ sessionManager: GCKSessionManager,
        didFailToResumeSession sessionID: String,
        withError error: Error?
    ) {
        resolvePending(false, "Could not resume Cast session.")
    }
}

extension CrateCastPlugin: GCKRequestDelegate {
    func requestDidComplete(_ request: GCKRequest) {
        guard let operation = pendingOperations.removeValue(forKey: request.requestID) else {
            return
        }
        var payload = Self.result(true, operation.successMessage)
        let session = GCKCastContext.sharedInstance().sessionManager.currentCastSession
        if let targetName = session?.device.friendlyName {
            payload["targetName"] = targetName
        }
        operation.call.resolve(payload)
        if operation.activatesSession {
            bindSession(session)
            emit("sessionChanged", sessionPayload(session))
            publishPlaybackState()
        }
    }

    func request(_ request: GCKRequest, didFailWithError error: GCKError) {
        guard let operation = pendingOperations.removeValue(forKey: request.requestID) else {
            return
        }
        operation.call.resolve(Self.result(false, operation.failureMessage))
    }

    func request(_ request: GCKRequest, didAbortWith reason: GCKRequestAbortReason) {
        guard let operation = pendingOperations.removeValue(forKey: request.requestID) else {
            return
        }
        operation.call.resolve(Self.result(false, operation.failureMessage))
    }
}

extension CrateCastPlugin: GCKRemoteMediaClientListener {
    func remoteMediaClient(_ client: GCKRemoteMediaClient, didUpdate mediaStatus: GCKMediaStatus?) {
        publishPlaybackState()
    }

    func remoteMediaClient(_ client: GCKRemoteMediaClient, didUpdate mediaMetadata: GCKMediaMetadata?) {
        publishPlaybackState()
    }

    func remoteMediaClientDidUpdateQueue(_ client: GCKRemoteMediaClient) {
        publishPlaybackState()
    }
}

extension CrateCastPlugin: GCKGenericChannelDelegate {
    func cast(_ channel: GCKGenericChannel, didReceiveTextMessage message: String, withNamespace protocolNamespace: String) {
        emit("protocolMessage", ["namespace": protocolNamespace, "message": message])
    }
}

