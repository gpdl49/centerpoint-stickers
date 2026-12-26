import SwiftUI

@main
struct CenterpointApp: App {
    var body: some Scene {
        WindowGroup {
            TabView {
                CatalogView()
                    .tabItem { Label("Browse", systemImage: "square.grid.2x2") }
                PersonalView()
                    .tabItem { Label("My Packs", systemImage: "square.on.square") }
                SubmissionView()
                    .tabItem { Label("Submit", systemImage: "arrow.up.document") }
            }
            .tint(Color(red: 0.72, green: 0.25, blue: 0.13))
        }
    }
}

struct StickerTile: View {
    var image: CGImage?
    var label: String?
    var loading = false

    var body: some View {
        RoundedRectangle(cornerRadius: 16)
            .fill(Color.primary.opacity(0.055))
            .aspectRatio(1, contentMode: .fit)
            .overlay {
                if let image {
                    Image(decorative: image, scale: 1)
                        .resizable()
                        .scaledToFit()
                        .padding(5)
                } else if loading {
                    ProgressView()
                } else {
                    Image(systemName: "photo")
                        .foregroundStyle(.secondary)
                }
            }
            .accessibilityHidden(label == nil)
            .accessibilityLabel(label ?? "")
    }
}

struct CatalogImage: View {
    let path: String
    let version: String
    var label: String?
    @State private var image: CGImage?
    @State private var loading = true

    private struct MediaRevision: Equatable {
        let path: String
        let version: String
    }

    var body: some View {
        StickerTile(image: image, label: label, loading: loading)
            .task(id: MediaRevision(path: path, version: version)) {
                loading = true
                image = nil
                do {
                    let data = try await StickerAPI.shared.media(path)
                    try Task.checkCancellation()
                    image = StickerImages.preview(data)
                } catch {}
                if !Task.isCancelled { loading = false }
            }
    }
}

struct AddToWhatsApp: View {
    var disabled = false
    var payload: () async throws -> Data

    @State private var busy = false
    @State private var error: String?

    var body: some View {
        Button {
            busy = true
            Task {
                defer { busy = false }
                do {
                    let handoff = WhatsAppHandoff()
                    try handoff.checkAvailability()
                    let data = try await payload()
                    try await handoff.send(data)
                } catch {
                    self.error = error.localizedDescription
                }
            }
        } label: {
            Group {
                if busy {
                    HStack {
                        ProgressView().tint(.white)
                        Text("Preparing pack…")
                    }
                } else {
                    Label("Add to WhatsApp", systemImage: "arrow.up.right.square")
                }
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 5)
        }
        .buttonStyle(.borderedProminent)
        .disabled(disabled || busy)
        .alert("Couldn’t open WhatsApp", isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
            Button("OK", role: .cancel) { error = nil }
        } message: {
            Text(error ?? "")
        }
    }
}
