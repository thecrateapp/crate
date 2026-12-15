import XCTest
@testable import App

/// The download manager against the loopback server, through an injected `default` session:
/// the delegate logic is the same one the background session runs.
///
/// TEST_GAP: a real background session (the transfer while the app is suspended or killed, the
/// relaunch through `handleEventsForBackgroundURLSession` and `getAllTasks` returning the tasks
/// that outlived the process) does not run reliably under XCTest. It is checked manually in the
/// simulator (plan, phase 7) and on a device (D-11). Background sessions also follow redirects
/// without calling the delegate; the offline stream route answers without redirecting.
@MainActor
final class OfflineDownloadManagerTests: XCTestCase {
    private var directory: URL!
    private var www: URL!
    private var root: URL!
    private var server: SpikeHTTPServer!
    private var managers: [OfflineDownloadManager] = []
    private var payload = Data()

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("OfflineDownloadManagerTests-\(UUID().uuidString)", isDirectory: true)
        www = directory.appendingPathComponent("www", isDirectory: true)
        root = directory.appendingPathComponent("Documents", isDirectory: true)
        try FileManager.default.createDirectory(at: www, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        payload = Data((0..<(2 * 1024 * 1024)).map { UInt8(truncatingIfNeeded: $0 &* 31 &+ 7) })
        try payload.write(to: www.appendingPathComponent("a.bin"))
        server = try SpikeHTTPServer(root: www)
        try await server.start()
    }

    override func tearDown() async throws {
        managers.forEach { $0.invalidate() }
        server?.stop()
        try? FileManager.default.removeItem(at: directory)
    }

    private var storeURL: URL { directory.appendingPathComponent("store.json") }

    private func makeManager() -> OfflineDownloadManager {
        let manager = OfflineDownloadManager(
            configuration: .ephemeral,
            root: root,
            store: OfflineDownloadStore(url: storeURL),
            allowLoopbackHttp: true
        )
        managers.append(manager)
        return manager
    }

    private func request(
        _ key: String = "profile|a",
        file: String = "a.bin",
        expected: Int64? = nil,
        authorized: Bool = true,
        on server: SpikeHTTPServer? = nil
    ) -> OfflineDownloadRequest {
        OfflineDownloadRequest(
            key: key,
            url: "http://127.0.0.1:\((server ?? self.server).port)/\(file)",
            headers: authorized ? ["Authorization": SpikeHTTPServer.authorization] : [:],
            expectedBytes: expected ?? Int64(payload.count),
            allowLoopbackHttp: true
        )!
    }

    private func download(
        _ manager: OfflineDownloadManager,
        _ request: OfflineDownloadRequest,
        to path: String = "offline-media/profile/.a.v1.part.bin"
    ) async -> Result<OfflineDownloadManager.Delivery, OfflineDownloadFailure> {
        await withCheckedContinuation { continuation in
            manager.download(request, to: path) { continuation.resume(returning: $0) }
        }
    }

    private func records(_ manager: OfflineDownloadManager) async -> [OfflineDownloadRecord] {
        await withCheckedContinuation { continuation in
            manager.snapshot { continuation.resume(returning: $0) }
        }
    }

    private func waitForState(_ manager: OfflineDownloadManager, _ key: String, _ state: OfflineDownloadRecord.State) async throws {
        for _ in 0..<200 {
            if await records(manager).first(where: { $0.key == key })?.state == state { return }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTFail("\(key) never reached \(state)")
    }

    private func file(_ path: String) -> URL { root.appendingPathComponent(path) }

    private func heldFiles(_ manager: OfflineDownloadManager) -> [String] {
        (try? FileManager.default.contentsOfDirectory(atPath: manager.heldDirectory.path)) ?? []
    }

    private func assertNothingLeft(_ manager: OfflineDownloadManager, at path: String, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertFalse(FileManager.default.fileExists(atPath: self.file(path).path), "partial at \(path)", file: file, line: line)
        XCTAssertEqual(heldFiles(manager), [], "held partials", file: file, line: line)
    }

    // MARK: - Delivery

    func testADownloadLandsAtThePathValidAndExcludedFromBackup() async throws {
        let manager = makeManager()
        let path = "offline-media/profile/.a.v1.part.bin"

        let result = await download(manager, request(), to: path)

        XCTAssertEqual(result, .success(.init(path: path, size: Int64(payload.count))))
        XCTAssertEqual(try Data(contentsOf: file(path)), payload)
        XCTAssertEqual(try file(path).resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
        XCTAssertEqual(heldFiles(manager), [])
        let remaining = await records(manager)
        XCTAssertEqual(remaining, [])
        XCTAssertEqual(server.requests.map(\.authorized), [true])
    }

    func testASizeMismatchIsAnIntegrityFailureWithoutAFile() async {
        let manager = makeManager()

        let result = await download(manager, request(expected: Int64(payload.count) + 1))

        XCTAssertEqual(result, .failure(.integrity))
        assertNothingLeft(manager, at: "offline-media/profile/.a.v1.part.bin")
    }

    func testErrorResponsesAreTypedFailuresAndLeaveNoFile() async {
        let manager = makeManager()

        let unauthorized = await download(manager, request("k401", authorized: false))
        let missing = await download(manager, request("k404", file: "missing.bin"))

        XCTAssertEqual(unauthorized, .failure(.unauthorized))
        XCTAssertEqual(missing, .failure(.notFound))
        assertNothingLeft(manager, at: "offline-media/profile/.a.v1.part.bin")
        let failures = await records(manager).map { "\($0.key):\($0.failure?.rawValue ?? "")" }
        XCTAssertEqual(failures, ["k401:unauthorized", "k404:not_found"])
    }

    func testAPathOutsideTheDataRootOrInTheHeldDirectoryIsRejected() async {
        let manager = makeManager()

        let escaping = await download(manager, request(), to: "../outside.bin")
        let absolute = await download(manager, request(), to: "/tmp/outside.bin")
        let held = await download(manager, request(), to: "offline-media/.downloads/x.part")

        XCTAssertEqual(escaping, .failure(.invalidRequest))
        XCTAssertEqual(absolute, .failure(.invalidRequest))
        XCTAssertEqual(held, .failure(.invalidRequest))
        XCTAssertEqual(server.requests.count, 0)
    }

    // MARK: - Redirects

    // TEST_GAP: the redirect tests run the delegate on a `default` session. A background session
    // follows redirects without calling `willPerformHTTPRedirection`, and the offline stream
    // route does not redirect today; a redirecting route would need a device check first.
    func testASameOriginRedirectKeepsTheAuthorization() async {
        server.redirect("r.bin", to: "/a.bin", status: "307 Temporary Redirect")
        let manager = makeManager()

        let result = await download(manager, request(file: "r.bin"))

        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v1.part.bin", size: Int64(payload.count))))
        XCTAssertEqual(server.requests.map(\.path), ["r.bin", "a.bin"])
        XCTAssertEqual(server.requests.last?.authorized, true)
    }

    func testACrossOriginRedirectDropsTheAuthorization() async throws {
        let other = try SpikeHTTPServer(root: www)
        try await other.start()
        defer { other.stop() }
        server.redirect("r.bin", to: "http://127.0.0.1:\(other.port)/a.bin", status: "307 Temporary Redirect")
        let manager = makeManager()

        let result = await download(manager, request(file: "r.bin"))

        XCTAssertEqual(result, .failure(.unauthorized))
        XCTAssertEqual(other.requests.map(\.authorized), [false])
        assertNothingLeft(manager, at: "offline-media/profile/.a.v1.part.bin")
    }

    // MARK: - Resume and reconciliation

    func testADroppedConnectionResumesFromTheReceivedBytes() async {
        server.setHeaders("a.bin", ["ETag": "\"a-v1\"", "Last-Modified": "Sat, 12 Dec 2026 10:00:00 GMT"])
        server.setBehavior("a.bin", .truncateOnce(bytes: 512 * 1024))
        let manager = makeManager()

        let result = await download(manager, request())

        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v1.part.bin", size: Int64(payload.count))))
        XCTAssertEqual(try? Data(contentsOf: file("offline-media/profile/.a.v1.part.bin")), payload)
        XCTAssertEqual(server.requests.count, 2)
        XCTAssertEqual(server.requests.last?.range.map { $0.hasPrefix("bytes=") && !$0.hasPrefix("bytes=0-") }, true, "\(server.requests.map(\.range))")
    }

    func testAnEnqueuedDownloadIsClaimedWithoutASecondRequest() async throws {
        let manager = makeManager()
        manager.enqueue([request()])
        try await waitForState(manager, "profile|a", .completed)

        let result = await download(manager, request(), to: "offline-media/profile/.a.v2.part.bin")

        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v2.part.bin", size: Int64(payload.count))))
        XCTAssertEqual(server.requests.count, 1)
        XCTAssertEqual(heldFiles(manager), [])
    }

    func testAHeldFileDamagedBeforeItIsClaimedIsRejectedAndRemoved() async throws {
        let manager = makeManager()
        manager.enqueue([request()])
        try await waitForState(manager, "profile|a", .completed)
        let held = manager.heldFile(for: "profile|a")
        try payload.prefix(1024).write(to: held)

        let result = await download(manager, request())

        XCTAssertEqual(result, .failure(.integrity))
        assertNothingLeft(manager, at: "offline-media/profile/.a.v1.part.bin")
    }

    func testADownloadInFlightIsAttachedNotRestarted() async throws {
        server.setBehavior("a.bin", .delay(seconds: 0.5))
        let manager = makeManager()
        manager.enqueue([request()])
        try await waitForState(manager, "profile|a", .running)

        let result = await download(manager, request())

        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v1.part.bin", size: Int64(payload.count))))
        XCTAssertEqual(server.requests.count, 1)
    }

    func testAResultFinishedBeforeARelaunchIsClaimedAfterIt() async throws {
        let first = makeManager()
        first.enqueue([request()])
        try await waitForState(first, "profile|a", .completed)
        first.invalidate()

        let relaunched = makeManager()
        let result = await download(relaunched, request(), to: "offline-media/profile/.a.v9.part.bin")

        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v9.part.bin", size: Int64(payload.count))))
        XCTAssertEqual(server.requests.count, 1)
    }

    func testARunningRecordLostWithTheProcessIsInterruptedAndRestartsWhenAskedAgain() async throws {
        server.setBehavior("a.bin", .hang)
        let first = makeManager()
        first.enqueue([request()])
        try await waitForState(first, "profile|a", .running)
        first.invalidate()
        server.setBehavior("a.bin", nil)

        let relaunched = makeManager()
        let state = await records(relaunched)
        XCTAssertEqual(state.map(\.failure), [.interrupted])
        let result = await download(relaunched, request())

        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v1.part.bin", size: Int64(payload.count))))
    }

    func testTheStoreNeverHoldsTheTokenOrTheUrl() async throws {
        let manager = makeManager()
        manager.enqueue([request()])
        try await waitForState(manager, "profile|a", .completed)

        let stored = try String(contentsOf: storeURL, encoding: .utf8)

        XCTAssertTrue(stored.contains("profile|a"))
        XCTAssertFalse(stored.contains("spike-token"))
        XCTAssertFalse(stored.contains("127.0.0.1"))
    }

    func testADetachedDownloadKeepsGoingAndIsClaimedByTheNextRequest() async throws {
        server.setBehavior("a.bin", .delay(seconds: 0.3))
        let manager = makeManager()
        var firstResult: Result<OfflineDownloadManager.Delivery, OfflineDownloadFailure>?
        manager.download(request(), to: "offline-media/profile/.a.v1.part.bin") { firstResult = $0 }
        try await waitForState(manager, "profile|a", .running)

        manager.detach("profile|a")
        try await waitForState(manager, "profile|a", .completed)
        let result = await download(manager, request(), to: "offline-media/profile/.a.v2.part.bin")

        XCTAssertNil(firstResult)
        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v2.part.bin", size: Int64(payload.count))))
        XCTAssertFalse(FileManager.default.fileExists(atPath: file("offline-media/profile/.a.v1.part.bin").path))
        XCTAssertEqual(server.requests.count, 1)
    }

    func testACorruptStoreIsSetAsideAndTheManagerStartsAfresh() async throws {
        try Data("not json".utf8).write(to: storeURL)
        let manager = makeManager()
        try FileManager.default.createDirectory(at: manager.heldDirectory, withIntermediateDirectories: true)
        let held = manager.heldFile(for: "profile|earlier")
        try payload.write(to: held)

        let result = await download(manager, request())

        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v1.part.bin", size: Int64(payload.count))))
        XCTAssertEqual(try String(contentsOf: storeURL.appendingPathExtension("corrupt"), encoding: .utf8), "not json")
        XCTAssertFalse(FileManager.default.fileExists(atPath: held.path), "a held file no record names is an orphan")
        XCTAssertNotEqual(try String(contentsOf: storeURL, encoding: .utf8), "not json", "a new store is written")
    }

    func testARecordThatDoesNotDecodeCostsOnlyItself() throws {
        let good = OfflineDownloadRecord(key: "profile|a", state: .completed, expectedBytes: 4, size: 4, attempts: 0, updatedAt: Date(timeIntervalSince1970: 0))
        let encoded = try JSONEncoder().encode([good])
        var rows = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [Any])
        rows.append(["key": "profile|b", "state": "exploded"])
        try JSONSerialization.data(withJSONObject: rows).write(to: storeURL)

        XCTAssertEqual(OfflineDownloadStore(url: storeURL).load(), .records(["profile|a": good]))
    }

    func testAProtectedStoreIsReadOnlyFromProtectedDataAvailabilityOn() throws {
        try Data("[]".utf8).write(to: storeURL)
        try FileManager.default.setAttributes([.posixPermissions: 0], ofItemAtPath: storeURL.path)
        addTeardownBlock { try? FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: self.storeURL.path) }

        XCTAssertEqual(OfflineDownloadStore(url: storeURL, protectedDataAvailable: { false }).load(), .protected)
        XCTAssertEqual(OfflineDownloadStore(url: storeURL, protectedDataAvailable: { true }).load(), .corrupt)
    }

    /// Before the first unlock the store cannot be read: requests wait instead of starting keys
    /// it may hold as completed, and nothing is cleaned or overwritten until it can.
    func testRequestsWaitForAProtectedStoreAndAHeldResultIsDeliveredWithoutTheNetwork() async throws {
        let seed = makeManager()
        seed.enqueue([request()])
        try await waitForState(seed, "profile|a", .completed)
        seed.invalidate()
        let stored = try Data(contentsOf: storeURL)
        try FileManager.default.setAttributes([.posixPermissions: 0], ofItemAtPath: storeURL.path)
        var available = false
        let center = NotificationCenter()
        let manager = OfflineDownloadManager(
            configuration: .ephemeral,
            root: root,
            store: OfflineDownloadStore(url: storeURL, protectedDataAvailable: { available }),
            allowLoopbackHttp: true,
            notificationCenter: center
        )
        managers.append(manager)
        var result: Result<OfflineDownloadManager.Delivery, OfflineDownloadFailure>?
        manager.download(request(), to: "offline-media/profile/.a.v3.part.bin") { result = $0 }
        for _ in 0..<10 { await drainMainQueue() }

        XCTAssertNil(result, "it waits while the store is protected")
        XCTAssertTrue(FileManager.default.fileExists(atPath: manager.heldFile(for: "profile|a").path))

        try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: storeURL.path)
        XCTAssertEqual(try Data(contentsOf: storeURL), stored, "never overwritten while locked")
        available = true
        center.post(name: UIApplication.protectedDataDidBecomeAvailableNotification, object: nil)
        for _ in 0..<50 where result == nil { await drainMainQueue() }

        XCTAssertEqual(result, .success(.init(path: "offline-media/profile/.a.v3.part.bin", size: Int64(payload.count))))
        XCTAssertEqual(server.requests.count, 1, "the held result is claimed, not downloaded again")
    }

    // MARK: - Events before the launch reconciliation

    func testAFileMovedBeforeTheReconciliationSurvivesItsOrphanCleanup() async throws {
        let manager = makeManager()
        let location = directory.appendingPathComponent("early.tmp")
        try payload.write(to: location)
        let early = FinishedDownloadTask(
            identifier: 9_001,
            description: request().descriptor.encoded,
            response: HTTPURLResponse(url: request().url, statusCode: 200, httpVersion: nil, headerFields: nil)
        )

        manager.activate()
        manager.urlSession(URLSession.shared, downloadTask: early, didFinishDownloadingTo: location)
        _ = await records(manager)

        XCTAssertEqual(heldFiles(manager), [manager.heldFile(for: "profile|a").lastPathComponent])
    }

    func testATaskRetriedBeforeTheReconciliationIsNotInterrupted() async throws {
        server.setBehavior("a.bin", .hang)
        let manager = makeManager()
        let failed = FinishedDownloadTask(
            identifier: 9_002,
            description: request().descriptor.encoded,
            response: nil,
            request: request().urlRequest
        )

        manager.activate()
        manager.urlSession(
            URLSession.shared,
            task: failed,
            didCompleteWithError: NSError(domain: NSURLErrorDomain, code: NSURLErrorTimedOut)
        )
        let state = await records(manager)

        XCTAssertEqual(state.map(\.state), [.running])
        XCTAssertEqual(state.map(\.failure), [nil])
    }

    // MARK: - Cancellation

    func testAFinishedFileOfACancelledTaskIsNotHeld() async throws {
        server.setBehavior("a.bin", .hang)
        let manager = makeManager()
        manager.enqueue([request()])
        try await waitForState(manager, "profile|a", .running)
        let task = try XCTUnwrap(manager.trackedTask(for: "profile|a"))
        let location = directory.appendingPathComponent("finished.tmp")
        try payload.write(to: location)
        let late = FinishedDownloadTask(
            identifier: task.taskIdentifier,
            description: task.taskDescription,
            response: HTTPURLResponse(url: task.originalRequest!.url!, statusCode: 200, httpVersion: nil, headerFields: nil)
        )

        manager.cancel(["profile|a"])
        manager.urlSession(URLSession.shared, downloadTask: late, didFinishDownloadingTo: location)

        XCTAssertEqual(heldFiles(manager), [])
    }

    func testCancellingFailsTheWaiterAndRemovesEverything() async throws {
        server.setBehavior("a.bin", .hang)
        let manager = makeManager()
        let pending = Task { await self.download(manager, self.request()) }
        try await waitForState(manager, "profile|a", .running)

        manager.cancel(["profile|a"])
        let result = await pending.value

        XCTAssertEqual(result, .failure(.cancelled))
        assertNothingLeft(manager, at: "offline-media/profile/.a.v1.part.bin")
        let remaining = await records(manager)
        XCTAssertEqual(remaining, [])
    }

    func testCancellingEverythingDropsUnclaimedResults() async throws {
        let manager = makeManager()
        manager.enqueue([request()])
        try await waitForState(manager, "profile|a", .completed)

        manager.cancel(nil)
        let remaining = await records(manager)

        XCTAssertEqual(remaining, [])
        XCTAssertEqual(heldFiles(manager), [])
    }

    // MARK: - Background events

    func testEveryPendingBackgroundCompletionIsCalled() async {
        let identifier = "app.cratemusic.crate.tests.\(UUID().uuidString)"
        let manager = OfflineDownloadManager(
            configuration: .background(withIdentifier: identifier),
            root: root,
            store: OfflineDownloadStore(url: storeURL)
        )
        managers.append(manager)
        let first = expectation(description: "first wake")
        let second = expectation(description: "second wake")
        _ = manager.handleEvents(forBackgroundURLSession: identifier) { first.fulfill() }
        _ = manager.handleEvents(forBackgroundURLSession: identifier) { second.fulfill() }

        manager.urlSessionDidFinishEvents(forBackgroundURLSession: URLSession.shared)

        await fulfillment(of: [first, second], timeout: 2)
    }

    func testBackgroundEventsCompleteOnMainAfterTheSessionFinishes() async {
        let identifier = "app.cratemusic.crate.tests.\(UUID().uuidString)"
        let manager = OfflineDownloadManager(
            configuration: .background(withIdentifier: identifier),
            root: root,
            store: OfflineDownloadStore(url: storeURL)
        )
        managers.append(manager)
        let finished = expectation(description: "completion handler")
        XCTAssertFalse(manager.handleEvents(forBackgroundURLSession: "other") { XCTFail("not ours") })
        XCTAssertTrue(manager.handleEvents(forBackgroundURLSession: identifier) {
            XCTAssertTrue(Thread.isMainThread)
            finished.fulfill()
        })

        DispatchQueue.global().async { manager.urlSessionDidFinishEvents(forBackgroundURLSession: URLSession.shared) }

        await fulfillment(of: [finished], timeout: 2)
    }
}

/// A download task as `didFinishDownloadingTo` sees it, for the late-delivery race.
private final class FinishedDownloadTask: URLSessionDownloadTask, @unchecked Sendable {
    private let identifier: Int
    private let finishedResponse: URLResponse?
    private var finishedDescription: String?

    private let request: URLRequest?

    init(identifier: Int, description: String?, response: URLResponse?, request: URLRequest? = nil) {
        self.identifier = identifier
        finishedResponse = response
        finishedDescription = description
        self.request = request
        super.init()
    }

    override var taskIdentifier: Int { identifier }
    override var originalRequest: URLRequest? { request }
    override var response: URLResponse? { finishedResponse }
    override var taskDescription: String? {
        get { finishedDescription }
        set { finishedDescription = newValue }
    }
}
