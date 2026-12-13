import CryptoKit
import Foundation
import UIKit

/// Offline downloads that keep running while the app is suspended or not running.
///
/// One `URLSession` with a background configuration (a `default` one in tests) downloads each
/// key into a held file under `offline-media/.downloads`. `download` claims that file and moves
/// it to the path JS asked for, the staging path of `offline-native-assets.ts`, after checking it
/// with `OfflineAssetIntegrity`. Keys are stable across launches, so a download that finished
/// while JS was not running is claimed without touching the network.
///
/// It does not belong to the Capacitor plugin: a relaunch for background session events may
/// happen before the bridge registers plugins. All state lives on main and the session delivers
/// its delegate calls on the main queue.
@MainActor
final class OfflineDownloadManager: NSObject {
    nonisolated static let sessionIdentifier = "app.cratemusic.crate.offline-downloads"

    static let shared = OfflineDownloadManager(
        configuration: {
            let configuration = URLSessionConfiguration.background(withIdentifier: sessionIdentifier)
            configuration.sessionSendsLaunchEvents = true
            configuration.isDiscretionary = false
            configuration.httpMaximumConnectionsPerHost = 2
            // Listen has no mobile-data preference, and WebKit has no `navigator.connection`, so
            // `waitForOfflineTransferPermission` only gates on visibility and `onLine` on iOS,
            // the same as the `Filesystem.downloadFile` path: cellular and Low Data Mode stay
            // allowed for downloads the user asked for.
            configuration.allowsExpensiveNetworkAccess = true
            configuration.allowsConstrainedNetworkAccess = true
            return configuration
        }(),
        root: CrateOfflineIntegrityPlugin.dataRoot,
        store: .live
    )

    struct Delivery: Equatable {
        let path: String
        let size: Int64
    }

    typealias Completion = (Result<Delivery, OfflineDownloadFailure>) -> Void

    private struct Waiter {
        let path: String
        let completion: Completion
    }

    private let configuration: URLSessionConfiguration
    private let root: URL
    private let store: OfflineDownloadStore
    private let allowLoopbackHttp: Bool
    private let now: () -> Date
    private let notificationCenter: NotificationCenter
    private var protectedDataObserver: NSObjectProtocol?
    /// The store exists but is still locked (before the first unlock after a reboot): requests
    /// wait in `pending` until it can be read, so a completed key is never started again.
    private var storeProtected = false
    private var deferredLiveTasks: [URLSessionDownloadTask] = []
    private var session: URLSession?
    private var isReady = false
    private var pending: [() -> Void] = []
    private var records: [String: OfflineDownloadRecord] = [:]
    private var tasks: [String: URLSessionDownloadTask] = [:]
    private var finished: [Int: (key: String, outcome: OfflineDownloadMachine.Finish)] = [:]
    private var storeReadable = true
    private var cancelledTasks: Set<Int> = []
    private var waiters: [String: Waiter] = [:]
    private var backgroundCompletions: [() -> Void] = []

    init(
        configuration: URLSessionConfiguration,
        root: URL,
        store: OfflineDownloadStore,
        allowLoopbackHttp: Bool = NativeTrustedOrigin.allowsLoopbackHttp,
        now: @escaping () -> Date = Date.init,
        notificationCenter: NotificationCenter = .default
    ) {
        self.configuration = configuration
        self.root = root
        self.store = store
        self.allowLoopbackHttp = allowLoopbackHttp
        self.now = now
        self.notificationCenter = notificationCenter
        super.init()
    }

    var heldDirectory: URL {
        root.appendingPathComponent("offline-media/.downloads", isDirectory: true)
    }

    func heldFile(for key: String) -> URL {
        let digest = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
        return heldDirectory.appendingPathComponent("\(digest).part")
    }

    // MARK: - Lifecycle

    /// Recreates the session with its identifier, which reattaches the tasks that survived the
    /// process, and reconciles the store with them. Requests wait until that is done.
    func activate() {
        guard session == nil else { return }
        loadStore()
        let queue = OperationQueue.main
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: queue)
        self.session = session
        session.getAllTasks { tasks in
            let downloads = tasks.compactMap { $0 as? URLSessionDownloadTask }
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self.reconcile(downloads) }
            }
        }
    }

    /// `application(_:handleEventsForBackgroundURLSession:completionHandler:)`.
    func handleEvents(forBackgroundURLSession identifier: String, completionHandler: @escaping () -> Void) -> Bool {
        guard identifier == configuration.identifier else { return false }
        backgroundCompletions.append(completionHandler)
        activate()
        return true
    }

    /// A protected store waits for `protectedDataDidBecomeAvailable`; a corrupt one is moved
    /// aside and the manager starts empty (its held files go with the orphan cleanup). Records
    /// changed in memory meanwhile win over the ones read.
    private func loadStore() {
        switch store.load() {
        case .records(let loaded):
            records = loaded.merging(records) { _, inMemory in inMemory }
            storeProtected = false
            storeReadable = true
        case .protected:
            storeProtected = true
            storeReadable = false
            observeProtectedData()
        case .corrupt:
            store.quarantine()
            storeProtected = false
            storeReadable = true
        }
    }

    private func observeProtectedData() {
        guard protectedDataObserver == nil else { return }
        protectedDataObserver = notificationCenter.addObserver(
            forName: UIApplication.protectedDataDidBecomeAvailableNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.protectedDataBecameAvailable() }
        }
    }

    private func protectedDataBecameAvailable() {
        guard storeProtected else { return }
        loadStore()
        guard !storeProtected else { return }
        if let protectedDataObserver {
            notificationCenter.removeObserver(protectedDataObserver)
            self.protectedDataObserver = nil
        }
        guard session != nil, !isReady else { return }
        let live = deferredLiveTasks
        deferredLiveTasks = []
        reconcile(live)
    }

    private func reconcile(_ live: [URLSessionDownloadTask]) {
        guard !storeProtected else {
            deferredLiveTasks = live
            for task in live where task.state == .running || task.state == .suspended {
                if let descriptor = OfflineDownloadDescriptor.decode(task.taskDescription), tasks[descriptor.key] == nil {
                    tasks[descriptor.key] = task
                }
            }
            return
        }
        var descriptors: [OfflineDownloadDescriptor] = []
        for task in live where task.state == .running || task.state == .suspended {
            guard let descriptor = OfflineDownloadDescriptor.decode(task.taskDescription) else {
                task.cancel()
                continue
            }
            if tasks[descriptor.key] == nil { tasks[descriptor.key] = task }
            descriptors.append(descriptor)
        }
        let tracked = tasks.map { key, task in
            OfflineDownloadDescriptor.decode(task.taskDescription)
                ?? OfflineDownloadDescriptor(key: key, expectedBytes: records[key]?.expectedBytes ?? 0)
        }
        let live = OfflineDownloadMachine.liveTasks(session: descriptors, tracked: tracked)
        let result = OfflineDownloadMachine.reconcile(records, liveTasks: live, now: now())
        records = result.records
        if storeReadable {
            result.expired.forEach { try? FileManager.default.removeItem(at: heldFile(for: $0)) }
            removeOrphanedHeldFiles()
        }
        save()
        isReady = true
        let queued = pending
        pending = []
        queued.forEach { $0() }
    }

    private func whenReady(_ body: @escaping () -> Void) {
        activate()
        if isReady { body() } else { pending.append(body) }
    }

    private func removeOrphanedHeldFiles() {
        let held = finished.values.compactMap { entry -> String? in
            if case .hold = entry.outcome { return entry.key }
            return nil
        }
        let kept = Set(OfflineDownloadMachine.heldKeys(records, pendingHolds: held).map { heldFile(for: $0).lastPathComponent })
        let files = (try? FileManager.default.contentsOfDirectory(at: heldDirectory, includingPropertiesForKeys: nil)) ?? []
        for file in files where !kept.contains(file.lastPathComponent) {
            try? FileManager.default.removeItem(at: file)
        }
    }

    // MARK: - Requests

    /// Starts every key that is neither in flight nor held.
    func enqueue(_ requests: [OfflineDownloadRequest]) {
        whenReady {
            for request in requests {
                switch self.claim(request.key) {
                case .start: self.start(request, attempts: 0)
                case .attach, .deliver: break
                }
            }
            self.save()
        }
    }

    /// Delivers `request.key` to `path` (relative to the data root) once it is downloaded and
    /// valid: from the held file, from the task in flight, or from a new task.
    func download(_ request: OfflineDownloadRequest, to path: String, completion: @escaping Completion) {
        guard isDeliverable(path) else {
            completion(.failure(.invalidRequest))
            return
        }
        whenReady {
            if let previous = self.waiters.removeValue(forKey: request.key) {
                previous.completion(.failure(.superseded))
            }
            self.waiters[request.key] = Waiter(path: path, completion: completion)
            switch self.claim(request.key) {
            case .deliver: self.deliver(request.key)
            case .attach: break
            case .start: self.start(request, attempts: 0)
            }
            self.save()
        }
    }

    /// Stops waiting for `key` without cancelling its task: the result stays held for the next
    /// `download` of the same key. JS detaches a transfer that cannot finish now (offline).
    func detach(_ key: String) {
        whenReady { self.waiters[key] = nil }
    }

    /// Cancels `keys`, or every download when nil: tasks stop, held files go and waiters fail.
    func cancel(_ keys: [String]?, completion: @escaping (Int) -> Void = { _ in }) {
        whenReady {
            let targets = Set(keys ?? Array(Set(self.records.keys).union(self.tasks.keys).union(self.waiters.keys)))
            for key in targets {
                if let task = self.tasks.removeValue(forKey: key) {
                    self.cancelledTasks.insert(task.taskIdentifier)
                    task.cancel()
                }
                self.records[key] = nil
                try? FileManager.default.removeItem(at: self.heldFile(for: key))
                self.waiters.removeValue(forKey: key)?.completion(.failure(.cancelled))
            }
            self.save()
            completion(targets.count)
        }
    }

    /// The reconciled records, for JS to see what finished or failed while it was not running.
    func snapshot(_ completion: @escaping ([OfflineDownloadRecord]) -> Void) {
        whenReady { completion(self.records.values.sorted { $0.key < $1.key }) }
    }

    private func claim(_ key: String) -> OfflineDownloadMachine.Claim {
        OfflineDownloadMachine.claim(
            records[key],
            hasLiveTask: tasks[key] != nil,
            heldFileExists: FileManager.default.fileExists(atPath: heldFile(for: key).path)
        )
    }

    private func isDeliverable(_ path: String) -> Bool {
        guard !path.isEmpty, !path.hasPrefix("/") else { return false }
        let url = root.appendingPathComponent(path)
        return OfflineAssetIntegrity.isContained(url, in: root)
            && !OfflineAssetIntegrity.isContained(url, in: heldDirectory)
    }

    private func start(_ request: OfflineDownloadRequest, attempts: Int) {
        guard let session else { return }
        let task = session.downloadTask(with: request.urlRequest)
        launch(task, descriptor: request.descriptor, attempts: attempts)
    }

    private func launch(_ task: URLSessionDownloadTask, descriptor: OfflineDownloadDescriptor, attempts: Int) {
        task.taskDescription = descriptor.encoded
        if let previous = tasks[descriptor.key], previous !== task {
            cancelledTasks.insert(previous.taskIdentifier)
            previous.cancel()
        }
        try? FileManager.default.removeItem(at: heldFile(for: descriptor.key))
        tasks[descriptor.key] = task
        records[descriptor.key] = OfflineDownloadRecord(
            key: descriptor.key,
            state: .running,
            expectedBytes: descriptor.expectedBytes,
            attempts: attempts,
            updatedAt: now()
        )
        task.resume()
    }

    // MARK: - Results

    /// Runs inside `didFinishDownloadingTo`: the system deletes `location` when it returns.
    private func finishDownload(_ task: URLSessionDownloadTask, at location: URL) {
        guard !cancelledTasks.contains(task.taskIdentifier),
              let descriptor = OfflineDownloadDescriptor.decode(task.taskDescription),
              owns(task, key: descriptor.key) else {
            return
        }
        let size = ((try? FileManager.default.attributesOfItem(atPath: location.path))?[.size] as? NSNumber)?.int64Value ?? 0
        let status = (task.response as? HTTPURLResponse)?.statusCode
        var outcome = OfflineDownloadMachine.finish(
            status: status,
            size: size,
            expectedBytes: descriptor.expectedBytes,
            relaunched: (records[descriptor.key]?.attempts ?? 0) > 0
        )
        if case .hold = outcome {
            let held = heldFile(for: descriptor.key)
            do {
                try FileManager.default.createDirectory(at: heldDirectory, withIntermediateDirectories: true)
                try? OfflineAssetIntegrity.excludeFromBackup(url: heldDirectory)
                try? FileManager.default.removeItem(at: held)
                try FileManager.default.moveItem(at: location, to: held)
            } catch {
                outcome = .fail(.storage)
            }
        }
        if case .fail = outcome, let status { records[descriptor.key]?.status = status }
        finished[task.taskIdentifier] = (descriptor.key, outcome)
    }

    private func completeTask(_ task: URLSessionTask, error: Error?) {
        let outcome = finished.removeValue(forKey: task.taskIdentifier)?.outcome
        if cancelledTasks.remove(task.taskIdentifier) != nil { return }
        guard let task = task as? URLSessionDownloadTask,
              let descriptor = OfflineDownloadDescriptor.decode(task.taskDescription),
              owns(task, key: descriptor.key) else { return }
        let key = descriptor.key
        tasks[key] = nil
        var record = records[key] ?? OfflineDownloadRecord(
            key: key, state: .running, expectedBytes: descriptor.expectedBytes, attempts: 0, updatedAt: now()
        )
        record.updatedAt = now()
        switch outcome {
        case .hold(let size)?:
            record.state = .completed
            record.size = size
            record.failure = nil
        case .fail(let failure)?:
            record.state = .failed
            record.failure = failure
        case nil:
            let nsError = (error as NSError?) ?? NSError(domain: NSURLErrorDomain, code: NSURLErrorUnknown)
            let resumeData = nsError.userInfo[NSURLSessionDownloadTaskResumeData] as? Data
            let decision = OfflineDownloadMachine.retry(
                errorCode: nsError.code,
                hasResumeData: resumeData != nil,
                cancelledBySystem: nsError.userInfo[NSURLErrorBackgroundTaskCancelledReasonKey] != nil,
                attempts: record.attempts + 1
            )
            switch decision {
            case .resume:
                if let resumeData, let session {
                    launch(session.downloadTask(withResumeData: resumeData), descriptor: descriptor, attempts: record.attempts + 1)
                    save()
                    return
                }
                record.state = .failed
                record.failure = .network
            case .restart:
                if let original = task.originalRequest, let session {
                    launch(session.downloadTask(with: original), descriptor: descriptor, attempts: record.attempts + 1)
                    save()
                    return
                }
                record.state = .failed
                record.failure = .network
            case .fail(let failure):
                record.state = .failed
                record.failure = failure
            }
        }
        records[key] = record
        if record.state == .completed {
            deliver(key)
        } else {
            waiters.removeValue(forKey: key)?.completion(.failure(record.failure ?? .network))
        }
        save()
    }

    /// A task belongs to its key while it is the tracked one, or while nothing is tracked yet
    /// (an event that arrives before the launch reconciliation).
    private func owns(_ task: URLSessionTask, key: String) -> Bool {
        guard let tracked = tasks[key] else { return true }
        return tracked === task || tracked.taskIdentifier == task.taskIdentifier
    }

    /// Moves the held file of `key` to its waiter's path and checks it there. A failure removes
    /// the file: no partial or invalid asset is left at the path JS reads.
    private func deliver(_ key: String) {
        guard let waiter = waiters.removeValue(forKey: key), let record = records[key] else { return }
        let held = heldFile(for: key)
        let destination = root.appendingPathComponent(waiter.path)
        records[key] = nil
        do {
            try FileManager.default.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? FileManager.default.removeItem(at: destination)
            try FileManager.default.moveItem(at: held, to: destination)
        } catch {
            try? FileManager.default.removeItem(at: held)
            try? FileManager.default.removeItem(at: destination)
            save()
            waiter.completion(.failure(.storage))
            return
        }
        let size = ((try? FileManager.default.attributesOfItem(atPath: destination.path))?[.size] as? NSNumber)?.int64Value ?? 0
        guard OfflineAssetIntegrity.isValid(size: size, expected: record.expectedBytes) else {
            try? FileManager.default.removeItem(at: destination)
            save()
            waiter.completion(.failure(.integrity))
            return
        }
        try? OfflineAssetIntegrity.excludeFromBackup(url: destination)
        save()
        waiter.completion(.success(Delivery(path: waiter.path, size: size)))
    }

    /// The task tracked for `key`, for tests that drive the delegate directly.
    func trackedTask(for key: String) -> URLSessionDownloadTask? {
        tasks[key]
    }

    /// An unreadable store is never overwritten: its records may still name held files.
    private func save() {
        guard storeReadable else { return }
        store.save(records)
    }

    /// Tests end their default session here; the background one lives as long as the app.
    func invalidate() {
        session?.invalidateAndCancel()
    }

    private func finishBackgroundEvents() {
        let completions = backgroundCompletions
        backgroundCompletions = []
        completions.forEach { $0() }
    }
}

extension OfflineDownloadManager: URLSessionDownloadDelegate {
    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        MainActor.assumeIsolated { finishDownload(downloadTask, at: location) }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        MainActor.assumeIsolated { completeTask(task, error: error) }
    }

    /// Only default sessions call this. Background sessions follow redirects themselves and this
    /// is never called for them (`NSURLSession.h`).
    nonisolated func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        guard let original = task.originalRequest else {
            completionHandler(nil)
            return
        }
        let allowLoopbackHttp = MainActor.assumeIsolated { self.allowLoopbackHttp }
        completionHandler(NativeTrustedOrigin.redirect(request, from: original, allowLoopbackHttp: allowLoopbackHttp))
    }

    nonisolated func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        DispatchQueue.main.async {
            MainActor.assumeIsolated { self.finishBackgroundEvents() }
        }
    }
}
