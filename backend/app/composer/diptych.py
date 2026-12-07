"""Side-by-side 4K portrait diptych rendering with gallery matte and recessed bevel."""

from __future__ import annotations

from typing import Any

from PIL import Image, ImageDraw

from .edits import PhotoEditConfig, apply_photo_edits
from .smart_crop import compute_smart_crop

CANVAS_WIDTH = 3840
CANVAS_HEIGHT = 2160


def parse_hex_rgb(
    color_hex: str, default: tuple[int, int, int] = (244, 241, 234)
) -> tuple[int, int, int]:
    """Convert a #RRGGBB hex string to an RGB tuple."""
    cleaned = color_hex.strip().lstrip("#")
    if len(cleaned) != 6:
        return default
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return default


def _adjust_rgb(rgb: tuple[int, int, int], delta: int) -> tuple[int, int, int]:
    return (
        max(0, min(255, rgb[0] + delta)),
        max(0, min(255, rgb[1] + delta)),
        max(0, min(255, rgb[2] + delta)),
    )


def draw_gallery_bevel(
    canvas: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    matte_rgb: tuple[int, int, int],
) -> None:
    """Draw a subtle 2px recessed gallery mat bevel around an artwork opening."""
    luminance = 0.299 * matte_rgb[0] + 0.587 * matte_rgb[1] + 0.114 * matte_rgb[2]
    if luminance > 64:
        shadow = _adjust_rgb(matte_rgb, -24)
        highlight = _adjust_rgb(matte_rgb, 14)
    else:
        shadow = _adjust_rgb(matte_rgb, -12)
        highlight = _adjust_rgb(matte_rgb, 26)

    draw = ImageDraw.Draw(canvas)
    # Outer recessed shadow on top & left, soft highlight on bottom & right
    for offset in (1, 2):
        draw.line([(x - offset, y - offset), (x + w + offset - 1, y - offset)], fill=shadow)
        draw.line([(x - offset, y - offset), (x - offset, y + h + offset - 1)], fill=shadow)
        draw.line(
            [(x - offset, y + h + offset - 1), (x + w + offset - 1, y + h + offset - 1)],
            fill=highlight,
        )
        draw.line(
            [(x + w + offset - 1, y - offset), (x + w + offset - 1, y + h + offset - 1)],
            fill=highlight,
        )


def fit_image_in_opening(
    img: Image.Image,
    faces_raw: list[dict[str, Any]],
    opening_w: int,
    opening_h: int,
) -> Image.Image:
    """Smart-crop an image into the target opening and resize with high-quality Lanczos."""
    crop = compute_smart_crop(img, opening_w / opening_h, faces_raw=faces_raw)
    cropped = img.crop(crop.box)
    if cropped.size != (opening_w, opening_h):
        cropped = cropped.resize((opening_w, opening_h), Image.Resampling.LANCZOS)
    return cropped


def compose_diptych(
    left_img: Image.Image,
    left_faces: list[dict[str, Any]],
    right_img: Image.Image,
    right_faces: list[dict[str, Any]],
    matte_color: str = "#F4F1EA",
    matte_size_pct: float = 6.0,
    canvas_size: tuple[int, int] = (CANVAS_WIDTH, CANVAS_HEIGHT),
    edits: PhotoEditConfig | None = None,
) -> Image.Image:
    """Render two portrait photos side-by-side inside a matted 4K gallery frame."""
    cw, ch = canvas_size
    matte_rgb = parse_hex_rgb(matte_color)
    clamped_pct = max(2.5, min(14.0, float(matte_size_pct or 6.0)))
    outer_margin = int(round(ch * (clamped_pct / 100.0)))
    gutter = max(36, int(round(outer_margin * 0.55)))

    opening_w = (cw - 2 * outer_margin - gutter) // 2
    opening_h = ch - 2 * outer_margin

    left_tile = apply_photo_edits(
        fit_image_in_opening(left_img, left_faces, opening_w, opening_h), edits
    )
    right_tile = apply_photo_edits(
        fit_image_in_opening(right_img, right_faces, opening_w, opening_h), edits
    )

    canvas = Image.new("RGB", (cw, ch), matte_rgb)
    left_x = outer_margin
    right_x = outer_margin + opening_w + gutter
    top_y = outer_margin

    canvas.paste(left_tile, (left_x, top_y))
    canvas.paste(right_tile, (right_x, top_y))

    draw_gallery_bevel(canvas, left_x, top_y, opening_w, opening_h, matte_rgb)
    draw_gallery_bevel(canvas, right_x, top_y, opening_w, opening_h, matte_rgb)
    return canvas
