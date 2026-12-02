"""Broadcast-grade 1280x720 HD editorial news poster generator (Pillow).

Generates a sleek dark-mode graphic card when a source article has neither
video nor a usable photo (or when a publisher blocks remote image fetches),
and for Daily Digest roundups — keeping @ArmeniaUpdateID visually premium on
every single post with zero external image API cost.
"""

from __future__ import annotations

import io
import os
from datetime import datetime, timezone
from typing import Sequence

POSTER_WIDTH = 1280
POSTER_HEIGHT = 720

# Category color themes: (bg_top, bg_bottom, accent, pill_bg, badge_label)
_CATEGORY_THEMES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], str]] = {
    "breaking": ((15, 11, 20), (28, 12, 20), (239, 68, 68), (185, 28, 28), "BREAKING NEWS"),
    "crime": ((16, 11, 18), (30, 14, 22), (244, 63, 94), (190, 18, 60), "KRIMINAL"),
    "disaster": ((18, 12, 14), (34, 18, 14), (249, 115, 22), (194, 65, 12), "BENCANA"),
    "security": ((8, 15, 28), (14, 28, 52), (56, 189, 248), (3, 105, 161), "KEAMANAN"),
    "government": ((10, 17, 30), (18, 30, 50), (245, 158, 11), (180, 83, 9), "PEMERINTAHAN"),
    "politics": ((11, 16, 30), (20, 28, 48), (245, 158, 11), (180, 83, 9), "POLITIK"),
    "diplomacy": ((9, 14, 28), (18, 26, 54), (96, 165, 250), (29, 78, 216), "DIPLOMASI"),
    "economy": ((8, 18, 22), (14, 34, 36), (16, 185, 129), (4, 120, 87), "EKONOMI"),
    "international": ((10, 15, 28), (18, 26, 46), (129, 140, 248), (67, 56, 202), "INTERNASIONAL"),
    "national": ((14, 14, 22), (24, 20, 32), (239, 68, 68), (185, 28, 28), "NASIONAL"),
    "digest": ((10, 14, 26), (22, 24, 44), (245, 158, 11), (180, 83, 9), "RINGKASAN HARIAN"),
}

_BOLD_FONT_CANDIDATES: tuple[str, ...] = (
    "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)

_REGULAR_FONT_CANDIDATES: tuple[str, ...] = (
    "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


def _load_font(candidates: Sequence[str], size: int) -> object:
    from PIL import ImageFont

    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_text(draw: object, text: str, font: object, max_width: int, max_lines: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        trial = f"{current} {word}"
        bbox = draw.textbbox((0, 0), trial, font=font)  # type: ignore[attr-defined]
        if (bbox[2] - bbox[0]) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
            if len(lines) >= max_lines - 1:
                break
    lines.append(current)

    used_words = sum(len(line.split()) for line in lines)
    if used_words < len(words) and lines:
        last = lines[-1].rstrip(".,;:-")
        while last:
            candidate = last + "..."
            bbox = draw.textbbox((0, 0), candidate, font=font)  # type: ignore[attr-defined]
            if (bbox[2] - bbox[0]) <= max_width:
                lines[-1] = candidate
                break
            parts = last.rsplit(" ", 1)
            last = parts[0] if len(parts) > 1 else last[:-1]

    return lines[:max_lines]


def generate_news_poster(
    headline: str,
    *,
    category: str = "international",
    region: str = "Armenia",
    source: str = "",
    excerpt: str = "",
    brand: str = "@ArmeniaUpdateID",
    date_label: str | None = None,
) -> bytes | None:
    """Render a 1280x720 HD dark-mode editorial news poster PNG in memory.

    Returns raw PNG bytes, or ``None`` if Pillow is unavailable or rendering
    fails (never raises so callers can fall back cleanly).
    """
    if not headline or not headline.strip():
        return None

    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None

    try:
        theme = _CATEGORY_THEMES.get(
            (category or "international").strip().lower(),
            _CATEGORY_THEMES["international"],
        )
        bg_top, bg_bottom, accent, pill_bg, cat_label = theme

        # 1) Smooth vertical gradient base canvas.
        img = Image.new("RGBA", (POSTER_WIDTH, POSTER_HEIGHT), (*bg_top, 255))
        draw = ImageDraw.Draw(img)
        for y in range(POSTER_HEIGHT):
            ratio = y / (POSTER_HEIGHT - 1)
            r = int(bg_top[0] + (bg_bottom[0] - bg_top[0]) * ratio)
            g = int(bg_top[1] + (bg_bottom[1] - bg_top[1]) * ratio)
            b = int(bg_top[2] + (bg_bottom[2] - bg_top[2]) * ratio)
            draw.line([(0, y), (POSTER_WIDTH, y)], fill=(r, g, b, 255))

        # 2) Subtle editorial ambient glow + geometric accents on overlay layer.
        overlay = Image.new("RGBA", (POSTER_WIDTH, POSTER_HEIGHT), (0, 0, 0, 0))
        ov = ImageDraw.Draw(overlay)

        cx, cy = POSTER_WIDTH - 140, 120
        for radius, alpha in ((440, 14), (320, 18), (210, 22), (120, 26)):
            ov.ellipse(
                (cx - radius, cy - radius, cx + radius, cy + radius),
                fill=(*accent, alpha),
            )

        for gx in range(84, POSTER_WIDTH, 160):
            ov.line([(gx, 0), (gx, POSTER_HEIGHT)], fill=(255, 255, 255, 9), width=1)
        for gy in range(96, POSTER_HEIGHT, 160):
            ov.line([(0, gy), (POSTER_WIDTH, gy)], fill=(255, 255, 255, 9), width=1)

        ov.polygon(
            [(POSTER_WIDTH - 240, POSTER_HEIGHT), (POSTER_WIDTH, POSTER_HEIGHT - 240), (POSTER_WIDTH, POSTER_HEIGHT - 190), (POSTER_WIDTH - 190, POSTER_HEIGHT)],
            fill=(*accent, 28),
        )
        ov.polygon(
            [(POSTER_WIDTH - 140, POSTER_HEIGHT), (POSTER_WIDTH, POSTER_HEIGHT - 140), (POSTER_WIDTH, POSTER_HEIGHT - 105), (POSTER_WIDTH - 105, POSTER_HEIGHT)],
            fill=(255, 255, 255, 18),
        )
        img = Image.alpha_composite(img, overlay)
        draw = ImageDraw.Draw(img)

        # 3) Sleek 7px top flag/region stripe.
        region_lower = (region or "").strip().lower()
        if region_lower == "indonesia":
            draw.rectangle([(0, 0), (POSTER_WIDTH // 2, 7)], fill=(220, 38, 38, 255))
            draw.rectangle([(POSTER_WIDTH // 2, 0), (POSTER_WIDTH, 7)], fill=(241, 245, 249, 255))
        elif region_lower in ("armenia", ""):
            third = POSTER_WIDTH // 3
            draw.rectangle([(0, 0), (third, 7)], fill=(217, 0, 18, 255))
            draw.rectangle([(third, 0), (third * 2, 7)], fill=(0, 51, 160, 255))
            draw.rectangle([(third * 2, 0), (POSTER_WIDTH, 7)], fill=(242, 168, 0, 255))
        else:
            q = POSTER_WIDTH // 4
            draw.rectangle([(0, 0), (q, 7)], fill=(217, 0, 18, 255))
            draw.rectangle([(q, 0), (q * 2, 7)], fill=(0, 51, 160, 255))
            draw.rectangle([(q * 2, 0), (q * 3, 7)], fill=(242, 168, 0, 255))
            draw.rectangle([(q * 3, 0), (POSTER_WIDTH, 7)], fill=(241, 245, 249, 255))

        # 4) Fonts.
        badge_font = _load_font(_BOLD_FONT_CANDIDATES, 22)
        meta_font = _load_font(_REGULAR_FONT_CANDIDATES, 21)
        clean_headline = " ".join(headline.strip().split())
        hl_size = 54 if len(clean_headline) <= 68 else (46 if len(clean_headline) <= 105 else 40)
        headline_font = _load_font(_BOLD_FONT_CANDIDATES, hl_size)
        excerpt_font = _load_font(_REGULAR_FONT_CANDIDATES, 24)
        brand_font = _load_font(_BOLD_FONT_CANDIDATES, 24)
        desk_font = _load_font(_REGULAR_FONT_CANDIDATES, 19)

        margin_x = 84

        # 5) Top bar: Category Pill (left) + Source | Date (right).
        region_tag = region.upper() if region else "ARMENIA"
        pill_text = (
            f"{cat_label}"
            if category.lower() == "digest"
            else f"{cat_label}  •  {region_tag}"
        )
        pill_bbox = draw.textbbox((0, 0), pill_text, font=badge_font)
        pill_w = (pill_bbox[2] - pill_bbox[0]) + 40
        pill_h = 44
        pill_y = 66
        draw.rounded_rectangle(
            [(margin_x, pill_y), (margin_x + pill_w, pill_y + pill_h)],
            radius=10,
            fill=(*pill_bg, 255),
            outline=(*accent, 220),
            width=2,
        )
        draw.text(
            (margin_x + 20, pill_y + 9),
            pill_text,
            font=badge_font,
            fill=(255, 255, 255, 255),
        )

        stamp_date = date_label or datetime.now(timezone.utc).strftime("%d %b %Y").upper()
        right_meta = f"{source.upper()}  |  {stamp_date}" if source else stamp_date
        rm_bbox = draw.textbbox((0, 0), right_meta, font=meta_font)
        rm_w = rm_bbox[2] - rm_bbox[0]
        draw.text(
            (POSTER_WIDTH - margin_x - rm_w, pill_y + 10),
            right_meta,
            font=meta_font,
            fill=(148, 163, 184, 255),
        )

        # 6) Hero Headline with crisp vertical accent bar.
        text_x = margin_x + 28
        max_text_w = POSTER_WIDTH - text_x - margin_x
        hl_lines = _wrap_text(draw, clean_headline, headline_font, max_text_w, max_lines=4)
        line_h = int(hl_size * 1.24)
        hl_top = 186 if len(hl_lines) <= 3 else 156
        hl_block_h = len(hl_lines) * line_h

        draw.rounded_rectangle(
            [(margin_x, hl_top + 4), (margin_x + 9, hl_top + hl_block_h - 6)],
            radius=4,
            fill=(*accent, 255),
        )

        y_cursor = hl_top
        for line in hl_lines:
            draw.text((text_x + 2, y_cursor + 3), line, font=headline_font, fill=(0, 0, 0, 140))
            draw.text((text_x, y_cursor), line, font=headline_font, fill=(248, 250, 252, 255))
            y_cursor += line_h

        # 7) Optional 2-line lead excerpt below headline.
        clean_excerpt = " ".join((excerpt or "").strip().split())
        if clean_excerpt:
            ex_lines = _wrap_text(draw, clean_excerpt, excerpt_font, max_text_w, max_lines=2)
            ex_y = min(y_cursor + 24, POSTER_HEIGHT - 190)
            for line in ex_lines:
                draw.text((text_x, ex_y), line, font=excerpt_font, fill=(203, 213, 225, 255))
                ex_y += 34

        # 8) Bottom editorial footer bar.
        footer_y = POSTER_HEIGHT - 96
        draw.line(
            [(margin_x, footer_y), (POSTER_WIDTH - margin_x, footer_y)],
            fill=(255, 255, 255, 36),
            width=1,
        )

        dot_y = footer_y + 30
        draw.ellipse([(margin_x, dot_y), (margin_x + 12, dot_y + 12)], fill=(*accent, 255))
        draw.text(
            (margin_x + 24, footer_y + 22),
            brand,
            font=brand_font,
            fill=(248, 250, 252, 255),
        )

        desk_label = "ARMENIA  •  INDONESIA NEWS DESK"
        dl_bbox = draw.textbbox((0, 0), desk_label, font=desk_font)
        dl_w = dl_bbox[2] - dl_bbox[0]
        draw.text(
            (POSTER_WIDTH - margin_x - dl_w, footer_y + 25),
            desk_label,
            font=desk_font,
            fill=(148, 163, 184, 255),
        )

        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    except Exception:
        return None
