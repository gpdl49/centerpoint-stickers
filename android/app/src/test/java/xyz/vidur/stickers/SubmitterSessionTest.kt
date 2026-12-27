package xyz.vidur.stickers

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

class SubmitterSessionTest {
    @After fun clear() {
        SubmitterSessions.current(0)?.let(SubmitterSessions::clear)
    }

    @Test fun requiresEverySettingAndRequestsProjectAudience() {
        assertNull(OidcConfig.of("", "", ""))
        assertNull(OidcConfig.of("https://issuer.example", "client", ""))
        assertEquals(
            listOf("openid", "urn:zitadel:iam:org:project:id:123:aud"),
            OidcConfig.of("https://issuer.example", "client", "123")?.scopes,
        )
    }

    @Test fun forgetsSessionShortlyBeforeExpiry() {
        val session = session(expiresAt = 100_000)
        SubmitterSessions.save(session)
        assertSame(session, SubmitterSessions.current(now = 69_999))
        assertNull(SubmitterSessions.current(now = 70_000))
        assertNull(SubmitterSessions.current(now = 0))
    }

    @Test fun clearsOnlyTheExpectedSession() {
        val old = session(expiresAt = 100_000)
        val new = session(expiresAt = 200_000)
        SubmitterSessions.save(new)
        SubmitterSessions.clear(old)
        assertSame(new, SubmitterSessions.current(0))
        SubmitterSessions.clear(new)
        assertNull(SubmitterSessions.current(0))
    }

    @Test fun redactsTokens() {
        assertFalse(session(1).toString().contains("secret"))
    }

    private fun session(expiresAt: Long) = SubmitterSession("secret-access", "secret-id", expiresAt, null)
}
