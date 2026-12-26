package xyz.vidur.stickers

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.UriMatcher
import android.content.res.AssetFileDescriptor
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import java.io.FileNotFoundException

internal object WhatsApp {
    const val ACTION = "com.whatsapp.intent.action.ENABLE_STICKER_PACK"
    val clients = listOf("com.whatsapp" to "WhatsApp", "com.whatsapp.w4b" to "WhatsApp Business")

    fun authority(context: Context) = "${context.packageName}.stickercontentprovider"

    fun addIntent(context: Context, pack: SavedPack, client: String): Intent =
        Intent(ACTION).setPackage(client)
            .putExtra("sticker_pack_id", pack.id)
            .putExtra("sticker_pack_authority", authority(context))
            .putExtra("sticker_pack_name", pack.name)
}

class StickerProvider : ContentProvider() {
    private lateinit var store: PackStore
    private lateinit var authority: String
    private lateinit var matcher: UriMatcher

    override fun onCreate(): Boolean {
        val app = requireNotNull(context)
        store = PackStore(app)
        authority = WhatsApp.authority(app)
        matcher = UriMatcher(UriMatcher.NO_MATCH).apply {
            addURI(authority, "metadata", ALL)
            addURI(authority, "metadata/*", PACK)
            addURI(authority, "stickers/*", STICKERS)
            addURI(authority, "stickers_asset/*/*", ASSET)
        }
        return true
    }

    override fun query(
        uri: Uri, projection: Array<out String>?, selection: String?,
        selectionArgs: Array<out String>?, sortOrder: String?,
    ): Cursor = when (matcher.match(uri)) {
        ALL -> metadata(store.all())
        PACK -> metadata(listOfNotNull(store.find(uri.pathSegments[1])))
        STICKERS -> MatrixCursor(stickerColumns).apply {
            store.find(uri.pathSegments[1])?.stickers?.forEach { sticker ->
                addRow(arrayOf(sticker.filename, sticker.emojis.joinToString(","), "", null))
            }
        }
        else -> throw IllegalArgumentException("Unknown sticker URI")
    }

    private fun metadata(packs: List<SavedPack>) = MatrixCursor(metadataColumns).apply {
        packs.forEach { pack ->
            addRow(
                arrayOf<Any>(
                    pack.id, pack.name, pack.publisher, pack.tray, "", "", "", "", "", "",
                    pack.version, 0, if (pack.animated) 1 else 0,
                ),
            )
        }
    }

    override fun getType(uri: Uri): String = when (matcher.match(uri)) {
        ALL -> "vnd.android.cursor.dir/vnd.$authority.metadata"
        PACK -> "vnd.android.cursor.item/vnd.$authority.metadata"
        STICKERS -> "vnd.android.cursor.dir/vnd.$authority.stickers"
        ASSET -> when (uri.lastPathSegment?.substringAfterLast('.')) {
            "png" -> "image/png"
            "webp" -> "image/webp"
            else -> throw IllegalArgumentException("Unknown sticker asset type")
        }
        else -> throw IllegalArgumentException("Unknown sticker URI")
    }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (mode != "r" || matcher.match(uri) != ASSET) throw FileNotFoundException("Unknown sticker asset")
        return store.open(uri.pathSegments[1], uri.pathSegments[2])
    }

    override fun openAssetFile(uri: Uri, mode: String): AssetFileDescriptor {
        val descriptor = openFile(uri, mode)
        return AssetFileDescriptor(descriptor, 0, descriptor.statSize)
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri = throw UnsupportedOperationException()
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException()
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException()

    private companion object {
        const val ALL = 1
        const val PACK = 2
        const val STICKERS = 3
        const val ASSET = 4

        val metadataColumns = arrayOf(
            "sticker_pack_identifier", "sticker_pack_name", "sticker_pack_publisher", "sticker_pack_icon",
            "android_play_store_link", "ios_app_download_link", "sticker_pack_publisher_email",
            "sticker_pack_publisher_website", "sticker_pack_privacy_policy_website",
            "sticker_pack_license_agreement_website", "image_data_version",
            "whatsapp_will_not_cache_stickers", "animated_sticker_pack",
        )
        val stickerColumns = arrayOf(
            "sticker_file_name", "sticker_emoji", "sticker_accessibility_text", "sticker_sound_file_name",
        )
    }
}
