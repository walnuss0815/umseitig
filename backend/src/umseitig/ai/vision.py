"""The vision check: a model that cannot read a typed word must not be asked to read handwriting."""

import io
import secrets

from PIL import Image, ImageDraw, ImageFont

WORDS = ("MAPLE", "ORBIT", "LANTERN", "COBALT", "FALCON", "MEADOW")
QUESTION = "Which word is written in this image? Answer with that word only."


def image_of(word: str) -> bytes:
    image = Image.new("RGB", (640, 240), "white")
    font = ImageFont.load_default(size=120)
    ImageDraw.Draw(image).text((320, 120), word, fill="black", font=font, anchor="mm")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def new_word() -> str:
    return secrets.choice(WORDS)


def passed(word: str, answer: str) -> bool:
    return word.casefold() in answer.casefold()
