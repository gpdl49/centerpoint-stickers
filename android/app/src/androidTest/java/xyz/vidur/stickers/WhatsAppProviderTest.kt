package xyz.vidur.stickers

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.net.Uri
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.FileNotFoundException

@RunWith(AndroidJUnit4::class)
class WhatsAppProviderTest {
    private val context: Context get() = InstrumentationRegistry.getInstrumentation().targetContext
    private val resolver get() = context.contentResolver
    private val base get() = Uri.parse("content://${WhatsApp.authority(context)}")

    @Test fun normalizedOriginalsRemainReadableThroughTheProvider() {
        val art = listOf(Color.RED, Color.BLUE, Color.GREEN).map(::original)
        val trayBitmap = StickerImages.normalized(art.first(), 96)
        val tray = StickerImages.encodeTray(trayBitmap)
        trayBitmap.recycle()
        val tags = listOf("🙂")
        val stickers = art.map { png ->
            val bitmap = StickerImages.normalized(png, 512)
            try {
                StickerImages.encodeSticker(bitmap) to tags
            } finally {
                bitmap.recycle()
            }
        }
        val id = PackStore.personalId()
        val pack = PackStore(context).install(id, "Original shapes", "Test artist", "1", false, tray, stickers)
        assertEquals(pack, PackStore(context).find(id))

        val metadata = base.buildUpon().appendPath("metadata").appendPath(id).build()
        requireNotNull(resolver.query(metadata, null, null, null, null)).use { cursor ->
            assertEquals(1, cursor.count)
            assertTrue(cursor.moveToFirst())
            assertEquals(pack.id, cursor.getString(cursor.getColumnIndexOrThrow("sticker_pack_identifier")))
            assertEquals("1", cursor.getString(cursor.getColumnIndexOrThrow("image_data_version")))
            assertEquals(0, cursor.getInt(cursor.getColumnIndexOrThrow("animated_sticker_pack")))
            assertEquals(pack.tray, cursor.getString(cursor.getColumnIndexOrThrow("sticker_pack_icon")))
        }

        val listing = base.buildUpon().appendPath("stickers").appendPath(id).build()
        requireNotNull(resolver.query(listing, null, null, null, null)).use { cursor ->
            assertEquals(3, cursor.count)
            assertTrue(cursor.moveToFirst())
            assertEquals(pack.stickers.first().filename, cursor.getString(cursor.getColumnIndexOrThrow("sticker_file_name")))
            assertEquals("🙂", cursor.getString(cursor.getColumnIndexOrThrow("sticker_emoji")))
        }

        val trayUri = asset(id, pack.tray)
        val stickerUri = asset(id, pack.stickers.first().filename)
        assertEquals("image/png", resolver.getType(trayUri))
        assertEquals("image/webp", resolver.getType(stickerUri))
        assertArrayEquals(tray, readAsset(trayUri))
        assertArrayEquals(stickers.first().first, readAsset(stickerUri))
        assertThrows(FileNotFoundException::class.java) { readAsset(asset(id, "../pack.json")) }
        assertThrows(FileNotFoundException::class.java) { resolver.openAssetFileDescriptor(trayUri, "w")?.close() }

        val intent = WhatsApp.addIntent(context, pack, "com.whatsapp.w4b")
        assertEquals("com.whatsapp.intent.action.ENABLE_STICKER_PACK", intent.action)
        assertEquals("com.whatsapp.w4b", intent.`package`)
        assertEquals(pack.id, intent.getStringExtra("sticker_pack_id"))
        assertEquals(WhatsApp.authority(context), intent.getStringExtra("sticker_pack_authority"))
        assertEquals(pack.name, intent.getStringExtra("sticker_pack_name"))
    }

    @Test fun failedReplacementPreservesThePreviousSnapshot() {
        val id = PackStore.catalogId("originals")
        val trayBitmap = StickerImages.normalized(original(Color.YELLOW), 96)
        val tray = StickerImages.encodeTray(trayBitmap)
        trayBitmap.recycle()
        val bitmap = StickerImages.normalized(original(Color.YELLOW), 512)
        val sticker = StickerImages.encodeSticker(bitmap)
        bitmap.recycle()
        val store = PackStore(context)
        val pack = store.install(id, "Shapes", "Artist", "1", false, tray, List(3) { sticker to emptyList() })
        assertThrows(IllegalArgumentException::class.java) {
            store.install(id, "Shapes", "Artist", "2", false, tray, List(3) { ByteArray(40) to emptyList() })
        }
        assertEquals("1", PackStore(context).find(id)?.version)
        assertArrayEquals(sticker, readAsset(asset(id, pack.stickers[1].filename)))

        val revised = store.install(id, "Shapes", "Artist", "2", false, tray, List(3) { sticker to emptyList() })
        assertEquals("2", PackStore(context).find(id)?.version)
        assertArrayEquals(sticker, readAsset(asset(id, revised.stickers[1].filename)))
        assertThrows(FileNotFoundException::class.java) { readAsset(asset(id, pack.stickers[1].filename)) }
    }

    @Test fun blockingAndUnblockingPersistsAcrossStoreInstances() {
        val publisher = "Original test publisher"
        PackStore(context).setBlocked(publisher, true)
        assertTrue(publisher in PackStore(context).blockedPublishers())
        PackStore(context).setBlocked(publisher, false)
        assertTrue(publisher !in PackStore(context).blockedPublishers())
    }

    private fun original(color: Int): ByteArray {
        val bitmap = Bitmap.createBitmap(140, 100, Bitmap.Config.ARGB_8888)
        Canvas(bitmap).drawCircle(70f, 50f, 36f, Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = color })
        return try {
            StickerImages.encodeTray(bitmap)
        } finally {
            bitmap.recycle()
        }
    }

    private fun asset(id: String, name: String): Uri =
        base.buildUpon().appendPath("stickers_asset").appendPath(id).appendPath(name).build()

    private fun readAsset(uri: Uri): ByteArray =
        requireNotNull(resolver.openAssetFileDescriptor(uri, "r")).use { descriptor ->
            descriptor.createInputStream().use { it.readBytes() }
        }
}
