import XCTest
@testable import App

/// The pure state machine of the background offline downloads: which responses become an
/// asset, when a transport error retries, how a request claims a key and how a relaunch
/// reconciles the store with the session's tasks.
final class OfflineDownloadMachineTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)

    func testOnlyA2xxBodyOfTheExpectedSizeIsHeld() {
        XCTAssertEqual(OfflineDownloadMachine.finish(status: 200, size: 10, expectedBytes: 10), .hold(size: 10))
        XCTAssertEqual(OfflineDownloadMachine.finish(status: 206, size: 10, expectedBytes: 0), .hold(size: 10))
        XCTAssertEqual(OfflineDownloadMachine.finish(status: 200, size: 9, expectedBytes: 10), .fail(.integrity))
        XCTAssertEqual(OfflineDownloadMachine.finish(status: 200, size: 0, expectedBytes: 0), .fail(.integrity))
        XCTAssertEqual(OfflineDownloadMachine.finish(status: nil, size: 10, expectedBytes: 10), .fail(.httpError))
    }

    func testErrorResponsesAreTypedFailuresEvenWithTheExpectedSize() {
        let cases: [(Int, OfflineDownloadFailure)] = [
            (401, .unauthorized), (403, .forbidden), (404, .notFound), (410, .notFound),
            (500, .serverError), (503, .serverError), (302, .httpError), (416, .httpError),
        ]
        for (status, failure) in cases {
            XCTAssertEqual(OfflineDownloadMachine.finish(status: status, size: 10, expectedBytes: 10), .fail(failure), "\(status)")
        }
    }

    func testAnAuthorizationRefusalOfARelaunchedTaskIsAnInterruption() {
        XCTAssertEqual(OfflineDownloadMachine.finish(status: 401, size: 10, expectedBytes: 10, relaunched: true), .fail(.interrupted))
        XCTAssertEqual(OfflineDownloadMachine.finish(status: 403, size: 10, expectedBytes: 10, relaunched: true), .fail(.interrupted))
        XCTAssertEqual(OfflineDownloadMachine.finish(status: 401, size: 10, expectedBytes: 10), .fail(.unauthorized))
        XCTAssertEqual(OfflineDownloadMachine.finish(status: 404, size: 10, expectedBytes: 10, relaunched: true), .fail(.notFound))
        XCTAssertEqual(
            OfflineDownloadMachine.claim(
                OfflineDownloadRecord(key: "k", state: .failed, expectedBytes: 1, failure: .interrupted, attempts: 1, updatedAt: Date()),
                hasLiveTask: false,
                heldFileExists: false
            ),
            .start,
            "JS's next request starts it with fresh credentials"
        )
    }

    func testFailureCodesAreTheJsContract() {
        XCTAssertEqual(
            [OfflineDownloadFailure.unauthorized, .forbidden, .notFound, .serverError, .httpError, .integrity,
             .network, .cancelled, .storage, .interrupted, .superseded, .invalidRequest].map(\.rawValue),
            ["unauthorized", "forbidden", "not_found", "server_error", "http_error", "integrity",
             "network", "cancelled", "storage", "interrupted", "superseded", "invalid_request"]
        )
    }

    func testTransportErrorsResumeOrRestartUntilTheAttemptLimit() {
        typealias M = OfflineDownloadMachine
        XCTAssertEqual(M.retry(errorCode: NSURLErrorNetworkConnectionLost, hasResumeData: true, cancelledBySystem: false, attempts: 1), .resume)
        XCTAssertEqual(M.retry(errorCode: NSURLErrorTimedOut, hasResumeData: false, cancelledBySystem: false, attempts: 1), .restart)
        XCTAssertEqual(M.retry(errorCode: NSURLErrorBadURL, hasResumeData: false, cancelledBySystem: false, attempts: 1), .fail(.network))
        XCTAssertEqual(
            M.retry(errorCode: NSURLErrorNetworkConnectionLost, hasResumeData: true, cancelledBySystem: false, attempts: M.maxAttempts),
            .fail(.network)
        )
    }

    func testOnlyASystemCancellationIsRetried() {
        typealias M = OfflineDownloadMachine
        XCTAssertEqual(M.retry(errorCode: NSURLErrorCancelled, hasResumeData: true, cancelledBySystem: false, attempts: 1), .fail(.cancelled))
        XCTAssertEqual(M.retry(errorCode: NSURLErrorCancelled, hasResumeData: true, cancelledBySystem: true, attempts: 1), .resume)
        XCTAssertEqual(M.retry(errorCode: NSURLErrorCancelled, hasResumeData: false, cancelledBySystem: true, attempts: 1), .restart)
    }

    func testAClaimDeliversAHeldFileAttachesToALiveTaskAndOtherwiseStarts() {
        typealias M = OfflineDownloadMachine
        let completed = record("a", .completed)
        let running = record("a", .running)
        let failed = record("a", .failed, failure: .unauthorized)
        XCTAssertEqual(M.claim(completed, hasLiveTask: false, heldFileExists: true), .deliver)
        XCTAssertEqual(M.claim(completed, hasLiveTask: false, heldFileExists: false), .start)
        XCTAssertEqual(M.claim(running, hasLiveTask: true, heldFileExists: false), .attach)
        XCTAssertEqual(M.claim(running, hasLiveTask: false, heldFileExists: false), .start)
        XCTAssertEqual(M.claim(failed, hasLiveTask: false, heldFileExists: false), .start)
        XCTAssertEqual(M.claim(nil, hasLiveTask: false, heldFileExists: false), .start)
    }

    func testReconcileFailsLostTasksAdoptsUnknownOnesAndExpiresUnclaimedResults() {
        let old = now.addingTimeInterval(-OfflineDownloadMachine.unclaimedLifetime - 1)
        let records = [
            "lost": record("lost", .running),
            "live": record("live", .running),
            "fresh": record("fresh", .completed),
            "stale": record("stale", .completed, updatedAt: old),
            "staleFailure": record("staleFailure", .failed, failure: .network, updatedAt: old),
        ]
        let result = OfflineDownloadMachine.reconcile(
            records,
            liveTasks: [
                OfflineDownloadDescriptor(key: "live", expectedBytes: 5),
                OfflineDownloadDescriptor(key: "adopted", expectedBytes: 7),
            ],
            now: now
        )
        XCTAssertEqual(result.records["lost"]?.state, .failed)
        XCTAssertEqual(result.records["lost"]?.failure, .interrupted)
        XCTAssertEqual(result.records["live"]?.state, .running)
        XCTAssertEqual(result.records["fresh"]?.state, .completed)
        XCTAssertEqual(result.records["adopted"]?.state, .running)
        XCTAssertEqual(result.records["adopted"]?.expectedBytes, 7)
        XCTAssertNil(result.records["stale"])
        XCTAssertNil(result.records["staleFailure"])
        XCTAssertEqual(result.expired, ["stale", "staleFailure"])
    }

    func testATaskRelaunchedBeforeGetAllTasksAnsweredIsLive() {
        let session = [OfflineDownloadDescriptor(key: "a", expectedBytes: 1)]
        let tracked = [
            OfflineDownloadDescriptor(key: "a", expectedBytes: 1),
            OfflineDownloadDescriptor(key: "retried", expectedBytes: 2),
        ]
        let live = OfflineDownloadMachine.liveTasks(session: session, tracked: tracked)
        XCTAssertEqual(live.map(\.key), ["a", "retried"])

        let result = OfflineDownloadMachine.reconcile(["retried": record("retried", .running)], liveTasks: live, now: now)
        XCTAssertEqual(result.records["retried"]?.state, .running)
        XCTAssertNil(result.records["retried"]?.failure)
    }

    func testAFileMovedBeforeItsCompletionRanIsKeptByTheOrphanCleanup() {
        let records = ["done": record("done", .completed), "running": record("running", .running)]
        XCTAssertEqual(OfflineDownloadMachine.heldKeys(records, pendingHolds: ["moved"]), ["done", "moved"])
    }

    func testAuthorizationIsKeptOnlyForATrustedOrigin() {
        let headers = ["Authorization": "Bearer t", "X-Crate-App": "listen"]
        let https = OfflineDownloadRequest(key: "k", url: "https://api.example.test/a", headers: headers, expectedBytes: 1, allowLoopbackHttp: false)
        let plain = OfflineDownloadRequest(key: "k", url: "http://192.168.1.2/a", headers: headers, expectedBytes: 1, allowLoopbackHttp: false)
        let loopback = OfflineDownloadRequest(key: "k", url: "http://127.0.0.1:8080/a", headers: headers, expectedBytes: 1, allowLoopbackHttp: false)
        XCTAssertEqual(https?.urlRequest.value(forHTTPHeaderField: "Authorization"), "Bearer t")
        XCTAssertNil(plain?.urlRequest.value(forHTTPHeaderField: "Authorization"))
        XCTAssertEqual(plain?.urlRequest.value(forHTTPHeaderField: "X-Crate-App"), "listen")
        XCTAssertNil(loopback?.urlRequest.value(forHTTPHeaderField: "Authorization"))
        XCTAssertNil(OfflineDownloadRequest(key: "", url: "https://api.example.test/a", headers: [:], expectedBytes: 1))
        XCTAssertNil(OfflineDownloadRequest(key: "k", url: "file:///etc/passwd", headers: [:], expectedBytes: 1))
    }

    func testTheTaskDescriptorRoundTripsWithoutHeaders() {
        let request = OfflineDownloadRequest(
            key: "p|a", url: "https://api.example.test/a", headers: ["Authorization": "Bearer secret"], expectedBytes: 3
        )!
        let encoded = request.descriptor.encoded
        XCTAssertEqual(OfflineDownloadDescriptor.decode(encoded), OfflineDownloadDescriptor(key: "p|a", expectedBytes: 3))
        XCTAssertFalse(encoded.contains("secret"))
        XCTAssertNil(OfflineDownloadDescriptor.decode("not json"))
    }

    private func record(
        _ key: String,
        _ state: OfflineDownloadRecord.State,
        failure: OfflineDownloadFailure? = nil,
        updatedAt: Date? = nil
    ) -> OfflineDownloadRecord {
        OfflineDownloadRecord(
            key: key, state: state, expectedBytes: 10, size: state == .completed ? 10 : nil,
            failure: failure, attempts: 0, updatedAt: updatedAt ?? now
        )
    }
}
