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

    func testOfflineArtworkInsideTheOfflineRootIsAccepted() throws {
        let root = try makeOfflineRoot()
        var state = CrateMediaSessionArtworkState(offlineRoot: root)
        let cover = root.appendingPathComponent("profile/cover.jpg")

        XCTAssertNotNil(state.beginRequest(for: cover.absoluteString))
    }

    func testFilesOutsideTheOfflineRootAreRejected() throws {
        let root = try makeOfflineRoot()
        var state = CrateMediaSessionArtworkState(offlineRoot: root)
        let sibling = root.deletingLastPathComponent().appendingPathComponent("offline-media-evil/cover.jpg")
        let traversal = URL(string: root.absoluteString + "../secret.jpg")!

        XCTAssertNil(state.beginRequest(for: sibling.absoluteString))
        XCTAssertNil(state.beginRequest(for: traversal.absoluteString))
        XCTAssertNil(state.beginRequest(for: "file:///etc/hosts"))
        XCTAssertNil(state.beginRequest(for: "ftp://example.com/cover.jpg"))
    }

    func testASymlinkEscapingTheOfflineRootIsRejected() throws {
        let root = try makeOfflineRoot()
        let outside = root.deletingLastPathComponent().appendingPathComponent("outside", isDirectory: true)
        try FileManager.default.createDirectory(at: outside, withIntermediateDirectories: true)
        let link = root.appendingPathComponent("link", isDirectory: true)
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: outside)
        var state = CrateMediaSessionArtworkState(offlineRoot: root)

        XCTAssertNil(state.beginRequest(for: link.appendingPathComponent("cover.jpg").absoluteString))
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

    private func makeOfflineRoot() throws -> URL {
        let base = FileManager.default.temporaryDirectory
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        let root = base.appendingPathComponent("offline-media", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: base) }
        return root
    }
}
