"""Broadcast-grade 1200x900 HD editorial news poster generator (Pillow).

Supports two cohesive visual modes sharing the exact same magazine design
system for @ArmeniaUpdateID / News Update ID-AM:

1. **Photo Editorial Poster** (when ``source_image_bytes`` is supplied):
   Center-crops the authentic news photo (upper-biased so faces stay framed),
   applies a cinematic dark gradient scrim over the lower half, adds top
   region flag accent strip, frosted category pill, source/date stamp,
   bold magazine headline with vertical accent bar, and bottom channel desk
   branding.
2. **Dark-Mode Typographic Poster** (when no valid source photo exists, or for
   Daily Digest roundups): Deep editorial gradient with ambient accent glow,
   subtle broadcast grid, headline, lead excerpt, and identical branding.
"""

from __future__ import annotations

import io
import os
from datetime import datetime, timezone
from typing import Sequence

POSTER_WIDTH = 1200
POSTER_HEIGHT = 900

# Category themes: (bg_top, bg_bottom, accent, pill_bg, badge_label)
_CATEGORY_THEMES: dict[
    str,
    tuple[
        tuple[int, int, int],
        tuple[int, int, int],
        tuple[int, int, int],
        tuple[int, int, int],
        str,
    ],
] = {
    "breaking": ((14, 10, 18), (28, 12, 20), (239, 68, 68), (185, 28, 28), "BREAKING NEWS"),
    "crime": ((15, 10, 18), (32, 13, 24), (244, 63, 94), (190, 18, 60), "KRIMINAL"),
    "disaster": ((18, 12, 14), (36, 18, 14), (249, 115, 22), (194, 65, 12), "BENCANA"),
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


def _wrap_text(
    draw: object, text: str, font: object, max_width: int, max_lines: int
) -> list[str]:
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


def _prepare_photo_canvas(source_image_bytes: bytes) -> object | None:
    """Decode and upper-center crop a source news photo to 1200x900 RGBA."""
    from PIL import Image, ImageEnhance, ImageOps

    try:
        src = Image.open(io.BytesIO(source_image_bytes))
        src = ImageOps.exif_transpose(src)
        w, h = src.size
        # Reject tiny low-res thumbnails / icons so we fall back to crisp dark poster.
        if w < 260 or h < 180:
            return None
        fitted = ImageOps.fit(
            src.convert("RGB"),
            (POSTER_WIDTH, POSTER_HEIGHT),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.25),
        )
        # Subtle editorial color/contrast polish.
        fitted = ImageEnhance.Contrast(fitted).enhance(1.06)
        fitted = ImageEnhance.Color(fitted).enhance(1.04)
        return fitted.convert("RGBA")
    except Exception:
        return None


def _draw_top_region_stripe(draw: object, region: str) -> None:
    region_lower = (region or "").strip().lower()
    stripe_h = 9
    if region_lower == "indonesia":
        draw.rectangle([(0, 0), (POSTER_WIDTH // 2, stripe_h)], fill=(220, 38, 38, 255))  # type: ignore[attr-defined]
        draw.rectangle([(POSTER_WIDTH // 2, 0), (POSTER_WIDTH, stripe_h)], fill=(248, 250, 252, 255))  # type: ignore[attr-defined]
    elif region_lower in ("armenia", ""):
        third = POSTER_WIDTH // 3
        draw.rectangle([(0, 0), (third, stripe_h)], fill=(217, 0, 18, 255))  # type: ignore[attr-defined]
        draw.rectangle([(third, 0), (third * 2, stripe_h)], fill=(0, 51, 160, 255))  # type: ignore[attr-defined]
        draw.rectangle([(third * 2, 0), (POSTER_WIDTH, stripe_h)], fill=(242, 168, 0, 255))  # type: ignore[attr-defined]
    else:
        q = POSTER_WIDTH // 4
        draw.rectangle([(0, 0), (q, stripe_h)], fill=(217, 0, 18, 255))  # type: ignore[attr-defined]
        draw.rectangle([(q, 0), (q * 2, stripe_h)], fill=(0, 51, 160, 255))  # type: ignore[attr-defined]
        draw.rectangle([(q * 2, 0), (q * 3, stripe_h)], fill=(242, 168, 0, 255))  # type: ignore[attr-defined]
        draw.rectangle([(q * 3, 0), (POSTER_WIDTH, stripe_h)], fill=(248, 250, 252, 255))  # type: ignore[attr-defined]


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
) -> bytes | None:
    """Render a 1200x900 HD magazine-grade editorial news poster PNG in memory.

    When ``source_image_bytes`` is provided and high enough resolution,
    composites the authentic news photo with a cinematic dark bottom scrim,
    category badge, bold headline, and channel branding. Otherwise renders the
    matching dark-mode typographic editorial card.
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

        photo_base = (
            _prepare_photo_canvas(source_image_bytes)
            if source_image_bytes
            else None
        )
        has_photo = photo_base is not None

        if has_photo:
            img = photo_base
            # Apply smooth top subtle vignette + strong bottom editorial scrim so
            # white magazine typography is razor-sharp over any photo.
            scrim = Image.new("RGBA", (POSTER_WIDTH, POSTER_HEIGHT), (0, 0, 0, 0))
            sd = ImageDraw.Draw(scrim)
            for y in range(POSTER_HEIGHT):
                if y < 140:
                    # Subtle top dark gradient for badge/date legibility.
                    alpha = int(145 * ((140 - y) / 140) ** 1.4)
                    sd.line([(0, y), (POSTER_WIDTH, y)], fill=(8, 12, 20, alpha))
                elif y >= 310:
                    # Smooth cinematic bottom scrim from 35% height down to 100%.
                    t = (y - 310) / (POSTER_HEIGHT - 310)
                    alpha = int(242 * (t ** 1.25))
                    sd.line([(0, y), (POSTER_WIDTH, y)], fill=(8, 12, 20, min(244, alpha)))
            img = Image.alpha_composite(img, scrim)
            draw = ImageDraw.Draw(img)
        else:
            # Dark-mode editorial gradient canvas.
            img = Image.new("RGBA", (POSTER_WIDTH, POSTER_HEIGHT), (*bg_top, 255))
            draw = ImageDraw.Draw(img)
            for y in range(POSTER_HEIGHT):
                ratio = y / (POSTER_HEIGHT - 1)
                r = int(bg_top[0] + (bg_bottom[0] - bg_top[0]) * ratio)
                g = int(bg_top[1] + (bg_bottom[1] - bg_top[1]) * ratio)
                b = int(bg_top[2] + (bg_bottom[2] - bg_top[2]) * ratio)
                draw.line([(0, y), (POSTER_WIDTH, y)], fill=(r, g, b, 255))

            overlay = Image.new("RGBA", (POSTER_WIDTH, POSTER_HEIGHT), (0, 0, 0, 0))
            ov = ImageDraw.Draw(overlay)
            cx, cy = POSTER_WIDTH - 150, 140
            for radius, alpha in ((480, 14), (340, 18), (220, 22), (130, 28)):
                ov.ellipse(
                    (cx - radius, cy - radius, cx + radius, cy + radius),
                    fill=(*accent, alpha),
                )
            for gx in range(72, POSTER_WIDTH, 150):
                ov.line([(gx, 0), (gx, POSTER_HEIGHT)], fill=(255, 255, 255, 10), width=1)
            for gy in range(90, POSTER_HEIGHT, 150):
                ov.line([(0, gy), (POSTER_WIDTH, gy)], fill=(255, 255, 255, 10), width=1)
            ov.polygon(
                [
                    (POSTER_WIDTH - 260, POSTER_HEIGHT),
                    (POSTER_WIDTH, POSTER_HEIGHT - 260),
                    (POSTER_WIDTH, POSTER_HEIGHT - 205),
                    (POSTER_WIDTH - 205, POSTER_HEIGHT),
                ],
                fill=(*accent, 30),
            )
            img = Image.alpha_composite(img, overlay)
            draw = ImageDraw.Draw(img)

        # Top region accent stripe.
        _draw_top_region_stripe(draw, region)

        # Fonts.
        badge_font = _load_font(_BOLD_FONT_CANDIDATES, 22)
        meta_font = _load_font(_BOLD_FONT_CANDIDATES, 19)
        clean_headline = " ".join(headline.strip().split())
        if has_photo:
            hl_size = 50 if len(clean_headline) <= 64 else (44 if len(clean_headline) <= 95 else 38)
        else:
            hl_size = 56 if len(clean_headline) <= 64 else (48 if len(clean_headline) <= 98 else 42)
        headline_font = _load_font(_BOLD_FONT_CANDIDATES, hl_size)
        excerpt_font = _load_font(_REGULAR_FONT_CANDIDATES, 24)
        brand_font = _load_font(_BOLD_FONT_CANDIDATES, 24)
        desk_font = _load_font(_BOLD_FONT_CANDIDATES, 18)

        margin_x = 68

        # Top bar: Category Pill (left) + frosted Source | Date badge (right).
        region_tag = region.upper() if region else "ARMENIA"
        pill_text = (
            f"{cat_label}"
            if category.lower() == "digest"
            else f"{cat_label}  •  {region_tag}"
        )
        pill_bbox = draw.textbbox((0, 0), pill_text, font=badge_font)
        pill_w = (pill_bbox[2] - pill_bbox[0]) + 40
        pill_h = 46
        pill_y = 48
        draw.rounded_rectangle(
            [(margin_x, pill_y), (margin_x + pill_w, pill_y + pill_h)],
            radius=10,
            fill=(*pill_bg, 238),
            outline=(*accent, 255),
            width=2,
        )
        draw.text(
            (margin_x + 20, pill_y + 10),
            pill_text,
            font=badge_font,
            fill=(255, 255, 255, 255),
        )

        stamp_date = date_label or datetime.now(timezone.utc).strftime("%d %b %Y").upper()
        right_meta = f"{source.upper()}  |  {stamp_date}" if source else stamp_date
        rm_bbox = draw.textbbox((0, 0), right_meta, font=meta_font)
        rm_w = rm_bbox[2] - rm_bbox[0]
        rm_pad_x = 18
        rm_x0 = POSTER_WIDTH - margin_x - rm_w - (rm_pad_x * 2)
        draw.rounded_rectangle(
            [(rm_x0, pill_y + 3), (POSTER_WIDTH - margin_x, pill_y + pill_h - 3)],
            radius=8,
            fill=(10, 15, 26, 195),
            outline=(255, 255, 255, 55),
            width=1,
        )
        draw.text(
            (rm_x0 + rm_pad_x, pill_y + 12),
            right_meta,
            font=meta_font,
            fill=(226, 232, 240, 255),
        )

        # Headline block (anchored cleanly in lower third on photo cards, centered on typographic cards).
        text_x = margin_x + 26
        max_text_w = POSTER_WIDTH - text_x - margin_x
        hl_lines = _wrap_text(
            draw,
            clean_headline,
            headline_font,
            max_text_w,
            max_lines=3 if has_photo else 4,
        )
        line_h = int(hl_size * 1.24)
        hl_block_h = len(hl_lines) * line_h

        footer_y = POSTER_HEIGHT - 88
        if has_photo:
            hl_top = footer_y - hl_block_h - 34
        else:
            hl_top = 220 if len(hl_lines) <= 3 else 185

        # Crisp vertical category accent bar next to headline.
        draw.rounded_rectangle(
            [(margin_x, hl_top + 4), (margin_x + 10, hl_top + hl_block_h - 6)],
            radius=5,
            fill=(*accent, 255),
        )

        y_cursor = hl_top
        for line in hl_lines:
            draw.text((text_x + 2, y_cursor + 3), line, font=headline_font, fill=(0, 0, 0, 170))
            draw.text((text_x, y_cursor), line, font=headline_font, fill=(248, 250, 252, 255))
            y_cursor += line_h

        # Lead excerpt on typographic (no-photo) cards.
        if not has_photo:
            clean_excerpt = " ".join((excerpt or "").strip().split())
            if clean_excerpt:
                ex_lines = _wrap_text(draw, clean_excerpt, excerpt_font, max_text_w, max_lines=3)
                ex_y = min(y_cursor + 28, footer_y - 135)
                for line in ex_lines:
                    draw.text((text_x, ex_y), line, font=excerpt_font, fill=(203, 213, 225, 255))
                    ex_y += 35

        # Bottom editorial brand bar.
        draw.line(
            [(margin_x, footer_y), (POSTER_WIDTH - margin_x, footer_y)],
            fill=(255, 255, 255, 65),
            width=1,
        )

        dot_y = footer_y + 28
        draw.ellipse([(margin_x, dot_y), (margin_x + 12, dot_y + 12)], fill=(*accent, 255))
        draw.text(
            (margin_x + 24, footer_y + 20),
            brand,
            font=brand_font,
            fill=(248, 250, 252, 255),
        )

        desk_label = "NEWS UPDATE ID-AM  •  ARMENIA & INDONESIA"
        dl_bbox = draw.textbbox((0, 0), desk_label, font=desk_font)
        dl_w = dl_bbox[2] - dl_bbox[0]
        draw.text(
            (POSTER_WIDTH - margin_x - dl_w, footer_y + 24),
            desk_label,
            font=desk_font,
            fill=(203, 213, 225, 255),
        )

        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    except Exception:
        return None
