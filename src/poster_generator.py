"""Elite editorial news poster generator (Pillow), 1080x1350 (4:5) — 18 Templates.

Inspired by luxury print & digital publications (Monocle, The Economist,
NYT Magazine, Vogue, Financial Times) for "Indonesia di Armenia" / @ArmeniaUpdateID:
- 18 distinct templates = 6 centered/wide editorial compositions x 3 curated
  light-paper luxury editions (Archival Ivory, Alabaster Gallery, Warm Champagne),
  paired with 8 rotating faded Armenian landmark backdrops.
- Every news photo is displayed CENTERED in natural wide proportions (16:9/3:2)
  with upper-center face-safe framing — never squeezed into awkward narrow boxes.
- Playfair Display (Bold + Bold Italic) headlines paired with Montserrat metadata/body.
- 4x-supersampled crisp geometric vector icons (globe, calendar, Telegram plane, spark).
- Auto-fitted headlines (zero mid-word truncation) and whole-sentence summaries.
- Executive WNI relevance briefing card ("KENAPA PENTING UNTUK WNI DI ARMENIA").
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
    # Edition 0: Archival Ivory & Midnight Navy (classic luxury magazine)
    _Edition(
        name="ivory_midnight",
        paper=(248, 246, 241),
        card_bg=(253, 252, 249),
        rule=(214, 207, 194),
        ink=(12, 26, 52),
        body=(52, 60, 74),
        muted=(114, 120, 132),
        wni_top=(12, 26, 52),
        wni_bot=(20, 41, 79),
        wni_rule=(46, 66, 104),
        wni_text=(238, 241, 247),
        wni_bar=GOLD,
        footer_light=False,
        footer_bg=(9, 20, 42),
        accents=(CRIMSON, AMBER, SAPPHIRE),
    ),
    # Edition 1: Crisp Alabaster Gallery & Light Print Folio (airy modern Swiss)
    _Edition(
        name="alabaster_gallery",
        paper=(250, 251, 253),
        card_bg=(255, 255, 255),
        rule=(216, 222, 232),
        ink=(15, 28, 54),
        body=(54, 64, 80),
        muted=(110, 120, 136),
        wni_top=(18, 36, 68),
        wni_bot=(26, 50, 92),
        wni_rule=(54, 78, 118),
        wni_text=(240, 244, 250),
        wni_bar=(214, 174, 92),
        footer_light=True,
        footer_bg=(15, 28, 54),
        accents=(SAPPHIRE, CRIMSON, TEAL_DEEP),
    ),
    # Edition 2: Warm Champagne & Obsidian Editorial (Financial Times / Vogue mood)
    _Edition(
        name="champagne_obsidian",
        paper=(245, 240, 232),
        card_bg=(252, 249, 244),
        rule=(208, 197, 180),
        ink=(22, 24, 30),
        body=(58, 56, 54),
        muted=(120, 112, 102),
        wni_top=(22, 25, 34),
        wni_bot=(34, 38, 50),
        wni_rule=(68, 70, 82),
        wni_text=(242, 239, 233),
        wni_bar=GOLD,
        footer_light=False,
        footer_bg=(18, 20, 28),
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
                px[x, y] = (140, 128, 108, 11)
            elif v < 40:
                px[x, y] = (255, 255, 255, 9)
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
    out = ImageEnhance.Color(out).enhance(0.95)
    return out


def _paste_seamless_hero(
    canvas: object,
    img: object,
    height: int,
    centering: tuple[float, float] = (0.5, 0.25),
    fade_bottom: bool = True,
) -> None:
    from PIL import Image, ImageDraw, ImageOps

    fitted = ImageOps.fit(
        _harmonize_photo(img),
        (POSTER_WIDTH, height),
        method=Image.LANCZOS,
        centering=centering,
    ).convert("RGBA")

    # Subtle dark top scrim so floating masthead stays crisp
    scrim = Image.new("RGBA", (POSTER_WIDTH, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    top_h = int(height * 0.34)
    for yy in range(top_h):
        t = 1.0 - (yy / max(1, top_h - 1))
        sd.line((0, yy, POSTER_WIDTH, yy), fill=(9, 18, 36, int(130 * (t ** 1.5))))
    fitted = Image.alpha_composite(fitted, scrim)

    mask = Image.new("L", (POSTER_WIDTH, height), 255)
    if fade_bottom:
        fade_start = int(height * 0.62)
        md = ImageDraw.Draw(mask)
        span = max(1, height - fade_start)
        for yy in range(fade_start, height):
            t = (yy - fade_start) / span
            md.line((0, yy, POSTER_WIDTH, yy), fill=int(255 * ((1.0 - t) ** 1.6)))

    canvas.paste(fitted, (0, 5), mask)  # type: ignore[attr-defined]


def _paste_gallery_photo(
    canvas: object,
    img: object,
    box: tuple[int, int, int, int],
    ed: _Edition,
    radius: int = 16,
    caption: str = "",
    centering: tuple[float, float] = (0.5, 0.26),
) -> None:
    from PIL import Image, ImageDraw, ImageFilter, ImageOps

    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0

    for dy, blur, alpha in ((8, 12, 48), (20, 26, 32)):
        sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))  # type: ignore[attr-defined]
        layer = Image.new("RGBA", (w, h), (12, 22, 42, alpha))
        sh.paste(layer, (x0, y0 + dy), _rounded_mask((w, h), radius))
        canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)))  # type: ignore[attr-defined]

    mat = 7
    frame = Image.new("RGBA", (w + 2 * mat, h + 2 * mat), ed.card_bg + (255,))
    canvas.paste(frame, (x0 - mat, y0 - mat), _rounded_mask(frame.size, radius + mat))  # type: ignore[attr-defined]
    fd = ImageDraw.Draw(canvas)  # type: ignore[arg-type]
    fd.rounded_rectangle(
        (x0 - mat, y0 - mat, x1 + mat, y1 + mat),
        radius=radius + mat,
        outline=GOLD_SOFT,
        width=2,
    )

    fitted = ImageOps.fit(
        _harmonize_photo(img), (w, h), method=Image.LANCZOS, centering=centering
    )
    canvas.paste(fitted, (x0, y0), _rounded_mask((w, h), radius))  # type: ignore[attr-defined]

    if caption:
        cf = _font("Medium", 14)
        cw = fd.textlength(caption, font=cf)
        fd.text((int(x0 + (w - cw) / 2), y1 + mat + 8), caption, font=cf, fill=ed.muted)


def _paste_cinema_strip(
    canvas: object,
    img: object,
    y0: int,
    height: int,
    ed: _Edition,
    caption: str = "",
) -> int:
    """Edge-to-edge full-width cinematic photo strip framed by crisp gold hairlines."""
    from PIL import Image, ImageDraw, ImageOps

    fitted = ImageOps.fit(
        _harmonize_photo(img),
        (POSTER_WIDTH, height),
        method=Image.LANCZOS,
        centering=(0.5, 0.26),
    )
    canvas.paste(fitted, (0, y0))  # type: ignore[attr-defined]
    d = ImageDraw.Draw(canvas)  # type: ignore[arg-type]
    d.line((0, y0, POSTER_WIDTH, y0), fill=GOLD, width=3)
    d.line((0, y0 + height, POSTER_WIDTH, y0 + height), fill=GOLD, width=3)
    if caption:
        cf = _font("Medium", 14)
        cw = d.textlength(caption, font=cf)
        d.text((int((POSTER_WIDTH - cw) / 2), y0 + height + 10), caption, font=cf, fill=ed.muted)
        return y0 + height + 34
    return y0 + height + 18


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


def _base_canvas(
    bg: object | None,
    ed: _Edition,
    region: tuple[int, int, int, int],
    strength: float,
    direction: str,
    colors: Sequence[tuple[int, int, int]],
) -> object:
    from PIL import Image, ImageDraw, ImageOps

    canvas = Image.new("RGBA", (POSTER_WIDTH, POSTER_HEIGHT), ed.paper + (255,))
    if bg is not None and strength > 0:
        x0, y0, x1, y1 = region
        w, h = x1 - x0, y1 - y0
        photo = ImageOps.fit(bg, (w, h), method=Image.LANCZOS, centering=(0.5, 0.36))
        gray = ImageOps.grayscale(photo).convert("RGB")
        photo = Image.blend(gray, photo, 0.48)
        veil = Image.new("RGB", (w, h), ed.paper)
        photo = Image.blend(veil, photo, strength)

        grad = Image.new("L", (w, h), 0)
        px = grad.load()
        for yy in range(h):
            ty = yy / max(1, h - 1)
            bottom_fade = min(1.0, max(0.0, (1.0 - ty) / 0.42))
            for xx in range(0, w, 4):
                tx = xx / max(1, w - 1)
                if direction == "left":
                    v = min(1.0, max(0.0, (tx - 0.12) / 0.55)) * bottom_fade
                elif direction == "down":
                    v = min(1.0, max(0.0, (0.90 - ty) / 0.68))
                else:
                    v = min(1.0, max(0.0, (tx - 0.14) / 0.56)) * min(1.0, max(0.0, (0.90 - ty) / 0.60))
                a = int(255 * v)
                for k in range(4):
                    if xx + k < w:
                        px[xx + k, yy] = a
        canvas.paste(photo, (x0, y0), grad)

    canvas.alpha_composite(_paper_grain())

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
        fill=(12, 22, 42, 75),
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
    size: int = 23,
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
        draw, text, "Medium", inner_w, 4 * 34, (23, 22, 21, 20, 19), line_gap=1.42
    )
    return 86 + lh * len(lines) + 26, font, lines, lh


def _draw_wni_card(
    canvas: object, draw: object, x: int, y: int, width: int, text: str, ed: _Edition
) -> int:
    from PIL import Image, ImageDraw, ImageFilter

    h, font, lines, lh = _wni_box_metrics(draw, text, width)
    radius = 20

    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))  # type: ignore[attr-defined]
    sh.paste(Image.new("RGBA", (width, h), (9, 20, 42, 66)), (x, y + 12), _rounded_mask((width, h), radius))
    canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(16)))  # type: ignore[attr-defined]

    card = Image.new("RGBA", (width, h), ed.wni_top + (255,))
    cd = ImageDraw.Draw(card)
    for yy in range(h):
        t = yy / max(1, h - 1)
        r = int(ed.wni_top[0] + (ed.wni_bot[0] - ed.wni_top[0]) * t)
        g = int(ed.wni_top[1] + (ed.wni_bot[1] - ed.wni_top[1]) * t)
        b = int(ed.wni_top[2] + (ed.wni_bot[2] - ed.wni_top[2]) * t)
        cd.line((0, yy, width, yy), fill=(r, g, b, 255))

    cd.rectangle((0, 0, 7, h), fill=ed.wni_bar + (255,))
    canvas.paste(card, (x, y), _rounded_mask((width, h), radius))  # type: ignore[attr-defined]
    draw.rounded_rectangle((x, y, x + width, y + h), radius=radius, outline=ed.wni_rule, width=1)  # type: ignore[attr-defined]

    icx, icy = x + 64, y + 58
    draw.ellipse((icx - 28, icy - 28, icx + 28, icy + 28), fill=ed.wni_bot, outline=ed.wni_bar, width=2)  # type: ignore[attr-defined]
    canvas.alpha_composite(_make_icon("spark", 32, GOLD_SOFT), (icx - 16, icy - 16))  # type: ignore[attr-defined]

    tx = x + 114
    _spaced(draw, (tx, y + 27), "KENAPA PENTING UNTUK WNI DI ARMENIA", _font("SemiBold", 15), GOLD_SOFT, 2)
    draw.line((tx, y + 56, x + width - 32, y + 56), fill=ed.wni_rule, width=1)  # type: ignore[attr-defined]
    for i, line in enumerate(lines):
        draw.text((tx, y + 70 + i * lh), line, font=font, fill=ed.wni_text)  # type: ignore[attr-defined]
    return y + h


def _draw_footer(
    canvas: object,
    draw: object,
    source: str,
    date_label: str,
    city: str,
    brand: str,
    ed: _Edition,
    light_override: bool | None = None,
) -> None:
    light = ed.footer_light if light_override is None else light_override
    y0 = POSTER_HEIGHT - 104
    x0, x1 = 52, POSTER_WIDTH - 52

    if light:
        draw.line((x0, y0, x1, y0), fill=ed.rule, width=2)  # type: ignore[attr-defined]
        draw.line((x0, y0 + 4, x1, y0 + 4), fill=GOLD_SOFT, width=1)  # type: ignore[attr-defined]
        bg_icon_ring = ed.card_bg
        icon_col, top_col, bot_col, div_col = ed.ink, ed.muted, ed.ink, ed.rule
        cy_off = 48
    else:
        draw.rounded_rectangle((x0 - 12, y0 - 4, x1 + 12, POSTER_HEIGHT - 26), radius=18, fill=ed.footer_bg)  # type: ignore[attr-defined]
        draw.line((x0 + 8, y0 - 4, x1 - 8, y0 - 4), fill=GOLD, width=2)  # type: ignore[attr-defined]
        bg_icon_ring = ed.wni_bot
        icon_col, top_col, bot_col, div_col = GOLD_SOFT, (152, 165, 190), WHITE, ed.wni_rule
        cy_off = 38

    cols = [
        ("globe", "SUMBER BERITA", source or "-"),
        ("calendar", date_label, city),
        ("telegram", "TELEGRAM CHANNEL", brand),
    ]
    col_w = (x1 - x0) // 3
    small = _font("SemiBold", 13)
    for i, (kind, top, bottom) in enumerate(cols):
        cx = x0 + i * col_w
        icx, icy = cx + 28, y0 + cy_off
        draw.ellipse((icx - 20, icy - 20, icx + 20, icy + 20), fill=bg_icon_ring, outline=GOLD_SOFT if not light else ed.rule, width=1)  # type: ignore[attr-defined]
        canvas.alpha_composite(_make_icon(kind, 24, icon_col), (icx - 12, icy - 12))  # type: ignore[attr-defined]

        tx = cx + 60
        avail = col_w - 72
        bfont = _fit_text(draw, bottom, "SemiBold", avail, 28, (19, 17, 16, 14, 13))[0]
        draw.text((tx, icy - 18), top, font=small, fill=top_col)  # type: ignore[attr-defined]
        btxt = bottom
        while draw.textlength(btxt, font=bfont) > avail and len(btxt) > 3:  # type: ignore[attr-defined]
            btxt = btxt[:-2] + "…"
        draw.text((tx, icy + 1), btxt, font=bfont, fill=bot_col)  # type: ignore[attr-defined]
        if i > 0:
            draw.line((cx - 8, icy - 18, cx - 8, icy + 20), fill=div_col, width=1)  # type: ignore[attr-defined]


def _draw_masthead_bar(
    canvas: object, draw: object, margin: int, date_txt: str, city: str, ed: _Edition, logo_right: bool = False
) -> int:
    W = POSTER_WIDTH
    bar_y = 28
    logo_size = 104
    if logo_right:
        _draw_logo(canvas, W - margin - logo_size // 2, bar_y + logo_size // 2, logo_size)
        _spaced(draw, (margin, bar_y + 20), "INDONESIA DI ARMENIA", _font("ExtraBold", 21), ed.ink, 4)
        _spaced(draw, (margin, bar_y + 54), f"EDISI {date_txt}  •  {city.upper()}", _font("SemiBold", 12), ed.muted, 2)
    else:
        _draw_logo(canvas, margin + logo_size // 2, bar_y + logo_size // 2, logo_size)
        _spaced(draw, (margin + logo_size + 22, bar_y + 20), "INDONESIA DI ARMENIA", _font("ExtraBold", 21), ed.ink, 4)
        _spaced(draw, (margin + logo_size + 22, bar_y + 53), "BERITA  •  UPDATE  •  TERPERCAYA", _font("SemiBold", 12), ed.muted, 3)
        _spaced(draw, (W - margin, bar_y + 38), date_txt, _font("SemiBold", 14), GOLD, 2, anchor="right")
    rule_y = bar_y + logo_size + 16
    draw.line((margin, rule_y, W - margin, rule_y), fill=ed.rule, width=1)  # type: ignore[attr-defined]
    return rule_y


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
    """Render an elite editorial poster PNG (18 templates); returns None if Pillow is unavailable."""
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
    from PIL import Image, ImageDraw, ImageFilter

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
        lay = 5  # Broadsheet / Executive Frame handles no-photo gracefully

    accent = CRIMSON if is_id else ed.accents[(seed // 19) % len(ed.accents)]
    bg = _load_background(seed // 29)
    label = _CATEGORY_LABELS.get((category or "").lower(), (category or "BERITA").upper())
    date_txt = (date_label or datetime.now(timezone.utc).strftime("%d %b %Y")).upper()
    city = "Jakarta, Indonesia" if is_id else "Yerevan, Armenia"
    colors = (CRIMSON, ed.rule, CRIMSON) if is_id else (CRIMSON, ed.ink, GOLD)
    photo_caption = f"Foto: {source} / Arsip" if source else ""

    margin = 58
    W = POSTER_WIDTH
    footer_top = POSTER_HEIGHT - 122

    if lay == 0:
        # TEMPLATE GROUP 1: Seamless Cinematic Hero — full-bleed photo melting into paper.
        canvas = _base_canvas(bg, ed, (0, 500, W, POSTER_HEIGHT), 0.14, "left", colors)
        _paste_seamless_hero(canvas, photo, height=520, centering=(0.5, 0.25), fade_bottom=True)
        draw = ImageDraw.Draw(canvas)
        _draw_logo(canvas, margin + 52, 76, 104)
        _spaced(draw, (margin + 120, 52), "INDONESIA DI ARMENIA", _font("ExtraBold", 19), WHITE, 4)
        _spaced(draw, (margin + 120, 82), f"{date_txt}  •  {city.upper()}", _font("SemiBold", 12), (226, 232, 242), 2)

        y = 500
        y = _draw_kicker(draw, margin, y, label, accent, centered=True) + 8
        y = _draw_serif_headline(draw, margin, y, W - 2 * margin, 220, headline, ed, accent, range(54, 30, -2), centered=True) + 18
        _draw_ornament_rule(draw, margin + 100, y, W - 2 * (margin + 100), ed, accent, centered=True)
        y += 24

        box_h = _wni_box_metrics(draw, relevance, W - 2 * margin)[0] if relevance else 0
        _draw_body(draw, margin + 16, y, W - 2 * (margin + 16), (footer_top - 22 - box_h - 24) - y, excerpt, ed, size=23, centered=True)
        if relevance:
            _draw_wni_card(canvas, draw, margin, footer_top - 22 - box_h, W - 2 * margin, relevance, ed)
        _draw_footer(canvas, draw, source, date_txt, city, brand, ed)

    elif lay == 1:
        # TEMPLATE GROUP 2: The Monocle Gallery — masthead bar + wide centered 16:9 gallery frame.
        canvas = _base_canvas(bg, ed, (0, 0, W, 640), 0.24, "down", colors)
        draw = ImageDraw.Draw(canvas)
        y = _draw_masthead_bar(canvas, draw, margin, date_txt, city, ed, logo_right=False) + 24

        _paste_gallery_photo(canvas, photo, (margin, y, W - margin, y + 370), ed, radius=16, caption=photo_caption)
        y += 412

        y = _draw_kicker(draw, margin, y, label, accent) + 6
        y = _draw_serif_headline(draw, margin, y, W - 2 * margin, 200, headline, ed, accent, range(52, 30, -2)) + 16
        _draw_ornament_rule(draw, margin, y, W - 2 * margin, ed, accent)
        y += 22

        box_h = _wni_box_metrics(draw, relevance, W - 2 * margin)[0] if relevance else 0
        _draw_body(draw, margin, y, W - 2 * margin, (footer_top - 22 - box_h - 22) - y, excerpt, ed, size=23)
        if relevance:
            _draw_wni_card(canvas, draw, margin, footer_top - 22 - box_h, W - 2 * margin, relevance, ed)
        _draw_footer(canvas, draw, source, date_txt, city, brand, ed)

    elif lay == 2:
        # TEMPLATE GROUP 3: The Editorial Sandwich — emblem & headline TOP + wide photo MIDDLE.
        canvas = _base_canvas(bg, ed, (0, 0, W, 560), 0.22, "both", colors)
        draw = ImageDraw.Draw(canvas)
        _draw_logo(canvas, W // 2, 78, 118)
        _spaced(draw, (W // 2, 148), "INDONESIA DI ARMENIA  •  BERITA TERPERCAYA", _font("SemiBold", 13), ed.ink, 3, anchor="center")
        draw.line((margin, 178, W - margin, 178), fill=ed.rule, width=1)
        draw.line((margin, 183, W - margin, 183), fill=GOLD_SOFT, width=1)

        y = 202
        y = _draw_kicker(draw, margin, y, label, accent, centered=True) + 6
        y = _draw_serif_headline(draw, margin, y, W - 2 * margin, 195, headline, ed, accent, range(52, 30, -2), centered=True) + 22

        photo_h = 335
        _paste_gallery_photo(canvas, photo, (margin + 18, y, W - margin - 18, y + photo_h), ed, radius=16, caption=photo_caption)
        y += photo_h + 42

        box_h = _wni_box_metrics(draw, relevance, W - 2 * margin)[0] if relevance else 0
        wni_y = footer_top - 22 - box_h
        _draw_body(draw, margin + 12, y, W - 2 * (margin + 12), wni_y - y - 20, excerpt, ed, size=22, centered=True)
        if relevance:
            _draw_wni_card(canvas, draw, margin, wni_y, W - 2 * margin, relevance, ed)
        _draw_footer(canvas, draw, source, date_txt, city, brand, ed)

    elif lay == 3:
        # TEMPLATE GROUP 4: The Overlapping Magazine Sheet — full-bleed top photo + floating rounded editorial sheet.
        canvas = _base_canvas(bg, ed, (0, 520, W, POSTER_HEIGHT), 0.14, "left", colors)
        _paste_seamless_hero(canvas, photo, height=530, centering=(0.5, 0.24), fade_bottom=False)
        draw = ImageDraw.Draw(canvas)
        _draw_logo(canvas, W // 2, 82, 116)

        # Elevated floating editorial sheet overlapping upward over the photo
        box_h = _wni_box_metrics(draw, relevance, W - 2 * margin)[0] if relevance else 0
        sheet_top = 455
        sheet_bot = footer_top - 22 - box_h - 22
        sx0, sx1 = 44, W - 44
        sw, sh_h = sx1 - sx0, sheet_bot - sheet_top
        sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        sh.paste(Image.new("RGBA", (sw, sh_h), (10, 20, 42, 65)), (sx0, sheet_top + 10), _rounded_mask((sw, sh_h), 24))
        canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)))
        sheet = Image.new("RGBA", (sw, sh_h), ed.card_bg + (255,))
        canvas.paste(sheet, (sx0, sheet_top), _rounded_mask((sw, sh_h), 24))
        draw.rounded_rectangle((sx0, sheet_top, sx1, sheet_bot), radius=24, outline=GOLD_SOFT, width=2)
        # Centered gold accent bar at top of sheet
        draw.rounded_rectangle((W // 2 - 54, sheet_top + 14, W // 2 + 54, sheet_top + 19), radius=3, fill=GOLD)

        pad_x = sx0 + 40
        pad_w = sw - 80
        y = sheet_top + 38
        y = _draw_kicker(draw, pad_x, y, label, accent) + 8
        y = _draw_serif_headline(draw, pad_x, y, pad_w, 200, headline, ed, accent, range(50, 28, -2)) + 16
        _draw_ornament_rule(draw, pad_x, y, pad_w, ed, accent)
        y += 20
        _draw_body(draw, pad_x, y, pad_w, sheet_bot - y - 20, excerpt, ed, size=22)

        if relevance:
            _draw_wni_card(canvas, draw, margin, footer_top - 22 - box_h, W - 2 * margin, relevance, ed)
        _draw_footer(canvas, draw, source, date_txt, city, brand, ed)

    elif lay == 4:
        # TEMPLATE GROUP 5: Masthead Right + Bold Headline Top + Full-Width Cinema Strip Middle.
        canvas = _base_canvas(bg, ed, (0, 0, W, 560), 0.20, "left", colors)
        draw = ImageDraw.Draw(canvas)
        y = _draw_masthead_bar(canvas, draw, margin, date_txt, city, ed, logo_right=True) + 24

        y = _draw_kicker(draw, margin, y, label, accent) + 8
        y = _draw_serif_headline(draw, margin, y, W - 2 * margin, 210, headline, ed, accent, range(54, 30, -2)) + 24

        y = _paste_cinema_strip(canvas, photo, y, height=320, ed=ed, caption=photo_caption) + 6

        box_h = _wni_box_metrics(draw, relevance, W - 2 * margin)[0] if relevance else 0
        wni_y = footer_top - 22 - box_h
        _draw_body(draw, margin, y, W - 2 * margin, wni_y - y - 20, excerpt, ed, size=23)
        if relevance:
            _draw_wni_card(canvas, draw, margin, wni_y, W - 2 * margin, relevance, ed)
        _draw_footer(canvas, draw, source, date_txt, city, brand, ed)

    else:
        # TEMPLATE GROUP 6: Executive Double-Frame Cover (with wide framed photo OR atmospheric landmark broadsheet).
        backdrop = bg if photo is not None else bg
        canvas = _base_canvas(backdrop, ed, (0, 0, W, 820), 0.25 if photo is None else 0.18, "down", colors)
        draw = ImageDraw.Draw(canvas)

        draw.rectangle((26, 26, W - 26, POSTER_HEIGHT - 26), outline=ed.rule, width=1)
        draw.rectangle((34, 34, W - 34, POSTER_HEIGHT - 34), outline=GOLD_SOFT, width=1)

        if photo is not None:
            _draw_logo(canvas, W // 2, 92, 114)
            _spaced(draw, (W // 2, 160), f"INDONESIA DI ARMENIA  •  {date_txt}", _font("SemiBold", 13), ed.muted, 3, anchor="center")
            y = 194
            _paste_gallery_photo(canvas, photo, (margin + 14, y, W - margin - 14, y + 330), ed, radius=14, caption=photo_caption)
            y += 374
            # Left vertical gold editorial bar next to headline
            bar_x = margin + 14
            hy_start = y
            y = _draw_kicker(draw, bar_x + 22, y, label, accent) + 6
            y = _draw_serif_headline(draw, bar_x + 22, y, W - 2 * (margin + 14) - 24, 195, headline, ed, accent, range(50, 28, -2))
            draw.rectangle((bar_x, hy_start, bar_x + 5, y), fill=GOLD)
            y += 22

            box_h = _wni_box_metrics(draw, relevance, W - 2 * (margin + 12))[0] if relevance else 0
            wni_y = footer_top - 28 - box_h
            _draw_body(draw, bar_x, y, W - 2 * bar_x, wni_y - y - 20, excerpt, ed, size=22)
            if relevance:
                _draw_wni_card(canvas, draw, margin + 12, wni_y, W - 2 * (margin + 12), relevance, ed)
        else:
            _draw_logo(canvas, W // 2, 128, 152)
            _spaced(draw, (W // 2, 220), "INDONESIA DI ARMENIA", _font("ExtraBold", 20), ed.ink, 5, anchor="center")
            _spaced(draw, (W // 2, 250), f"LAPORAN KHUSUS  •  {date_txt}", _font("SemiBold", 13), ed.muted, 3, anchor="center")
            _draw_ornament_rule(draw, margin + 20, 286, W - 2 * (margin + 20), ed, accent, centered=True)

            kf = _font("SemiBold", 16)
            kw = int(draw.textlength(label, font=kf)) + 3 * max(0, len(label) - 1)
            _spaced(draw, (W // 2, 314), label, kf, accent, 3, anchor="center")
            draw.line((W // 2 - kw // 2, 342, W // 2 + kw // 2, 342), fill=accent, width=2)

            inner_x = margin + 20
            inner_w = W - 2 * inner_x
            y = _draw_serif_headline(draw, inner_x, 368, inner_w, 300, headline, ed, accent, range(64, 34, -2), centered=True) + 28
            _draw_ornament_rule(draw, inner_x + 80, y, inner_w - 160, ed, accent, centered=True)
            y += 34

            box_h = _wni_box_metrics(draw, relevance, W - 2 * (margin + 12))[0] if relevance else 0
            wni_y = footer_top - 32 - box_h
            _draw_body(draw, inner_x + 12, y, inner_w - 24, wni_y - y - 28, excerpt, ed, size=26, centered=True)
            if relevance:
                _draw_wni_card(canvas, draw, margin + 12, wni_y, W - 2 * (margin + 12), relevance, ed)

        _draw_footer(canvas, draw, source, date_txt, city, brand, ed, light_override=True)

    out = io.BytesIO()
    canvas.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()
