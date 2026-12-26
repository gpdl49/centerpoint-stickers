import SwiftUI
import UniformTypeIdentifiers

struct SubmissionView: View {
    @State private var file: SubmissionFile?
    @State private var invite = ""
    @State private var terms = false
    @State private var rights = false
    @State private var picking = false
    @State private var working = false
    @State private var sent = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Button(file == nil ? "Choose File" : "Choose Another File", systemImage: "paperclip") {
                        picking = true
                    }
                    if let selected = file {
                        LabeledContent("Selected file", value: selected.name)
                        Button("Remove File", role: .destructive) { file = nil }
                    }
                } header: {
                    Text("File")
                } footer: {
                    Text("Choose the submission file requested by the operator, up to 20 MiB.")
                }
                Section {
                    SecureField("Operator invite", text: $invite)
                        .textContentType(.none)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .privacySensitive()
                } header: {
                    Text("Invite")
                }
                Section {
                    Toggle("I accept the submission terms", isOn: $terms)
                    Toggle("I own the work or have permission to distribute it", isOn: $rights)
                } header: {
                    Text("Submission Terms")
                } footer: {
                    Text("Submit only authorized material. Keep private information, chat content, and abusive or illegal material out of submissions. The operator may review and reject submissions before publication.")
                }
                Section {
                    Button(working ? "Working…" : "Send for Review", action: send)
                        .disabled(file == nil || invite.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !terms || !rights)
                    if sent {
                        Label("Submission sent for review", systemImage: "checkmark.circle")
                    }
                    if let error { Text(error).foregroundStyle(.red) }
                }
            }
            .disabled(working)
            .navigationTitle("Submit a Pack")
            .fileImporter(isPresented: $picking, allowedContentTypes: [.data]) { result in
                switch result {
                case .success(let url):
                    working = true
                    file = nil
                    error = nil
                    sent = false
                    Task {
                        defer { working = false }
                        do { file = try await SubmissionFile.read(url) }
                        catch { self.error = error.localizedDescription }
                    }
                case .failure(let error):
                    if (error as NSError).code != NSUserCancelledError {
                        self.error = error.localizedDescription
                    }
                }
            }
        }
    }

    private func send() {
        guard let file else { return }
        working = true
        sent = false
        error = nil
        Task {
            defer { working = false }
            do {
                try await StickerAPI.shared.submit(file: file, invite: invite, termsAccepted: terms, rightsConfirmed: rights)
                self.file = nil
                invite = ""
                terms = false
                rights = false
                sent = true
            } catch {
                self.error = error.localizedDescription
            }
        }
    }
}
