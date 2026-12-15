import Capacitor
import Foundation

/// `CrateOfflineDownloads`: background offline downloads for `offline-native-assets.ts` on iOS.
///
/// - `enqueue({downloads})` starts every download of a sync up front, so the whole set keeps
///   going while the app is suspended.
/// - `download({key, url, headers, expectedBytes, path})` resolves `{path, size}` once the file is
///   at `path` and valid, or rejects with an `OfflineDownloadFailure` code (and `status` for an
///   HTTP failure).
/// - `detach({key})` stops waiting for a download without cancelling it (JS went offline); the
///   next `download` of the key claims it.
/// - `cancel({keys?})` and `getDownloads()` cancel and report state; JS reads what finished while
///   it was not running here instead of from retained events.
///
/// The request headers, Authorization included, travel only in the URLSession request, as with
/// `Filesystem.downloadFile`; the plugin's own store never sees them.
@objc(CrateOfflineDownloadsPlugin)
class CrateOfflineDownloadsPlugin: CAPPlugin, CAPBridgedPlugin {
    let identifier = "CrateOfflineDownloadsPlugin"
    let jsName = "CrateOfflineDownloads"
    let pluginMethods: [CAPPluginMethod] = ["enqueue", "download", "detach", "cancel", "getDownloads"]
        .map { CAPPluginMethod(name: $0, returnType: CAPPluginReturnPromise) }

    private let resolveManager: @MainActor () -> OfflineDownloadManager

    init(manager: @escaping @MainActor () -> OfflineDownloadManager) {
        resolveManager = manager
        super.init()
    }

    override convenience init() {
        self.init(manager: { OfflineDownloadManager.shared })
    }

    nonisolated static func request(_ raw: [String: Any]) -> OfflineDownloadRequest? {
        let headers = (raw["headers"] as? [String: Any] ?? [:]).compactMapValues { $0 as? String }
        return OfflineDownloadRequest(
            key: raw["key"] as? String ?? "",
            url: raw["url"] as? String ?? "",
            headers: headers,
            expectedBytes: (raw["expectedBytes"] as? NSNumber)?.int64Value ?? 0
        )
    }

    @objc func enqueue(_ call: CAPPluginCall) {
        let raw = call.getArray("downloads") ?? []
        let requests = raw.compactMap { ($0 as? [String: Any]).flatMap(Self.request) }
        guard requests.count == raw.count else {
            call.reject("Offline download batch is invalid", OfflineDownloadFailure.invalidRequest.rawValue)
            return
        }
        performOnMain {
            MainActor.assumeIsolated {
                self.resolveManager().enqueue(requests)
                call.resolve(["accepted": requests.count])
            }
        }
    }

    @objc func download(_ call: CAPPluginCall) {
        guard let request = Self.request(call.options as? [String: Any] ?? [:]),
              let path = call.getString("path") else {
            call.reject("Offline download is invalid", OfflineDownloadFailure.invalidRequest.rawValue)
            return
        }
        performOnMain {
            MainActor.assumeIsolated {
                self.resolveManager().download(request, to: path) { result in
                    switch result {
                    case .success(let delivery):
                        call.resolve(["path": delivery.path, "size": delivery.size])
                    case .failure(let failure):
                        call.reject("Offline download failed: \(failure.rawValue)", failure.rawValue)
                    }
                }
            }
        }
    }

    @objc func detach(_ call: CAPPluginCall) {
        guard let key = call.getString("key"), !key.isEmpty else {
            call.reject("Offline download key is invalid", OfflineDownloadFailure.invalidRequest.rawValue)
            return
        }
        performOnMain {
            MainActor.assumeIsolated {
                self.resolveManager().detach(key)
                call.resolve()
            }
        }
    }

    @objc func cancel(_ call: CAPPluginCall) {
        let keys = call.getArray("keys")?.compactMap { $0 as? String }
        performOnMain {
            MainActor.assumeIsolated {
                self.resolveManager().cancel(keys) { count in call.resolve(["cancelled": count]) }
            }
        }
    }

    @objc func getDownloads(_ call: CAPPluginCall) {
        performOnMain {
            MainActor.assumeIsolated {
                self.resolveManager().snapshot { records in
                    call.resolve(["downloads": records.map(Self.payload)])
                }
            }
        }
    }

    nonisolated static func payload(_ record: OfflineDownloadRecord) -> [String: Any] {
        var payload: [String: Any] = ["key": record.key, "state": record.state.rawValue]
        if let size = record.size { payload["size"] = size }
        if let failure = record.failure { payload["failure"] = failure.rawValue }
        if let status = record.status { payload["status"] = status }
        return payload
    }
}
