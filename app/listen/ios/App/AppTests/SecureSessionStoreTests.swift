import XCTest
@testable import App

final class SecureSessionStoreTests: XCTestCase {
    private let sessionKey = "crate.session.contract"
    private let oauthKey = "crate.oauth.contract"
    private let value = #"{"token":"secret","refreshToken":"refresh"}"#
    private var store: CrateSecureSessionStore!

    override func setUp() {
        super.setUp()
        store = CrateSecureSessionStore(service: "app.cratemusic.crate.tests.\(UUID().uuidString)")
    }

    override func tearDown() {
        _ = try? store.clearPrefix("crate.session.")
        _ = try? store.clearPrefix("crate.oauth.")
        store = nil
        super.tearDown()
    }

    func testRoundTripPreservesTheValue() throws {
        try store.set(key: sessionKey, value: value)

        XCTAssertEqual(try store.get(key: sessionKey), value)
    }

    func testPrefixListingStaysWithinItsNamespace() throws {
        try store.set(key: sessionKey, value: value)
        try store.set(key: oauthKey, value: #"{"verifier":"value"}"#)

        XCTAssertEqual(try store.listKeys(prefix: "crate.session."), [sessionKey])
    }

    func testRemovalDeletesTheEntry() throws {
        try store.set(key: sessionKey, value: value)

        try store.remove(key: sessionKey)

        XCTAssertNil(try store.get(key: sessionKey))
    }

    func testAKeyOutsideTheAllowedNamespacesIsRejected() {
        XCTAssertThrowsError(try store.set(key: "invalid", value: value))
    }

    func testANonJsonValueIsRejected() {
        XCTAssertThrowsError(try store.set(key: oauthKey, value: "not-json"))
    }

    // MARK: - Install guard

    private func makeGuard(
        defaults: UserDefaults,
        priorInstallData: Bool
    ) -> CrateSessionInstallGuard {
        CrateSessionInstallGuard(defaults: defaults, store: store, hasPriorInstallData: { priorInstallData })
    }

    private func isolatedDefaults() -> UserDefaults {
        let suite = "app.cratemusic.crate.tests.defaults.\(UUID().uuidString)"
        addTeardownBlock { UserDefaults().removePersistentDomain(forName: suite) }
        return UserDefaults(suiteName: suite)!
    }

    func testAFreshInstallClearsTheSessionTheKeychainKeptAndMarksTheInstall() throws {
        try store.set(key: sessionKey, value: value)
        try store.set(key: oauthKey, value: #"{"verifier":"value"}"#)
        let defaults = isolatedDefaults()

        let outcome = makeGuard(defaults: defaults, priorInstallData: false).run()

        XCTAssertEqual(outcome, .clearedOrphanedSession(removed: 2))
        XCTAssertNil(try store.get(key: sessionKey))
        XCTAssertNil(try store.get(key: oauthKey))
        XCTAssertTrue(defaults.bool(forKey: CrateSessionInstallGuard.markerKey))
    }

    func testAnUpdateFromABuildWithoutTheMarkerKeepsTheSession() throws {
        try store.set(key: sessionKey, value: value)
        let defaults = isolatedDefaults()

        let outcome = makeGuard(defaults: defaults, priorInstallData: true).run()

        XCTAssertEqual(outcome, .adoptedExistingInstall)
        XCTAssertEqual(try store.get(key: sessionKey), value)
        XCTAssertTrue(defaults.bool(forKey: CrateSessionInstallGuard.markerKey))
    }

    func testAMarkedInstallNeverClearsTheSession() throws {
        let defaults = isolatedDefaults()
        defaults.set(true, forKey: CrateSessionInstallGuard.markerKey)
        try store.set(key: sessionKey, value: value)

        let outcome = makeGuard(defaults: defaults, priorInstallData: false).run()

        XCTAssertEqual(outcome, .alreadyMarked)
        XCTAssertEqual(try store.get(key: sessionKey), value)
    }

    func testPriorInstallDataIsAnyOfTheContainerDirectories() throws {
        let base = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: base) }
        let webKit = base.appendingPathComponent("Library/WebKit", isDirectory: true)
        let offline = base.appendingPathComponent("Documents/offline-media", isDirectory: true)

        XCTAssertFalse(CrateSessionInstallGuard.priorInstallData(in: [webKit, offline]))
        try FileManager.default.createDirectory(at: offline, withIntermediateDirectories: true)
        XCTAssertTrue(CrateSessionInstallGuard.priorInstallData(in: [webKit, offline]))
    }

    func testTheLiveProbeLooksAtWebKitDataAndOfflineMedia() {
        let paths = CrateSessionInstallGuard.containerDirectories().map(\.path)

        XCTAssertTrue(paths.contains { $0.hasSuffix("/Library/WebKit") })
        XCTAssertTrue(paths.contains { $0.hasSuffix("/Library/Caches/WebKit") })
        XCTAssertTrue(paths.contains { $0.hasSuffix("/Documents/offline-media") })
    }

    func testTheHostAppMarkedItsInstallAtLaunch() {
        XCTAssertTrue(UserDefaults.standard.bool(forKey: CrateSessionInstallGuard.markerKey))
    }
}
