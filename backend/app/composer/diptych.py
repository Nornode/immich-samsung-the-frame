"""Side-by-side 4K portrait diptych rendering with gallery matte and recessed bevel."""

from __future__ import annotations

from typing import Any

import numpy as np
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
    """Render a realistic cut-mat (passepartout) around an artwork opening.

    Draws, outside the photo: a 45-degree mitred bevel showing the white mat core
    (lit from the upper left, so the bottom/right facets are brighter), a hairline
    where the mat face meets the bevel, and a soft inner shadow cast onto the photo.
    """
    cw, ch = canvas.size
    bw = max(5, int(round(min(cw, ch) * 0.0048)))  # bevel width (~10 px at 4K)
    # Bevel core takes the mat colour (slightly lightened) so a cream mat stays cream
    mat_lum = 0.299 * matte_rgb[0] + 0.587 * matte_rgb[1] + 0.114 * matte_rgb[2]
    lighten = 0.12 + 0.23 * min(1.0, mat_lum / 200.0)  # dark mats: subtle, light mats: cream-white
    core = tuple(min(255, int(round(c + (255 - c) * lighten))) for c in matte_rgb)
    lit = core
    shade = tuple(int(c * 0.94) for c in core)

    draw = ImageDraw.Draw(canvas)
    x0, y0, x1, y1 = x, y, x + w, y + h  # photo rectangle [x0,x1) x [y0,y1)
    ox0, oy0, ox1, oy1 = x0 - bw, y0 - bw, x1 + bw, y1 + bw
    # Mitred facets (trapezoids meeting on the corner diagonals)
    draw.polygon([(ox0, oy0), (ox1, oy0), (x1, y0), (x0, y0)], fill=shade)  # top
    draw.polygon([(ox0, oy0), (x0, y0), (x0, y1), (ox0, oy1)], fill=shade)  # left
    draw.polygon([(x0, y1), (x1, y1), (ox1, oy1), (ox0, oy1)], fill=lit)  # bottom
    draw.polygon([(x1, y0), (ox1, oy0), (ox1, oy1), (x1, y1)], fill=lit)  # right

    # Hairline where the mat face drops into the bevel
    luminance = 0.299 * matte_rgb[0] + 0.587 * matte_rgb[1] + 0.114 * matte_rgb[2]
    edge = _adjust_rgb(matte_rgb, -30 if luminance > 64 else 18)
    draw.rectangle([ox0 - 1, oy0 - 1, ox1, oy1], outline=edge)

    # Soft inner shadow from the mat onto the photo (stronger top/left)
    sh = max(10, bw * 3)
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    top = np.clip(1.0 - ys / sh, 0, 1) ** 2
    left = np.clip(1.0 - xs / sh, 0, 1) ** 2
    bottom = np.clip(1.0 - (h - 1 - ys) / (sh * 0.5), 0, 1) ** 2
    right = np.clip(1.0 - (w - 1 - xs) / (sh * 0.5), 0, 1) ** 2
    alpha = np.clip(0.38 * np.maximum(top, left) + 0.14 * np.maximum(bottom, right), 0, 0.5)
    region = np.asarray(canvas.crop((x0, y0, x1, y1)), dtype=np.float32)
    region *= (1.0 - alpha)[..., None]
    canvas.paste(Image.fromarray(region.astype(np.uint8), "RGB"), (x0, y0))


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
