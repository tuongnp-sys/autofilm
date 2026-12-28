from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from autofilm.core.config import get_settings
from autofilm.core.models import VocabItem

BG_TOP = (14, 22, 38)
BG_BOTTOM = (28, 52, 84)
WHITE = (245, 248, 252)
MUTED = (176, 194, 214)
GOLD = (255, 200, 48)
SKY = (168, 231, 255)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    fonts = get_settings().media.fonts
    path = fonts.get("bold" if bold else "regular", "")
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default(size)


def _canvas(width: int, height: int) -> Image.Image:
    image = Image.new("RGB", (width, height), BG_TOP)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(height - 1, 1)
        colour = tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM))
        draw.line([(0, y), (width, y)], fill=colour)
    return image


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if current and draw.textlength(trial, font=font) > max_width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    return lines


def _block(draw, text, font, max_width, gap):
    lines = _wrap(draw, text, font, max_width)
    line_h = int(font.size * 1.3)
    return lines, line_h, len(lines) * line_h + gap


def _centered_stack(image: Image.Image, items: list[tuple[str, ImageFont.FreeTypeFont, tuple, int]]) -> None:
    draw = ImageDraw.Draw(image)
    width, height = image.size
    max_width = int(width * 0.84)
    blocks = [(_block(draw, text, font, max_width, gap), font, colour) for text, font, colour, gap in items if text]
    total = sum(block[2] for block, _, _ in blocks)
    y = (height - total) // 2
    for (lines, line_h, block_h), font, colour in blocks:
        for i, line in enumerate(lines):
            draw.text((width // 2, y + i * line_h), line, font=font, fill=colour, anchor="ma")
        y += block_h


def _save(image: Image.Image, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)
    return output


def title_card(output: Path, size: tuple[int, int], *, title: str, level: str, subtitle: str = "") -> Path:
    width, height = size
    unit = min(width, height)
    image = _canvas(width, height)
    _centered_stack(
        image,
        [
            (f"ENGLISH SHADOWING  ·  {level}", _font(int(unit * 0.04), True), GOLD, int(unit * 0.04)),
            (title, _font(int(unit * 0.075), True), WHITE, int(unit * 0.04)),
            (subtitle, _font(int(unit * 0.038)), MUTED, 0),
        ],
    )
    return _save(image, output)


def round_card(output: Path, size: tuple[int, int], *, heading: str, detail: str) -> Path:
    width, height = size
    unit = min(width, height)
    image = _canvas(width, height)
    _centered_stack(
        image,
        [
            (heading, _font(int(unit * 0.09), True), GOLD, int(unit * 0.03)),
            (detail, _font(int(unit * 0.05), True), WHITE, 0),
        ],
    )
    return _save(image, output)


def vocab_card(output: Path, size: tuple[int, int], *, item: VocabItem, index: int, total: int) -> Path:
    width, height = size
    unit = min(width, height)
    image = _canvas(width, height)
    ipa = item.ipa or ""
    if ipa and not ipa.startswith(("/", "[")):
        ipa = f"/{ipa}/"
    _centered_stack(
        image,
        [
            (f"TỪ VỰNG {index}/{total}", _font(int(unit * 0.036), True), MUTED, int(unit * 0.05)),
            (item.term, _font(int(unit * 0.09), True), GOLD, int(unit * 0.02)),
            (ipa, _font(int(unit * 0.05)), SKY, int(unit * 0.04)),
            (item.meaning_vi, _font(int(unit * 0.055), True), WHITE, int(unit * 0.05)),
            (item.example or "", _font(int(unit * 0.038)), MUTED, 0),
        ],
    )
    return _save(image, output)


def frame_overlay(output: Path, size: tuple[int, int], *, title: str, level: str, label: str) -> Path:
    """Transparent header placed over the vertical lesson frame."""
    width, height = size
    unit = min(width, height)
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    title_font = _font(int(unit * 0.05), True)
    label_font = _font(int(unit * 0.036), True)
    lines = _wrap(draw, title, title_font, int(width * 0.86))[:2]
    y = int(height * 0.05)
    for line in lines:
        draw.text((width // 2, y), line, font=title_font, fill=WHITE, anchor="ma", stroke_width=2, stroke_fill=(0, 0, 0))
        y += int(title_font.size * 1.3)
    draw.text(
        (width // 2, y + int(unit * 0.015)),
        f"{level}  ·  {label}",
        font=label_font,
        fill=GOLD,
        anchor="ma",
        stroke_width=2,
        stroke_fill=(0, 0, 0),
    )
    return _save(image, output)
