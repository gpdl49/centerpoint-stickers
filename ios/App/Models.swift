import Foundation

struct Catalog: Decodable {
    let packs: [CatalogPack]
}

struct CatalogPack: Decodable, Identifiable {
    struct Sticker: Decodable, Identifiable {
        let id: String
        let url: String
        let emojis: [String]
    }

    let id: String
    let name: String
    let publisher: String
    let version: String
    let animated: Bool
    let trayURL: String
    let stickers: [Sticker]

    enum CodingKeys: String, CodingKey {
        case id, name, publisher, version, animated, stickers
        case trayURL = "tray_url"
    }
}

struct PersonalPack: Codable, Identifiable {
    var id = UUID()
    var name: String
    var publisher: String
    var stickers: [Sticker]

    struct Sticker: Codable, Identifiable {
        var id = UUID()
        let image: Data
        let tray: Data
        var emoji = ""
    }

    var export: StickerPack {
        StickerPack(
            identifier: "personal-\(id.uuidString.lowercased())",
            name: name,
            publisher: publisher,
            animated: false,
            tray: stickers.first?.tray ?? Data(),
            stickers: stickers.map { .init(image: $0.image, emojis: $0.emoji.isEmpty ? [] : [$0.emoji]) }
        )
    }
}

struct StickerPack {
    struct Sticker {
        let image: Data
        let emojis: [String]
    }

    let identifier: String
    let name: String
    let publisher: String
    let animated: Bool
    let tray: Data
    let stickers: [Sticker]
}

enum AppIssue: LocalizedError {
    case message(String)
    case signInRequired

    var errorDescription: String? {
        switch self {
        case .message(let text): text
        case .signInRequired: "Your sign-in is no longer valid. Sign in again to send this submission."
        }
    }
}

func publisherKey(_ name: String) -> String {
    name.trimmingCharacters(in: .whitespacesAndNewlines)
        .folding(options: [.caseInsensitive, .widthInsensitive], locale: Locale(identifier: "en_US_POSIX"))
        .precomposedStringWithCanonicalMapping
}
