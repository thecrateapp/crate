import XCTest
@testable import App

final class OfflineAssetIntegrityTests: XCTestCase {
    func testAByteForByteSizeMatchIsValid() {
        XCTAssertTrue(OfflineAssetIntegrity.isValid(size: 3, expected: 3))
    }

    func testANonEmptyFileWithoutAnExpectedSizeIsValid() {
        XCTAssertTrue(OfflineAssetIntegrity.isValid(size: 5, expected: 0))
    }

    func testAnEmptyFileIsNeverValid() {
        XCTAssertFalse(OfflineAssetIntegrity.isValid(size: 0, expected: 3))
        XCTAssertFalse(OfflineAssetIntegrity.isValid(size: 0, expected: 0))
    }

    func testASizeMismatchIsInvalid() {
        XCTAssertFalse(OfflineAssetIntegrity.isValid(size: 4, expected: 3))
    }

    func testVerificationReportsAnInvalidFileWithoutDeletingIt() throws {
        let root = try makeRoot()
        let file = root.appendingPathComponent("offline-media/profile/truncated.flac")
        try FileManager.default.createDirectory(
            at: file.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        FileManager.default.createFile(atPath: file.path, contents: Data([1, 2]))

        let results = CrateOfflineIntegrityPlugin.verify(
            [["path": "offline-media/profile/truncated.flac", "expectedBytes": 4096]],
            root: root
        )

        XCTAssertEqual(results.first?["exists"] as? Bool, true)
        XCTAssertEqual(results.first?["valid"] as? Bool, false)
        XCTAssertTrue(FileManager.default.fileExists(atPath: file.path))
    }

    func testVerificationTreatsAPathEscapingTheRootAsMissing() throws {
        let root = try makeRoot()
        let outside = root.deletingLastPathComponent().appendingPathComponent("outside.flac")
        FileManager.default.createFile(atPath: outside.path, contents: Data([1]))
        addTeardownBlock { try? FileManager.default.removeItem(at: outside) }

        let results = CrateOfflineIntegrityPlugin.verify([["path": "../outside.flac"]], root: root)

        XCTAssertEqual(results.first?["exists"] as? Bool, false)
    }

    func testContainmentResolvesSymlinksOutOfTheRoot() throws {
        let root = try makeRoot()
        let outside = root.deletingLastPathComponent()
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: outside, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: outside) }
        let link = root.appendingPathComponent("link")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: outside)

        XCTAssertFalse(OfflineAssetIntegrity.isContained(link.appendingPathComponent("a.flac"), in: root))
        XCTAssertTrue(OfflineAssetIntegrity.isContained(root.appendingPathComponent("a/b.flac"), in: root))
    }

    func testOfflineMediaIsExcludedFromBackup() throws {
        var url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        FileManager.default.createFile(atPath: url.path, contents: Data([1]))
        defer { try? FileManager.default.removeItem(at: url) }

        try OfflineAssetIntegrity.excludeFromBackup(url: url)

        url.removeAllCachedResourceValues()
        let values = try url.resourceValues(forKeys: [.isExcludedFromBackupKey])
        XCTAssertEqual(values.isExcludedFromBackup, true)
    }

    private func makeRoot() throws -> URL {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return root
    }
}
