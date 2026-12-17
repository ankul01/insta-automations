"""Pillow renderers for on-screen cards, headers, badges, and cover art."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont, ImageOps

from reel_factory.schema import OverlayRect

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


def get_pip_rect(pip_position: str) -> OverlayRect:
    """Canonical PiP rectangle on a 1080×1920 canvas (RF-05 aligned)."""
    if pip_position == "bottom_left":
        return OverlayRect(x1=60, y1=1080, x2=340, y2=1360)
    if pip_position == "top_left":
        return OverlayRect(x1=60, y1=260, x2=340, y2=540)
    raise ValueError(f"unsupported pip_position: {pip_position}")


def scale_hook_badge(img: Image.Image, scale: float) -> Image.Image:
    if scale == 1.0:
        return img
    w = max(1, int(img.width * scale))
    h = max(1, int(img.height * scale))
    return img.resize((w, h), Image.Resampling.LANCZOS)


def render_top_header_png(text: str, width: int, *, band_height: int = 100) -> Image.Image:
    font_size = max(22, min(width // 24, band_height - 16))
    font = load_font("sans_bold", font_size)
    img = Image.new("RGBA", (width, band_height), (0, 0, 0, 0))
    pad = max(8, (band_height - font_size) // 2)
    draw = ImageDraw.Draw(img)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    x = (width - tw) // 2
    y = pad
    draw.text((x, y), text, fill=_WHITE, font=font)
    return img


def render_hook_badge_png(text: str) -> Image.Image:
    max_w = 820
    font_size = 36
    font = load_font("sans_bold", font_size)
    dummy = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(dummy)
    words = text.split()
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        trial = " ".join(current + [word])
        if draw.textbbox((0, 0), trial, font=font)[2] > max_w - 56 and current:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    lines = lines[:2]
    pad_x, pad_y = 32, 18
    line_h = font_size + 6
    tw = max(draw.textbbox((0, 0), line, font=font)[2] for line in lines) if lines else 0
    tw = min(tw, max_w - pad_x * 2)
    h = pad_y * 2 + line_h * len(lines)
    w = min(max_w, tw + pad_x * 2)
    img = Image.new("RGBA", (w, h + 6), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (w, h + 6), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    draw = ImageDraw.Draw(img)
    radius = h // 2
    sdraw.rounded_rectangle((3, 4, w + 3, h + 4), radius=radius, fill=(0, 0, 0, 120))
    draw.rounded_rectangle((0, 0, w, h), radius=radius, fill=_HOOK_RED)
    y = pad_y
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        tw_line = bbox[2] - bbox[0]
        x = (w - tw_line) // 2
        draw.text((x, y), line, fill=_WHITE, font=font)
        y += line_h
    return Image.alpha_composite(shadow, img)


def _parse_emphasis_flash(text: str) -> tuple[str, set[str]]:
    emphasis: set[str] = set()
    cleaned_parts: list[str] = []
    parts = text.split("*")
    for idx, part in enumerate(parts):
        if idx % 2 == 1 and part.strip():
            emphasis.add(part.strip().lower())
            cleaned_parts.append(part)
        else:
            cleaned_parts.append(part)
    return "".join(cleaned_parts), emphasis


def render_flash_card_png(text: str, size: tuple[int, int]) -> Image.Image:
    w, h = size
    plain, emphasis_words = _parse_emphasis_flash(text)
    img = Image.new("RGBA", (w, h), _FLASH_BG)
    draw = ImageDraw.Draw(img)
    for edge in range(8):
        shade = 30 + edge * 8
        draw.rectangle(
            [(edge, edge), (w - edge, h - edge)],
            outline=(shade, shade, shade + 4, 80),
        )
    font = load_font("sans_bold", max(32, w // 22))
    em_font = load_font("serif_italic", max(32, w // 22))
    words = plain.split()
    y = h // 2 - 40
    x_pad = int(w * 0.08)
    for word in words:
        key = word.strip(".,!?").lower()
        f = em_font if key in emphasis_words else font
        draw.text((x_pad, y), word + " ", fill=_WHITE, font=f)
        x_pad += int(f.getlength(word + " "))
        if x_pad > w * 0.85:
            x_pad = int(w * 0.08)
            y += int(f.getbbox("Ay")[3]) + 8
    return img


@dataclass(frozen=True)
class InfoCardLayers:
    background: Image.Image
    bullets: list[Image.Image]
    title_layer: Image.Image | None = None


def render_info_card_layers(
    title: str,
    bullets: list[str],
    size: tuple[int, int],
    *,
    style: Literal["floating", "fullscreen_list"] = "floating",
    cumulative: bool = False,
) -> InfoCardLayers:
    _ = cumulative
    w, h = size
    ref_w = 640
    scale = w / ref_w if ref_w else 1.0
    pad = max(8, int(32 * scale))
    title_font = load_font("sans_bold", max(14, int(28 * scale)))
    bullet_font = load_font("sans_bold", max(12, int(24 * scale)))
    row_h = max(32, int(64 * scale))
    if style == "fullscreen_list":
        bg = Image.new("RGBA", (w, h), (17, 17, 20, 210))
        title_layer = Image.new("RGBA", (w, int(120 * scale)), (0, 0, 0, 0))
        td = ImageDraw.Draw(title_layer)
        td.text((int(60 * scale), int(24 * scale)), title, fill=_WHITE, font=title_font)
    else:
        bg = Image.new("RGBA", (w, h), _INFO_CREAM)
        draw = ImageDraw.Draw(bg)
        draw.text((pad, pad), title, fill=(40, 36, 32, 255), font=title_font)
        title_layer = None
    bullet_imgs: list[Image.Image] = []
    bullet_top = pad + int(56 * scale)
    for bullet in bullets:
        layer = Image.new("RGBA", (max(1, w - pad * 2), row_h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(layer)
        bd.text((int(8 * scale), int(8 * scale)), f"• {bullet}", fill=(50, 45, 40, 255), font=bullet_font)
        bullet_imgs.append(layer)
    _ = bullet_top
    return InfoCardLayers(background=bg, bullets=bullet_imgs, title_layer=title_layer)


def render_cta_png(handle: str, tagline: str) -> Image.Image:
    w, h = 820, 180
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    handle_font = load_font("sans_bold", 40)
    tag_font = load_font("sans_bold", 28)
    draw.rounded_rectangle((0, 0, w, h), radius=28, fill=(32, 32, 38, 185))
    draw.rounded_rectangle((4, 4, w - 4, h - 4), radius=24, outline=(255, 255, 255, 40), width=2)
    pill_w, pill_h = 120, 36
    draw.rounded_rectangle(
        (w - pill_w - 24, 28, w - 24, 28 + pill_h),
        radius=pill_h // 2,
        fill=(184, 41, 47, 255),
    )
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


def _wrap_title_lines(title: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    words = title.split()
    if not words:
        return [title]
    lines: list[str] = []
    current: list[str] = []
    dummy = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(dummy)
    for word in words:
        trial = " ".join(current + [word]) if current else word
        if draw.textbbox((0, 0), trial, font=font)[2] > max_width and current:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    return lines


def render_cover_jpg(frame_path: Path, title: str, out_path: Path) -> Path:
    base = Image.open(frame_path).convert("RGB")
    base = ImageOps.fit(base, (1080, 1920), method=Image.Resampling.LANCZOS)
    font = load_font("sans_bold", 52)
    placement = cover_title_placement(title)
    lines = _wrap_title_lines(title, font, 960)
    line_h = font.getbbox("Ay")[3] - font.getbbox("Ay")[1]
    block_h = line_h * len(lines) + max(0, len(lines) - 1) * 6
    y = placement.y_center - block_h // 2
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for i, line in enumerate(lines):
        tw = sd.textbbox((0, 0), line, font=font)[2]
        x = (1080 - tw) // 2
        ly = y + i * (line_h + 6)
        sd.text((x + 2, ly + 2), line, fill=(0, 0, 0, 160), font=font)
    base = Image.alpha_composite(base.convert("RGBA"), shadow).convert("RGB")
    draw = ImageDraw.Draw(base)
    for i, line in enumerate(lines):
        tw = draw.textbbox((0, 0), line, font=font)[2]
        x = (1080 - tw) // 2
        ly = y + i * (line_h + 6)
        draw.text((x, ly), line, fill=(255, 252, 245), font=font)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    base.save(out, format="JPEG", quality=90, optimize=True)
    return out


def dominant_color(img: Image.Image, *, sample: tuple[int, int] | None = None) -> tuple[int, int, int]:
    if sample is not None:
        return img.convert("RGB").getpixel(sample)
    return img.convert("RGB").getpixel((2, 2))