"""Elite editorial news poster generator (Pillow), 1080x1350 (4:5) — 18 Frosted Hero Templates.

Signature design system for "Indonesia di Armenia" / @ArmeniaUpdateID:
- Built around the Overlapping Hero Photo + Frosted Glass Editorial Sheet
  aesthetic: full-bleed centered news photo at top (face-safe upper-center
  crop), clearly visible translucent Armenian landmark backdrop across the
  lower canvas, and a frosted ivory/alabaster/champagne editorial card so the
  Armenia scenery softly breathes through while text stays razor-sharp.
- 18 distinct templates = 6 refined variations of the signature hero-sheet
  architecture x 3 curated luxury light-paper editions (Archival Ivory,
  Alabaster Gallery, Warm Champagne) + 8 rotating Armenian landmarks.
- Playfair Display (Bold + Bold Italic) headlines paired with Montserrat body.
- 4x-supersampled crisp geometric vector icons (globe, calendar, Telegram, spark).
- Auto-fitted headlines (zero mid-word truncation) and whole-sentence summaries.
"""

from __future__ import annotations

import hashlib
import io
import os
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Sequence

POSTER_WIDTH = 1080
POSTER_HEIGHT = 1350
NUM_LAYOUTS = 6
NUM_EDITIONS = 3
NUM_TEMPLATES = NUM_LAYOUTS * NUM_EDITIONS  # 18 distinct templates

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ASSETS = os.path.join(_ROOT, "assets")
_FONT_DIR = os.path.join(_ASSETS, "fonts")
_BG_DIR = os.path.join(_ASSETS, "backgrounds")
_LOGO_PATH = os.path.join(_ASSETS, "logo.png")

WHITE = (255, 255, 255)
GOLD = (196, 155, 76)
GOLD_SOFT = (218, 186, 120)
CRIMSON = (168, 28, 40)
SAPPHIRE = (24, 68, 142)
AMBER = (194, 114, 24)
BURGUNDY = (138, 24, 42)
TEAL_DEEP = (18, 72, 82)


@dataclass(frozen=True)
class _Edition:
    name: str
    paper: tuple[int, int, int]
    card_bg: tuple[int, int, int]
    rule: tuple[int, int, int]
    ink: tuple[int, int, int]
    body: tuple[int, int, int]
    muted: tuple[int, int, int]
    wni_top: tuple[int, int, int]
    wni_bot: tuple[int, int, int]
    wni_rule: tuple[int, int, int]
    wni_text: tuple[int, int, int]
    wni_bar: tuple[int, int, int]
    footer_light: bool
    footer_bg: tuple[int, int, int]
    accents: tuple[tuple[int, int, int], ...]


_EDITIONS: tuple[_Edition, ...] = (
    # Edition 0: Archival Ivory & Midnight Navy
    _Edition(
        name="ivory_midnight",
        paper=(248, 246, 241),
        card_bg=(254, 253, 250),
        rule=(214, 207, 194),
        ink=(12, 26, 52),
        body=(40, 48, 62),
        muted=(96, 102, 114),
        wni_top=(12, 26, 52),
        wni_bot=(20, 41, 79),
        wni_rule=(46, 66, 104),
        wni_text=(238, 241, 247),
        wni_bar=GOLD,
        footer_light=False,
        footer_bg=(9, 20, 42),
        accents=(CRIMSON, AMBER, SAPPHIRE),
    ),
    # Edition 1: Crisp Alabaster Gallery & Light Frosted Folio
    _Edition(
        name="alabaster_gallery",
        paper=(250, 251, 253),
        card_bg=(255, 255, 255),
        rule=(210, 218, 228),
        ink=(15, 28, 54),
        body=(42, 52, 68),
        muted=(92, 102, 118),
        wni_top=(16, 34, 66),
        wni_bot=(24, 48, 88),
        wni_rule=(54, 78, 118),
        wni_text=(240, 244, 250),
        wni_bar=(214, 174, 92),
        footer_light=True,
        footer_bg=(15, 28, 54),
        accents=(SAPPHIRE, CRIMSON, TEAL_DEEP),
    ),
    # Edition 2: Warm Champagne & Obsidian Editorial
    _Edition(
        name="champagne_obsidian",
        paper=(245, 240, 232),
        card_bg=(253, 250, 245),
        rule=(206, 195, 178),
        ink=(20, 22, 28),
        body=(46, 44, 42),
        muted=(104, 96, 88),
        wni_top=(20, 23, 32),
        wni_bot=(32, 36, 48),
        wni_rule=(68, 70, 82),
        wni_text=(242, 239, 233),
        wni_bar=GOLD,
        footer_light=False,
        footer_bg=(16, 18, 26),
        accents=(BURGUNDY, AMBER, TEAL_DEEP),
    ),
)

_CATEGORY_LABELS: dict[str, str] = {
    "breaking": "BREAKING NEWS",
    "crime": "KRIMINAL & HUKUM",
    "disaster": "BENCANA & DARURAT",
    "security": "KEAMANAN & PERTAHANAN",
    "government": "PEMERINTAHAN",
    "politics": "POLITIK & KEBIJAKAN",
    "diplomacy": "DIPLOMASI",
    "economy": "EKONOMI & KEUANGAN",
    "international": "INTERNASIONAL",
    "national": "NASIONAL",
    "digest": "RINGKASAN HARIAN",
}

_SYSTEM_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/georgiab.ttf",
)
_SYSTEM_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
)

_NON_BMP_RE = re.compile(r"[^\u0000-\uFFFF]|[\u2600-\u27BF\uFE0F]")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")

_font_cache: dict[tuple[str, int], object] = {}
_grain_cache: object | None = None


def _font(family: str, size: int) -> object:
    from PIL import ImageFont

    key = (family, size)
    if key in _font_cache:
        return _font_cache[key]

    mapping = {
        "SerifBold": "PlayfairDisplay-Bold.ttf",
        "SerifItalic": "PlayfairDisplay-BoldItalic.ttf",
        "ExtraBold": "Montserrat-ExtraBold.ttf",
        "SemiBold": "Montserrat-SemiBold.ttf",
        "Medium": "Montserrat-Medium.ttf",
    }
    fname = mapping.get(family, f"Montserrat-{family}.ttf")
    candidates: list[str] = [os.path.join(_FONT_DIR, fname)]
    if family.startswith("Serif"):
        candidates.append(os.path.join(_FONT_DIR, "Montserrat-ExtraBold.ttf"))
        candidates += list(_SYSTEM_BOLD)
    elif family in ("ExtraBold", "SemiBold"):
        candidates += list(_SYSTEM_BOLD)
    else:
        candidates += list(_SYSTEM_REGULAR)

    font: object | None = None
    for path in candidates:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size=size)
                break
            except OSError:
                continue
    if font is None:
        font = ImageFont.load_default()
    _font_cache[key] = font
    return font


def _clean(text: str) -> str:
    text = _NON_BMP_RE.sub("", text or "")
    return re.sub(r"\s+", " ", text).strip()


def _wrap(draw: object, text: str, font: object, max_width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= max_width:  # type: ignore[attr-defined]
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _fit_text(
    draw: object,
    text: str,
    family: str,
    max_width: int,
    max_height: int,
    sizes: Sequence[int],
    line_gap: float = 1.14,
) -> tuple[object, list[str], int, int]:
    last: tuple[object, list[str], int, int] | None = None
    for size in sizes:
        font = _font(family, size)
        lines = _wrap(draw, text, font, max_width)
        too_wide = any(draw.textlength(l, font=font) > max_width for l in lines)  # type: ignore[attr-defined]
        lh = int(size * line_gap)
        last = (font, lines, lh, size)
        if not too_wide and lh * len(lines) <= max_height:
            return last
    assert last is not None
    return last


def _sentences_that_fit(
    draw: object, text: str, font: object, max_width: int, max_lines: int
) -> list[str]:
    sentences = [s.strip() for s in _SENTENCE_RE.split(text) if s.strip()]
    chosen = ""
    lines: list[str] = []
    for s in sentences:
        trial = f"{chosen} {s}".strip()
        trial_lines = _wrap(draw, trial, font, max_width)
        if len(trial_lines) > max_lines:
            break
        chosen, lines = trial, trial_lines
    return lines


def _rounded_mask(size: tuple[int, int], radius: int) -> object:
    from PIL import Image, ImageDraw

    scale = 4
    m = Image.new("L", (size[0] * scale, size[1] * scale), 0)
    ImageDraw.Draw(m).rounded_rectangle(
        (0, 0, size[0] * scale - 1, size[1] * scale - 1),
        radius=radius * scale,
        fill=255,
    )
    return m.resize(size, Image.LANCZOS)


def _paper_grain() -> object:
    global _grain_cache
    if _grain_cache is not None:
        return _grain_cache
    from PIL import Image

    rng = random.Random(2026)
    gw, gh = 270, 338
    grain = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
    px = grain.load()
    for y in range(gh):
        for x in range(gw):
            v = rng.randint(0, 255)
            if v > 215:
                px[x, y] = (140, 128, 108, 10)
            elif v < 40:
                px[x, y] = (255, 255, 255, 8)
    _grain_cache = grain.resize((POSTER_WIDTH, POSTER_HEIGHT), Image.BILINEAR)
    return _grain_cache


def _make_icon(kind: str, size: int, color: tuple[int, int, int]) -> object:
    from PIL import Image, ImageDraw

    S = size * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    col = color + (255,)
    lw = max(4, S // 16)
    pad = int(S * 0.14)

    if kind == "globe":
        d.ellipse((pad, pad, S - pad, S - pad), outline=col, width=lw)
        d.ellipse((int(S * 0.31), pad, int(S * 0.69), S - pad), outline=col, width=max(3, lw - 1))
        d.line((pad, S // 2, S - pad, S // 2), fill=col, width=max(3, lw - 1))
        d.arc((pad, int(S * 0.28), S - pad, int(S * 0.44)), 15, 165, fill=col, width=max(3, lw - 2))
        d.arc((pad, int(S * 0.56), S - pad, int(S * 0.72)), 195, 345, fill=col, width=max(3, lw - 2))
    elif kind == "calendar":
        top = int(S * 0.24)
        d.rounded_rectangle((pad, top, S - pad, S - pad), radius=S // 10, outline=col, width=lw)
        d.line((pad, int(S * 0.44), S - pad, int(S * 0.44)), fill=col, width=lw)
        d.line((int(S * 0.34), int(S * 0.14), int(S * 0.34), int(S * 0.30)), fill=col, width=lw)
        d.line((int(S * 0.66), int(S * 0.14), int(S * 0.66), int(S * 0.30)), fill=col, width=lw)
        for ry in (0.58, 0.72):
            for rx in (0.33, 0.50, 0.67):
                r = max(3, S // 26)
                cx, cy = int(S * rx), int(S * ry)
                d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
    elif kind == "telegram":
        pts = [
            (int(S * 0.86), int(S * 0.18)),
            (int(S * 0.12), int(S * 0.48)),
            (int(S * 0.42), int(S * 0.58)),
            (int(S * 0.74), int(S * 0.32)),
            (int(S * 0.49), int(S * 0.63)),
            (int(S * 0.72), int(S * 0.82)),
        ]
        d.polygon([pts[0], pts[1], pts[2]], fill=col)
        d.polygon([pts[0], pts[4], pts[5]], fill=col)
        d.polygon([pts[2], pts[4], (int(S * 0.44), int(S * 0.78))], fill=col)
    elif kind == "spark":
        cx, cy = S // 2, S // 2
        outer, inner = int(S * 0.40), int(S * 0.11)
        pts = [
            (cx, cy - outer), (cx + inner, cy - inner), (cx + outer, cy), (cx + inner, cy + inner),
            (cx, cy + outer), (cx - inner, cy + inner), (cx - outer, cy), (cx - inner, cy - inner),
        ]
        d.polygon(pts, fill=col)
    return img.resize((size, size), Image.LANCZOS)


def _harmonize_photo(img: object) -> object:
    from PIL import ImageEnhance

    out = img.convert("RGB")  # type: ignore[attr-defined]
    out = ImageEnhance.Contrast(out).enhance(1.05)
    out = ImageEnhance.Color(out).enhance(0.96)
    return out


def _paste_hero_photo(
    canvas: object,
    img: object,
    height: int,
    *,
    centering: tuple[float, float] = (0.5, 0.25),
    fade_bottom: bool = False,
    inset: int = 0,
    radius: int = 0,
    top_y: int = 5,
) -> None:
    """Centered wide hero photo (full-bleed or subtly inset) with top scrim for logo legibility."""
    from PIL import Image, ImageDraw, ImageFilter, ImageOps

    w = POSTER_WIDTH - 2 * inset
    fitted = ImageOps.fit(
        _harmonize_photo(img),
        (w, height),
        method=Image.LANCZOS,
        centering=centering,
    ).convert("RGBA")

    # Gentle top gradient scrim so floating logo/masthead pops cleanly
    scrim = Image.new("RGBA", (w, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    top_h = int(height * 0.36)
    for yy in range(top_h):
        t = 1.0 - (yy / max(1, top_h - 1))
        sd.line((0, yy, w, yy), fill=(9, 18, 36, int(135 * (t ** 1.5))))
    fitted = Image.alpha_composite(fitted, scrim)

    if inset > 0 and radius > 0:
        sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))  # type: ignore[attr-defined]
        sh.paste(Image.new("RGBA", (w, height), (10, 20, 42, 55)), (inset, top_y + 10), _rounded_mask((w, height), radius))
        canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(14)))  # type: ignore[attr-defined]
        canvas.paste(fitted, (inset, top_y), _rounded_mask((w, height), radius))  # type: ignore[attr-defined]
        ImageDraw.Draw(canvas).rounded_rectangle(  # type: ignore[arg-type]
            (inset, top_y, inset + w, top_y + height), radius=radius, outline=GOLD_SOFT, width=2
        )
        return

    mask = Image.new("L", (w, height), 255)
    if fade_bottom:
        fade_start = int(height * 0.62)
        md = ImageDraw.Draw(mask)
        span = max(1, height - fade_start)
        for yy in range(fade_start, height):
            t = (yy - fade_start) / span
            md.line((0, yy, w, yy), fill=int(255 * ((1.0 - t) ** 1.5)))
    canvas.paste(fitted, (inset, top_y), mask)  # type: ignore[attr-defined]


def _paste_frosted_sheet(
    canvas: object,
    box: tuple[int, int, int, int],
    ed: _Edition,
    radius: int = 24,
    alpha: int = 212,
) -> None:
    """Translucent frosted-glass editorial card so the Armenia landmark breathes through clearly."""
    from PIL import Image, ImageDraw, ImageFilter

    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    mask = _rounded_mask((w, h), radius)

    # Ambient drop shadow
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))  # type: ignore[attr-defined]
    sh.paste(Image.new("RGBA", (w, h), (10, 20, 42, 68)), (x0, y0 + 12), mask)
    canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)))  # type: ignore[attr-defined]

    # Frosted glass backdrop: gently blur the Armenia landmark behind the card + blend translucent paper tint
    region = canvas.crop((x0, y0, x1, y1)).convert("RGBA")  # type: ignore[attr-defined]
    blurred = region.filter(ImageFilter.GaussianBlur(6))
    tint = Image.new("RGBA", (w, h), ed.card_bg + (alpha,))
    frosted = Image.alpha_composite(blurred, tint)
    canvas.paste(frosted, (x0, y0), mask)  # type: ignore[attr-defined]

    # Crisp gold border hairline
    ImageDraw.Draw(canvas).rounded_rectangle(  # type: ignore[arg-type]
        (x0, y0, x1, y1), radius=radius, outline=GOLD_SOFT, width=2
    )


def _load_background(index: int) -> object | None:
    from PIL import Image

    try:
        files = sorted(
            f for f in os.listdir(_BG_DIR) if f.lower().endswith((".jpg", ".jpeg", ".png"))
        )
    except OSError:
        return None
    if not files:
        return None
    try:
        return Image.open(os.path.join(_BG_DIR, files[index % len(files)])).convert("RGB")
    except Exception:
        return None


def _base_canvas_with_armenia(
    bg: object | None,
    ed: _Edition,
    colors: Sequence[tuple[int, int, int]],
    *,
    strength: float = 0.44,
    top_y: int = 380,
) -> object:
    """Warm paper canvas with a CLEARLY visible yet tasteful Armenia landmark across the lower canvas."""
    from PIL import Image, ImageDraw, ImageOps

    canvas = Image.new("RGBA", (POSTER_WIDTH, POSTER_HEIGHT), ed.paper + (255,))
    if bg is not None and strength > 0:
        h = POSTER_HEIGHT - top_y
        photo = ImageOps.fit(bg, (POSTER_WIDTH, h), method=Image.LANCZOS, centering=(0.5, 0.35))
        # Preserve rich recognizable Armenia colors (75% color) blended cleanly with light paper
        gray = ImageOps.grayscale(photo).convert("RGB")
        photo = Image.blend(gray, photo, 0.78)
        veil = Image.new("RGB", (POSTER_WIDTH, h), ed.paper)
        photo = Image.blend(veil, photo, strength)

        # Gentle fade only at very top edge (so it meets the hero smoothly) and keep strong across lower half
        mask = Image.new("L", (POSTER_WIDTH, h), 255)
        if top_y > 0:
            md = ImageDraw.Draw(mask)
            fade_h = min(140, h // 4)
            for yy in range(fade_h):
                a = int(255 * (yy / max(1, fade_h - 1)))
                md.line((0, yy, POSTER_WIDTH, yy), fill=a)
        canvas.paste(photo, (0, top_y), mask)

    canvas.alpha_composite(_paper_grain())

    # 5px tricolor top ribbon
    d = ImageDraw.Draw(canvas)
    seg = POSTER_WIDTH // len(colors)
    for i, c in enumerate(colors):
        d.rectangle((i * seg, 0, POSTER_WIDTH if i == len(colors) - 1 else (i + 1) * seg, 5), fill=c)
    return canvas


def _draw_logo(canvas: object, cx: int, cy: int, size: int) -> None:
    from PIL import Image, ImageDraw, ImageFilter

    if not os.path.exists(_LOGO_PATH):
        return
    try:
        logo = Image.open(_LOGO_PATH).convert("RGBA").resize((size, size), Image.LANCZOS)
    except Exception:
        return
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))  # type: ignore[attr-defined]
    ImageDraw.Draw(sh).ellipse(
        (cx - size // 2, cy - size // 2 + 8, cx + size // 2, cy + size // 2 + 8),
        fill=(12, 22, 42, 85),
    )
    canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(12)))  # type: ignore[attr-defined]
    canvas.alpha_composite(logo, (cx - size // 2, cy - size // 2))  # type: ignore[attr-defined]


def _spaced(
    draw: object,
    xy: tuple[int, int],
    text: str,
    font: object,
    fill: tuple[int, int, int],
    spacing: int,
    anchor: str = "left",
) -> None:
    total = sum(draw.textlength(ch, font=font) for ch in text) + spacing * max(0, len(text) - 1)  # type: ignore[attr-defined]
    x, y = xy
    if anchor == "center":
        x = int(x - total / 2)
    elif anchor == "right":
        x = int(x - total)
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)  # type: ignore[attr-defined]
        x += draw.textlength(ch, font=font) + spacing  # type: ignore[attr-defined]


def _draw_kicker(
    draw: object, x: int, y: int, label: str, accent: tuple[int, int, int], centered: bool = False
) -> int:
    font = _font("SemiBold", 16)
    if centered:
        W = POSTER_WIDTH
        tw = sum(draw.textlength(ch, font=font) for ch in label) + 3 * max(0, len(label) - 1)  # type: ignore[attr-defined]
        sx = int((W - tw) / 2)
        cy = y + 9
        draw.polygon([(sx - 16, cy - 5), (sx - 11, cy), (sx - 16, cy + 5), (sx - 21, cy)], fill=accent)  # type: ignore[attr-defined]
        draw.polygon([(int(sx + tw) + 16, cy - 5), (int(sx + tw) + 21, cy), (int(sx + tw) + 16, cy + 5), (int(sx + tw) + 11, cy)], fill=accent)  # type: ignore[attr-defined]
        _spaced(draw, (W // 2, y), label, font, accent, 3, anchor="center")
        return y + 30
    cy = y + 9
    draw.polygon([(x + 6, cy - 6), (x + 12, cy), (x + 6, cy + 6), (x, cy)], fill=accent)  # type: ignore[attr-defined]
    _spaced(draw, (x + 22, y), label, font, accent, 3)
    return y + 30


def _draw_ornament_rule(
    draw: object, x: int, y: int, width: int, ed: _Edition, accent: tuple[int, int, int], centered: bool = False
) -> None:
    if centered:
        cx = x + width // 2
        draw.line((x, y, cx - 18, y), fill=ed.rule, width=1)  # type: ignore[attr-defined]
        draw.line((cx + 18, y, x + width, y), fill=ed.rule, width=1)  # type: ignore[attr-defined]
        draw.polygon([(cx, y - 5), (cx + 6, y), (cx, y + 5), (cx - 6, y)], fill=GOLD)  # type: ignore[attr-defined]
    else:
        draw.rectangle((x, y - 1, x + 54, y + 2), fill=accent)  # type: ignore[attr-defined]
        draw.line((x + 66, y, x + width, y), fill=ed.rule, width=1)  # type: ignore[attr-defined]


def _draw_serif_headline(
    draw: object,
    x: int,
    y: int,
    max_w: int,
    max_h: int,
    text: str,
    ed: _Edition,
    accent: tuple[int, int, int],
    sizes: Sequence[int],
    centered: bool = False,
) -> int:
    font_bold, lines, lh, chosen_size = _fit_text(
        draw, text, "SerifBold", max_w, max_h, sizes, line_gap=1.13
    )
    font_italic = _font("SerifItalic", chosen_size)
    for i, line in enumerate(lines):
        is_last = i == len(lines) - 1 and len(lines) > 1
        use_font = font_italic if is_last else font_bold
        if is_last and draw.textlength(line, font=use_font) > max_w:  # type: ignore[attr-defined]
            use_font = font_bold
        color = accent if is_last else ed.ink
        lx = int(x + (max_w - draw.textlength(line, font=use_font)) / 2) if centered else x  # type: ignore[attr-defined]
        draw.text((lx, y + i * lh), line, font=use_font, fill=color)  # type: ignore[attr-defined]
    return y + lh * len(lines)


def _draw_body(
    draw: object,
    x: int,
    y: int,
    max_w: int,
    max_h: int,
    text: str,
    ed: _Edition,
    size: int = 22,
    centered: bool = False,
) -> int:
    if not text:
        return y
    font = _font("Medium", size)
    lh = int(size * 1.48)
    max_lines = max(0, max_h // lh)
    if max_lines <= 0:
        return y
    lines = _sentences_that_fit(draw, text, font, max_w, max_lines)
    for i, line in enumerate(lines):
        lx = int(x + (max_w - draw.textlength(line, font=font)) / 2) if centered else x  # type: ignore[attr-defined]
        draw.text((lx, y + i * lh), line, font=font, fill=ed.body)  # type: ignore[attr-defined]
    return y + lh * len(lines)


def _wni_box_metrics(draw: object, text: str, width: int) -> tuple[int, object, list[str], int]:
    inner_w = width - 146
    font, lines, lh, _ = _fit_text(
        draw, text, "Medium", inner_w, 4 * 34, (22, 21, 20, 19, 18), line_gap=1.42
    )
    return 84 + lh * len(lines) + 26, font, lines, lh


def _draw_wni_card(
    canvas: object, draw: object, x: int, y: int, width: int, text: str, ed: _Edition
) -> int:
    from PIL import Image, ImageDraw, ImageFilter

    h, font, lines, lh = _wni_box_metrics(draw, text, width)
    radius = 20

    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))  # type: ignore[attr-defined]
    sh.paste(Image.new("RGBA", (width, h), (9, 20, 42, 74)), (x, y + 12), _rounded_mask((width, h), radius))
    canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(16)))  # type: ignore[attr-defined]

    # Rich translucent deep navy/obsidian gradient (94% opaque so it feels anchored yet cohesive)
    card = Image.new("RGBA", (width, h), ed.wni_top + (242,))
    cd = ImageDraw.Draw(card)
    for yy in range(h):
        t = yy / max(1, h - 1)
        r = int(ed.wni_top[0] + (ed.wni_bot[0] - ed.wni_top[0]) * t)
        g = int(ed.wni_top[1] + (ed.wni_bot[1] - ed.wni_top[1]) * t)
        b = int(ed.wni_top[2] + (ed.wni_bot[2] - ed.wni_top[2]) * t)
        cd.line((0, yy, width, yy), fill=(r, g, b, 242))

    cd.rectangle((0, 0, 7, h), fill=ed.wni_bar + (255,))
    canvas.paste(card, (x, y), _rounded_mask((width, h), radius))  # type: ignore[attr-defined]
    draw.rounded_rectangle((x, y, x + width, y + h), radius=radius, outline=ed.wni_rule, width=1)  # type: ignore[attr-defined]

    icx, icy = x + 64, y + 56
    draw.ellipse((icx - 27, icy - 27, icx + 27, icy + 27), fill=ed.wni_bot, outline=ed.wni_bar, width=2)  # type: ignore[attr-defined]
    canvas.alpha_composite(_make_icon("spark", 30, GOLD_SOFT), (icx - 15, icy - 15))  # type: ignore[attr-defined]

    tx = x + 114
    _spaced(draw, (tx, y + 26), "KENAPA PENTING UNTUK WNI DI ARMENIA", _font("SemiBold", 15), GOLD_SOFT, 2)
    draw.line((tx, y + 54, x + width - 32, y + 54), fill=ed.wni_rule, width=1)  # type: ignore[attr-defined]
    for i, line in enumerate(lines):
        draw.text((tx, y + 68 + i * lh), line, font=font, fill=ed.wni_text)  # type: ignore[attr-defined]
    return y + h


def _draw_footer(
    canvas: object,
    draw: object,
    source: str,
    date_label: str,
    city: str,
    brand: str,
    ed: _Edition,
) -> None:
    from PIL import Image

    light = ed.footer_light
    y0 = POSTER_HEIGHT - 104
    x0, x1 = 44, POSTER_WIDTH - 44

    if light:
        # Frosted white pill footer so Armenia background stays visible around it AND text stays razor sharp
        fw, fh = x1 - x0, 78
        bar = Image.new("RGBA", (fw, fh), ed.card_bg + (225,))
        canvas.paste(bar, (x0, y0 - 2), _rounded_mask((fw, fh), 18))  # type: ignore[attr-defined]
        draw.rounded_rectangle((x0, y0 - 2, x1, y0 - 2 + fh), radius=18, outline=GOLD_SOFT, width=1)  # type: ignore[attr-defined]
        bg_icon_ring = ed.paper
        icon_col, top_col, bot_col, div_col = ed.ink, ed.muted, ed.ink, ed.rule
        cy_off = 37
    else:
        draw.rounded_rectangle((x0, y0 - 4, x1, POSTER_HEIGHT - 26), radius=18, fill=ed.footer_bg)  # type: ignore[attr-defined]
        draw.line((x0 + 18, y0 - 4, x1 - 18, y0 - 4), fill=GOLD, width=2)  # type: ignore[attr-defined]
        bg_icon_ring = ed.wni_bot
        icon_col, top_col, bot_col, div_col = GOLD_SOFT, (152, 165, 190), WHITE, ed.wni_rule
        cy_off = 38

    cols = [
        ("globe", "SUMBER BERITA", source or "-"),
        ("calendar", date_label, city),
        ("telegram", "TELEGRAM CHANNEL", brand),
    ]
    inner_x0, inner_x1 = x0 + 14, x1 - 14
    col_w = (inner_x1 - inner_x0) // 3
    small = _font("SemiBold", 13)
    for i, (kind, top, bottom) in enumerate(cols):
        cx = inner_x0 + i * col_w
        icx, icy = cx + 26, y0 + cy_off
        draw.ellipse((icx - 20, icy - 20, icx + 20, icy + 20), fill=bg_icon_ring, outline=GOLD_SOFT if not light else ed.rule, width=1)  # type: ignore[attr-defined]
        canvas.alpha_composite(_make_icon(kind, 24, icon_col), (icx - 12, icy - 12))  # type: ignore[attr-defined]

        tx = cx + 56
        avail = col_w - 66
        bfont = _fit_text(draw, bottom, "SemiBold", avail, 28, (19, 17, 16, 14, 13))[0]
        draw.text((tx, icy - 18), top, font=small, fill=top_col)  # type: ignore[attr-defined]
        btxt = bottom
        while draw.textlength(btxt, font=bfont) > avail and len(btxt) > 3:  # type: ignore[attr-defined]
            btxt = btxt[:-2] + "…"
        draw.text((tx, icy + 1), btxt, font=bfont, fill=bot_col)  # type: ignore[attr-defined]
        if i > 0:
            draw.line((cx - 8, icy - 18, cx - 8, icy + 20), fill=div_col, width=1)  # type: ignore[attr-defined]


def _open_image(data: bytes | None) -> object | None:
    if not data:
        return None
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        img.load()
        if img.width < 200 or img.height < 150:
            return None
        return img.convert("RGB")
    except Exception:
        return None


def generate_news_poster(
    headline: str,
    *,
    category: str = "international",
    region: str = "Armenia",
    source: str = "",
    excerpt: str = "",
    brand: str = "@ArmeniaUpdateID",
    date_label: str | None = None,
    source_image_bytes: bytes | None = None,
    relevance: str = "",
    variant_key: str | None = None,
    layout: int | None = None,
) -> bytes | None:
    """Render an elite frosted-sheet editorial poster PNG (18 templates)."""
    try:
        from PIL import Image, ImageDraw  # noqa: F401
    except Exception:
        return None
    try:
        return _render(
            headline=headline,
            category=category,
            region=region,
            source=source,
            excerpt=excerpt,
            brand=brand,
            date_label=date_label,
            source_image_bytes=source_image_bytes,
            relevance=relevance,
            variant_key=variant_key,
            layout=layout,
        )
    except Exception:
        return None


def _render(
    *,
    headline: str,
    category: str,
    region: str,
    source: str,
    excerpt: str,
    brand: str,
    date_label: str | None,
    source_image_bytes: bytes | None,
    relevance: str,
    variant_key: str | None,
    layout: int | None,
) -> bytes:
    from PIL import ImageDraw

    headline = _clean(headline) or "Update Berita"
    excerpt = _clean(excerpt)
    relevance = _clean(relevance)
    source = _clean(source)
    is_id = "indonesia" in (region or "").lower() and "armenia" not in (region or "").lower()

    seed = int(hashlib.sha256((variant_key or headline).encode("utf-8")).hexdigest(), 16)
    photo = _open_image(source_image_bytes)

    template_id = (layout if layout is not None else seed % NUM_TEMPLATES) % NUM_TEMPLATES
    lay = template_id % NUM_LAYOUTS
    ed = _EDITIONS[(template_id // NUM_LAYOUTS) % NUM_EDITIONS]
    if photo is None:
        lay = 5

    accent = CRIMSON if is_id else ed.accents[(seed // 19) % len(ed.accents)]
    bg = _load_background(seed // 29)
    label = _CATEGORY_LABELS.get((category or "").lower(), (category or "BERITA").upper())
    date_txt = (date_label or datetime.now(timezone.utc).strftime("%d %b %Y")).upper()
    city = "Jakarta, Indonesia" if is_id else "Yerevan, Armenia"
    colors = (CRIMSON, ed.rule, CRIMSON) if is_id else (CRIMSON, ed.ink, GOLD)

    margin = 44
    W = POSTER_WIDTH
    footer_top = POSTER_HEIGHT - 120

    # Clearly visible translucent Armenia landmark across lower canvas (or full canvas if no photo)
    bg_top = 0 if photo is None else 420
    canvas = _base_canvas_with_armenia(bg, ed, colors, strength=0.46 if photo is not None else 0.42, top_y=bg_top)
    draw = ImageDraw.Draw(canvas)

    box_h = _wni_box_metrics(draw, relevance, W - 2 * margin)[0] if relevance else 0
    wni_y = footer_top - 18 - box_h

    if lay == 0:
        # VARIATION 1 (Signature Classic): Full-bleed hero + centered logo + frosted sheet with top gold bar.
        _paste_hero_photo(canvas, photo, height=530, centering=(0.5, 0.24))
        _draw_logo(canvas, W // 2, 82, 118)

        sheet_top, sheet_bot = 452, wni_y - 20
        _paste_frosted_sheet(canvas, (margin, sheet_top, W - margin, sheet_bot), ed, radius=24, alpha=210)
        draw.rounded_rectangle((W // 2 - 54, sheet_top + 14, W // 2 + 54, sheet_top + 19), radius=3, fill=GOLD)

        px, pw = margin + 40, (W - 2 * margin) - 80
        y = _draw_kicker(draw, px, sheet_top + 38, label, accent) + 8
        y = _draw_serif_headline(draw, px, y, pw, 200, headline, ed, accent, range(52, 28, -2)) + 16
        _draw_ornament_rule(draw, px, y, pw, ed, accent)
        y += 20
        _draw_body(draw, px, y, pw, sheet_bot - y - 18, excerpt, ed, size=22)

    elif lay == 1:
        # VARIATION 2 (Left Masthead + Vertical Gold Accent): Full-bleed hero + top-left emblem & nameplate.
        _paste_hero_photo(canvas, photo, height=525, centering=(0.5, 0.25))
        _draw_logo(canvas, margin + 54, 78, 108)
        _spaced(draw, (margin + 124, 52), "INDONESIA DI ARMENIA", _font("ExtraBold", 19), WHITE, 4)
        _spaced(draw, (margin + 124, 82), f"{date_txt}  •  {city.upper()}", _font("SemiBold", 12), (228, 234, 244), 2)

        sheet_top, sheet_bot = 450, wni_y - 20
        _paste_frosted_sheet(canvas, (margin, sheet_top, W - margin, sheet_bot), ed, radius=24, alpha=208)

        px, pw = margin + 42, (W - 2 * margin) - 84
        hy_start = sheet_top + 36
        y = _draw_kicker(draw, px + 22, hy_start, label, accent) + 8
        y = _draw_serif_headline(draw, px + 22, y, pw - 22, 200, headline, ed, accent, range(50, 28, -2))
        draw.rectangle((px, hy_start, px + 5, y), fill=GOLD)
        y += 22
        _draw_body(draw, px, y, pw, sheet_bot - y - 18, excerpt, ed, size=22)

    elif lay == 2:
        # VARIATION 3 (Right Masthead + Centered Editorial Sheet): Centered serif headline & diamond ornament.
        _paste_hero_photo(canvas, photo, height=525, centering=(0.5, 0.25))
        _draw_logo(canvas, W - margin - 54, 78, 108)
        _spaced(draw, (margin + 6, 54), "INDONESIA DI ARMENIA", _font("ExtraBold", 19), WHITE, 4)
        _spaced(draw, (margin + 6, 84), "BERITA  •  UPDATE  •  TERPERCAYA", _font("SemiBold", 12), (228, 234, 244), 3)

        sheet_top, sheet_bot = 452, wni_y - 20
        _paste_frosted_sheet(canvas, (margin, sheet_top, W - margin, sheet_bot), ed, radius=24, alpha=210)
        draw.rounded_rectangle((W // 2 - 54, sheet_top + 14, W // 2 + 54, sheet_top + 19), radius=3, fill=GOLD)

        px, pw = margin + 40, (W - 2 * margin) - 80
        y = _draw_kicker(draw, px, sheet_top + 38, label, accent, centered=True) + 8
        y = _draw_serif_headline(draw, px, y, pw, 200, headline, ed, accent, range(52, 28, -2), centered=True) + 18
        _draw_ornament_rule(draw, px + 80, y, pw - 160, ed, accent, centered=True)
        y += 22
        _draw_body(draw, px + 8, y, pw - 16, sheet_bot - y - 18, excerpt, ed, size=22, centered=True)

    elif lay == 3:
        # VARIATION 4 (Seamless Photo Melt + Floating Frosted Sheet): Hero melts smoothly into Armenia landmark!
        _paste_hero_photo(canvas, photo, height=540, centering=(0.5, 0.24), fade_bottom=True)
        _draw_logo(canvas, W // 2, 82, 118)

        sheet_top, sheet_bot = 468, wni_y - 20
        _paste_frosted_sheet(canvas, (margin, sheet_top, W - margin, sheet_bot), ed, radius=26, alpha=206)
        draw.rounded_rectangle((W // 2 - 48, sheet_top + 14, W // 2 + 48, sheet_top + 19), radius=3, fill=accent)

        px, pw = margin + 40, (W - 2 * margin) - 80
        y = _draw_kicker(draw, px, sheet_top + 38, label, accent) + 8
        y = _draw_serif_headline(draw, px, y, pw, 195, headline, ed, accent, range(50, 28, -2)) + 16
        _draw_ornament_rule(draw, px, y, pw, ed, accent)
        y += 20
        _draw_body(draw, px, y, pw, sheet_bot - y - 18, excerpt, ed, size=22)

    elif lay == 4:
        # VARIATION 5 (Framed Hero Inset + Overlapping Frosted Sheet): Gold-framed inset hero over Armenia canvas!
        _paste_hero_photo(canvas, photo, height=485, centering=(0.5, 0.24), inset=28, radius=22, top_y=24)
        _draw_logo(canvas, W // 2, 92, 114)

        sheet_top, sheet_bot = 446, wni_y - 20
        _paste_frosted_sheet(canvas, (margin + 8, sheet_top, W - margin - 8, sheet_bot), ed, radius=24, alpha=210)
        draw.rounded_rectangle((W // 2 - 54, sheet_top + 14, W // 2 + 54, sheet_top + 19), radius=3, fill=GOLD)

        px, pw = margin + 48, (W - 2 * margin) - 96
        y = _draw_kicker(draw, px, sheet_top + 36, label, accent, centered=True) + 8
        y = _draw_serif_headline(draw, px, y, pw, 200, headline, ed, accent, range(50, 28, -2), centered=True) + 18
        _draw_ornament_rule(draw, px + 60, y, pw - 120, ed, accent, centered=True)
        y += 22
        _draw_body(draw, px, y, pw, sheet_bot - y - 18, excerpt, ed, size=22, centered=True)

    else:
        # VARIATION 6 (Full Armenia Landmark Backdrop + Floating Frosted Broadsheet — also used when no photo exists)
        if photo is not None:
            _paste_hero_photo(canvas, photo, height=505, centering=(0.5, 0.25))
            _draw_logo(canvas, margin + 54, 78, 108)
            _spaced(draw, (W - margin - 4, 68), date_txt, _font("SemiBold", 14), GOLD_SOFT, 3, anchor="right")
            sheet_top = 444
        else:
            _draw_logo(canvas, W // 2, 122, 148)
            _spaced(draw, (W // 2, 212), "INDONESIA DI ARMENIA", _font("ExtraBold", 21), ed.ink, 5, anchor="center")
            _spaced(draw, (W // 2, 242), f"LAPORAN KHUSUS  •  {date_txt}", _font("SemiBold", 13), ed.ink, 3, anchor="center")
            sheet_top = 286

        sheet_bot = wni_y - 22
        _paste_frosted_sheet(canvas, (margin, sheet_top, W - margin, sheet_bot), ed, radius=24, alpha=208)
        draw.rounded_rectangle((W // 2 - 54, sheet_top + 14, W // 2 + 54, sheet_top + 19), radius=3, fill=GOLD)

        px, pw = margin + 42, (W - 2 * margin) - 84
        y = _draw_kicker(draw, px, sheet_top + 38, label, accent, centered=True) + 10
        max_hh = 260 if photo is None else 200
        y = _draw_serif_headline(draw, px, y, pw, max_hh, headline, ed, accent, range(58 if photo is None else 50, 28, -2), centered=True) + 20
        _draw_ornament_rule(draw, px + 70, y, pw - 140, ed, accent, centered=True)
        y += 24
        _draw_body(draw, px + 10, y, pw - 20, sheet_bot - y - 20, excerpt, ed, size=24 if photo is None else 22, centered=True)

    if relevance:
        _draw_wni_card(canvas, draw, margin, wni_y, W - 2 * margin, relevance, ed)
    _draw_footer(canvas, draw, source, date_txt, city, brand, ed)

    out = io.BytesIO()
    canvas.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()
