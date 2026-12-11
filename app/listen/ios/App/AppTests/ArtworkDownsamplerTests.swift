import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
import XCTest
@testable import App

final class ArtworkDownsamplerTests: XCTestCase {
    func testDecodesLargeArtworkWithinTheRequestedBound() throws {
        let encoded = try makeJpeg(width: 2048, height: 1536)

        let thumbnail = try XCTUnwrap(
            CrateArtworkDownsampler.decode(data: encoded, maxPixelSize: 512)
        )

        XCTAssertLessThanOrEqual(max(thumbnail.width, thumbnail.height), 512)
    }

    private func makeJpeg(width: Int, height: Int) throws -> Data {
        let context = try XCTUnwrap(
            CGContext(
                data: nil,
                width: width,
                height: height,
                bitsPerComponent: 8,
                bytesPerRow: width * 4,
                space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
            )
        )
        context.setFillColor(CGColor(red: 0.1, green: 0.4, blue: 0.8, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        let image = try XCTUnwrap(context.makeImage())

        let encoded = NSMutableData()
        let destination = try XCTUnwrap(
            CGImageDestinationCreateWithData(encoded, UTType.jpeg.identifier as CFString, 1, nil)
        )
        CGImageDestinationAddImage(destination, image, nil)
        XCTAssertTrue(CGImageDestinationFinalize(destination))
        return encoded as Data
    }
}
