import Foundation
import UniformTypeIdentifiers

struct StickerAPI: Sendable {
    static let shared = StickerAPI()
    static let submissionLimit = 20 * 1024 * 1024

    let baseURL: URL
    private let session: URLSession

    init(
        baseURL: URL = URL(string: "https://stickers.vidur.xyz")!,
        session: URLSession? = nil
    ) {
        self.baseURL = baseURL
        self.session = session ?? Self.privateSession()
    }

    /// Keeps no cookies or cache and never follows a redirect with a credential.
    static func privateSession() -> URLSession {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 90
        return URLSession(configuration: configuration, delegate: RejectRedirects(), delegateQueue: nil)
    }

    func catalog() async throws -> [CatalogPack] {
        let request = URLRequest(url: baseURL.appending(path: "v1/packs"))
        let data = try await read(request, limit: 4 * 1024 * 1024)
        return try JSONDecoder().decode(Catalog.self, from: data).packs
    }

    func media(_ path: String, limit: Int = StickerImages.animatedLimit) async throws -> Data {
        guard let url = URL(string: path, relativeTo: baseURL)?.absoluteURL,
              url.scheme == baseURL.scheme, url.host?.lowercased() == baseURL.host?.lowercased(),
              (url.port ?? 443) == (baseURL.port ?? 443), url.user == nil, url.password == nil else {
            throw AppIssue.message("This pack has an invalid media URL.")
        }
        return try await read(URLRequest(url: url), limit: limit)
    }

    func export(_ pack: CatalogPack) async throws -> Data {
        try WhatsAppPayload.validateMetadata(
            identifier: pack.id, name: pack.name, publisher: pack.publisher, count: pack.stickers.count
        )
        let tray = try await media(pack.trayURL, limit: StickerImages.trayLimit)
        var stickers: [StickerPack.Sticker] = []
        for sticker in pack.stickers {
            let limit = pack.animated ? StickerImages.animatedLimit : StickerImages.staticLimit
            let data = try await media(sticker.url, limit: limit)
            stickers.append(.init(image: data, emojis: sticker.emojis))
        }
        return try WhatsAppPayload.encode(.init(
            identifier: pack.id, name: pack.name, publisher: pack.publisher,
            animated: pack.animated, tray: tray, stickers: stickers
        ))
    }

    func report(packID: String, reason: String) async throws {
        let reason = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !reason.isEmpty, reason.count <= 500 else {
            throw AppIssue.message("Enter a reason of up to 500 characters.")
        }
        var request = URLRequest(url: baseURL.appending(path: "v1/reports"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(["pack_id": packID, "reason": reason])
        _ = try await read(request, limit: 64 * 1024)
    }

    func submit(file: SubmissionFile, accessToken: String, termsAccepted: Bool, rightsConfirmed: Bool) async throws {
        guard !accessToken.isEmpty, accessToken.utf8.allSatisfy({ (33...126).contains($0) }) else {
            throw AppIssue.signInRequired
        }
        guard termsAccepted, rightsConfirmed else {
            throw AppIssue.message("Accept the submission terms and confirm your rights before sending.")
        }
        let boundary = UUID().uuidString
        let filename = file.name.replacingOccurrences(
            of: #"[^A-Za-z0-9._-]"#, with: "_", options: .regularExpression
        )
        let mime = UTType(filenameExtension: (filename as NSString).pathExtension)?.preferredMIMEType
            ?? "application/octet-stream"
        var body = Data()
        for field in ["terms_accepted", "rights_confirmed"] {
            body.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(field)\"\r\n\r\ntrue\r\n".utf8))
        }
        let partHeader = "--\(boundary)\r\n"
            + "Content-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"\r\n"
            + "Content-Type: \(mime)\r\n\r\n"
        body.append(Data(partHeader.utf8))
        body.append(file.data)
        body.append(Data("\r\n--\(boundary)--\r\n".utf8))

        var request = URLRequest(url: baseURL.appending(path: "v1/submissions"))
        request.httpMethod = "POST"
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        request.httpBody = body
        _ = try await read(request, limit: 64 * 1024)
    }

    private func read(_ request: URLRequest, limit: Int) async throws -> Data {
        let (bytes, response) = try await session.bytes(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw AppIssue.message("The server returned an invalid response.")
        }
        switch http.statusCode {
        case 200..<300: break
        case 401 where request.value(forHTTPHeaderField: "Authorization") != nil:
            throw AppIssue.signInRequired
        case 403 where request.value(forHTTPHeaderField: "Authorization") != nil:
            throw AppIssue.message("Your account can’t submit stickers. Contact the operator.")
        case 503 where request.value(forHTTPHeaderField: "Authorization") != nil:
            throw AppIssue.message("Submissions are unavailable right now. Try again later.")
        case 413: throw AppIssue.message("The server rejected the file size.")
        case 429: throw AppIssue.message("Too many requests. Try again in a moment.")
        default: throw AppIssue.message("The server returned HTTP \(http.statusCode).")
        }
        guard response.expectedContentLength <= limit else {
            throw AppIssue.message("The server response exceeds the size limit.")
        }
        var data = Data()
        for try await byte in bytes {
            guard data.count < limit else {
                throw AppIssue.message("The server response exceeds the size limit.")
            }
            data.append(byte)
        }
        return data
    }
}

private final class RejectRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

struct SubmissionFile: Sendable {
    let name: String
    let data: Data

    init(name: String, data: Data) throws {
        guard !data.isEmpty, data.count <= StickerAPI.submissionLimit else {
            throw AppIssue.message("Choose a file between 1 byte and 20 MiB.")
        }
        self.name = name
        self.data = data
    }

    static func read(_ url: URL) async throws -> Self {
        try await Task.detached(priority: .userInitiated) {
            let hasAccess = url.startAccessingSecurityScopedResource()
            defer { if hasAccess { url.stopAccessingSecurityScopedResource() } }
            var coordinationError: NSError?
            var result: Result<Self, Error>?
            NSFileCoordinator().coordinate(readingItemAt: url, options: [], error: &coordinationError) { item in
                result = Result {
                    let file = try FileHandle(forReadingFrom: item)
                    defer { try? file.close() }
                    let data = try file.read(upToCount: StickerAPI.submissionLimit + 1) ?? Data()
                    return try Self(name: url.lastPathComponent, data: data)
                }
            }
            if let coordinationError { throw coordinationError }
            guard let result else { throw AppIssue.message("The selected file could not be opened.") }
            return try result.get()
        }.value
    }
}
