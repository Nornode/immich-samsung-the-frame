"""Samsung The Frame native matte preview simulation for 1:1 WebUI rendering."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageOps

from .diptych import draw_gallery_bevel, parse_hex_rgb

# Approximations of Samsung The Frame's built-in matte palette (matching TVsPage MATTE_SWATCHES)
SAMSUNG_MATTE_COLORS: dict[str, str] = {
    "black": "#1A1A1A",
    "neutral": "#CFCBC2",
    "antique": "#D6C9AE",
    "warm": "#E6D9C2",
    "polar": "#F2F2EF",
    "sand": "#D9C7A8",
    "seafoam": "#BFD4CB",
    "sage": "#A9B49A",
    "burgundy": "#6B2A33",
    "navy": "#23304A",
    "apricot": "#E8B58E",
    "byzantine": "#7A3E6B",
    "lavender": "#B9AED0",
    "redorange": "#C5503A",
    "skyblue": "#A9C6DC",
    "turquoise": "#3F9AA3",
}

# (vertical_pct, horizontal_pct) for each Samsung matte style on a 16:9 canvas
SAMSUNG_MATTE_STYLE_MARGINS: dict[str, tuple[float, float]] = {
    "none": (0.0, 0.0),
    "modernthin": (3.5, 3.5),
    "modern": (8.0, 8.0),
    "modernwide": (14.5, 14.5),
    "flexible": (6.5, 13.0),
    "shadowbox": (9.5, 9.5),
    "panoramic": (8.0, 8.0),
    "triptych": (8.0, 8.0),
    "mix": (8.0, 8.0),
    "squares": (8.0, 8.0),
}


def parse_samsung_matte_id(matte_id: str | None) -> tuple[str, str]:
    """Parse a Samsung matte_id like 'modern_warm' into (style, color_name)."""
    raw = (matte_id or "").strip().lower()
    if not raw or raw == "none":
        return "none", "polar"
    style, sep, color = raw.partition("_")
    if not sep:
        return style, "polar"
    return style, color or "polar"


def get_samsung_matte_style_spec(matte_id: str | None) -> tuple[str, float]:
    """Return (color_hex, border_pct) for a Samsung matte_id."""
    style, color_name = parse_samsung_matte_id(matte_id)
    color_hex = SAMSUNG_MATTE_COLORS.get(color_name, "#F2F2EF")
    v_pct, _ = SAMSUNG_MATTE_STYLE_MARGINS.get(style, (8.0, 8.0))
    return color_hex, v_pct


def _apply_shadowbox_recess(
    canvas: Image.Image, x: int, y: int, w: int, h: int
) -> None:
    """Add a deeper 3D recessed shadowbox drop-shadow inside the photo opening."""
    sh = max(14, int(round(min(canvas.size) * 0.032)))
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    top = np.clip(1.0 - ys / sh, 0, 1) ** 1.6
    left = np.clip(1.0 - xs / sh, 0, 1) ** 1.6
    bottom = np.clip(1.0 - (h - 1 - ys) / (sh * 0.45), 0, 1) ** 2
    right = np.clip(1.0 - (w - 1 - xs) / (sh * 0.45), 0, 1) ** 2
    alpha = np.clip(0.55 * np.maximum(top, left) + 0.20 * np.maximum(bottom, right), 0, 0.65)
    region = np.asarray(canvas.crop((x, y, x + w, y + h)), dtype=np.float32)
    region *= (1.0 - alpha)[..., None]
    canvas.paste(Image.fromarray(region.astype(np.uint8), "RGB"), (x, y))


def render_samsung_matte_preview(
    img: Image.Image,
    matte_id: str | None,
    canvas_size: tuple[int, int] = (960, 540),
) -> Image.Image:
    """Render a 16:9 preview simulating Samsung The Frame's native matte around an image."""
    cw, ch = canvas_size
    style, color_name = parse_samsung_matte_id(matte_id)

    if style == "none":
        fitted = ImageOps.contain(img, (cw, ch), method=Image.Resampling.LANCZOS)
        if fitted.size == (cw, ch):
            return fitted
        canvas = Image.new("RGB", (cw, ch), (15, 15, 18))
        canvas.paste(fitted, ((cw - fitted.width) // 2, (ch - fitted.height) // 2))
        return canvas

    color_hex = SAMSUNG_MATTE_COLORS.get(color_name, "#F2F2EF")
    matte_rgb = parse_hex_rgb(color_hex)
    v_pct, h_pct = SAMSUNG_MATTE_STYLE_MARGINS.get(style, (8.0, 8.0))

    margin_y = max(8, int(round(ch * (v_pct / 100.0))))
    margin_x = max(8, int(round(cw * (h_pct / 100.0)))) if h_pct != v_pct else margin_y
    avail_w = max(16, cw - 2 * margin_x)
    avail_h = max(16, ch - 2 * margin_y)

    fitted = ImageOps.contain(img, (avail_w, avail_h), method=Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (cw, ch), matte_rgb)
    paste_x = (cw - fitted.width) // 2
    paste_y = (ch - fitted.height) // 2
    canvas.paste(fitted, (paste_x, paste_y))
    draw_gallery_bevel(canvas, paste_x, paste_y, fitted.width, fitted.height, matte_rgb)
    if style == "shadowbox":
        _apply_shadowbox_recess(canvas, paste_x, paste_y, fitted.width, fitted.height)
    return canvas
