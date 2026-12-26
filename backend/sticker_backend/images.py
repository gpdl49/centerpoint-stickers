from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGE_SIDE = 8192
MAX_WEBP_BYTES = 100 * 1024
SUPPORTED_FORMATS = ("PNG", "JPEG", "WEBP")


class InvalidImage(ValueError):
    pass


def normalize(data):
    try:
        with Image.open(BytesIO(data), formats=SUPPORTED_FORMATS) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise InvalidImage("Image exceeds 16 megapixels.")
            if max(source.size) > MAX_IMAGE_SIDE:
                raise InvalidImage("Image dimensions exceed 8192 pixels.")
            if getattr(source, "n_frames", 1) != 1:
                raise InvalidImage("Only static images are accepted.")
            source.verify()

        with Image.open(BytesIO(data), formats=SUPPORTED_FORMATS) as source:
            oriented = ImageOps.exif_transpose(source).convert("RGBA")
    except InvalidImage:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError, ValueError) as error:
        raise InvalidImage("Upload a valid PNG, JPEG, or WebP image.") from error

    bounds = oriented.getbbox()
    if bounds is None:
        raise InvalidImage("The image is fully transparent.")
    picture = oriented.crop(bounds)
    scale = 480 / max(picture.size)
    size = tuple(max(1, round(dimension * scale)) for dimension in picture.size)
    picture = picture.resize(size, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (512, 512))
    canvas.paste(picture, ((512 - picture.width) // 2, (512 - picture.height) // 2))
    for quality in (90, 75, 60, 45, 30, 15, 5):
        encoded = BytesIO()
        canvas.save(encoded, "WEBP", quality=quality, method=4)
        if encoded.tell() <= MAX_WEBP_BYTES:
            return encoded.getvalue()
    raise InvalidImage("Image is too complex to encode within 100 KiB.")


def make_tray(sticker):
    with Image.open(BytesIO(sticker)) as image:
        icon = image.resize((96, 96), Image.Resampling.LANCZOS)
        encoded = BytesIO()
        icon.save(encoded, "PNG", optimize=True)
    return encoded.getvalue()
