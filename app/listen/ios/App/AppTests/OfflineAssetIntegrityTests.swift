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

    func testOfflineMediaIsExcludedFromBackup() throws {
        var url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        FileManager.default.createFile(atPath: url.path, contents: Data([1]))
        defer { try? FileManager.default.removeItem(at: url) }

        try OfflineAssetIntegrity.excludeFromBackup(url: url)

        url.removeAllCachedResourceValues()
        let values = try url.resourceValues(forKeys: [.isExcludedFromBackupKey])
        XCTAssertEqual(values.isExcludedFromBackup, true)
    }
}
