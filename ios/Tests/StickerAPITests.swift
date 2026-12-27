import UIKit
import XCTest
@testable import CenterpointStickers

final class StickerAPITests: XCTestCase {
    func testCatalogContractAndRelativeMedia() async throws {
        let api = stub { request in
            XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
            XCTAssertEqual(request.httpMethod, "GET")
            switch request.url?.path {
            case "/v1/packs":
                return (200, Data("""
                    {"packs":[{"id":"slug","name":"Title","publisher":"Centerpoint","version":"1","animated":false,"tray_url":"/media/icon.png","stickers":[{"id":"id","url":"/media/id.webp","emojis":["🙂"]}]}]}
                    """.utf8))
            case "/media/icon.png": return (200, Data([1, 2, 3]))
            default: XCTFail("Unexpected request"); return (404, Data())
            }
        }
        let packs = try await api.catalog()
        XCTAssertEqual(packs.map(\.id), ["slug"])
        let pack = try XCTUnwrap(packs.first)
        XCTAssertEqual(pack.version, "1")
        XCTAssertEqual(pack.stickers.first?.emojis, ["🙂"])
        let data = try await api.media(pack.trayURL)
        XCTAssertEqual(data, Data([1, 2, 3]))
    }

    func testCatalogExportUsesTheSelectedPacksMedia() async throws {
        let png = UIGraphicsImageRenderer(size: CGSize(width: 140, height: 140)).pngData { context in
            UIColor.systemTeal.setFill()
            context.cgContext.fillEllipse(in: CGRect(x: 12, y: 12, width: 116, height: 116))
        }
        let sticker = try StickerImages.makePersonalSticker(png)
        let api = stub { request in
            switch request.url?.path {
            case "/media/tray.png": return (200, sticker.tray)
            case "/media/a.webp", "/media/b.webp", "/media/c.webp": return (200, sticker.image)
            default: XCTFail("Unexpected media request"); return (404, Data())
            }
        }
        let pack = CatalogPack(
            id: "shapes", name: "Shapes", publisher: "Centerpoint", version: "2", animated: false,
            trayURL: "/media/tray.png", stickers: [
                .init(id: "a", url: "/media/a.webp", emojis: ["🟢"]),
                .init(id: "b", url: "/media/b.webp", emojis: ["🔶"]),
                .init(id: "c", url: "/media/c.webp", emojis: [])
            ]
        )
        let data = try await api.export(pack)
        let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let entries = try XCTUnwrap(payload["stickers"] as? [[String: Any]])
        XCTAssertEqual(payload["identifier"] as? String, "shapes")
        XCTAssertEqual(payload["tray_image"] as? String, sticker.tray.base64EncodedString())
        XCTAssertEqual(entries.compactMap { $0["emojis"] as? [String] }, [["🟢"], ["🔶"], []])
    }

    func testSubmissionHasOnlyDocumentedFieldsAndAccessToken() async throws {
        let api = stub { request in
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.url?.path, "/v1/submissions")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer fixture.access-token")
            let contentType = try XCTUnwrap(request.value(forHTTPHeaderField: "Content-Type"))
            let boundary = try XCTUnwrap(contentType.components(separatedBy: "boundary=").last)
            XCTAssertTrue(contentType.hasPrefix("multipart/form-data;"))
            let expected = """
                --\(boundary)\r
                Content-Disposition: form-data; name="terms_accepted"\r
                \r
                true\r
                --\(boundary)\r
                Content-Disposition: form-data; name="rights_confirmed"\r
                \r
                true\r
                --\(boundary)\r
                Content-Disposition: form-data; name="file"; filename="my_pack.zip"\r
                Content-Type: application/zip\r
                \r
                original fixture bytes\r
                --\(boundary)--\r

                """
            XCTAssertEqual(String(decoding: try Self.body(request), as: UTF8.self), expected)
            return (201, Data())
        }
        let file = try SubmissionFile(name: "my pack.zip", data: Data("original fixture bytes".utf8))
        try await api.submit(file: file, accessToken: "fixture.access-token", termsAccepted: true, rightsConfirmed: true)
    }

    func testReportJSONWithoutAuthorization() async throws {
        let api = stub { request in
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.url?.path, "/v1/reports")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
            XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
            let report = try JSONDecoder().decode([String: String].self, from: Self.body(request))
            XCTAssertEqual(report, ["pack_id": "slug", "reason": "Fixture reason"])
            return (204, Data())
        }
        try await api.report(packID: "slug", reason: " Fixture reason\n")
    }

    func testRejectsOffOriginMediaAndIncompleteConsent() async throws {
        let api = stub { _ in XCTFail("Unexpected network request"); return (500, Data()) }
        await expectError { _ = try await api.media("https://example.org/media/icon.png") }
        await expectError { _ = try await api.media("//example.org/media/icon.png") }
        await expectError { _ = try await api.media("https://stickers.vidur.xyz:444/media/icon.png") }
        let file = try SubmissionFile(name: "fixture.png", data: Data([1]))
        await expectError { try await api.submit(file: file, accessToken: "fixture-token", termsAccepted: true, rightsConfirmed: false) }
        await expectError { try await api.submit(file: file, accessToken: "fixture-token", termsAccepted: false, rightsConfirmed: true) }
        await expectError { try await api.submit(file: file, accessToken: "tok\nen", termsAccepted: true, rightsConfirmed: true) }
        await expectError { try await api.report(packID: "slug", reason: "  ") }
    }

    func testOnlyARefusedTokenAsksForSignIn() async throws {
        let file = try SubmissionFile(name: "fixture.png", data: Data([1]))
        for (status, needsSignIn) in [(401, true), (403, false), (503, false)] {
            let api = stub { _ in (status, Data()) }
            do {
                try await api.submit(file: file, accessToken: "fixture-token", termsAccepted: true, rightsConfirmed: true)
                XCTFail("Expected HTTP \(status) to fail.")
            } catch {
                if case AppIssue.signInRequired = error { XCTAssertTrue(needsSignIn) } else { XCTAssertFalse(needsSignIn) }
            }
        }
    }

    func testOversizedAndNonSuccessfulResponses() async {
        let api = stub { request in
            if request.url?.path == "/media/oversize" { return (200, Data(repeating: 1, count: 5)) }
            return (503, Data())
        }
        await expectError { _ = try await api.media("/media/oversize", limit: 4) }
        await expectError { _ = try await api.catalog() }
    }

    private func expectError(_ operation: () async throws -> Void) async {
        do {
            try await operation()
            XCTFail("Expected request to fail.")
        } catch {}
    }

    private func stub(_ handler: @escaping (URLRequest) throws -> (Int, Data)) -> StickerAPI {
        FixtureProtocol.handler = handler
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [FixtureProtocol.self]
        return StickerAPI(session: URLSession(configuration: configuration))
    }

    private static func body(_ request: URLRequest) throws -> Data {
        if let data = request.httpBody { return data }
        let stream = try XCTUnwrap(request.httpBodyStream)
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while true {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count < 0 { throw try XCTUnwrap(stream.streamError) }
            if count == 0 { return data }
            data.append(contentsOf: buffer.prefix(count))
        }
    }
}

private final class FixtureProtocol: URLProtocol {
    static var handler: ((URLRequest) throws -> (Int, Data))?

    override class func canInit(with request: URLRequest) -> Bool { true }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        do {
            let handler = try XCTUnwrap(Self.handler)
            let (status, data) = try handler(request)
            let url = try XCTUnwrap(request.url)
            let response = try XCTUnwrap(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}
