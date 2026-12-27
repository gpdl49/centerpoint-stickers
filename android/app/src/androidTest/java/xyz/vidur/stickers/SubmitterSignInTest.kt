package xyz.vidur.stickers

import android.content.Intent
import android.net.Uri
import android.util.Base64
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.TextView
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import net.openid.appauth.AuthorizationRequest
import net.openid.appauth.AuthorizationResponse
import net.openid.appauth.connectivity.ConnectionBuilder
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import java.net.URL
import java.security.MessageDigest
import javax.net.ssl.HttpsURLConnection

@RunWith(AndroidJUnit4::class)
class SubmitterSignInTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext
    private val server = MockWebServer()
    private lateinit var issuer: String
    private lateinit var advertisedIssuer: String
    private lateinit var signIn: SubmitterSignIn
    private var nonce: String? = null
    private var includeIdToken = true

    @Before fun start() {
        val certificate = HeldCertificate.Builder().addSubjectAlternativeName("localhost").build()
        val serverTls = HandshakeCertificates.Builder().heldCertificate(certificate).build()
        val clientTls = HandshakeCertificates.Builder().addTrustedCertificate(certificate.certificate).build()
        server.useHttps(serverTls.sslSocketFactory(), false)
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when (request.path) {
                "/.well-known/openid-configuration" -> MockResponse().setBody(discovery())
                "/oauth/v2/token" -> MockResponse().setBody(tokens())
                "/oauth/v2/revoke" -> MockResponse()
                else -> MockResponse().setResponseCode(404)
            }
        }
        server.start()
        issuer = "https://localhost:${server.port}"
        advertisedIssuer = issuer
        val connections = ConnectionBuilder { uri ->
            (URL(uri.toString()).openConnection() as HttpsURLConnection).apply {
                sslSocketFactory = clientTls.sslSocketFactory()
                instanceFollowRedirects = false
            }
        }
        signIn = SubmitterSignIn(context, OidcConfig(issuer, "android-client", "123"), connections)
    }

    @After fun stop() {
        signIn.close()
        server.shutdown()
        SubmitterSessions.current(0)?.let(SubmitterSessions::clear)
        MainActivity.oidcConfig = null
    }

    @Test fun completesPkceFlowThenRevokesAndEndsSession() {
        val request = signIn.authorizationRequest()
        val url = request.toUri()
        assertEquals("$issuer/oauth/v2/authorize", url.buildUpon().clearQuery().build().toString())
        assertEquals("code", url.getQueryParameter("response_type"))
        assertEquals("android-client", url.getQueryParameter("client_id"))
        assertEquals("xyz.vidur.stickers.android:/oauth2redirect", url.getQueryParameter("redirect_uri"))
        assertEquals("openid urn:zitadel:iam:org:project:id:123:aud", url.getQueryParameter("scope"))
        assertEquals("S256", url.getQueryParameter("code_challenge_method"))
        assertFalse(url.getQueryParameter("state").isNullOrEmpty())
        assertFalse(url.getQueryParameter("nonce").isNullOrEmpty())
        server.takeRequest()

        nonce = request.nonce
        val session = signIn.exchange(authorized(request))
        assertEquals("access", session.accessToken)
        val exchange = form(server.takeRequest())
        assertEquals("code-1", exchange.getQueryParameter("code"))
        assertEquals("android-client", exchange.getQueryParameter("client_id"))
        assertNull(exchange.getQueryParameter("client_secret"))
        val verifier = exchange.getQueryParameter("code_verifier").orEmpty()
        assertEquals(
            url.getQueryParameter("code_challenge"),
            base64(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray())),
        )

        assertTrue(signIn.revoke(session))
        val revocation = form(server.takeRequest())
        assertEquals("access", revocation.getQueryParameter("token"))
        assertEquals("android-client", revocation.getQueryParameter("client_id"))

        val end = requireNotNull(signIn.endSessionRequest(session)).toUri()
        assertEquals("$issuer/oidc/v1/end_session", end.buildUpon().clearQuery().build().toString())
        assertEquals(session.idToken, end.getQueryParameter("id_token_hint"))
        assertEquals("xyz.vidur.stickers.android:/oauth2redirect", end.getQueryParameter("post_logout_redirect_uri"))
    }

    @Test fun rejectsWrongNonceMissingIdTokenAndForeignIssuer() {
        val request = signIn.authorizationRequest()
        nonce = "someone-else"
        assertThrows(SignInException::class.java) { signIn.exchange(authorized(request)) }
        nonce = request.nonce
        includeIdToken = false
        assertThrows(SignInException::class.java) { signIn.exchange(authorized(request)) }
        advertisedIssuer = "https://other.example"
        assertThrows(SignInException::class.java) { signIn.authorizationRequest() }
    }

    @Test fun onlyTheAppReceivesItsRedirect() {
        val redirect = Intent(Intent.ACTION_VIEW, Uri.parse(OIDC_REDIRECT)).addCategory(Intent.CATEGORY_BROWSABLE)
        val receivers = context.packageManager.queryIntentActivities(redirect, 0).map { it.activityInfo }
        assertEquals(listOf(context.packageName), receivers.map { it.packageName })
        assertEquals("net.openid.appauth.RedirectUriReceiverActivity", receivers.single().name)
    }

    @Test fun submitTabRequiresSignInAndKeepsConsents() {
        MainActivity.oidcConfig = OidcConfig(issuer, "android-client", "123")
        withActivity { activity ->
            assertNotNull(activity.view("Refresh"))
            requireNotNull(activity.view("Submit")).performClick()
            assertNotNull(activity.view("Sign in"))
            assertNull(activity.view("Sign out"))
            assertNotNull(activity.view("Read submission terms"))
            val consents = activity.views().filterIsInstance<CheckBox>()
            assertEquals(2, consents.size)
            assertTrue(consents.none { it.isChecked })

            SubmitterSessions.save(SubmitterSession("access", "id", Long.MAX_VALUE, null))
            requireNotNull(activity.view("My packs")).performClick()
            requireNotNull(activity.view("Submit")).performClick()
            assertNull(activity.view("Sign in"))
            requireNotNull(activity.view("Sign out")).performClick()
            assertNull(SubmitterSessions.current())
            assertNotNull(activity.view("Sign in"))
        }
    }

    @Test fun unconfiguredBuildKeepsBrowsingAndDisablesSubmissions() {
        MainActivity.oidcConfig = null
        withActivity { activity ->
            assertNotNull(activity.view("Refresh"))
            requireNotNull(activity.view("Submit")).performClick()
            assertNull(activity.view("Sign in"))
            assertNull(activity.view("Send submission"))
        }
    }

    private fun withActivity(check: (MainActivity) -> Unit) {
        val intent = Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        val activity = instrumentation.startActivitySync(intent) as MainActivity
        try {
            instrumentation.runOnMainSync { check(activity) }
        } finally {
            instrumentation.runOnMainSync { activity.finish() }
        }
    }

    private fun MainActivity.views(): List<View> {
        fun walk(view: View): List<View> =
            listOf(view) + if (view is ViewGroup) (0 until view.childCount).flatMap { walk(view.getChildAt(it)) } else emptyList()
        return walk(window.decorView)
    }

    private fun MainActivity.view(text: String) =
        views().filterIsInstance<TextView>().firstOrNull { it.text.toString() == text }

    private fun authorized(request: AuthorizationRequest) =
        AuthorizationResponse.Builder(request).setAuthorizationCode("code-1").setState(request.state).build()

    private fun form(request: RecordedRequest) = Uri.parse("https://form.example/?${request.body.readUtf8()}")

    private fun base64(bytes: ByteArray) =
        Base64.encodeToString(bytes, Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP)

    private fun discovery() = JSONObject()
        .put("issuer", advertisedIssuer)
        .put("authorization_endpoint", "$issuer/oauth/v2/authorize")
        .put("token_endpoint", "$issuer/oauth/v2/token")
        .put("revocation_endpoint", "$issuer/oauth/v2/revoke")
        .put("end_session_endpoint", "$issuer/oidc/v1/end_session")
        .put("jwks_uri", "$issuer/oauth/v2/keys")
        .put("response_types_supported", JSONArray(listOf("code")))
        .put("subject_types_supported", JSONArray(listOf("public")))
        .put("id_token_signing_alg_values_supported", JSONArray(listOf("RS256")))
        .toString()

    private fun tokens(): String {
        val now = System.currentTimeMillis() / 1000
        val claims = JSONObject().put("iss", issuer).put("sub", "user").put("aud", JSONArray(listOf("android-client", "123")))
            .put("iat", now).put("exp", now + 600).put("nonce", nonce)
        val idToken = listOf("""{"alg":"RS256"}""", claims.toString()).joinToString(".") { base64(it.toByteArray()) } + ".sig"
        return JSONObject().put("access_token", "access").put("token_type", "Bearer").put("expires_in", 600)
            .apply { if (includeIdToken) put("id_token", idToken) }.toString()
    }
}
