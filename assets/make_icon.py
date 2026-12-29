"""Build helper: generate assets/kook.ico (requires Pillow)."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    assets = root / "assets"
    assets.mkdir(exist_ok=True)

    size = 256
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (8, 8, size - 8, size - 8), radius=56, fill=(217, 74, 132, 255)
    )
    draw.rounded_rectangle(
        (8, 8, size - 8, size - 8), radius=56, outline=(255, 255, 255, 55), width=6
    )
    font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 158)
    draw.text(
        (size / 2, size / 2 - 2),
        "7",
        font=font,
        fill=(255, 255, 255, 255),
        anchor="mm",
    )
    draw.ellipse((182, 38, 206, 62), fill=(255, 227, 239, 255))
    image.save(
        assets / "kook.ico",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)],
    )
    print("created", assets / "kook.ico")


if __name__ == "__main__":
    main()
