import AppAuth
import XCTest
@testable import CenterpointStickers

@MainActor
final class SubmitterSessionTests: XCTestCase {
    private let info = [
        "STICKERS_OIDC_ISSUER": "https://identity.example.invalid",
        "STICKERS_OIDC_CLIENT_ID": "ios-test-client",
        "STICKERS_OIDC_PROJECT_ID": "100000000000000001"
    ]

    func testConfigurationNeedsEveryValidValue() throws {
        XCTAssertNotNil(OIDCConfiguration(info: info))
        XCTAssertNil(OIDCConfiguration(info: [:]))
        for key in info.keys {
            XCTAssertNil(OIDCConfiguration(info: info.merging([key: ""]) { $1 }), key)
        }
        XCTAssertNil(OIDCConfiguration(info: info.merging(["STICKERS_OIDC_ISSUER": "http://identity.example.invalid"]) { $1 }))
        XCTAssertNil(OIDCConfiguration(info: info.merging(["STICKERS_OIDC_PROJECT_ID": "1 openid"]) { $1 }))
    }

    func testAuthorizationRequestUsesPKCEAndProjectAudience() throws {
        let configuration = try XCTUnwrap(OIDCConfiguration(info: info))
        let request = AppAuthAuthorizer.request(configuration, service: try service())
        let url = request.externalUserAgentRequestURL()
        let query = try XCTUnwrap(URLComponents(url: XCTUnwrap(url), resolvingAgainstBaseURL: false)?.queryItems)
        let values = Dictionary(uniqueKeysWithValues: query.map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(values["response_type"], "code")
        XCTAssertEqual(values["client_id"], "ios-test-client")
        XCTAssertEqual(values["redirect_uri"], "xyz.vidur.stickers.ios:/oauth2redirect")
        XCTAssertEqual(values["scope"], "openid urn:zitadel:iam:org:project:id:100000000000000001:aud")
        XCTAssertEqual(values["code_challenge_method"], "S256")
        XCTAssertFalse(try XCTUnwrap(values["code_challenge"]).isEmpty)
        XCTAssertFalse(try XCTUnwrap(values["state"]).isEmpty)
        XCTAssertFalse(try XCTUnwrap(values["nonce"]).isEmpty)
        XCTAssertNil(request.clientSecret)
    }

    func testDiscoveredServiceMustMatchTheIssuer() throws {
        let issuer = try XCTUnwrap(URL(string: "https://identity.example.invalid"))
        XCTAssertNoThrow(try AppAuthAuthorizer.validate(service(), issuer: issuer))
        XCTAssertThrowsError(try AppAuthAuthorizer.validate(service(issuer: "https://other.example.invalid"), issuer: issuer))
        XCTAssertThrowsError(try AppAuthAuthorizer.validate(service(token: "http://identity.example.invalid/token"), issuer: issuer))
    }

    func testGrantUsesTheAccessTokenAndDiscoveredRevocationEndpoint() throws {
        let configuration = try XCTUnwrap(OIDCConfiguration(info: info))
        let request = OIDTokenRequest(
            configuration: try service(), grantType: OIDGrantTypeAuthorizationCode, authorizationCode: "code",
            redirectURL: OIDCConfiguration.redirectURL, clientID: configuration.clientID, clientSecret: nil,
            scope: nil, refreshToken: nil, codeVerifier: "verifier", additionalParameters: nil
        )
        func response(_ parameters: [String: NSCopying & NSObjectProtocol]) -> OIDTokenResponse {
            OIDTokenResponse(request: request, parameters: parameters)
        }
        let valid: [String: NSCopying & NSObjectProtocol] = [
            "access_token": "access" as NSString, "id_token": "identity" as NSString,
            "token_type": "Bearer" as NSString, "expires_in": 3600 as NSNumber
        ]
        let grant = try AppAuthAuthorizer.grant(from: response(valid))
        XCTAssertEqual(grant.accessToken, "access")
        XCTAssertEqual(grant.revocationURL?.absoluteString, "https://identity.example.invalid/revoke")
        for key in ["access_token", "token_type", "expires_in"] {
            var incomplete = valid
            incomplete[key] = nil
            XCTAssertThrowsError(try AppAuthAuthorizer.grant(from: response(incomplete)), key)
        }
    }

    func testRevocationSendsThePublicClientInTheBody() throws {
        let url = try XCTUnwrap(URL(string: "https://identity.example.invalid/revoke"))
        let request = AppAuthAuthorizer.revocationRequest(url, token: "a+b/c=", clientID: "ios@test")
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
        XCTAssertEqual(
            request.httpBody.map { String(decoding: $0, as: UTF8.self) },
            "token=a%2Bb%2Fc%3D&token_type_hint=access_token&client_id=ios%40test"
        )
    }

    func testCancellingIsNotAnError() {
        let cancelled = NSError(domain: OIDGeneralErrorDomain, code: OIDErrorCode.userCanceledAuthorizationFlow.rawValue)
        XCTAssertTrue(AppAuthAuthorizer.issue(for: cancelled) is CancellationError)
        let detail = NSError(domain: "provider", code: 1, userInfo: [NSLocalizedDescriptionKey: "secret detail"])
        XCTAssertFalse(AppAuthAuthorizer.issue(for: detail).localizedDescription.contains("secret detail"))
    }

    func testSessionLifecycle() async throws {
        let authorizer = FakeAuthorizer()
        let session = SubmitterSession(configuration: OIDCConfiguration(info: info), authorizer: authorizer)
        XCTAssertEqual(session.state, .signedOut)
        XCTAssertThrowsError(try session.accessToken())

        authorizer.result = .failure(CancellationError())
        try await session.signIn()
        XCTAssertEqual(session.state, .signedOut)

        authorizer.result = .success(.init(accessToken: "access", expiresAt: .now.addingTimeInterval(3600)))
        try await session.signIn()
        XCTAssertEqual(session.state, .signedIn)
        XCTAssertEqual(try session.accessToken(), "access")

        await session.signOut()
        XCTAssertEqual(session.state, .signedOut)
        XCTAssertThrowsError(try session.accessToken())
        XCTAssertEqual(authorizer.revoked, ["access"])
    }

    func testExpiredTokenIsDroppedBeforeSending() async throws {
        let authorizer = FakeAuthorizer()
        authorizer.result = .success(.init(accessToken: "access", expiresAt: .now.addingTimeInterval(60)))
        let session = SubmitterSession(configuration: OIDCConfiguration(info: info), authorizer: authorizer)
        try await session.signIn()
        XCTAssertThrowsError(try session.accessToken(now: .now.addingTimeInterval(45)))
        XCTAssertEqual(session.state, .signedOut)
    }

    func testUnconfiguredBuildCannotSignIn() async throws {
        let session = SubmitterSession(configuration: nil, authorizer: FakeAuthorizer())
        try await session.signIn()
        XCTAssertEqual(session.state, .unavailable)
    }

    private func service(
        issuer: String = "https://identity.example.invalid", token: String = "https://identity.example.invalid/token"
    ) throws -> OIDServiceConfiguration {
        let document = try OIDServiceDiscovery(dictionary: [
            "issuer": issuer, "authorization_endpoint": "https://identity.example.invalid/authorize",
            "token_endpoint": token, "jwks_uri": "https://identity.example.invalid/keys",
            "revocation_endpoint": "https://identity.example.invalid/revoke",
            "response_types_supported": ["code"], "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"]
        ])
        return OIDServiceConfiguration(discoveryDocument: document)
    }
}

@MainActor
private final class FakeAuthorizer: SubmitterAuthorizing {
    var result: Result<AccessGrant, Error> = .failure(CancellationError())
    var revoked: [String] = []

    func authorize(_ configuration: OIDCConfiguration) async throws -> AccessGrant { try result.get() }
    func revoke(_ grant: AccessGrant, clientID: String) async { revoked.append(grant.accessToken) }
}
