package xyz.vidur.stickers

import android.content.Context
import android.os.ParcelFileDescriptor
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileNotFoundException
import java.io.IOException
import java.security.MessageDigest
import java.util.UUID

internal data class SavedSticker(val filename: String, val emojis: List<String>)

internal data class SavedPack(
    val id: String,
    val name: String,
    val publisher: String,
    val version: String,
    val animated: Boolean,
    val tray: String,
    val stickers: List<SavedSticker>,
) {
    val personal: Boolean get() = id.startsWith("personal-")
}

internal class PackStore(context: Context) {
    private val root = File(context.noBackupFilesDir, "sticker-packs")
    private val catalogFile = AtomicFile(File(context.noBackupFilesDir, "catalog.json"))
    private val preferences = context.getSharedPreferences("catalog_filters", Context.MODE_PRIVATE)

    fun blockedPublishers(): Set<String> = preferences.getStringSet("blocked", emptySet()).orEmpty().toSet()

    fun setBlocked(publisher: String, blocked: Boolean) {
        val current = blockedPublishers()
        preferences.edit().putStringSet("blocked", if (blocked) current + publisher else current - publisher).apply()
    }

    fun cachedCatalog(): List<CatalogPack> =
        runCatching { parseCatalog(catalogFile.readFully().toString(Charsets.UTF_8)) }.getOrDefault(emptyList())

    fun cacheCatalog(json: String) = writeAtomic(catalogFile, json)

    fun all(): List<SavedPack> = synchronized(lock) {
        root.listFiles().orEmpty().mapNotNull { directory -> find(directory.name) }.sortedBy { it.name }
    }

    fun find(id: String): SavedPack? = synchronized(lock) {
        if (!packId.matches(id)) return@synchronized null
        runCatching {
            val pack = parseSaved(File(File(root, id), "pack.json").readBytes())
            pack.takeIf { it.id == id }
        }.getOrNull()
    }

    fun open(id: String, filename: String): ParcelFileDescriptor = synchronized(lock) {
        val pack = find(id) ?: throw FileNotFoundException("Unknown pack")
        if (!assetName.matches(filename) || (pack.tray != filename && pack.stickers.none { it.filename == filename })) {
            throw FileNotFoundException("Unknown sticker asset")
        }
        ParcelFileDescriptor.open(File(File(root, id), filename), ParcelFileDescriptor.MODE_READ_ONLY)
    }

    fun install(
        id: String,
        name: String,
        publisher: String,
        version: String,
        animated: Boolean,
        tray: ByteArray,
        stickers: List<Pair<ByteArray, List<String>>>,
    ): SavedPack {
        require(packId.matches(id))
        StickerRules.pack(name, publisher, version, stickers.map { it.second })
        StickerImages.validateTray(tray)
        stickers.forEach { StickerImages.validateSticker(it.first, animated) }

        return synchronized(lock) {
            val directory = File(root, id)
            if (!directory.mkdirs() && !directory.isDirectory) throw IOException("Could not save the pack.")
            val revision = UUID.randomUUID().toString()
            val trayName = "$revision.png"
            val saved = SavedPack(
                id, name, publisher, version, animated, trayName,
                stickers.mapIndexed { index, (_, emojis) -> SavedSticker("$revision-$index.webp", emojis) },
            )
            val assets = listOf(trayName to tray) + stickers.mapIndexed { index, (bytes, _) ->
                saved.stickers[index].filename to bytes
            }
            try {
                assets.forEach { (filename, bytes) ->
                    File(directory, filename).outputStream().use { stream ->
                        stream.write(bytes)
                        stream.fd.sync()
                    }
                }
                // The manifest is the commit point. Readers see a complete old or new revision.
                val pending = File(directory, "pack-pending.json")
                pending.outputStream().use { stream ->
                    stream.write(saved.toJson().toString().toByteArray(Charsets.UTF_8))
                    stream.fd.sync()
                }
                if (!pending.renameTo(File(directory, "pack.json"))) throw IOException("Could not save the pack.")
            } catch (error: Exception) {
                assets.forEach { (filename, _) -> File(directory, filename).delete() }
                throw error
            }
            val current = assets.map { it.first }.toSet()
            directory.listFiles().orEmpty().filter { assetName.matches(it.name) && it.name !in current }
                .forEach { it.delete() }
            saved
        }
    }

    private fun writeAtomic(file: AtomicFile, json: String) {
        val stream = file.startWrite()
        try {
            stream.write(json.toByteArray(Charsets.UTF_8))
            file.finishWrite(stream)
        } catch (error: Exception) {
            file.failWrite(stream)
            throw error
        }
    }

    private fun SavedPack.toJson() = JSONObject()
        .put("id", id).put("name", name).put("publisher", publisher).put("version", version)
        .put("animated", animated).put("tray", tray)
        .put("stickers", JSONArray().apply {
            stickers.forEach { sticker ->
                put(JSONObject().put("filename", sticker.filename).put("emojis", JSONArray(sticker.emojis)))
            }
        })

    private fun parseSaved(bytes: ByteArray): SavedPack {
        val json = JSONObject(bytes.toString(Charsets.UTF_8))
        val stickers = json.getJSONArray("stickers")
        return SavedPack(
            json.getString("id"), json.getString("name"), json.getString("publisher"),
            json.getString("version"), json.getBoolean("animated"), json.getString("tray"),
            List(stickers.length()) { index ->
                val item = stickers.getJSONObject(index)
                val emojis = item.getJSONArray("emojis")
                SavedSticker(item.getString("filename"), List(emojis.length()) { emojis.getString(it) })
            },
        )
    }

    companion object {
        private val lock = Any()
        private val packId = Regex("(catalog|personal)-[a-f0-9-]{36,64}")
        private val assetName = Regex("[a-f0-9-]{36}(?:-[0-9]{1,2}\\.webp|\\.png)")

        fun catalogId(id: String): String {
            val hash = MessageDigest.getInstance("SHA-256").digest(id.toByteArray(Charsets.UTF_8))
            return "catalog-" + hash.joinToString("") { "%02x".format(it) }
        }

        fun personalId(): String = "personal-${UUID.randomUUID()}"
    }
}
