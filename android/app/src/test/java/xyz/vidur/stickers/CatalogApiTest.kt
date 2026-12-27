package xyz.vidur.stickers

import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.IOException

class CatalogApiTest {
    private lateinit var server: MockWebServer
    private lateinit var api: CatalogApi

    @Before fun startServer() {
        server = MockWebServer()
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when (request.path) {
                "/v1/packs" -> MockResponse().setBody(catalog)
                "/media/tray.png" -> MockResponse().setBody("four")
                "/v1/submissions", "/v1/reports" -> MockResponse().setResponseCode(202).setBody("{}")
                "/redirect" -> MockResponse().setResponseCode(302).addHeader("Location", "/media/tray.png")
                else -> MockResponse().setResponseCode(404)
            }
        }
        server.start()
        api = CatalogApi(server.url("/").toUri())
    }

    @After fun stopServer() {
        if (::server.isInitialized) server.shutdown()
    }

    @Test fun readsCatalogAndRelativeMedia() {
        val pack = parseCatalog(api.catalog()).single()
        assertEquals("slug", pack.id)
        assertEquals("1", pack.version)
        assertFalse(pack.animated)
        assertEquals(listOf("🙂"), pack.stickers.single().emojis)
        val request = server.takeRequest()
        assertEquals("GET", request.method)
        assertNull(request.getHeader("Authorization"))
        assertArrayEquals("four".toByteArray(), api.asset(pack.trayUrl, 4))
        assertThrows(IllegalArgumentException::class.java) { api.asset(pack.trayUrl, 3) }
    }

    @Test fun postsReportAsJsonAnonymously() {
        api.report("slug", "  Original work attribution concern  ")
        val request = server.takeRequest()
        val body = JSONObject(request.body.readUtf8())
        assertEquals("POST", request.method)
        assertNull(request.getHeader("Authorization"))
        assertTrue(request.getHeader("Content-Type").orEmpty().startsWith("application/json"))
        assertEquals("slug", body.getString("pack_id"))
        assertEquals("Original work attribution concern", body.getString("reason"))
    }

    @Test fun postsMultipartWithBinaryFileAndBothConsents() {
        val file = byteArrayOf(0, -1, 1)
        api.submit(file, "image/webp", "test-access-token", terms = true, rights = true)
        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("Bearer test-access-token", request.getHeader("Authorization"))
        assertTrue(request.getHeader("Content-Type").orEmpty().startsWith("multipart/form-data; boundary="))
        val parts = request.body.readString(Charsets.ISO_8859_1)
        assertTrue(parts.contains("name=\"terms_accepted\"\r\n\r\ntrue"))
        assertTrue(parts.contains("name=\"rights_confirmed\"\r\n\r\ntrue"))
        assertTrue(parts.contains("name=\"file\"; filename=\"sticker.webp\""))
        assertTrue(parts.contains("Content-Type: image/webp\r\n\r\n" + file.toString(Charsets.ISO_8859_1)))
    }

    @Test fun rejectsMissingConsentWithoutSendingAndRejectsForeignOrRedirectedMedia() {
        assertThrows(IllegalArgumentException::class.java) {
            api.submit(byteArrayOf(0), "image/png", "test-access-token", terms = true, rights = false)
        }
        assertThrows(IllegalArgumentException::class.java) { api.asset("https://example.invalid/tray.png", 100) }
        assertEquals(0, server.requestCount)
        assertThrows(IOException::class.java) { api.asset("/redirect", 100) }
        assertEquals(1, server.requestCount)
    }

    @Test fun distinguishesRejectedSessionFromDeniedAccount() {
        fun submitWithStatus(code: Int) {
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest) = MockResponse().setResponseCode(code)
            }
            api.submit(byteArrayOf(0), "image/png", "test-access-token", terms = true, rights = true)
        }
        assertThrows(SessionRejectedException::class.java) { submitWithStatus(401) }
        listOf(403, 503).forEach { code ->
            val error = assertThrows(IOException::class.java) { submitWithStatus(code) }
            assertFalse(error is SessionRejectedException)
        }
    }

    @Test fun rejectsUnsafeTokensWithoutSending() {
        listOf("", "a b", "a\r\nX-Injected: 1", "a".repeat(MAX_ACCESS_TOKEN + 1)).forEach { token ->
            assertThrows(IllegalArgumentException::class.java) {
                api.submit(byteArrayOf(0), "image/png", token, terms = true, rights = true)
            }
        }
        assertEquals(0, server.requestCount)
    }

    private companion object {
        const val catalog = """{"packs":[{"id":"slug","name":"Title","publisher":"Centerpoint",
            "version":"1","animated":false,"tray_url":"/media/tray.png",
            "stickers":[{"id":"original","url":"/media/original.webp","emojis":["🙂"]}]}]}"""
    }
}
