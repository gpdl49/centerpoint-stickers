import UIKit

enum WhatsAppPayload {
    static func validateMetadata(identifier: String, name: String, publisher: String, count: Int) throws {
        let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.- ")
        guard !identifier.trimmingCharacters(in: .whitespaces).isEmpty, identifier.count < 128,
              identifier.unicodeScalars.allSatisfy(allowed.contains) else {
            throw AppIssue.message("The sticker pack has an invalid identifier.")
        }
        try validateTitle(name, publisher: publisher)
        guard (3...30).contains(count) else {
            throw AppIssue.message("WhatsApp packs need 3 to 30 stickers.")
        }
    }

    static func validateTitle(_ name: String, publisher: String) throws {
        guard [name, publisher].allSatisfy({
            !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0.count <= 128
        }) else {
            throw AppIssue.message("Enter a name and publisher of up to 128 characters each.")
        }
    }

    static func encode(_ pack: StickerPack) throws -> Data {
        try validateMetadata(
            identifier: pack.identifier, name: pack.name, publisher: pack.publisher, count: pack.stickers.count
        )
        try StickerImages.validateTray(pack.tray)
        var stickers: [[String: Any]] = []
        for sticker in pack.stickers {
            guard sticker.emojis.count <= 3 else {
                throw AppIssue.message("A sticker can have up to three emoji tags.")
            }
            try StickerImages.validateWebP(sticker.image, animated: pack.animated)
            stickers.append(["image_data": sticker.image.base64EncodedString(), "emojis": sticker.emojis])
        }
        return try JSONSerialization.data(withJSONObject: [
            "identifier": pack.identifier,
            "name": pack.name,
            "publisher": pack.publisher,
            "animated_sticker_pack": pack.animated,
            "tray_image": pack.tray.base64EncodedString(),
            "stickers": stickers
        ])
    }
}

@MainActor
struct WhatsAppHandoff {
    static let pasteboardType = "net.whatsapp.third-party.sticker-pack"
    static let url = URL(string: "whatsapp://stickerPack")!

    var canOpen: (URL) -> Bool = UIApplication.shared.canOpenURL
    var write: ([[String: Any]], [UIPasteboard.OptionsKey: Any]) -> Void = { items, options in
        UIPasteboard.general.setItems(items, options: options)
    }
    var open: (URL) async -> Bool = { await UIApplication.shared.open($0) }

    func checkAvailability() throws {
        guard canOpen(Self.url) else {
            throw AppIssue.message("Install WhatsApp on this iPhone to add a sticker pack.")
        }
    }

    func send(_ data: Data, now: Date = Date()) async throws {
        try checkAvailability()
        write([[Self.pasteboardType: data]], [
            .localOnly: true,
            .expirationDate: now.addingTimeInterval(60)
        ])
        guard await open(Self.url) else {
            throw AppIssue.message("WhatsApp could not be opened. Try adding the pack again.")
        }
    }
}
