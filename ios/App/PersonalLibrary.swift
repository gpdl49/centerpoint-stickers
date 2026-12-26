import Foundation

actor PersonalLibrary {
    private var directory: URL

    init(directory: URL? = nil) {
        self.directory = directory ?? URL.applicationSupportDirectory.appending(path: "PersonalPacks", directoryHint: .isDirectory)
    }

    func load() throws -> [PersonalPack] {
        try prepareDirectory()
        return try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "json" }
            .map { try JSONDecoder().decode(PersonalPack.self, from: Data(contentsOf: $0)) }
            .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    func save(_ pack: PersonalPack) throws {
        try WhatsAppPayload.validateTitle(pack.name, publisher: pack.publisher)
        guard pack.stickers.count <= 30 else {
            throw AppIssue.message("A personal pack can have up to 30 stickers.")
        }
        try prepareDirectory()
        let data = try JSONEncoder().encode(pack)
        try data.write(to: path(pack.id), options: [.atomic, .completeFileProtection])
    }

    func delete(_ id: UUID) throws {
        try FileManager.default.removeItem(at: path(id))
    }

    private func prepareDirectory() throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try directory.setResourceValues(values)
    }

    private func path(_ id: UUID) -> URL {
        directory.appending(path: id.uuidString).appendingPathExtension("json")
    }
}
