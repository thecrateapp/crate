@testable import App
import XCTest

/// Port of the session/continuation cases of Android's `NativeStreamAuthorizationTest`. The
/// device-token cases have no iOS counterpart: iOS has no device profile.
final class NativeStreamAuthorizationTests: XCTestCase {
    private static let expSeconds: Int64 = 1_792_316_460
    private static let expMs = expSeconds * 1000

    private static func sessionBearer(_ expSeconds: Int64) -> String {
        func encode(_ text: String) -> String {
            Data(text.utf8).base64EncodedString()
                .replacingOccurrences(of: "+", with: "-")
                .replacingOccurrences(of: "/", with: "_")
                .replacingOccurrences(of: "=", with: "")
        }
        return "Bearer \(encode(#"{"alg":"HS256"}"#)).\(encode(#"{"user_id":1,"sid":"s","exp":\#(expSeconds)}"#)).signature"
    }

    func testReadsTheExpiryOfASessionBearer() {
        XCTAssertEqual(NativeStreamAuthorization.bearerExpiryMs(Self.sessionBearer(Self.expSeconds)), Self.expMs)
        XCTAssertEqual(NativeStreamAuthorization.bearerExpiryMs("Bearer not-a-jwt"), 0)
        XCTAssertEqual(NativeStreamAuthorization.bearerExpiryMs("Basic abc"), 0)
    }

    func testKeepsTheSessionBearerWhileItIsValid() {
        let session = Self.sessionBearer(Self.expSeconds)
        XCTAssertEqual(NativeStreamAuthorization.choose(session: session, continuationToken: "crv_continuation", nowWallMs: Self.expMs - 120_000), session)
    }

    func testSwitchesToTheContinuationTokenNearSessionExpiry() {
        let session = Self.sessionBearer(Self.expSeconds)
        XCTAssertEqual(NativeStreamAuthorization.choose(session: session, continuationToken: "crv_continuation", nowWallMs: Self.expMs - 30_000), "Bearer crv_continuation")
        XCTAssertEqual(NativeStreamAuthorization.choose(session: "Bearer opaque", continuationToken: "crv_continuation", nowWallMs: 0), "Bearer crv_continuation")
    }

    func testKeepsTheSessionBearerWithoutAContinuationToken() {
        let session = Self.sessionBearer(Self.expSeconds)
        XCTAssertEqual(NativeStreamAuthorization.choose(session: session, continuationToken: nil, nowWallMs: Self.expMs + 1), session)
        XCTAssertNil(NativeStreamAuthorization.choose(session: nil, continuationToken: "", nowWallMs: 0))
    }

    func testTheClockKeepsCountingWhileTheDeviceSleeps() {
        let monotonicMs = Int64(clock_gettime_nsec_np(CLOCK_MONOTONIC) / 1_000_000)
        XCTAssertLessThan(abs(SystemPlaybackClock().uptimeMs - monotonicMs), 1000)
    }
}
