package xyz.vidur.stickers

import android.content.ContentResolver
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.ImageDecoder
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.drawable.Drawable
import android.net.Uri
import android.os.Build
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import kotlin.math.roundToInt

internal object StickerImages {
    fun read(resolver: ContentResolver, uri: Uri): ByteArray =
        requireNotNull(resolver.openInputStream(uri)) { "The selected file is unavailable." }
            .use { it.readLimited(MAX_UPLOAD) }

    fun submissionType(bytes: ByteArray): String {
        var type = ""
        ImageDecoder.decodeBitmap(source(bytes)) { decoder, info, _ ->
            type = info.mimeType
            require(type in setOf("image/png", "image/jpeg", "image/webp")) {
                "Choose a PNG, JPEG or WebP image."
            }
            require(!info.isAnimated && info.size.width.toLong() * info.size.height <= 16_000_000) {
                "Choose a still image up to 16 megapixels."
            }
            resize(decoder, info, 512)
        }.recycle()
        return type
    }

    fun normalized(sourceBytes: ByteArray, size: Int): Bitmap {
        val bitmap = ImageDecoder.decodeBitmap(source(sourceBytes)) { decoder, info, _ ->
            require(!info.isAnimated) { "Personal packs accept still images." }
            resize(decoder, info, if (size == 512) 480 else size, enlarge = true)
        }
        return try {
            val target = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
            val left = (size - bitmap.width) / 2
            val top = (size - bitmap.height) / 2
            val bounds = Rect(left, top, left + bitmap.width, top + bitmap.height)
            Canvas(target).drawBitmap(bitmap, null, bounds, Paint(Paint.FILTER_BITMAP_FLAG))
            target
        } finally {
            bitmap.recycle()
        }
    }

    @Suppress("DEPRECATION")
    fun encodeSticker(bitmap: Bitmap): ByteArray {
        val encodeFormat = if (Build.VERSION.SDK_INT >= 30) Bitmap.CompressFormat.WEBP_LOSSY
            else Bitmap.CompressFormat.WEBP
        for (quality in listOf(95, 85, 75, 60, 45, 30, 15, 0)) {
            val encoded = encode(bitmap, encodeFormat, quality)
            if (encoded.size <= StickerRules.STATIC_LIMIT) return encoded
        }
        throw IllegalArgumentException("One of the images could not fit the 100 KB sticker limit.")
    }

    fun encodeTray(bitmap: Bitmap): ByteArray = encode(bitmap, Bitmap.CompressFormat.PNG, 100)

    private fun encode(bitmap: Bitmap, format: Bitmap.CompressFormat, quality: Int): ByteArray {
        val output = ByteArrayOutputStream()
        check(bitmap.compress(format, quality, output)) { "The image could not be encoded." }
        return output.toByteArray()
    }

    fun validateTray(bytes: ByteArray) {
        StickerRules.tray(bytes)
        ImageDecoder.decodeBitmap(source(bytes)) { _, info, _ ->
            require(info.mimeType == "image/png" && !info.isAnimated) { "The tray icon must be a still PNG." }
        }.recycle()
    }

    fun validateSticker(bytes: ByteArray, animated: Boolean) {
        StickerRules.webp(bytes, animated)
        ImageDecoder.decodeBitmap(source(bytes)) { _, info, _ ->
            require(info.mimeType == "image/webp" && info.isAnimated == animated &&
                info.size.width == 512 && info.size.height == 512
            ) { "The WebP sticker could not be validated." }
        }.recycle()
    }

    fun preview(bytes: ByteArray): Drawable = ImageDecoder.decodeDrawable(source(bytes)) { decoder, info, _ ->
        resize(decoder, info, 256)
    }

    private fun source(bytes: ByteArray) = ImageDecoder.createSource(ByteBuffer.wrap(bytes))

    private fun resize(
        decoder: ImageDecoder, info: ImageDecoder.ImageInfo, max: Int, enlarge: Boolean = false,
    ) {
        val (width, height) = info.size.let { it.width to it.height }
        val ratio = max.toDouble() / maxOf(width, height)
        val scale = if (enlarge) ratio else minOf(1.0, ratio)
        decoder.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE)
        decoder.setTargetSize(
            (width * scale).roundToInt().coerceAtLeast(1),
            (height * scale).roundToInt().coerceAtLeast(1),
        )
    }
}
