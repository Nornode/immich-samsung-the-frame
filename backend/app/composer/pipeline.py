"""Unified 4K artwork composition pipeline for Samsung The Frame TV."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageOps

from .diptych import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    compose_diptych,
    draw_gallery_bevel,
    parse_hex_rgb,
)
from .edits import PhotoEditConfig, apply_photo_edits
from .samsung_matte import get_samsung_matte_style_spec, render_samsung_matte_preview
from .smart_crop import compute_smart_crop, normalize_image


@dataclass(slots=True)
class StyleConfig:
    """Visual framing configuration for rendering a Frame TV image."""

    landscape_matte_mode: str = "none"  # "none" | "rendered" | "samsung"
    samsung_matte_id: str = "none"
    matte_color: str = "#F4F1EA"
    matte_size_pct: float = 6.0
    jpeg_quality: int = 92
    edits: PhotoEditConfig = field(default_factory=PhotoEditConfig)


@dataclass(slots=True)
class ComposedArtwork:
    """Output JPEG bytes, WebP preview bytes, and layout metadata."""

    jpeg_bytes: bytes
    preview_webp_bytes: bytes
    layout_mode: str  # "landscape" | "diptych" | "matted_fit"
    fit_fallback: bool
    width: int = CANVAS_WIDTH
    height: int = CANVAS_HEIGHT


def build_presentation_snapshot(
    style: StyleConfig,
    layout_mode: str,
    portrait_pairing_enabled: bool = True,
) -> dict[str, Any]:
    """Serialize framing, matte, and photo edits into a portable JSON-safe dict."""
    return {
        "landscape_matte_mode": style.landscape_matte_mode,
        "samsung_matte_id": style.samsung_matte_id,
        "matte_color": style.matte_color,
        "matte_size_pct": float(style.matte_size_pct),
        "portrait_pairing_enabled": bool(portrait_pairing_enabled),
        "layout_mode": layout_mode,
        "edits": {
            "grayscale": bool(style.edits.grayscale),
            "grain_intensity": int(style.edits.grain_intensity),
            "contrast": int(style.edits.contrast),
            "brightness": int(style.edits.brightness),
            "warmth": int(style.edits.warmth),
            "vignette": int(style.edits.vignette),
        },
    }


def style_from_presentation(
    presentation: dict[str, Any] | None,
    fallback: StyleConfig,
) -> StyleConfig:
    """Reconstruct a StyleConfig from a saved presentation snapshot, falling back cleanly."""
    if not isinstance(presentation, dict) or not presentation:
        return fallback
    edits_dict = presentation.get("edits")
    edits = (
        PhotoEditConfig.from_source_config(edits_dict)
        if isinstance(edits_dict, dict)
        else fallback.edits
    )
    if not fallback.edits.is_identity:
        edits = fallback.edits
    return StyleConfig(
        landscape_matte_mode=str(
            presentation.get("landscape_matte_mode") or fallback.landscape_matte_mode
        ),
        samsung_matte_id=str(
            presentation.get("samsung_matte_id") or fallback.samsung_matte_id
        ),
        matte_color=str(presentation.get("matte_color") or fallback.matte_color),
        matte_size_pct=float(
            presentation.get("matte_size_pct")
            if presentation.get("matte_size_pct") is not None
            else fallback.matte_size_pct
        ),
        jpeg_quality=fallback.jpeg_quality,
        edits=edits,
    )


def _encode_outputs(
    canvas: Image.Image,
    jpeg_quality: int,
    preview_samsung_matte_id: str | None = None,
) -> tuple[bytes, bytes]:
    jpeg_buf = io.BytesIO()
    canvas.save(
        jpeg_buf,
        format="JPEG",
        quality=max(70, min(100, int(jpeg_quality))),
        subsampling=0,
        optimize=True,
    )

    if preview_samsung_matte_id and preview_samsung_matte_id != "none":
        preview = render_samsung_matte_preview(
            canvas, preview_samsung_matte_id, canvas_size=(960, 540)
        )
    else:
        preview = canvas.resize((960, 540), Image.Resampling.LANCZOS)
    webp_buf = io.BytesIO()
    preview.save(webp_buf, format="WEBP", quality=84, method=4)
    return jpeg_buf.getvalue(), webp_buf.getvalue()


def _compose_matted_fit(
    img: Image.Image,
    matte_color: str,
    matte_size_pct: float,
    canvas_size: tuple[int, int] = (CANVAS_WIDTH, CANVAS_HEIGHT),
    edits: PhotoEditConfig | None = None,
) -> Image.Image:
    """Fit an uncropped photo cleanly inside a gallery matte canvas."""
    cw, ch = canvas_size
    matte_rgb = parse_hex_rgb(matte_color)
    effective_pct = max(5.0, min(16.0, float(matte_size_pct or 6.0)))
    margin_y = int(round(ch * (effective_pct / 100.0)))
    margin_x = margin_y

    avail_w = cw - 2 * margin_x
    avail_h = ch - 2 * margin_y
    fitted = apply_photo_edits(
        ImageOps.contain(img, (avail_w, avail_h), method=Image.Resampling.LANCZOS),
        edits,
    )

    canvas = Image.new("RGB", (cw, ch), matte_rgb)
    paste_x = (cw - fitted.width) // 2
    paste_y = (ch - fitted.height) // 2
    canvas.paste(fitted, (paste_x, paste_y))
    draw_gallery_bevel(canvas, paste_x, paste_y, fitted.width, fitted.height, matte_rgb)
    return canvas


def compose_frame_artwork(
    raw_images_with_faces: list[tuple[bytes, list[dict[str, Any]]]],
    requested_mode: str,
    style: StyleConfig,
) -> ComposedArtwork:
    """Compose 1 or 2 raw Immich photos into a 3840x2160 Frame TV JPEG + WebP preview."""
    if not raw_images_with_faces:
        raise ValueError("At least one image is required to compose Frame artwork")

    matte_rgb = parse_hex_rgb(style.matte_color)
    if style.landscape_matte_mode == "samsung" and style.samsung_matte_id != "none":
        portrait_matte_color, portrait_matte_pct = get_samsung_matte_style_spec(
            style.samsung_matte_id
        )
        if portrait_matte_pct <= 0:
            portrait_matte_pct = style.matte_size_pct
    else:
        portrait_matte_color = style.matte_color
        portrait_matte_pct = style.matte_size_pct
    portrait_matte_rgb = parse_hex_rgb(portrait_matte_color)

    if requested_mode == "diptych" and len(raw_images_with_faces) >= 2:
        left_raw, left_faces = raw_images_with_faces[0]
        right_raw, right_faces = raw_images_with_faces[1]
        left_img = normalize_image(left_raw, bg_rgb=portrait_matte_rgb)
        right_img = normalize_image(right_raw, bg_rgb=portrait_matte_rgb)
        canvas = compose_diptych(
            left_img=left_img,
            left_faces=left_faces,
            right_img=right_img,
            right_faces=right_faces,
            matte_color=portrait_matte_color,
            matte_size_pct=portrait_matte_pct,
            edits=style.edits,
        )
        jpeg_bytes, preview_webp = _encode_outputs(canvas, style.jpeg_quality)
        return ComposedArtwork(
            jpeg_bytes=jpeg_bytes,
            preview_webp_bytes=preview_webp,
            layout_mode="diptych",
            fit_fallback=False,
        )

    raw_bytes, faces_raw = raw_images_with_faces[0]
    img = normalize_image(raw_bytes, bg_rgb=matte_rgb)

    # If metadata lacked dimensions and decoded image turns out to be portrait while
    # requested_mode was "landscape", use matted_fit instead of heavily cropping a portrait!
    if requested_mode == "matted_fit" or (img.height > img.width and requested_mode == "landscape"):
        canvas = _compose_matted_fit(
            img,
            matte_color=portrait_matte_color,
            matte_size_pct=portrait_matte_pct,
            edits=style.edits,
        )
        jpeg_bytes, preview_webp = _encode_outputs(canvas, style.jpeg_quality)
        return ComposedArtwork(
            jpeg_bytes=jpeg_bytes,
            preview_webp_bytes=preview_webp,
            layout_mode="matted_fit",
            fit_fallback=False,
        )

    # Single landscape image
    if style.landscape_matte_mode == "rendered" and style.matte_size_pct > 0:
        margin = int(round(CANVAS_HEIGHT * (min(16.0, style.matte_size_pct) / 100.0)))
        opening_w = CANVAS_WIDTH - 2 * margin
        opening_h = CANVAS_HEIGHT - 2 * margin
        crop = compute_smart_crop(img, opening_w / opening_h, faces_raw=faces_raw)
        if crop.fit_fallback:
            canvas = _compose_matted_fit(
                img, style.matte_color, style.matte_size_pct, edits=style.edits
            )
            layout_mode = "matted_fit"
        else:
            cropped = img.crop(crop.box)
            if cropped.size != (opening_w, opening_h):
                cropped = cropped.resize((opening_w, opening_h), Image.Resampling.LANCZOS)
            cropped = apply_photo_edits(cropped, style.edits)
            canvas = Image.new("RGB", (CANVAS_WIDTH, CANVAS_HEIGHT), matte_rgb)
            canvas.paste(cropped, (margin, margin))
            draw_gallery_bevel(canvas, margin, margin, opening_w, opening_h, matte_rgb)
            layout_mode = "landscape"
        jpeg_bytes, preview_webp = _encode_outputs(canvas, style.jpeg_quality)
        return ComposedArtwork(
            jpeg_bytes=jpeg_bytes,
            preview_webp_bytes=preview_webp,
            layout_mode=layout_mode,
            fit_fallback=crop.fit_fallback,
        )

    # Full-bleed 16:9 smart crop (unless uncroppable group faces trigger safe matted fallback)
    crop = compute_smart_crop(img, CANVAS_WIDTH / CANVAS_HEIGHT, faces_raw=faces_raw)
    if crop.fit_fallback:
        canvas = _compose_matted_fit(
            img, portrait_matte_color, portrait_matte_pct, edits=style.edits
        )
        layout_mode = "matted_fit"
    else:
        cropped = img.crop(crop.box)
        if cropped.size != (CANVAS_WIDTH, CANVAS_HEIGHT):
            cropped = cropped.resize((CANVAS_WIDTH, CANVAS_HEIGHT), Image.Resampling.LANCZOS)
        canvas = apply_photo_edits(cropped, style.edits)
        layout_mode = "landscape"

    preview_matte = (
        style.samsung_matte_id
        if layout_mode == "landscape" and style.landscape_matte_mode == "samsung"
        else None
    )
    jpeg_bytes, preview_webp = _encode_outputs(
        canvas,
        style.jpeg_quality,
        preview_samsung_matte_id=preview_matte,
    )
    return ComposedArtwork(
        jpeg_bytes=jpeg_bytes,
        preview_webp_bytes=preview_webp,
        layout_mode=layout_mode,
        fit_fallback=crop.fit_fallback,
    )
