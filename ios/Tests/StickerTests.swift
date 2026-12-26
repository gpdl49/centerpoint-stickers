import UIKit
import XCTest
import libwebp
@testable import CenterpointStickers

final class StickerTests: XCTestCase {
    func testPersonalPhotoConversionAndPayload() throws {
        let sticker = try makeSticker()
        let pack = PersonalPack(name: "Shapes", publisher: "Personal", stickers: [sticker, sticker, sticker])
        let data = try WhatsAppPayload.encode(pack.export)
        let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(payload["identifier"] as? String, pack.export.identifier)
        XCTAssertEqual(payload["name"] as? String, "Shapes")
        XCTAssertEqual(payload["publisher"] as? String, "Personal")
        XCTAssertEqual(payload["animated_sticker_pack"] as? Bool, false)
        XCTAssertEqual(payload["tray_image"] as? String, sticker.tray.base64EncodedString())
        let entries = try XCTUnwrap(payload["stickers"] as? [[String: Any]])
        XCTAssertEqual(entries.count, 3)
        XCTAssertEqual(entries.first?["image_data"] as? String, sticker.image.base64EncodedString())
        XCTAssertEqual(entries.first?["emojis"] as? [String], ["🙂"])
        sticker.image.withUnsafeBytes { data in
            var width: Int32 = 0
            var height: Int32 = 0
            let image = WebPDecodeRGBA(data.bindMemory(to: UInt8.self).baseAddress, data.count, &width, &height)
            defer { WebPFree(image) }
            XCTAssertEqual(width, 512)
            XCTAssertEqual(height, 512)
            XCTAssertEqual(image?[3], 0)
        }
    }

    func testAnimatedWebPAndPackValidation() throws {
        let url = try XCTUnwrap(Bundle(for: Self.self).url(forResource: "original-motion", withExtension: "webp"))
        let animation = try Data(contentsOf: url)
        let still = try makeSticker()
        let motion = StickerPack.Sticker(image: animation, emojis: [])
        let pack = StickerPack(
            identifier: "shapes", name: "Shapes", publisher: "Centerpoint", animated: true,
            tray: still.tray, stickers: [motion, motion, motion]
        )
        let data = try WhatsAppPayload.encode(pack)
        let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(payload["animated_sticker_pack"] as? Bool, true)
        XCTAssertThrowsError(try StickerImages.validateWebP(animation, animated: false))
        XCTAssertThrowsError(try StickerImages.validateWebP(still.image, animated: true))
        XCTAssertThrowsError(try StickerImages.validateWebP(Data(animation.prefix(35)), animated: true))
    }

    func testMalformedDimensionsLimitsAndTags() throws {
        let sticker = try makeSticker()
        XCTAssertThrowsError(try StickerImages.makePersonalSticker(Data()))
        XCTAssertThrowsError(try StickerImages.validateTray(sticker.image))
        XCTAssertThrowsError(try StickerImages.validateTray(makePNG()))
        XCTAssertThrowsError(try StickerImages.validateWebP(sticker.tray, animated: false))
        XCTAssertThrowsError(try StickerImages.validateWebP(Data(repeating: 0, count: StickerImages.staticLimit + 1), animated: false))
        for count in [2, 31] {
            XCTAssertThrowsError(try WhatsAppPayload.validateMetadata(identifier: "pack", name: "Name", publisher: "Publisher", count: count))
        }
        XCTAssertThrowsError(try WhatsAppPayload.validateMetadata(identifier: "bad/id", name: "Name", publisher: "Publisher", count: 3))
        XCTAssertThrowsError(try WhatsAppPayload.validateTitle("  ", publisher: "Publisher"))
        let invalid = StickerPack.Sticker(image: sticker.image, emojis: ["🙂", "🙃", "❤️", "✨"])
        XCTAssertThrowsError(try WhatsAppPayload.encode(
            .init(identifier: "pack", name: "Title", publisher: "Publisher", animated: false,
                  tray: sticker.tray, stickers: [invalid, invalid, invalid])
        ))
    }

    @MainActor
    func testHandoffWritesBeforeOpenAndUsesDeviceLocalExpiry() async throws {
        var handoff = WhatsAppHandoff()
        var events: [String] = []
        let payload = Data("payload".utf8)
        let now = Date(timeIntervalSince1970: 500)
        handoff.canOpen = { url in
            XCTAssertEqual(url.absoluteString, "whatsapp://stickerPack")
            events.append("check")
            return true
        }
        handoff.write = { items, options in
            events.append("write")
            XCTAssertEqual(items.count, 1)
            XCTAssertEqual(items[0]["net.whatsapp.third-party.sticker-pack"] as? Data, payload)
            XCTAssertEqual(options[.localOnly] as? Bool, true)
            XCTAssertEqual(options[.expirationDate] as? Date, now.addingTimeInterval(60))
        }
        handoff.open = { url in
            XCTAssertEqual(url.absoluteString, "whatsapp://stickerPack")
            events.append("open")
            return true
        }
        try await handoff.send(payload, now: now)
        XCTAssertEqual(events, ["check", "write", "open"])
    }

    @MainActor
    func testMissingWhatsAppDoesNotWritePasteboard() async {
        var handoff = WhatsAppHandoff()
        handoff.canOpen = { _ in false }
        handoff.write = { _, _ in XCTFail("Pasteboard should only be written when WhatsApp is available.") }
        handoff.open = { _ in XCTFail("Unexpected open"); return false }
        do {
            try await handoff.send(Data())
            XCTFail("Expected a missing WhatsApp error.")
        } catch {
            XCTAssertTrue(error.localizedDescription.contains("Install WhatsApp"))
        }
    }

    func testPackPersistsAndEditsKeepIdentifier() async throws {
        let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = PersonalLibrary(directory: directory)
        let sticker = try makeSticker()
        var pack = PersonalPack(name: "Draft", publisher: "Personal", stickers: [sticker])
        try await store.save(pack)
        let reopened = PersonalLibrary(directory: directory)
        let before = try await reopened.load()
        XCTAssertEqual(before.first?.id, pack.id)
        XCTAssertEqual(before.first?.stickers.first?.image, sticker.image)
        let backupFlag = try directory.resourceValues(forKeys: [.isExcludedFromBackupKey])
        XCTAssertEqual(backupFlag.isExcludedFromBackup, true)

        pack.name = "Revised"
        try await reopened.save(pack)
        let after = try await store.load()
        XCTAssertEqual(after.map(\.name), ["Revised"])
        XCTAssertEqual(after.first?.export.identifier, before.first?.export.identifier)
        try await store.delete(pack.id)
        let remaining = try await reopened.load()
        XCTAssertTrue(remaining.isEmpty)
    }

    func testPublisherKeysNormalizeCaseAndSpacing() {
        XCTAssertEqual(publisherKey(" Centerpoint\n"), publisherKey("CENTERPOINT"))
        XCTAssertEqual(publisherKey("Café"), publisherKey("CAFE\u{301}"))
        XCTAssertNotEqual(publisherKey("Cafe"), publisherKey("Café"))
    }

    private func makeSticker() throws -> PersonalPack.Sticker {
        var sticker = try StickerImages.makePersonalSticker(makePNG())
        sticker.emoji = "🙂"
        return sticker
    }

    private func makePNG() -> Data {
        UIGraphicsImageRenderer(size: CGSize(width: 320, height: 160)).pngData { context in
            UIColor.systemOrange.setFill()
            context.cgContext.fillEllipse(in: CGRect(x: 12, y: 12, width: 296, height: 136))
        }
    }
}
