"""Pillow renderers for on-screen cards, headers, badges, and cover art."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FONT_DIR = _REPO_ROOT / "assets" / "fonts"

_HOOK_RED = (0xB8, 0x29, 0x2F, 255)
_FLASH_BG = (0x11, 0x11, 0x14, 255)
_INFO_CREAM = (0xF5, 0xF0, 0xE6, 217)
_WHITE = (255, 255, 255, 255)
_COVER_TITLE_Y_MIN = 260
_COVER_TITLE_Y_MAX = 420


def _assets_font(name: str) -> Path:
    path = _FONT_DIR / name
    if path.is_file():
        return path
    raise FileNotFoundError(f"font not found: {path}")


def load_font(role: Literal["sans_bold", "serif_italic"], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        if role == "sans_bold":
            return ImageFont.truetype(str(_assets_font("NotoSans-Bold.ttf")), size=size)
        return ImageFont.truetype(str(_assets_font("NotoSerif-Italic.ttf")), size=size)
    except OSError:
        return ImageFont.load_default()


@dataclass(frozen=True)
class MixedEmphasisLayout:
    width: int
    height: int
    lines: list[str]


def measure_mixed_emphasis(
    text: str,
    emphasis_words: set[str],
    *,
    width: int,
    font_regular: ImageFont.ImageFont,
    font_emphasis: ImageFont.ImageFont,
) -> MixedEmphasisLayout:
    _ = emphasis_words, font_emphasis
    words = text.split()
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        trial = " ".join(current + [word]) if current else word
        bbox = font_regular.getbbox(trial)
        if bbox[2] - bbox[0] > width and current:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    line_height = font_regular.getbbox("Ay")[3] - font_regular.getbbox("Ay")[1]
    return MixedEmphasisLayout(
        width=width,
        height=max(line_height, 1) * max(len(lines), 1),
        lines=lines,
    )


def render_top_header_png(text: str, width: int) -> Image.Image:
    font_size = max(28, width // 24)
    font = load_font("sans_bold", font_size)
    pad = 24
    img = Image.new("RGBA", (width, font_size + pad * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    x = (width - tw) // 2
    y = pad
    draw.text((x, y), text, fill=_WHITE, font=font)
    return img


def render_hook_badge_png(text: str) -> Image.Image:
    font = load_font("sans_bold", 36)
    pad_x, pad_y = 28, 14
    dummy = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(dummy)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    w, h = tw + pad_x * 2, th + pad_y * 2
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    radius = h // 2
    draw.rounded_rectangle((0, 0, w, h), radius=radius, fill=_HOOK_RED)
    draw.text((pad_x, pad_y), text, fill=_WHITE, font=font)
    return img


def render_flash_card_png(text: str, size: tuple[int, int]) -> Image.Image:
    w, h = size
    img = Image.new("RGBA", (w, h), _FLASH_BG)
    font = load_font("sans_bold", max(32, w // 22))
    draw = ImageDraw.Draw(img)
    layout = measure_mixed_emphasis(
        text,
        set(),
        width=int(w * 0.85),
        font_regular=font,
        font_emphasis=font,
    )
    y = (h - layout.height) // 2
    for line in layout.lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        x = (w - tw) // 2
        draw.text((x, y), line, fill=_WHITE, font=font)
        y += font.getbbox("Ay")[3] - font.getbbox("Ay")[1] + 8
    return img


@dataclass(frozen=True)
class InfoCardLayers:
    background: Image.Image
    bullets: list[Image.Image]


def render_info_card_layers(
    title: str,
    bullets: list[str],
    size: tuple[int, int],
) -> InfoCardLayers:
    w, h = size
    bg = Image.new("RGBA", (w, h), _INFO_CREAM)
    title_font = load_font("sans_bold", max(28, w // 26))
    bullet_font = load_font("sans_bold", max(24, w // 30))
    draw = ImageDraw.Draw(bg)
    draw.text((32, 24), title, fill=(40, 36, 32, 255), font=title_font)
    bullet_imgs: list[Image.Image] = []
    y = 90
    for bullet in bullets:
        layer = Image.new("RGBA", (w - 48, 64), (0, 0, 0, 0))
        bd = ImageDraw.Draw(layer)
        bd.text((8, 8), f"• {bullet}", fill=(50, 45, 40, 255), font=bullet_font)
        bullet_imgs.append(layer)
        y += 72
    return InfoCardLayers(background=bg, bullets=bullet_imgs)


def render_cta_png(handle: str, tagline: str) -> Image.Image:
    w, h = 880, 180
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    handle_font = load_font("sans_bold", 40)
    tag_font = load_font("sans_bold", 28)
    draw.rounded_rectangle((0, 0, w, h), radius=24, fill=(20, 20, 24, 210))
    draw.text((32, 28), handle, fill=_WHITE, font=handle_font)
    draw.text((32, 88), tagline, fill=(230, 226, 220, 255), font=tag_font)
    return img


@dataclass(frozen=True)
class CoverTitlePlacement:
    y_center: int


def cover_title_placement(title: str, canvas_width: int = 1080) -> CoverTitlePlacement:
    font = load_font("sans_bold", 52)
    dummy = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(dummy)
    bbox = draw.textbbox((0, 0), title, font=font)
    th = bbox[3] - bbox[1]
    y_center = _COVER_TITLE_Y_MIN + (_COVER_TITLE_Y_MAX - _COVER_TITLE_Y_MIN) // 2
    y_top = y_center - th // 2
    y_top = max(_COVER_TITLE_Y_MIN, min(y_top, _COVER_TITLE_Y_MAX - th))
    return CoverTitlePlacement(y_center=y_top + th // 2)


def render_cover_jpg(frame_path: Path, title: str, out_path: Path) -> Path:
    base = Image.open(frame_path).convert("RGB")
    base = base.resize((1080, 1920), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(base)
    font = load_font("sans_bold", 52)
    placement = cover_title_placement(title)
    bbox = draw.textbbox((0, 0), title, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = (1080 - tw) // 2
    y = placement.y_center - th // 2
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.text((x + 2, y + 2), title, fill=(0, 0, 0, 160), font=font)
    base = Image.alpha_composite(base.convert("RGBA"), shadow).convert("RGB")
    draw = ImageDraw.Draw(base)
    draw.text((x, y), title, fill=(255, 252, 245), font=font)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    base.save(out, format="JPEG", quality=90, optimize=True)
    return out


def dominant_color(img: Image.Image, *, sample: tuple[int, int] | None = None) -> tuple[int, int, int]:
    if sample is not None:
        return img.convert("RGB").getpixel(sample)
    return img.convert("RGB").getpixel((2, 2))