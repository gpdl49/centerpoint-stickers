import SwiftUI

struct CatalogView: View {
    @AppStorage("blockedPublishers") private var blockedData = Data()
    @State private var packs: [CatalogPack]?
    @State private var error: String?
    @State private var loading = false
    @State private var query = ""
    @State private var showBlocks = false

    private var blocked: [String: String] {
        (try? JSONDecoder().decode([String: String].self, from: blockedData)) ?? [:]
    }

    private var results: [CatalogPack] {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return (packs ?? []).filter { pack in
            guard blocked[publisherKey(pack.publisher)] == nil else { return false }
            return term.isEmpty || pack.name.localizedCaseInsensitiveContains(term)
                || pack.publisher.localizedCaseInsensitiveContains(term)
                || pack.stickers.contains { $0.emojis.contains(term) }
        }
    }

    var body: some View {
        NavigationStack {
            Group {
                if let error, packs == nil {
                    ContentUnavailableView {
                        Label("Catalog unavailable", systemImage: "wifi.exclamationmark")
                    } description: {
                        Text(error)
                    } actions: {
                        Button("Try Again") { Task { await reload() } }
                    }
                } else if packs == nil {
                    ProgressView("Loading catalog")
                } else if results.isEmpty {
                    if query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        ContentUnavailableView("No packs to show", systemImage: "square.grid.2x2", description: Text("New packs appear here after review."))
                    } else {
                        ContentUnavailableView.search(text: query)
                    }
                } else {
                    ScrollView {
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 16)], spacing: 20) {
                            ForEach(results) { pack in
                                NavigationLink {
                                    CatalogDetail(pack: pack) { updateBlock(pack.publisher, isBlocked: true) }
                                } label: {
                                    VStack(alignment: .leading, spacing: 6) {
                                        CatalogImage(path: pack.trayURL, version: pack.version)
                                        Text(pack.name).font(.headline).lineLimit(2)
                                        Text(pack.publisher).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                                        Text("\(pack.stickers.count) stickers\(pack.animated ? " · Animated" : "")")
                                            .font(.caption).foregroundStyle(.secondary)
                                    }
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .padding(16)
                    }
                }
            }
            .navigationTitle("Browse Packs")
            .searchable(text: $query, prompt: "Name, publisher, or emoji")
            .refreshable { await reload() }
            .task { if packs == nil { await reload() } }
            .toolbar {
                Menu {
                    Button("Refresh Catalog", systemImage: "arrow.clockwise") { Task { await reload() } }
                    Button("Blocked Publishers", systemImage: "hand.raised") { showBlocks = true }
                } label: {
                    Label("Catalog Options", systemImage: "ellipsis.circle")
                }
            }
            .alert("Refresh failed", isPresented: Binding(
                get: { error != nil && packs != nil },
                set: { if !$0 { error = nil } }
            )) {
                Button("OK", role: .cancel) { error = nil }
            } message: {
                Text(error ?? "")
            }
            .sheet(isPresented: $showBlocks) {
                NavigationStack {
                    Group {
                        if blocked.isEmpty {
                            ContentUnavailableView("No blocked publishers", systemImage: "hand.raised")
                        } else {
                            List(blocked.values.sorted(), id: \.self) { publisher in
                                HStack {
                                    Text(publisher)
                                    Spacer()
                                    Button("Unblock") { updateBlock(publisher, isBlocked: false) }
                                        .buttonStyle(.bordered)
                                }
                            }
                        }
                    }
                    .navigationTitle("Blocked Publishers")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar { Button("Done") { showBlocks = false } }
                }
            }
        }
    }

    private func reload() async {
        guard !loading else { return }
        loading = true
        defer { loading = false }
        do {
            let latest = try await StickerAPI.shared.catalog()
            try Task.checkCancellation()
            packs = latest
            error = nil
        } catch {
            if !Task.isCancelled { self.error = error.localizedDescription }
        }
    }

    private func updateBlock(_ publisher: String, isBlocked: Bool) {
        var entries = blocked
        entries[publisherKey(publisher)] = isBlocked ? publisher : nil
        blockedData = (try? JSONEncoder().encode(entries)) ?? blockedData
    }
}

private struct CatalogDetail: View {
    let pack: CatalogPack
    let block: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var showReport = false
    @State private var showBlock = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(spacing: 16) {
                    CatalogImage(path: pack.trayURL, version: pack.version).frame(width: 76)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(pack.name).font(.title2.bold())
                        Text(pack.publisher).foregroundStyle(.secondary)
                        Text(pack.animated ? "Animated · Preview frames shown" : "Static")
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                }
                AddToWhatsApp { try await StickerAPI.shared.export(pack) }
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 92), spacing: 12)], spacing: 12) {
                    ForEach(Array(pack.stickers.enumerated()), id: \.offset) { index, sticker in
                        let tags = sticker.emojis.joined(separator: " ")
                        CatalogImage(
                            path: sticker.url, version: pack.version,
                            label: tags.isEmpty ? "Sticker \(index + 1)" : "Sticker \(index + 1), \(tags)"
                        )
                    }
                }
            }
            .padding(16)
        }
        .navigationTitle("Sticker Pack")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            Menu {
                Button("Report Pack", systemImage: "flag") { showReport = true }
                Button("Block Publisher", systemImage: "hand.raised", role: .destructive) { showBlock = true }
            } label: {
                Label("Pack Options", systemImage: "ellipsis.circle")
            }
        }
        .confirmationDialog("Block \(pack.publisher)?", isPresented: $showBlock, titleVisibility: .visible) {
            Button("Block Publisher", role: .destructive) {
                block()
                dismiss()
            }
        } message: {
            Text("Packs from this publisher will be hidden on this device.")
        }
        .sheet(isPresented: $showReport) { ReportView(packID: pack.id) }
    }
}

private struct ReportView: View {
    let packID: String
    @Environment(\.dismiss) private var dismiss
    @State private var reason = ""
    @State private var sending = false
    @State private var sent = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                TextField("Why are you reporting this pack?", text: $reason, axis: .vertical)
                    .lineLimit(3...7)
                if let error { Text(error).foregroundStyle(.red) }
                if sent {
                    Label("Report sent", systemImage: "checkmark.circle")
                } else {
                    Button(sending ? "Sending…" : "Send Report") {
                        sending = true
                        error = nil
                        Task {
                            defer { sending = false }
                            do {
                                try await StickerAPI.shared.report(packID: packID, reason: reason)
                                sent = true
                            } catch { self.error = error.localizedDescription }
                        }
                    }
                    .disabled(sending || reason.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || reason.count > 500)
                }
            }
            .disabled(sending)
            .navigationTitle("Report Pack")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() }.disabled(sending) }
        }
        .interactiveDismissDisabled(sending)
    }
}
