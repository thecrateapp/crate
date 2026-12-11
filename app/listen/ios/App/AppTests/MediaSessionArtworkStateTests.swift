import XCTest
@testable import App

final class MediaSessionArtworkStateTests: XCTestCase {
    func testAValidUrlStartsARequest() throws {
        var state = CrateMediaSessionArtworkState()

        let request = try XCTUnwrap(state.beginRequest(for: "https://example.com/first.jpg"))

        XCTAssertTrue(state.isCurrent(request.id))
    }

    func testAnEmptyUrlCancelsThePendingRequest() throws {
        var state = CrateMediaSessionArtworkState()
        let first = try XCTUnwrap(state.beginRequest(for: "https://example.com/first.jpg"))

        XCTAssertNil(state.beginRequest(for: ""))

        XCTAssertFalse(state.isCurrent(first.id))
        XCTAssertNil(state.pendingUrl)
    }

    func testTheSameUrlDoesNotStartASecondRequest() throws {
        var state = CrateMediaSessionArtworkState()
        let second = try XCTUnwrap(state.beginRequest(for: "https://example.com/second.jpg"))

        XCTAssertNil(state.beginRequest(for: "https://example.com/second.jpg"))

        XCTAssertTrue(state.isCurrent(second.id))
    }

    func testAnInvalidReplacementCancelsAndAllowsARetry() throws {
        var state = CrateMediaSessionArtworkState()
        let second = try XCTUnwrap(state.beginRequest(for: "https://example.com/second.jpg"))

        XCTAssertNil(state.beginRequest(for: "%"))
        XCTAssertFalse(state.isCurrent(second.id))
        XCTAssertNil(state.pendingUrl)

        XCTAssertNotNil(state.beginRequest(for: "https://example.com/third.jpg"))
    }

    func testCancelAndStopInvalidateTheCurrentRequest() throws {
        var state = CrateMediaSessionArtworkState()
        let third = try XCTUnwrap(state.beginRequest(for: "https://example.com/third.jpg"))

        state.cancelPendingRequest()
        XCTAssertFalse(state.isCurrent(third.id))
        XCTAssertNil(state.pendingUrl)

        state.stop()
        XCTAssertFalse(state.isCurrent(third.id))
        XCTAssertNil(state.pendingUrl)
    }
}
