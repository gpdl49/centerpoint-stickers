import AppAuth
import Observation
import UIKit

struct OIDCConfiguration: Equatable, Sendable {
    static let redirectURL = URL(string: "xyz.vidur.stickers.ios:/oauth2redirect")!

    let issuer: URL
    let clientID: String
    let projectID: String

    /// Returns nil when the build has no complete configuration, which leaves sign-in unavailable.
    init?(info: [String: Any]) {
        guard let issuer = (info["STICKERS_OIDC_ISSUER"] as? String).flatMap({ URL(string: $0) }),
              issuer.scheme == "https", issuer.host?.isEmpty == false,
              issuer.user == nil, issuer.query == nil, issuer.fragment == nil,
              let clientID = info["STICKERS_OIDC_CLIENT_ID"] as? String, !clientID.isEmpty,
              let projectID = info["STICKERS_OIDC_PROJECT_ID"] as? String, !projectID.isEmpty,
              projectID.utf8.allSatisfy({ (48...57).contains($0) }) else { return nil }
        self.issuer = issuer
        self.clientID = clientID
        self.projectID = projectID
    }

    var scopes: [String] {
        [OIDScopeOpenID, "urn:zitadel:iam:org:project:id:\(projectID):aud"]
    }
}

struct AccessGrant: Sendable {
    let accessToken: String
    let expiresAt: Date
    var revocationURL: URL?
}

@MainActor
protocol SubmitterAuthorizing {
    func authorize(_ configuration: OIDCConfiguration) async throws -> AccessGrant
    func revoke(_ grant: AccessGrant, clientID: String) async
}

/// Holds the submitter's access token in memory only. Browsing never touches this.
@MainActor
@Observable
final class SubmitterSession {
    enum State { case unavailable, signedOut, signingIn, signedIn }

    private(set) var state: State
    @ObservationIgnored private let configuration: OIDCConfiguration?
    @ObservationIgnored private let authorizer: SubmitterAuthorizing
    @ObservationIgnored private var grant: AccessGrant?

    init(
        configuration: OIDCConfiguration? = OIDCConfiguration(info: Bundle.main.infoDictionary ?? [:]),
        authorizer: SubmitterAuthorizing? = nil
    ) {
        self.configuration = configuration
        self.authorizer = authorizer ?? AppAuthAuthorizer()
        state = configuration == nil ? .unavailable : .signedOut
    }

    /// Signs in through the system browser. Cancelling returns to the signed-out state without an error.
    func signIn() async throws {
        guard state == .signedOut, let configuration else { return }
        state = .signingIn
        do {
            grant = try await authorizer.authorize(configuration)
            state = .signedIn
        } catch {
            state = .signedOut
            if !(error is CancellationError) { throw error }
        }
    }

    func accessToken(now: Date = .now) throws -> String {
        guard let grant else { throw AppIssue.message("Sign in before sending a submission.") }
        guard grant.expiresAt > now.addingTimeInterval(30) else {
            expire()
            throw AppIssue.signInRequired
        }
        return grant.accessToken
    }

    /// Drops a token that has expired or that the API refused.
    func expire() {
        guard grant != nil else { return }
        grant = nil
        state = .signedOut
    }

    /// Forgets the token at once, then asks the issuer to revoke it. Sign-out succeeds locally even when offline.
    func signOut() async {
        guard let grant, let configuration else { return }
        expire()
        await authorizer.revoke(grant, clientID: configuration.clientID)
    }
}

/// Authorization code flow with PKCE through AppAuth and ASWebAuthenticationSession.
@MainActor
final class AppAuthAuthorizer: SubmitterAuthorizing {
    private let session: URLSession
    private var flow: OIDExternalUserAgentSession?

    init(session: URLSession = StickerAPI.privateSession()) {
        self.session = session
    }

    func authorize(_ configuration: OIDCConfiguration) async throws -> AccessGrant {
        guard let presenter = Self.presenter else {
            throw AppIssue.message("Sign-in couldn’t open. Try again.")
        }
        // AppAuth uses this for discovery and the code exchange, so neither is cached or redirected.
        OIDURLSessionProvider.setSession(session)
        let service = try await discover(configuration.issuer)
        let request = Self.request(configuration, service: service)
        defer { flow = nil }
        let response: OIDTokenResponse = try await withCheckedThrowingContinuation { continuation in
            // The private browser session leaves no sign-in cookies behind after the sheet closes.
            flow = OIDAuthState.authState(
                byPresenting: request, presenting: presenter, prefersEphemeralSession: true
            ) { state, error in
                if let response = state?.lastTokenResponse {
                    continuation.resume(returning: response)
                } else {
                    continuation.resume(throwing: Self.issue(for: error))
                }
            }
        }
        return try Self.grant(from: response)
    }

    func revoke(_ grant: AccessGrant, clientID: String) async {
        guard let url = grant.revocationURL else { return }
        // Best effort. The app has already forgotten the token.
        _ = try? await session.data(for: Self.revocationRequest(url, token: grant.accessToken, clientID: clientID))
    }

    private func discover(_ issuer: URL) async throws -> OIDServiceConfiguration {
        let service: OIDServiceConfiguration = try await withCheckedThrowingContinuation { continuation in
            OIDAuthorizationService.discoverConfiguration(forIssuer: issuer) { service, error in
                if let service {
                    continuation.resume(returning: service)
                } else {
                    continuation.resume(throwing: Self.issue(for: error))
                }
            }
        }
        try Self.validate(service, issuer: issuer)
        return service
    }

    /// AppAuth checks the ID token against the discovered issuer, so the discovered issuer must be ours.
    nonisolated static func validate(_ service: OIDServiceConfiguration, issuer: URL) throws {
        guard service.issuer == issuer,
              service.authorizationEndpoint.scheme == "https", service.tokenEndpoint.scheme == "https" else {
            throw AppIssue.message("The sign-in service returned an unexpected configuration.")
        }
    }

    /// AppAuth adds the state, nonce and S256 code challenge.
    nonisolated static func request(
        _ configuration: OIDCConfiguration, service: OIDServiceConfiguration
    ) -> OIDAuthorizationRequest {
        OIDAuthorizationRequest(
            configuration: service, clientId: configuration.clientID, scopes: configuration.scopes,
            redirectURL: OIDCConfiguration.redirectURL, responseType: OIDResponseTypeCode, additionalParameters: nil
        )
    }

    nonisolated static func grant(from response: OIDTokenResponse) throws -> AccessGrant {
        guard let token = response.accessToken, !token.isEmpty,
              response.tokenType?.lowercased() == "bearer",
              let expiresAt = response.accessTokenExpirationDate else {
            throw AppIssue.message("The sign-in service returned an unusable response.")
        }
        let endpoint = response.request.configuration.discoveryDocument?.discoveryDictionary["revocation_endpoint"]
        let revocationURL = (endpoint as? String).flatMap { URL(string: $0) }.flatMap { $0.scheme == "https" ? $0 : nil }
        return AccessGrant(accessToken: token, expiresAt: expiresAt, revocationURL: revocationURL)
    }

    nonisolated static func revocationRequest(_ url: URL, token: String, clientID: String) -> URLRequest {
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        let body = [("token", token), ("token_type_hint", "access_token"), ("client_id", clientID)]
            .map { "\($0)=\($1.addingPercentEncoding(withAllowedCharacters: allowed) ?? "")" }
            .joined(separator: "&")
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data(body.utf8)
        return request
    }

    /// Maps AppAuth errors to fixed text, so provider responses never reach the screen.
    nonisolated static func issue(for error: Error?) -> Error {
        guard let error = error as NSError? else { return AppIssue.message("Sign-in failed. Try again.") }
        if error.domain == OIDGeneralErrorDomain {
            switch error.code {
            case OIDErrorCode.userCanceledAuthorizationFlow.rawValue: return CancellationError()
            case OIDErrorCode.networkError.rawValue:
                return AppIssue.message("The sign-in service couldn’t be reached. Check your connection and try again.")
            default: break
            }
        }
        if error.domain == OIDOAuthAuthorizationErrorDomain,
           error.code == OIDErrorCodeOAuthAuthorization.accessDenied.rawValue {
            return AppIssue.message("Your account can’t submit stickers. Contact the operator.")
        }
        return AppIssue.message("Sign-in failed. Try again.")
    }

    private static var presenter: UIViewController? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let window = scenes.first { $0.activationState == .foregroundActive }?.keyWindow
        var controller = window?.rootViewController
        while let presented = controller?.presentedViewController { controller = presented }
        return controller
    }
}
