package xyz.vidur.stickers

internal object StickerRules {
    const val STATIC_LIMIT = 100 * 1024
    const val ANIMATED_LIMIT = 500 * 1024
    const val TRAY_LIMIT = 50 * 1024

    fun pack(name: String, publisher: String, version: String, tags: List<List<String>>) {
        require(name.isNotBlank() && name.length <= 128) { "Enter a pack name of up to 128 characters." }
        require(publisher.isNotBlank() && publisher.length <= 128) {
            "Enter a publisher name of up to 128 characters."
        }
        require(version.isNotBlank() && version.length <= 128) { "The pack needs a valid version." }
        require(tags.size in 3..30) { "A pack needs 3 to 30 stickers." }
        require(tags.all { list ->
            list.size <= 3 && list.all { tag ->
                tag.isNotBlank() && tag.length <= 32 && tag.none { it == ',' || it.isISOControl() }
            }
        }) { "Each sticker supports up to three comma-separated emoji tags." }
    }

    fun tray(bytes: ByteArray) {
        val png = byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10)
        require(bytes.size in 24..TRAY_LIMIT && bytes.copyOfRange(0, 8).contentEquals(png) &&
            bytes.ascii(12) == "IHDR" && bytes.bigInt(16) == 96 && bytes.bigInt(20) == 96
        ) { "The tray icon must be a 96 × 96 PNG up to 50 KB." }
    }

    fun webp(bytes: ByteArray, animated: Boolean) {
        val limit = if (animated) ANIMATED_LIMIT else STATIC_LIMIT
        require(bytes.size in 20..limit && bytes.ascii(0) == "RIFF" &&
            bytes.ascii(8) == "WEBP" && bytes.little(4, 4) == bytes.size - 8
        ) { "Each sticker must be a WebP up to ${limit / 1024} KB." }

        var offset = 12
        var canvas: Pair<Int, Int>? = null
        var still: Pair<Int, Int>? = null
        var animationFlag = false
        var animationHeader = false
        var frames = 0
        var duration = 0
        while (offset + 8 <= bytes.size) {
            val fourcc = bytes.ascii(offset)
            val size = bytes.little(offset + 4, 4)
            val start = offset + 8
            require(size in 0..(bytes.size - start)) { "The WebP file is truncated." }
            when (fourcc) {
                "VP8X" -> {
                    require(size == 10 && canvas == null) { "Invalid WebP canvas." }
                    animationFlag = bytes[start].toInt() and 2 != 0
                    canvas = (bytes.little(start + 4, 3) + 1) to (bytes.little(start + 7, 3) + 1)
                }
                "VP8L" -> {
                    require(size >= 5 && bytes[start] == 0x2f.toByte() && still == null) {
                        "Invalid lossless WebP."
                    }
                    val dimensions = bytes.little(start + 1, 4)
                    still = ((dimensions and 0x3fff) + 1) to (((dimensions ushr 14) and 0x3fff) + 1)
                }
                "VP8 " -> {
                    require(size >= 10 && bytes[start + 3] == 0x9d.toByte() &&
                        bytes[start + 4] == 1.toByte() && bytes[start + 5] == 0x2a.toByte() && still == null
                    ) { "Invalid lossy WebP." }
                    still = (bytes.little(start + 6, 2) and 0x3fff) to
                        (bytes.little(start + 8, 2) and 0x3fff)
                }
                "ANIM" -> {
                    require(size == 6 && !animationHeader && frames == 0) { "Invalid WebP animation header." }
                    animationHeader = true
                }
                "ANMF" -> {
                    require(size > 16 && animationHeader) { "Invalid WebP frame." }
                    val frameMillis = bytes.little(start + 12, 3)
                    val right = 2 * bytes.little(start, 3) + bytes.little(start + 6, 3) + 1
                    val bottom = 2 * bytes.little(start + 3, 3) + bytes.little(start + 9, 3) + 1
                    require(frameMillis >= 8 && frameMillis <= 10_000 - duration) {
                        "Animation frames need at least 8 ms and at most 10 seconds total."
                    }
                    require(right <= 512 && bottom <= 512) { "A WebP frame exceeds the sticker canvas." }
                    duration += frameMillis
                    frames++
                }
            }
            offset = start + size + (size and 1)
        }
        val expected = 512 to 512
        require(offset == bytes.size && (canvas ?: still) == expected && (still == null || still == expected)) {
            "Each WebP sticker must be 512 × 512."
        }
        require(
            if (animated) animationFlag && animationHeader && frames > 0 && still == null
            else !animationFlag && !animationHeader && frames == 0 && still != null,
        ) { "All stickers must match the pack’s animation type." }
    }

    private fun ByteArray.ascii(offset: Int) = String(this, offset, 4, Charsets.US_ASCII)

    private fun ByteArray.little(offset: Int, bytes: Int): Int =
        (0 until bytes).fold(0) { value, index ->
            value or ((this[offset + index].toInt() and 255) shl (index * 8))
        }

    private fun ByteArray.bigInt(offset: Int): Int = Integer.reverseBytes(little(offset, 4))
}
