import XCTest
@testable import App

/// What App Store review and the system read from the built app bundle (the test host).
final class AppConfigurationTests: XCTestCase {
    private var info: [String: Any] { Bundle.main.infoDictionary ?? [:] }

    func testThePrivacyManifestShipsWithTheRequiredReasonsAndNoTracking() throws {
        let url = try XCTUnwrap(Bundle.main.url(forResource: "PrivacyInfo", withExtension: "xcprivacy"))
        let manifest = try XCTUnwrap(
            PropertyListSerialization.propertyList(from: Data(contentsOf: url), format: nil) as? [String: Any]
        )

        XCTAssertEqual(manifest["NSPrivacyTracking"] as? Bool, false)
        let reasons = Dictionary(
            uniqueKeysWithValues: (manifest["NSPrivacyAccessedAPITypes"] as? [[String: Any]] ?? []).map {
                ($0["NSPrivacyAccessedAPIType"] as? String ?? "", $0["NSPrivacyAccessedAPITypeReasons"] as? [String] ?? [])
            }
        )
        XCTAssertEqual(reasons["NSPrivacyAccessedAPICategorySystemBootTime"], ["35F9.1"])
        XCTAssertEqual(reasons["NSPrivacyAccessedAPICategoryFileTimestamp"], ["C617.1"])
        XCTAssertEqual(reasons["NSPrivacyAccessedAPICategoryUserDefaults"], ["CA92.1"])

        let collected = (manifest["NSPrivacyCollectedDataTypes"] as? [[String: Any]] ?? [])
        let types = Set(collected.compactMap { $0["NSPrivacyCollectedDataType"] as? String })
        XCTAssertTrue(types.isSuperset(of: [
            "NSPrivacyCollectedDataTypeCrashData",
            "NSPrivacyCollectedDataTypePerformanceData",
            "NSPrivacyCollectedDataTypeUserID",
        ]))
        XCTAssertTrue(collected.allSatisfy { $0["NSPrivacyCollectedDataTypeTracking"] as? Bool == false })
    }

    func testBonjourAdvertisesTheConfiguredReceiverService() {
        let services = info["NSBonjourServices"] as? [String] ?? []

        XCTAssertEqual(services, [
            "_googlecast._tcp",
            "_\(CrateCastPlugin.receiverApplicationID())._googlecast._tcp",
        ])
    }

    func testTheAppDeclaresOnlyExemptEncryption() {
        XCTAssertEqual(info["ITSAppUsesNonExemptEncryption"] as? Bool, false)
    }

    func testTheUsageDescriptionsHaveASpanishTranslation() throws {
        let path = try XCTUnwrap(Bundle.main.path(forResource: "InfoPlist", ofType: "strings", inDirectory: nil, forLocalization: "es"))
        let strings = try XCTUnwrap(NSDictionary(contentsOfFile: path) as? [String: String])

        XCTAssertEqual(
            strings["NSLocalNetworkUsageDescription"],
            "Crate usa la red local para encontrar y controlar receptores Cast."
        )
        XCTAssertTrue(Bundle.main.localizations.contains("es"))
    }
}
