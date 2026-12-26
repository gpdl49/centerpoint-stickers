"""Original Signal Sprites art, drawn from geometric shapes for Centerpoint."""

from io import BytesIO

from PIL import Image, ImageDraw

from .images import normalize

PACK_ID = "signal-sprites"
CREATOR_ID = "centerpoint"

SPRITES = (
    ("signal-hi", "👋", "#fabb45", "smile"),
    ("signal-wow", "😮", "#67e5bd", "surprise"),
    ("signal-love", "💜", "#b197fc", "heart"),
)


def draw_sprite(color, expression):
    image = Image.new("RGBA", (512, 512))
    draw = ImageDraw.Draw(image)
    ink = "#222243"
    draw.ellipse((59, 160, 453, 399), outline="#8a8ac9", width=15)
    draw.line((256, 153, 256, 107), fill=ink, width=19)
    draw.ellipse((232, 67, 280, 115), fill="#fff3a8", outline=ink, width=9)
    draw.rounded_rectangle((111, 139, 401, 389), 105, fill=color, outline=ink, width=13)
    draw.ellipse((169, 224, 199, 270), fill=ink)
    draw.ellipse((313, 224, 343, 270), fill=ink)
    if expression == "smile":
        draw.arc((205, 243, 307, 327), 10, 170, fill=ink, width=12)
    elif expression == "surprise":
        draw.ellipse((232, 265, 280, 319), fill=ink)
    else:
        draw.ellipse((226, 259, 261, 294), fill=ink)
        draw.ellipse((251, 259, 286, 294), fill=ink)
        draw.polygon([(228, 283), (284, 283), (256, 316)], fill=ink)
    for x, y in ((82, 131), (430, 369)):
        draw.polygon([(x, y - 22), (x + 18, y), (x, y + 22), (x - 18, y)], fill="#ffdd74")
    source = BytesIO()
    image.save(source, "PNG")
    return normalize(source.getvalue()).data
