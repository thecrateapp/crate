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
}
