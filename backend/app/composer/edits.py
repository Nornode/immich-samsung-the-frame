"""Non-destructive photographic edits (grayscale, film grain, tone, vignette) for Frame artwork."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image


def _clamp_int(value: Any, low: int, high: int, default: int = 0) -> int:
    try:
        parsed = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


@dataclass(slots=True)
class PhotoEditConfig:
    """Per-source photographic adjustments applied to composed photo tiles (not gallery mattes)."""

    grayscale: bool = False
    grain_intensity: int = 0  # 0..100
    contrast: int = 0  # -50..50
    brightness: int = 0  # -50..50
    warmth: int = 0  # -50..50
    vignette: int = 0  # 0..100

    @property
    def is_identity(self) -> bool:
        return (
            not self.grayscale
            and self.grain_intensity == 0
            and self.contrast == 0
            and self.brightness == 0
            and self.warmth == 0
            and self.vignette == 0
        )

    @classmethod
    def from_source_config(cls, config: dict[str, Any] | None) -> PhotoEditConfig:
        if not config:
            return cls()
        return cls(
            grayscale=bool(config.get("grayscale", False)),
            grain_intensity=_clamp_int(config.get("grain_intensity", 0), 0, 100),
            contrast=_clamp_int(config.get("contrast", 0), -50, 50),
            brightness=_clamp_int(config.get("brightness", 0), -50, 50),
            warmth=_clamp_int(config.get("warmth", 0), -50, 50),
            vignette=_clamp_int(config.get("vignette", 0), 0, 100),
        )


def _generate_film_grain(
    width: int,
    height: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Generate organic, clumped monochrome film grain scaled for 4K TV viewing."""
    # Coarse film-clump layer (~2.2px grain clumps at 4K) so grain stays visible
    # through JPEG compression, couch viewing distance, and 960x540 previews.
    coarse_w = max(1, int(round(width / 2.2)))
    coarse_h = max(1, int(round(height / 2.2)))
    coarse = rng.standard_normal((coarse_h, coarse_w), dtype=np.float32)
    if (coarse_w, coarse_h) != (width, height):
        coarse_img = Image.fromarray(coarse, mode="F").resize(
            (width, height), Image.Resampling.BILINEAR
        )
        coarse_full = np.asarray(coarse_img, dtype=np.float32)
    else:
        coarse_full = coarse

    # Blend with subtle fine pixel-level texture for crisp tactile sharpness
    fine = rng.standard_normal((height, width), dtype=np.float32)
    grain = 0.78 * coarse_full + 0.22 * fine
    # Re-normalize standard deviation to ~1.0 after bilinear interpolation attenuation
    std = float(grain.std())
    if std > 1e-6:
        grain /= std
    return grain


def apply_photo_edits(
    img: Image.Image,
    edits: PhotoEditConfig | None,
    *,
    seed: int | None = None,
) -> Image.Image:
    """Apply configured photographic edits to an RGB PIL image."""
    if edits is None or edits.is_identity:
        return img

    rgb = img if img.mode == "RGB" else img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.float32).copy()
    h, w = arr.shape[:2]

    # 1. Brightness (-50..+50 -> 0.5x..1.5x exposure gain)
    if edits.brightness != 0:
        arr *= 1.0 + (edits.brightness / 100.0)

    # 2. Contrast (-50..+50 -> 0.5x..1.5x around mid-gray)
    if edits.contrast != 0:
        factor = 1.0 + (edits.contrast / 100.0)
        arr = (arr - 127.5) * factor + 127.5

    # 3. Grayscale (Rec. 709 perceptual luminance)
    if edits.grayscale:
        lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
        arr[:, :, 0] = lum
        arr[:, :, 1] = lum
        arr[:, :, 2] = lum

    # 4. Warmth (-50..+50 -> cool blue to warm amber/sepia; works on grayscale too)
    if edits.warmth != 0:
        w_norm = edits.warmth / 50.0
        arr[:, :, 0] *= 1.0 + 0.14 * w_norm
        arr[:, :, 1] *= 1.0 + 0.03 * w_norm
        arr[:, :, 2] *= 1.0 - 0.14 * w_norm

    # 5. Vignette (0..100 -> smooth radial edge darkening)
    if edits.vignette > 0:
        ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)
        xs = np.linspace(-1.0, 1.0, w, dtype=np.float32)
        dist2 = (xs[None, :] ** 2 + ys[:, None] ** 2) * 0.5
        strength = (edits.vignette / 100.0) * 0.75
        mask = np.clip(1.0 - strength * (dist2**1.5), 0.15, 1.0)
        arr *= mask[:, :, None]

    # 6. Film grain (0..100 -> midtone-weighted organic monochrome luminance grain)
    if edits.grain_intensity > 0:
        rng = np.random.default_rng(seed)
        grain = _generate_film_grain(w, h, rng)
        lum_norm = np.clip(
            (0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]) / 255.0,
            0.0,
            1.0,
        )
        # Silver-halide response: richest in midtones, gentle taper in deep shadows & highlights
        midtone_weight = 0.35 + 0.65 * (4.0 * lum_norm * (1.0 - lum_norm))
        sigma = (edits.grain_intensity / 100.0) * 42.0
        arr += (grain * midtone_weight * sigma)[:, :, None]

    np.clip(arr, 0.0, 255.0, out=arr)
    return Image.fromarray(arr.astype(np.uint8), mode="RGB")
