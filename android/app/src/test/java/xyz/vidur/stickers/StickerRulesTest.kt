package xyz.vidur.stickers

import org.junit.Assert.assertThrows
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

class StickerRulesTest {
    @Test fun enforcesPackCountAndTagCount() {
        StickerRules.pack("Shapes", "Originals", "1", List(30) { listOf("🙂", "🎨", "🟩") })
        assertThrows(IllegalArgumentException::class.java) {
            StickerRules.pack("Shapes", "Originals", "1", List(2) { emptyList() })
        }
        assertThrows(IllegalArgumentException::class.java) {
            StickerRules.pack("Shapes", "Originals", "1", List(3) { listOf("🙂", "🎨", "🟩", "✨") })
        }
    }

    @Test fun rejectsWrongTypeDimensionsAndTruncation() {
        val valid = webp(chunk("VP8L", byteArrayOf(0x2f) + int(511 or (511 shl 14))))
        StickerRules.webp(valid, animated = false)
        assertThrows(IllegalArgumentException::class.java) { StickerRules.webp(valid, animated = true) }
        assertThrows(IllegalArgumentException::class.java) { StickerRules.webp(valid.dropLast(1).toByteArray(), false) }
        val wrongSize = webp(chunk("VP8L", byteArrayOf(0x2f) + int(510 or (511 shl 14))))
        assertThrows(IllegalArgumentException::class.java) { StickerRules.webp(wrongSize, false) }
    }

    @Test fun checksAnimatedFrameDurationsAndCanvas() {
        StickerRules.webp(animation(8, 9_992), animated = true)
        assertThrows(IllegalArgumentException::class.java) { StickerRules.webp(animation(7, 8), true) }
        assertThrows(IllegalArgumentException::class.java) { StickerRules.webp(animation(11, 9_990), true) }
        assertThrows(IllegalArgumentException::class.java) { StickerRules.webp(animation(50, 50), false) }
    }

    @Test fun rejectsOversizedTrayAndSticker() {
        assertThrows(IllegalArgumentException::class.java) { StickerRules.tray(ByteArray(StickerRules.TRAY_LIMIT + 1)) }
        assertThrows(IllegalArgumentException::class.java) {
            StickerRules.webp(ByteArray(StickerRules.STATIC_LIMIT + 1), false)
        }
        assertThrows(IllegalArgumentException::class.java) {
            StickerRules.webp(ByteArray(StickerRules.ANIMATED_LIMIT + 1), true)
        }
    }

    // These synthetic headers exercise the container validator. Android codec tests use real encoded images.
    private fun animation(vararg times: Int): ByteArray {
        val size = int(511).copyOf(3)
        val canvas = chunk("VP8X", byteArrayOf(2, 0, 0, 0) + size + size)
        val frames = times.map { time ->
            chunk("ANMF", ByteArray(6) + size + size + int(time).copyOf(3) + byteArrayOf(0, 0, 0))
        }
        return webp(canvas, chunk("ANIM", ByteArray(6)), *frames.toTypedArray())
    }

    private fun webp(vararg chunks: ByteArray): ByteArray {
        val payload = "WEBP".toByteArray() + chunks.reduce { all, next -> all + next }
        return "RIFF".toByteArray() + int(payload.size) + payload
    }

    private fun chunk(name: String, data: ByteArray) =
        name.toByteArray() + int(data.size) + data + ByteArray(data.size % 2)

    private fun int(number: Int) = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(number).array()
}
