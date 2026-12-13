"""Unit tests for EXIF normalization, smart face-aware cropping, and portrait diptychs."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageCms, ImageDraw

from app.composer.edits import PhotoEditConfig, apply_photo_edits
from app.composer.pipeline import StyleConfig, compose_frame_artwork
from app.composer.smart_crop import compute_smart_crop, normalize_image


def _make_jpeg_bytes(
    width: int,
    height: int,
    color: tuple[int, int, int] = (40, 90, 140),
    exif_orientation: int | None = None,
    icc_profile: bytes | None = None,
) -> bytes:
    img = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(img)
    # Paint distinctive bands so pixel checks can verify orientation/cropping
    draw.rectangle([0, 0, width // 2, height // 2], fill=(220, 80, 60))
    buf = io.BytesIO()
    save_kwargs: dict = {"format": "JPEG", "quality": 90}
    if exif_orientation is not None:
        exif = img.getexif()
        exif[274] = exif_orientation  # Orientation tag
        save_kwargs["exif"] = exif.tobytes()
    if icc_profile is not None:
        save_kwargs["icc_profile"] = icc_profile
    img.save(buf, **save_kwargs)
    return buf.getvalue()


def test_landscape_output_is_exact_4k_srgb() -> None:
    p3_icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    raw = _make_jpeg_bytes(2400, 1800, icc_profile=p3_icc)

    result = compose_frame_artwork(
        [(raw, [])],
        requested_mode="landscape",
        style=StyleConfig(landscape_matte_mode="none", jpeg_quality=92),
    )

    assert result.layout_mode == "landscape"
    assert result.fit_fallback is False
    out_img = Image.open(io.BytesIO(result.jpeg_bytes))
    assert out_img.size == (3840, 2160)
    assert out_img.mode == "RGB"
    preview_img = Image.open(io.BytesIO(result.preview_webp_bytes))
    assert preview_img.size == (960, 540)


def test_exif_orientation_transposes_before_cropping() -> None:
    # Raw stored pixels are 800x600 with Orientation=6 (90 deg CW -> portrait 600x800)
    raw = _make_jpeg_bytes(800, 600, exif_orientation=6)
    normalized = normalize_image(raw)
    assert normalized.size == (600, 800)

    # When requested as landscape without metadata dimensions, decoded portrait uses matted_fit
    result = compose_frame_artwork(
        [(raw, [])],
        requested_mode="landscape",
        style=StyleConfig(matte_color="#F4F1EA", matte_size_pct=6.0),
    )
    assert result.layout_mode == "matted_fit"
    out_img = Image.open(io.BytesIO(result.jpeg_bytes))
    assert out_img.size == (3840, 2160)
    # Outer corner should match matte color (#F4F1EA)
    r, g, b = out_img.getpixel((10, 10))
    assert abs(r - 244) <= 4 and abs(g - 241) <= 4 and abs(b - 234) <= 4


def test_smart_crop_preserves_face_near_top_edge() -> None:
    # Tall 1000x1000 square photo cropped to 16:9 (1000x563) with face near top
    img = Image.new("RGB", (1000, 1000), (120, 130, 140))
    faces = [
        {
            "imageWidth": 1000,
            "imageHeight": 1000,
            "boundingBoxX1": 400,
            "boundingBoxY1": 60,
            "boundingBoxX2": 580,
            "boundingBoxY2": 240,
        }
    ]
    crop = compute_smart_crop(img, 16 / 9, faces_raw=faces, headroom_ratio=0.25)
    x1, y1, x2, y2 = crop.box
    assert crop.fit_fallback is False
    # Face box [60..240] must sit completely inside [y1..y2]
    assert y1 <= 60
    assert y2 >= 240
    assert (x2 - x1) == 1000


def test_smart_crop_triggers_matted_fallback_for_uncroppable_faces() -> None:
    # 1000x1000 image with faces at top and bottom -> 16:9 crop (563px) cannot keep both
    raw = _make_jpeg_bytes(1000, 1000)
    faces = [
        {
            "imageWidth": 1000,
            "imageHeight": 1000,
            "boundingBoxX1": 420,
            "boundingBoxY1": 30,
            "boundingBoxX2": 560,
            "boundingBoxY2": 180,
        },
        {
            "imageWidth": 1000,
            "imageHeight": 1000,
            "boundingBoxX1": 420,
            "boundingBoxY1": 810,
            "boundingBoxX2": 560,
            "boundingBoxY2": 960,
        },
    ]

    result = compose_frame_artwork(
        [(raw, faces)],
        requested_mode="landscape",
        style=StyleConfig(matte_color="#18181B", matte_size_pct=6.0),
    )
    assert result.fit_fallback is True
    assert result.layout_mode == "matted_fit"
    out_img = Image.open(io.BytesIO(result.jpeg_bytes))
    assert out_img.size == (3840, 2160)
    # Matte edge pixel should be Obsidian (#18181B)
    r, g, b = out_img.getpixel((10, 10))
    assert r < 35 and g < 35 and b < 40


def test_portrait_diptych_composes_side_by_side_on_4k_matte() -> None:
    left_raw = _make_jpeg_bytes(1200, 1800, color=(30, 120, 190))
    right_raw = _make_jpeg_bytes(1200, 1800, color=(180, 90, 40))

    result = compose_frame_artwork(
        [(left_raw, []), (right_raw, [])],
        requested_mode="diptych",
        style=StyleConfig(matte_color="#FAFAFA", matte_size_pct=6.0),
    )
    assert result.layout_mode == "diptych"
    out_img = Image.open(io.BytesIO(result.jpeg_bytes))
    assert out_img.size == (3840, 2160)

    # Outer border is Polar (#FAFAFA)
    mr, mg, mb = out_img.getpixel((15, 15))
    assert mr > 240 and mg > 240 and mb > 240

    # Center gutter between left and right tile is also matte
    gr, gg, gb = out_img.getpixel((1920, 1080))
    assert gr > 240 and gg > 240 and gb > 240

    # Left opening pixel (lower half of left slot) reflects blue-ish left image
    lr, lg, lb = out_img.getpixel((1000, 1600))
    assert lb > lr

    # Right opening pixel (lower half of right slot) reflects warm orange right image
    rr, rg, rb = out_img.getpixel((2840, 1600))
    assert rr > rb


def test_photo_edits_grayscale_and_grain_preserve_matte() -> None:
    # Saturated blue-ish photo with a warm ivory rendered matte
    raw = _make_jpeg_bytes(1920, 1080, color=(30, 110, 210))
    edits = PhotoEditConfig(grayscale=True, grain_intensity=55)

    result = compose_frame_artwork(
        [(raw, [])],
        requested_mode="landscape",
        style=StyleConfig(
            landscape_matte_mode="rendered",
            matte_color="#F4F1EA",
            matte_size_pct=8.0,
            edits=edits,
        ),
    )
    out_img = Image.open(io.BytesIO(result.jpeg_bytes))
    assert out_img.size == (3840, 2160)

    # Outer gallery matte stays warm ivory (R > B), untouched by grayscale/grain
    mr, mg, mb = out_img.getpixel((20, 20))
    assert mr > mb + 5

    # Center photo region should be grayscale (R ≈ G ≈ B) and have visible grain variance
    center = np.asarray(out_img.crop((1600, 900, 2240, 1260)), dtype=np.float32)
    channel_diff = np.abs(center[:, :, 0] - center[:, :, 2]).mean()
    assert channel_diff < 2.5
    assert float(center[:, :, 0].std()) > 8.0


def test_photo_edits_identity_and_adjustments() -> None:
    base = Image.new("RGB", (200, 200), (100, 140, 180))

    # Identity config returns the exact same image object
    identity = PhotoEditConfig()
    assert identity.is_identity is True
    assert apply_photo_edits(base, identity) is base

    # Brightness +30 increases luminance
    bright = apply_photo_edits(base, PhotoEditConfig(brightness=30))
    assert np.asarray(bright).mean() > np.asarray(base).mean() + 20

    # Warmth +40 on grayscale shifts red above blue
    warm_bw = apply_photo_edits(base, PhotoEditConfig(grayscale=True, warmth=40))
    r, g, b = warm_bw.getpixel((100, 100))
    assert r > g > b

    # Vignette darkens corners relative to center
    vig = apply_photo_edits(base, PhotoEditConfig(vignette=80))
    center_lum = sum(vig.getpixel((100, 100)))
    corner_lum = sum(vig.getpixel((0, 0)))
    assert corner_lum < center_lum - 60

    # Film grain adds repeatable texture when seeded
    grainy = apply_photo_edits(base, PhotoEditConfig(grain_intensity=60), seed=42)
    assert float(np.asarray(grainy, dtype=np.float32).std()) > 10.0

    # Clamping from untrusted source config dicts
    parsed = PhotoEditConfig.from_source_config(
        {
            "grayscale": True,
            "grain_intensity": 250,
            "contrast": -99,
            "brightness": 99,
            "warmth": "15",
            "vignette": -10,
        }
    )
    assert parsed == PhotoEditConfig(
        grayscale=True,
        grain_intensity=100,
        contrast=-50,
        brightness=50,
        warmth=15,
        vignette=0,
    )


def test_samsung_matte_mode_keeps_tv_jpeg_full_bleed_and_renders_preview() -> None:
    from app.composer.samsung_matte import render_samsung_matte_preview

    # Deep blue landscape photo
    raw = _make_jpeg_bytes(1920, 1080, color=(20, 80, 210))
    result = compose_frame_artwork(
        [(raw, [])],
        requested_mode="landscape",
        style=StyleConfig(
            landscape_matte_mode="samsung",
            samsung_matte_id="modern_warm",
        ),
    )
    assert result.layout_mode == "landscape"

    # Uploaded 4K JPEG must remain full-bleed (top-left quadrant is red from _make_jpeg_bytes)
    tv_img = Image.open(io.BytesIO(result.jpeg_bytes))
    assert tv_img.size == (3840, 2160)
    tr, tg, tb = tv_img.getpixel((10, 10))
    assert tr > tb + 100

    # WebUI preview WebP must render the warm Samsung matte border (#E6D9C2) around the photo
    prev_img = Image.open(io.BytesIO(result.preview_webp_bytes))
    assert prev_img.size == (960, 540)
    pr, pg, pb = prev_img.getpixel((8, 8))
    assert pr > 200 and pg > 190 and pr > pb + 15
    cr, cg, cb = prev_img.getpixel((650, 400))
    assert cb > cr + 100

    # Non-16:9 portrait TV photo with shadowbox_polar matte fits cleanly without cropping
    portrait_img = Image.new("RGB", (600, 900), (40, 160, 80))
    matted_tv_photo = render_samsung_matte_preview(portrait_img, "shadowbox_polar")
    assert matted_tv_photo.size == (960, 540)
    mr, mg, mb = matted_tv_photo.getpixel((10, 10))
    assert mr > 225 and mg > 225 and mb > 225
    pr2, pg2, pb2 = matted_tv_photo.getpixel((480, 270))
    assert pg2 > pr2 + 50

