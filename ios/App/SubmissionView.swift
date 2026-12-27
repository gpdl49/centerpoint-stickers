import SwiftUI
import UniformTypeIdentifiers

struct SubmissionView: View {
    @State private var file: SubmissionFile?
    @State private var session = SubmitterSession()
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
                    switch session.state {
                    case .unavailable:
                        Text("Sign-in is unavailable in this build.")
                    case .signedOut:
                        Button("Sign In", systemImage: "person.crop.circle", action: signIn)
                    case .signingIn:
                        HStack {
                            ProgressView()
                            Text("Signing in…")
                        }
                    case .signedIn:
                        Label("Signed in", systemImage: "checkmark.circle")
                        Button("Sign Out", role: .destructive, action: signOut)
                    }
                } header: {
                    Text("Account")
                } footer: {
                    Text("You only need to sign in to submit. The app forgets your sign-in when it closes.")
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
                        .disabled(session.state != .signedIn || file == nil || !terms || !rights)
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

    private func signIn() {
        error = nil
        sent = false
        Task {
            do { try await session.signIn() }
            catch { self.error = error.localizedDescription }
        }
    }

    private func signOut() {
        // The next person to sign in must choose their own file and accept the terms themselves.
        clear()
        error = nil
        sent = false
        Task { await session.signOut() }
    }

    private func clear() {
        file = nil
        terms = false
        rights = false
    }

    private func send() {
        guard let file else { return }
        working = true
        sent = false
        error = nil
        Task {
            defer { working = false }
            do {
                try await StickerAPI.shared.submit(
                    file: file, accessToken: session.accessToken(), termsAccepted: terms, rightsConfirmed: rights
                )
                clear()
                sent = true
            } catch {
                if case AppIssue.signInRequired = error { session.expire() }
                self.error = error.localizedDescription
            }
        }
    }
}
