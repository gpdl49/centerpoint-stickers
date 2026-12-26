from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGE_SIDE = 8192
MAX_STATIC_BYTES = 100 * 1024
MAX_ANIMATED_BYTES = 500 * 1024
MAX_ANIMATION_FRAMES = 120
MAX_ANIMATION_PIXELS = 48_000_000
MIN_FRAME_MS = 8
MAX_ANIMATION_MS = 10_000
SUPPORTED_FORMATS = ("PNG", "JPEG", "WEBP")


class InvalidImage(ValueError):
    pass


@dataclass(frozen=True)
class NormalizedSticker:
    data: bytes
    animated: bool


def letterbox(picture):
    scale = 480 / max(picture.size)
    size = tuple(max(1, round(dimension * scale)) for dimension in picture.size)
    picture = picture.resize(size, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (512, 512))
    canvas.paste(picture, ((512 - picture.width) // 2, (512 - picture.height) // 2))
    return canvas


def encode_static(source):
    oriented = ImageOps.exif_transpose(source).convert("RGBA")
    bounds = oriented.getbbox()
    if bounds is None:
        raise InvalidImage("The image is fully transparent.")
    canvas = letterbox(oriented.crop(bounds))
    for quality in (90, 75, 60, 45, 30, 15, 5):
        encoded = BytesIO()
        canvas.save(encoded, "WEBP", quality=quality, method=4)
        if encoded.tell() <= MAX_STATIC_BYTES:
            return NormalizedSticker(encoded.getvalue(), animated=False)
    raise InvalidImage("Image is too complex to encode within 100 KiB.")


def encode_animation(source):
    frames, durations = [], []
    total_duration = 0
    for index in range(source.n_frames):
        source.seek(index)
        source.load()
        duration = source.info["duration"]
        if duration < MIN_FRAME_MS:
            raise InvalidImage("Each animation frame must last at least 8 ms.")
        total_duration += duration
        if total_duration > MAX_ANIMATION_MS:
            raise InvalidImage("Animation exceeds 10 seconds.")
        # Fit the original canvas consistently so moving elements keep their positions.
        picture = letterbox(ImageOps.exif_transpose(source).convert("RGBA"))
        if index == 0 and picture.getbbox() is None:
            raise InvalidImage("The first animation frame must be visible.")
        frames.append(picture)
        durations.append(duration)

    return save_animation(frames, durations, source.info["loop"])


def save_animation(frames, durations, loop):
    # WebP may crop every opaque subframe to its bounds and omit the alpha flag.
    # Full keyframes preserve the transparent canvas when that happens.
    for keyframes in ({}, {"kmin": 0, "kmax": 1, "allow_mixed": True}):
        for quality in (85, 65, 45, 25, 10):
            encoded = BytesIO()
            frames[0].save(
                encoded, "WEBP", save_all=True, append_images=frames[1:],
                duration=durations, loop=loop, quality=quality, method=2, **keyframes,
            )
            if encoded.tell() > MAX_ANIMATED_BYTES:
                continue
            with Image.open(encoded, formats=("WEBP",)) as result:
                if not result.is_animated:
                    raise InvalidImage("Animation has no visible frame changes after normalization.")
                if result.mode != "RGBA":
                    break
            return NormalizedSticker(encoded.getvalue(), animated=True)
    raise InvalidImage("Animation is too complex to encode within 500 KiB.")


def normalize(data):
    try:
        with Image.open(BytesIO(data), formats=SUPPORTED_FORMATS) as source:
            pixels = source.width * source.height
            if pixels > MAX_IMAGE_PIXELS:
                raise InvalidImage("Image exceeds 16 megapixels.")
            if max(source.size) > MAX_IMAGE_SIDE:
                raise InvalidImage("Image dimensions exceed 8192 pixels.")
            frames = getattr(source, "n_frames", 1)
            if frames > 1:
                if source.format != "WEBP":
                    raise InvalidImage("Use WebP for animated stickers.")
                if frames > MAX_ANIMATION_FRAMES or frames * pixels > MAX_ANIMATION_PIXELS:
                    raise InvalidImage("Animation exceeds the frame or decoded pixel limit.")
                return encode_animation(source)
            source.verify()

        with Image.open(BytesIO(data), formats=SUPPORTED_FORMATS) as source:
            return encode_static(source)
    except InvalidImage:
        raise
    except (OSError, EOFError, SyntaxError, Image.DecompressionBombError, ValueError) as error:
        raise InvalidImage("Upload a valid PNG, JPEG, or WebP image.") from error


def make_tray(sticker):
    with Image.open(BytesIO(sticker)) as image:
        icon = image.resize((96, 96), Image.Resampling.LANCZOS)
        encoded = BytesIO()
        icon.save(encoded, "PNG", optimize=True)
    return encoded.getvalue()
