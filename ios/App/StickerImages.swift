import ImageIO
import UIKit
import UniformTypeIdentifiers
import libwebp

enum StickerImages {
    static let staticLimit = 100 * 1024
    static let animatedLimit = 500 * 1024
    static let trayLimit = 50 * 1024
    static let inputLimit = 25 * 1024 * 1024

    static func preview(_ data: Data, pixels: Int = 256) -> CGImage? {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: pixels,
            kCGImageSourceShouldCacheImmediately: true
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    }

    static func makePersonalSticker(_ data: Data) throws -> PersonalPack.Sticker {
        guard data.count <= inputLimit, let image = preview(data, pixels: 512) else {
            throw AppIssue.message("Choose a readable photo under 25 MiB.")
        }
        for inset in [16, 48, 80] {
            guard let context = canvas(image, size: 512, inset: inset),
                  let backing = context.data else { break }
            defer { withExtendedLifetime(context) {} }
            let pixels = backing.assumingMemoryBound(to: UInt8.self)
            // Core Graphics draws premultiplied alpha. WebP expects straight RGBA.
            for offset in stride(from: 0, to: 512 * 512 * 4, by: 4) {
                let alpha = Int(pixels[offset + 3])
                guard alpha > 0, alpha < 255 else { continue }
                for channel in offset..<(offset + 3) {
                    pixels[channel] = UInt8(min(255, (Int(pixels[channel]) * 255 + alpha / 2) / alpha))
                }
            }
            for quality: Float in [85, 65, 45, 25] {
                var output: UnsafeMutablePointer<UInt8>?
                let count = WebPEncodeRGBA(pixels, 512, 512, 512 * 4, quality, &output)
                guard let output else { continue }
                defer { WebPFree(output) }
                if count > 0, count <= staticLimit,
                   let trayImage = canvas(image, size: 96, inset: 4)?.makeImage(),
                   let tray = UIImage(cgImage: trayImage).pngData(), tray.count <= trayLimit {
                    return .init(image: Data(bytes: output, count: count), tray: tray)
                }
            }
        }
        throw AppIssue.message("This photo could not be compressed into a WhatsApp sticker.")
    }

    private static func canvas(_ image: CGImage, size: Int, inset: Int) -> CGContext? {
        guard let canvas = CGContext(
            data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: size * 4,
            space: CGColorSpace(name: CGColorSpace.sRGB)!,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
        ) else { return nil }

        let scale = CGFloat(size - inset * 2) / CGFloat(max(image.width, image.height))
        let width = CGFloat(image.width) * scale
        let height = CGFloat(image.height) * scale
        canvas.clear(CGRect(x: 0, y: 0, width: size, height: size))
        canvas.interpolationQuality = .high
        canvas.draw(image, in: CGRect(
            x: (CGFloat(size) - width) / 2,
            y: (CGFloat(size) - height) / 2,
            width: width,
            height: height
        ))
        return canvas
    }

    static func validateTray(_ data: Data) throws {
        guard data.count <= trayLimit, let source = CGImageSourceCreateWithData(data as CFData, nil),
              CGImageSourceGetType(source) as String? == UTType.png.identifier,
              CGImageSourceGetCount(source) == 1,
              let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              properties[kCGImagePropertyPixelWidth] as? Int == 96,
              properties[kCGImagePropertyPixelHeight] as? Int == 96,
              CGImageSourceCreateImageAtIndex(source, 0, nil) != nil else {
            throw AppIssue.message("The tray icon must be a static 96 × 96 PNG up to 50 KiB.")
        }
    }

    static func validateWebP(_ data: Data, animated: Bool) throws {
        let limit = animated ? animatedLimit : staticLimit
        guard data.count <= limit else {
            throw AppIssue.message("A sticker exceeds the \(limit / 1024) KiB limit.")
        }

        try data.withUnsafeBytes { buffer in
            guard let bytes = buffer.bindMemory(to: UInt8.self).baseAddress,
                  buffer.count >= 12, buffer.prefix(4).elementsEqual("RIFF".utf8),
                  buffer[8..<12].elementsEqual("WEBP".utf8) else {
                throw AppIssue.message("Every sticker must be a WebP image.")
            }
            var webp = WebPData(bytes: bytes, size: data.count)
            guard let demux = WebPDemux(&webp) else {
                throw AppIssue.message("The pack contains unreadable WebP data.")
            }
            defer { WebPDemuxDelete(demux) }

            let flags = WebPDemuxGetI(demux, WEBP_FF_FORMAT_FLAGS)
            guard (flags & UInt32(ANIMATION_FLAG.rawValue) != 0) == animated else {
                throw AppIssue.message("All stickers must match the pack’s static or animated setting.")
            }
            guard WebPDemuxGetI(demux, WEBP_FF_CANVAS_WIDTH) == 512,
                  WebPDemuxGetI(demux, WEBP_FF_CANVAS_HEIGHT) == 512 else {
                throw AppIssue.message("Every sticker must be 512 × 512 pixels.")
            }

            var frame = WebPIterator()
            guard WebPDemuxGetFrame(demux, 1, &frame) != 0 else {
                throw AppIssue.message("The pack contains an unreadable WebP frame.")
            }
            defer { WebPDemuxReleaseIterator(&frame) }

            var duration = 0
            repeat {
                if animated {
                    duration += Int(frame.duration)
                    guard frame.duration >= 8, duration <= 10_000 else {
                        throw AppIssue.message("Animations need frames of at least 8 ms and must end within 10 seconds.")
                    }
                }
                guard frame.complete != 0,
                      let decoded = WebPDecodeRGBA(frame.fragment.bytes, frame.fragment.size, nil, nil) else {
                    throw AppIssue.message("The pack contains an unreadable WebP frame.")
                }
                WebPFree(decoded)
            } while WebPDemuxNextFrame(&frame) != 0
        }
    }
}
