import Foundation

/// Why a background offline download did not produce a valid asset. The raw value is the
/// rejection code JS receives.
enum OfflineDownloadFailure: String, Codable, Error, Equatable {
    case unauthorized
    case forbidden
    case notFound = "not_found"
    case serverError = "server_error"
    case httpError = "http_error"
    case integrity
    case network
    case cancelled
    case storage
    case interrupted
    case superseded
    case invalidRequest = "invalid_request"

    /// nil for a 2xx status.
    static func http(status: Int) -> OfflineDownloadFailure? {
        switch status {
        case 200..<300: return nil
        case 401: return .unauthorized
        case 403: return .forbidden
        case 404, 410: return .notFound
        case 500..<600: return .serverError
        default: return .httpError
        }
    }
}

/// What a download task carries in `taskDescription`. The system keeps it with the task across
/// relaunches, so a task the store has lost can still be matched to its key. It never holds
/// headers.
struct OfflineDownloadDescriptor: Codable, Equatable {
    let key: String
    let expectedBytes: Int64

    var encoded: String {
        (try? JSONEncoder().encode(self)).map { String(decoding: $0, as: UTF8.self) } ?? ""
    }

    static func decode(_ description: String?) -> OfflineDownloadDescriptor? {
        guard let data = description?.data(using: .utf8) else { return nil }
        return try? JSONDecoder().decode(OfflineDownloadDescriptor.self, from: data)
    }
}

/// The persisted state of one key. Requests, URLs and headers are never stored: a failed or
/// interrupted key restarts only when JS asks again with fresh credentials.
struct OfflineDownloadRecord: Codable, Equatable {
    enum State: String, Codable {
        case running
        case completed
        case failed
    }

    var key: String
    var state: State
    var expectedBytes: Int64
    var size: Int64?
    var failure: OfflineDownloadFailure?
    var status: Int?
    var attempts: Int
    var updatedAt: Date
}

/// One download as JS describes it. Authorization is kept only for a trusted origin
/// (`NativeTrustedOrigin`), the same rule as the native player's streams.
struct OfflineDownloadRequest {
    let key: String
    let url: URL
    let headers: [String: String]
    let expectedBytes: Int64

    init?(
        key: String,
        url: String,
        headers: [String: String],
        expectedBytes: Int64,
        allowLoopbackHttp: Bool = NativeTrustedOrigin.allowsLoopbackHttp
    ) {
        guard !key.isEmpty, let parsed = URL(string: url), let scheme = parsed.scheme?.lowercased(),
              scheme == "https" || scheme == "http", parsed.host?.isEmpty == false else { return nil }
        self.key = key
        self.url = parsed
        self.expectedBytes = max(0, expectedBytes)
        let trusted = NativeTrustedOrigin.isTrusted(parsed, allowLoopbackHttp: allowLoopbackHttp)
        self.headers = headers.filter { trusted || $0.key.caseInsensitiveCompare("Authorization") != .orderedSame }
    }

    var urlRequest: URLRequest {
        var request = URLRequest(url: url)
        for (name, value) in headers {
            request.setValue(value, forHTTPHeaderField: name)
        }
        return request
    }

    var descriptor: OfflineDownloadDescriptor {
        OfflineDownloadDescriptor(key: key, expectedBytes: expectedBytes)
    }
}

/// The download state machine, free of URLSession and the file system.
enum OfflineDownloadMachine {
    static let maxAttempts = 3
    static let unclaimedLifetime: TimeInterval = 7 * 24 * 3600

    enum Finish: Equatable {
        /// The file is a valid asset: keep it.
        case hold(size: Int64)
        case fail(OfflineDownloadFailure)
    }

    /// `didFinishDownloadingTo` fires for every response, error pages included: only a 2xx
    /// body of the expected size is kept.
    ///
    /// A task the manager relaunched on its own (`relaunched`: a resume or a restart after a
    /// transport error) still carries the Authorization JS gave it, which may have expired since.
    /// Its 401 or 403 is `interrupted`, not an authorization failure: like any failed record, the
    /// key starts again with JS's fresh credentials on its next `download` or `enqueue`. Short-
    /// lived media tickets do not fit here: they last 60 s for a session, far less than a
    /// background transfer can wait.
    static func finish(status: Int?, size: Int64, expectedBytes: Int64, relaunched: Bool = false) -> Finish {
        guard let status else { return .fail(.httpError) }
        if let failure = OfflineDownloadFailure.http(status: status) {
            if relaunched, failure == .unauthorized || failure == .forbidden { return .fail(.interrupted) }
            return .fail(failure)
        }
        guard OfflineAssetIntegrity.isValid(size: size, expected: expectedBytes) else {
            return .fail(.integrity)
        }
        return .hold(size: size)
    }

    enum Retry: Equatable {
        case resume
        case restart
        case fail(OfflineDownloadFailure)
    }

    /// A transport error: resume from the bytes already received when the system offers resume
    /// data, restart a transient failure, and give up after `maxAttempts`. A cancellation is
    /// final unless the system cancelled a background task (force quit, background disabled).
    static func retry(
        errorCode: Int,
        hasResumeData: Bool,
        cancelledBySystem: Bool,
        attempts: Int
    ) -> Retry {
        if errorCode == NSURLErrorCancelled, !cancelledBySystem { return .fail(.cancelled) }
        guard attempts < maxAttempts else { return .fail(.network) }
        if hasResumeData { return .resume }
        return transientErrorCodes.contains(errorCode) || cancelledBySystem ? .restart : .fail(.network)
    }

    private static let transientErrorCodes: Set<Int> = [
        NSURLErrorTimedOut,
        NSURLErrorNetworkConnectionLost,
        NSURLErrorNotConnectedToInternet,
        NSURLErrorCannotConnectToHost,
        NSURLErrorCannotFindHost,
        NSURLErrorDNSLookupFailed,
        NSURLErrorBackgroundSessionWasDisconnected,
    ]

    enum Claim: Equatable {
        /// A held file is ready: deliver it without touching the network.
        case deliver
        /// A task for the key is in flight: wait for it.
        case attach
        /// Nothing usable: start a task with the caller's request.
        case start
    }

    static func claim(_ record: OfflineDownloadRecord?, hasLiveTask: Bool, heldFileExists: Bool) -> Claim {
        switch record?.state {
        case .completed? where heldFileExists:
            return .deliver
        case .running? where hasLiveTask:
            return .attach
        default:
            return .start
        }
    }

    /// The tasks alive at reconciliation: the session's, plus any a retry relaunched before
    /// `getAllTasks` answered (it is not in that snapshot).
    static func liveTasks(
        session: [OfflineDownloadDescriptor],
        tracked: [OfflineDownloadDescriptor]
    ) -> [OfflineDownloadDescriptor] {
        let keys = Set(session.map(\.key))
        return session + tracked.filter { !keys.contains($0.key) }
    }

    /// Keys whose held file must survive the orphan cleanup: completed records, and tasks whose
    /// file was moved in `didFinishDownloadingTo` but whose completion has not run yet.
    static func heldKeys(_ records: [String: OfflineDownloadRecord], pendingHolds: [String]) -> Set<String> {
        Set(records.values.filter { $0.state == .completed }.map(\.key)).union(pendingHolds)
    }

    /// Matches the store with the session's tasks after a launch. A running record without a
    /// task was lost with the process; a task without a record is adopted. Unclaimed results
    /// older than `unclaimedLifetime` expire, and their held files go with them.
    static func reconcile(
        _ records: [String: OfflineDownloadRecord],
        liveTasks: [OfflineDownloadDescriptor],
        now: Date
    ) -> (records: [String: OfflineDownloadRecord], expired: [String]) {
        var next = records
        var expired: [String] = []
        let liveKeys = Set(liveTasks.map(\.key))
        for (key, record) in records {
            if record.state == .running, !liveKeys.contains(key) {
                next[key]?.state = .failed
                next[key]?.failure = .interrupted
                next[key]?.updatedAt = now
            } else if record.state != .running, now.timeIntervalSince(record.updatedAt) > unclaimedLifetime {
                next[key] = nil
                expired.append(key)
            }
        }
        for task in liveTasks where next[task.key]?.state != .running {
            next[task.key] = OfflineDownloadRecord(
                key: task.key,
                state: .running,
                expectedBytes: task.expectedBytes,
                attempts: next[task.key]?.attempts ?? 0,
                updatedAt: now
            )
        }
        return (next, expired.sorted())
    }
}
