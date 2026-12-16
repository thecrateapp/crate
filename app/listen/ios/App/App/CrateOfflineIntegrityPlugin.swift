import Capacitor
import Foundation

@objc(CrateOfflineIntegrityPlugin)
class CrateOfflineIntegrityPlugin: CAPPlugin, CAPBridgedPlugin {
    let identifier = "CrateOfflineIntegrityPlugin"
    let jsName = "CrateOfflineIntegrity"
    let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "verifyAssets", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "excludeFromBackup", returnType: CAPPluginReturnPromise)
    ]

    @objc func excludeFromBackup(_ call: CAPPluginCall) {
        guard let path = call.getString("path"), !path.isEmpty else {
            call.reject("Offline asset path is invalid")
            return
        }
        DispatchQueue.global(qos: .utility).async {
            let root = Self.dataRoot
            let url = root.appendingPathComponent(path)
            guard OfflineAssetIntegrity.isContained(url, in: root),
                  FileManager.default.fileExists(atPath: url.path) else {
                call.reject("Offline asset does not exist")
                return
            }
            do {
                try OfflineAssetIntegrity.excludeFromBackup(url: url)
                call.resolve(["excluded": true])
            } catch {
                call.reject("Could not exclude offline asset from backup", nil, error)
            }
        }
    }

    @objc func verifyAssets(_ call: CAPPluginCall) {
        guard let assets = call.getArray("assets"), assets.count <= 500 else {
            call.reject("Offline integrity batch is invalid")
            return
        }
        DispatchQueue.global(qos: .utility).async {
            let results = Self.verify(assets, root: Self.dataRoot)
            call.resolve(["assets": results])
        }
    }

    /// Capacitor's `Directory.Data` on iOS.
    static var dataRoot: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }

    /// Reports each asset without touching it. JS removes invalid files after it has pruned
    /// them from the offline index, so a concurrent re-download is never deleted here.
    static func verify(_ assets: [Any], root: URL) -> [[String: Any]] {
        assets.map { raw in
            guard let input = raw as? [String: Any],
                  let path = input["path"] as? String,
                  !path.isEmpty else {
                return ["path": "", "exists": false, "size": 0, "valid": false]
            }
            let url = root.appendingPathComponent(path)
            guard OfflineAssetIntegrity.isContained(url, in: root),
                  let attributes = try? FileManager.default.attributesOfItem(atPath: url.path),
                  let fileType = attributes[.type] as? FileAttributeType,
                  fileType == .typeRegular else {
                return ["path": path, "exists": false, "size": 0, "valid": false]
            }
            let size = (attributes[.size] as? NSNumber)?.int64Value ?? 0
            let expected = (input["expectedBytes"] as? NSNumber)?.int64Value ?? 0
            return [
                "path": path,
                "exists": true,
                "size": size,
                "valid": OfflineAssetIntegrity.isValid(size: size, expected: expected)
            ]
        }
    }
}
