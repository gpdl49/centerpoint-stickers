package xyz.vidur.stickers

import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URI
import java.util.UUID

internal data class CatalogSticker(val id: String, val url: String, val emojis: List<String>)

internal data class CatalogPack(
    val id: String,
    val name: String,
    val publisher: String,
    val version: String,
    val animated: Boolean,
    val trayUrl: String,
    val stickers: List<CatalogSticker>,
)

internal fun parseCatalog(json: String): List<CatalogPack> {
    val packs = JSONObject(json).getJSONArray("packs")
    return List(packs.length()) { index ->
        val pack = packs.getJSONObject(index)
        val stickers = pack.getJSONArray("stickers")
        CatalogPack(
            pack.getString("id"),
            pack.getString("name"),
            pack.getString("publisher"),
            pack.getString("version"),
            pack.getBoolean("animated"),
            pack.getString("tray_url"),
            List(stickers.length()) { stickerIndex ->
                val sticker = stickers.getJSONObject(stickerIndex)
                val tags = sticker.getJSONArray("emojis")
                CatalogSticker(
                    sticker.getString("id"),
                    sticker.getString("url"),
                    List(tags.length()) { tags.getString(it) },
                )
            },
        )
    }.also { packsList ->
        require(packsList.map { it.id }.distinct().size == packsList.size) {
            "The catalog contains duplicate pack identifiers."
        }
    }
}

internal const val MAX_UPLOAD = 8 * 1024 * 1024

internal fun InputStream.readLimited(limit: Int): ByteArray {
    val result = ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (true) {
        val count = read(buffer)
        if (count == -1) return result.toByteArray()
        require(result.size() + count <= limit) { "The file exceeds the size limit." }
        result.write(buffer, 0, count)
    }
}

internal const val MAX_ACCESS_TOKEN = 16 * 1024

/** The server no longer accepts the submitter's access token. */
internal class SessionRejectedException : IOException("Your sign-in has expired. Sign in again to submit.")

internal class CatalogApi(private val origin: URI = URI("https://stickers.vidur.xyz")) {
    fun catalog(): String = request("/v1/packs") { connection ->
        receive(connection, 4 * 1024 * 1024).toString(Charsets.UTF_8)
    }

    fun asset(path: String, limit: Int): ByteArray = request(path) { receive(it, limit) }

    fun report(packId: String, reason: String) {
        require(reason.isNotBlank() && reason.length <= 500) { "Enter a reason of up to 500 characters." }
        val body = JSONObject().put("pack_id", packId).put("reason", reason.trim())
            .toString().toByteArray(Charsets.UTF_8)
        request("/v1/reports") { connection ->
            connection.writeBody("application/json; charset=utf-8", body)
            checkStatus(connection)
        }
    }

    fun submit(file: ByteArray, mime: String, accessToken: String, terms: Boolean, rights: Boolean) {
        require(terms && rights) { "Accept the submission terms and confirm you own the artwork." }
        require(accessToken.isNotBlank() && accessToken.length <= MAX_ACCESS_TOKEN && accessToken.none { it <= ' ' || it >= '\u007f' }) {
            "Sign in again to submit."
        }
        require(file.isNotEmpty() && file.size <= MAX_UPLOAD) { "Choose a file up to 8 MiB." }
        val extension = when (mime) {
            "image/png" -> "png"
            "image/jpeg" -> "jpg"
            "image/webp" -> "webp"
            else -> throw IllegalArgumentException("Choose a PNG, JPEG or WebP image.")
        }
        val boundary = "Centerpoint-${UUID.randomUUID()}"
        val start = (
            "--$boundary\r\nContent-Disposition: form-data; name=\"terms_accepted\"\r\n\r\ntrue\r\n" +
                "--$boundary\r\nContent-Disposition: form-data; name=\"rights_confirmed\"\r\n\r\ntrue\r\n" +
                "--$boundary\r\nContent-Disposition: form-data; name=\"file\"; filename=\"sticker.$extension\"\r\n" +
                "Content-Type: $mime\r\n\r\n"
            ).toByteArray(Charsets.US_ASCII)
        val end = "\r\n--$boundary--\r\n".toByteArray(Charsets.US_ASCII)
        request("/v1/submissions") { connection ->
            connection.requestMethod = "POST"
            connection.doOutput = true
            connection.setRequestProperty("Authorization", "Bearer $accessToken")
            connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
            connection.setFixedLengthStreamingMode(start.size + file.size + end.size)
            connection.outputStream.use { output ->
                output.write(start)
                output.write(file)
                output.write(end)
            }
            when (connection.responseCode) {
                401 -> throw SessionRejectedException()
                403 -> throw IOException("The server doesn’t allow this account to submit artwork.")
                503 -> throw IOException("The server can’t accept submissions right now. Try again later.")
            }
            checkStatus(connection)
        }
    }

    private fun HttpURLConnection.writeBody(contentType: String, bytes: ByteArray) {
        requestMethod = "POST"
        doOutput = true
        setRequestProperty("Content-Type", contentType)
        setFixedLengthStreamingMode(bytes.size)
        outputStream.use { it.write(bytes) }
    }

    private fun receive(connection: HttpURLConnection, limit: Int): ByteArray {
        checkStatus(connection)
        return connection.inputStream.use { it.readLimited(limit) }
    }

    private fun checkStatus(connection: HttpURLConnection) {
        val code = connection.responseCode
        if (code in 200..299) return
        throw IOException(
            when (code) {
                401, 403 -> "The server denied access."
                413 -> "The server rejected the file size."
                429 -> "Too many requests. Try again later."
                else -> "The server returned HTTP $code."
            },
        )
    }

    private fun <T> request(path: String, block: (HttpURLConnection) -> T): T {
        val url = origin.resolve(URI(path))
        require(
            url.scheme == origin.scheme && url.host.equals(origin.host, ignoreCase = true) &&
                url.port == origin.port && url.userInfo == null && url.fragment == null,
        ) { "The catalog contains an invalid media URL." }
        val connection = url.toURL().openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = false
        connection.connectTimeout = 10_000
        connection.readTimeout = 15_000
        return try {
            block(connection)
        } finally {
            connection.disconnect()
        }
    }
}
