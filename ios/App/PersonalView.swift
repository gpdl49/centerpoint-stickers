import PhotosUI
import SwiftUI

struct PersonalView: View {
    @State private var library = PersonalLibrary()
    @State private var packs: [PersonalPack] = []
    @State private var draft: PersonalPack?
    @State private var error: String?
    @State private var loaded = false

    var body: some View {
        NavigationStack {
            Group {
                if !loaded && error == nil {
                    ProgressView("Opening your packs")
                } else if let error {
                    ContentUnavailableView {
                        Label("Couldn’t open your packs", systemImage: "exclamationmark.circle")
                    } description: {
                        Text(error)
                    } actions: {
                        Button("Try Again") { Task { await reload() } }
                    }
                } else if packs.isEmpty {
                    ContentUnavailableView {
                        Label("No personal packs", systemImage: "square.on.square")
                    } description: {
                        Text("Make a pack from your own photos or artwork.")
                    } actions: {
                        Button("New Pack", systemImage: "plus", action: newPack)
                            .buttonStyle(.borderedProminent)
                    }
                } else {
                    List(packs) { pack in
                        Button {
                            draft = pack
                        } label: {
                            HStack(spacing: 12) {
                                StickerTile(image: pack.stickers.first.flatMap { StickerImages.preview($0.tray, pixels: 96) })
                                    .frame(width: 48)
                                VStack(alignment: .leading) {
                                    Text(pack.name).font(.headline)
                                    Text("\(pack.stickers.count)/30 stickers")
                                        .font(.subheadline).foregroundStyle(.secondary)
                                }
                                Spacer()
                                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
                            }
                            .foregroundStyle(.primary)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .navigationTitle("My Packs")
            .toolbar {
                if loaded {
                    Button("New Pack", systemImage: "plus", action: newPack)
                        .labelStyle(.iconOnly)
                        .accessibilityIdentifier("new-pack")
                }
            }
            .task { await reload() }
            .sheet(item: $draft, onDismiss: { Task { await reload() } }) { pack in
                PackEditor(pack: pack, saved: packs.contains { $0.id == pack.id }, library: library)
            }
        }
    }

    private func newPack() {
        draft = PersonalPack(name: "", publisher: "Personal", stickers: [])
    }

    private func reload() async {
        do {
            packs = try await library.load()
            loaded = true
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct PackEditor: View {
    @State var pack: PersonalPack
    let saved: Bool
    let library: PersonalLibrary

    @Environment(\.dismiss) private var dismiss
    @State private var photos: [PhotosPickerItem] = []
    @State private var working = false
    @State private var notice: String?
    @State private var confirmDelete = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Pack Details") {
                    TextField("Pack name", text: $pack.name)
                    TextField("Publisher", text: $pack.publisher)
                }

                Section {
                    ForEach($pack.stickers) { $sticker in
                        HStack(spacing: 12) {
                            StickerTile(image: StickerImages.preview(sticker.tray, pixels: 96))
                                .frame(width: 46)
                            VStack(alignment: .leading, spacing: 3) {
                                Text(sticker.id == pack.stickers.first?.id ? "Tray icon" : "Sticker")
                                    .font(.subheadline)
                                TextField("Optional emoji", text: $sticker.emoji)
                                    .font(.footnote)
                                    .onChange(of: sticker.emoji) { _, value in
                                        sticker.emoji = String(value.prefix(1)).trimmingCharacters(in: .whitespacesAndNewlines)
                                    }
                            }
                            Menu {
                                if sticker.id != pack.stickers.first?.id {
                                    Button("Use as Tray Icon", systemImage: "photo") {
                                        if let index = pack.stickers.firstIndex(where: { $0.id == sticker.id }) {
                                            pack.stickers.move(fromOffsets: IndexSet(integer: index), toOffset: 0)
                                        }
                                    }
                                }
                                Button("Remove Sticker", systemImage: "trash", role: .destructive) {
                                    pack.stickers.removeAll { $0.id == sticker.id }
                                }
                            } label: {
                                Label("Sticker Options", systemImage: "ellipsis.circle")
                            }
                        }
                    }
                    if pack.stickers.count < 30 {
                        PhotosPicker(
                            selection: $photos,
                            maxSelectionCount: 30 - pack.stickers.count,
                            selectionBehavior: .ordered,
                            matching: .images
                        ) {
                            Label("Add Photos", systemImage: "photo.on.rectangle.angled")
                        }
                    }
                } header: {
                    Text("Stickers (\(pack.stickers.count)/30)")
                } footer: {
                    Text("Use photos or artwork you own. WhatsApp requires at least 3 stickers.")
                }

                Section {
                    AddToWhatsApp(disabled: !canExport) {
                        let export = cleaned.export
                        return try await Task.detached(priority: .userInitiated) { try WhatsAppPayload.encode(export) }.value
                    }
                }

                if saved {
                    Section {
                        Button("Delete Pack", role: .destructive) { confirmDelete = true }
                    }
                }
                if working { ProgressView() }
                if let notice { Text(notice).foregroundStyle(.secondary) }
            }
            .disabled(working)
            .navigationTitle(saved ? "Edit Pack" : "New Pack")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }.disabled(working)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save", action: save)
                        .disabled(working || !nameIsValid)
                }
            }
            .onChange(of: photos) { _, items in
                if !items.isEmpty { addPhotos(items) }
            }
            .confirmationDialog("Delete this personal pack?", isPresented: $confirmDelete, titleVisibility: .visible) {
                Button("Delete", role: .destructive, action: delete)
            }
        }
        .interactiveDismissDisabled(working)
    }

    private var cleaned: PersonalPack {
        var value = pack
        value.name = pack.name.trimmingCharacters(in: .whitespacesAndNewlines)
        value.publisher = pack.publisher.trimmingCharacters(in: .whitespacesAndNewlines)
        return value
    }

    private var nameIsValid: Bool {
        (try? WhatsAppPayload.validateTitle(cleaned.name, publisher: cleaned.publisher)) != nil
    }

    private var canExport: Bool { nameIsValid && (3...30).contains(pack.stickers.count) }

    private func addPhotos(_ items: [PhotosPickerItem]) {
        working = true
        notice = nil
        Task {
            defer {
                photos = []
                working = false
            }
            var failed = 0
            for item in items.prefix(30 - pack.stickers.count) {
                do {
                    guard let data = try await item.loadTransferable(type: Data.self) else {
                        failed += 1
                        continue
                    }
                    let sticker = try await Task.detached(priority: .userInitiated) {
                        try StickerImages.makePersonalSticker(data)
                    }.value
                    pack.stickers.append(sticker)
                } catch {
                    failed += 1
                }
            }
            if failed > 0 {
                notice = "\(failed) selected photo(s) couldn’t be converted. Try a readable still image under 25 MiB."
            }
        }
    }

    private func save() {
        working = true
        notice = nil
        Task {
            defer { working = false }
            do {
                try await library.save(cleaned)
                dismiss()
            } catch { notice = error.localizedDescription }
        }
    }

    private func delete() {
        working = true
        notice = nil
        Task {
            defer { working = false }
            do {
                try await library.delete(pack.id)
                dismiss()
            } catch { notice = error.localizedDescription }
        }
    }
}
