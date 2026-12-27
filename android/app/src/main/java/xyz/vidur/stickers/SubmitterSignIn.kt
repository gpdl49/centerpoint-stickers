package xyz.vidur.stickers

import android.content.Context
import android.content.Intent
import android.net.Uri
import net.openid.appauth.AppAuthConfiguration
import net.openid.appauth.AuthorizationException
import net.openid.appauth.AuthorizationRequest
import net.openid.appauth.AuthorizationResponse
import net.openid.appauth.AuthorizationService
import net.openid.appauth.AuthorizationServiceConfiguration
import net.openid.appauth.EndSessionRequest
import net.openid.appauth.ResponseTypeValues
import net.openid.appauth.TokenResponse
import net.openid.appauth.connectivity.ConnectionBuilder
import net.openid.appauth.connectivity.DefaultConnectionBuilder
import java.io.IOException
import java.net.URLEncoder
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ExecutionException
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

internal const val OIDC_REDIRECT = "xyz.vidur.stickers.android:/oauth2redirect"

internal class SignInException(message: String, cause: Throwable? = null) : IOException(message, cause)

internal data class OidcConfig(val issuer: String, val clientId: String, val projectId: String) {
    val scopes = listOf("openid", "urn:zitadel:iam:org:project:id:$projectId:aud")

    companion object {
        /** Returns null, meaning sign-in is unavailable in this build, unless every value is set. */
        fun of(issuer: String, clientId: String, projectId: String): OidcConfig? =
            if (issuer.isBlank() || clientId.isBlank() || projectId.isBlank()) null
            else OidcConfig(issuer, clientId, projectId)
    }
}

internal class SubmitterSession(
    val accessToken: String,
    val idToken: String,
    val expiresAt: Long,
    val service: AuthorizationServiceConfiguration?,
) {
    // Keeps credentials out of logs and crash reports.
    override fun toString() = "SubmitterSession(redacted)"
}

/** Holds the signed-in submitter for the life of the process. Tokens are never written to storage. */
internal object SubmitterSessions {
    private const val EXPIRY_MARGIN = 30_000L
    private var session: SubmitterSession? = null

    @Synchronized fun current(now: Long = System.currentTimeMillis()): SubmitterSession? {
        if (session?.let { it.expiresAt - EXPIRY_MARGIN <= now } == true) session = null
        return session
    }

    @Synchronized fun save(value: SubmitterSession) {
        session = value
    }

    /** Clears [expected] only, so that a late failure can't discard a newer sign-in. */
    @Synchronized fun clear(expected: SubmitterSession) {
        if (session === expected) session = null
    }
}

/** Browser-based authorization code flow with PKCE. Every method except [close] blocks, so call them off the main thread. */
internal class SubmitterSignIn(
    context: Context,
    private val config: OidcConfig,
    private val connections: ConnectionBuilder = DefaultConnectionBuilder.INSTANCE,
) {
    private val service = AuthorizationService(
        context, AppAuthConfiguration.Builder().setConnectionBuilder(connections).build(),
    )

    fun signInIntent(): Intent = service.getAuthorizationRequestIntent(authorizationRequest())

    fun authorizationRequest(): AuthorizationRequest =
        // AppAuth generates the state, nonce and S256 PKCE verifier.
        AuthorizationRequest.Builder(discover(), config.clientId, ResponseTypeValues.CODE, Uri.parse(OIDC_REDIRECT))
            .setScopes(config.scopes)
            .build()

    fun exchange(response: AuthorizationResponse): SubmitterSession {
        val tokens = await<TokenResponse> { result ->
            service.performTokenRequest(response.createTokenExchangeRequest()) { value, error ->
                result.finish(value, error)
            }
        }
        // AppAuth validates the claims of an ID token only when the response includes one.
        val idToken = tokens.idToken
        val accessToken = tokens.accessToken
        val expiresAt = tokens.accessTokenExpirationTime
        if (idToken.isNullOrEmpty() || accessToken.isNullOrEmpty() || expiresAt == null ||
            !tokens.tokenType.equals("Bearer", ignoreCase = true)
        ) {
            throw SignInException("The sign-in service returned an incomplete response. Try again.")
        }
        return SubmitterSession(accessToken, idToken, expiresAt, response.request.configuration)
    }

    /** Returns whether the service accepted the revocation. */
    fun revoke(session: SubmitterSession): Boolean {
        val endpoint = session.service?.discoveryDoc?.docJson?.optString("revocation_endpoint").orEmpty()
        if (endpoint.isEmpty()) return false
        return try {
            val connection = connections.openConnection(Uri.parse(endpoint))
            try {
                val body = mapOf(
                    "token" to session.accessToken,
                    "token_type_hint" to "access_token",
                    "client_id" to config.clientId,
                ).entries.joinToString("&") { (name, value) -> "$name=${URLEncoder.encode(value, "UTF-8")}" }
                    .toByteArray(Charsets.US_ASCII)
                connection.requestMethod = "POST"
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/x-www-form-urlencoded")
                connection.setFixedLengthStreamingMode(body.size)
                connection.outputStream.use { it.write(body) }
                connection.responseCode in 200..299
            } finally {
                connection.disconnect()
            }
        } catch (_: IOException) {
            false
        } catch (_: IllegalArgumentException) {
            false
        }
    }

    /** Ends the browser's session, or returns null if the service doesn't support that. */
    fun signOutIntent(session: SubmitterSession): Intent? =
        endSessionRequest(session)?.let(service::getEndSessionRequestIntent)

    fun endSessionRequest(session: SubmitterSession): EndSessionRequest? {
        val configuration = session.service?.takeIf { it.endSessionEndpoint?.scheme == "https" } ?: return null
        return EndSessionRequest.Builder(configuration)
            .setIdTokenHint(session.idToken)
            .setPostLogoutRedirectUri(Uri.parse(OIDC_REDIRECT))
            .build()
    }

    fun close() = service.dispose()

    private fun discover(): AuthorizationServiceConfiguration {
        val found = await<AuthorizationServiceConfiguration> { result ->
            AuthorizationServiceConfiguration.fetchFromIssuer(
                Uri.parse(config.issuer), { value, error -> result.finish(value, error) }, connections,
            )
        }
        if (found.discoveryDoc?.issuer != config.issuer ||
            found.authorizationEndpoint.scheme != "https" || found.tokenEndpoint.scheme != "https"
        ) {
            throw SignInException("The sign-in service configuration is invalid.")
        }
        return found
    }

    private fun <T> CompletableFuture<T>.finish(value: T?, error: AuthorizationException?) {
        if (value != null) complete(value)
        else completeExceptionally(error ?: IllegalStateException("AppAuth returned no result."))
    }

    private fun <T> await(start: (CompletableFuture<T>) -> Unit): T {
        val result = CompletableFuture<T>()
        start(result)
        return try {
            result.get(60, TimeUnit.SECONDS)
        } catch (error: ExecutionException) {
            throw SignInException(explain(error.cause), error.cause)
        } catch (error: TimeoutException) {
            throw SignInException("The sign-in service didn’t respond. Try again.", error)
        }
    }

    companion object {
        /** Explains a failure without including server-supplied text. */
        fun explain(error: Throwable?): String = when {
            error !is AuthorizationException -> "Sign-in failed. Try again."
            error == AuthorizationException.GeneralErrors.USER_CANCELED_AUTH_FLOW -> "Sign-in was canceled."
            error == AuthorizationException.GeneralErrors.NETWORK_ERROR ->
                "The sign-in service is unreachable. Check your connection and try again."
            error == AuthorizationException.AuthorizationRequestErrors.ACCESS_DENIED ->
                "This account can’t sign in to submit artwork."
            else -> "Sign-in failed. Try again."
        }
    }
}
