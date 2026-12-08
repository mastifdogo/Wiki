"""Draws tests/fixtures/recipe-card.jpg: a made-up recipe card, for the opt-in
live extraction test. Nothing in it comes from a real document."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

LINES = [
    ("Lemon rice", 54), ("", 20), ("Serves 4", 30), ("", 20), ("Ingredients", 36),
    ("1 1/2 cups long-grain rice", 30), ("3 cups water", 30), ("2 tbsp butter", 30),
    ("1 lemon, zest and juice", 30), ("1/2 tsp salt", 30), ("", 20), ("Method", 36),
    ("1. Rinse the rice. Bring the water and salt to the boil.", 28),
    ("2. Add the rice, cover and simmer for 15 minutes.", 28),
    ("3. Stir in the butter, lemon zest and juice. Rest 5 minutes.", 28),
]


def main() -> None:
    img = Image.new("RGB", (1000, 760), "#fbf7ee")
    draw = ImageDraw.Draw(img)
    y = 40
    for text, size in LINES:
        draw.text((60, y), text, fill="#222222", font=ImageFont.load_default(size=size))
        y += size + 14
    out = Path(__file__).parent.parent / "tests" / "fixtures" / "recipe-card.jpg"
    img.save(out, "JPEG", quality=85)
    print(out)


if __name__ == "__main__":
    main()
