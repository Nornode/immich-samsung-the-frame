"""Image normalization, ICC sRGB conversion, and face-aware smart cropping."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
import pillow_heif
from PIL import Image, ImageCms, ImageOps

pillow_heif.register_heif_opener()

logger = logging.getLogger(__name__)

_SRGB_PROFILE = ImageCms.createProfile("sRGB")


@dataclass(slots=True)
class FaceBox:
    """Face bounding box in normalized pixel coordinates of the decoded image."""

    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def width(self) -> float:
        return max(0.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(0.0, self.y2 - self.y1)

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass(slots=True)
class CropResult:
    """Computed optimal crop box (left, top, right, bottom) and safety status."""

    box: tuple[int, int, int, int]
    fit_fallback: bool
    faces: list[FaceBox]


# Explicit cap (Pillow errors out at 2x this) so crafted images cannot exhaust memory.
Image.MAX_IMAGE_PIXELS = 100_000_000


def normalize_image(
    raw_bytes: bytes, bg_rgb: tuple[int, int, int] = (244, 241, 234)
) -> Image.Image:
    """Decode image bytes, apply EXIF orientation, and convert to sRGB RGB."""
    with Image.open(io.BytesIO(raw_bytes)) as opened:
        img = ImageOps.exif_transpose(opened)
        img.load()

    icc_bytes = img.info.get("icc_profile")
    if icc_bytes and img.mode in ("RGB", "RGBA"):
        try:
            src_profile = ImageCms.ImageCmsProfile(io.BytesIO(icc_bytes))
            if img.mode == "RGBA":
                alpha = img.getchannel("A")
                rgb = ImageCms.profileToProfile(img.convert("RGB"), src_profile, _SRGB_PROFILE)
                bg = Image.new("RGB", rgb.size, bg_rgb)
                bg.paste(rgb, mask=alpha)
                return bg
            converted = ImageCms.profileToProfile(
                img, src_profile, _SRGB_PROFILE, outputMode="RGB"
            )
            if converted is not None:
                return converted
        except Exception as exc:  # noqa: BLE001
            logger.debug("ICC profile conversion skipped: %s", exc)

    if img.mode == "RGBA":
        bg = Image.new("RGB", img.size, bg_rgb)
        bg.paste(img, mask=img.getchannel("A"))
        return bg
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def scale_face_boxes(
    faces_raw: list[dict[str, Any]],
    img_width: int,
    img_height: int,
) -> list[FaceBox]:
    """Scale Immich AssetFaceResponseDto boxes to the decoded image dimensions."""
    boxes: list[FaceBox] = []
    for face in faces_raw:
        try:
            fw = float(face.get("imageWidth") or 0)
            fh = float(face.get("imageHeight") or 0)
            x1 = float(face.get("boundingBoxX1", 0))
            y1 = float(face.get("boundingBoxY1", 0))
            x2 = float(face.get("boundingBoxX2", 0))
            y2 = float(face.get("boundingBoxY2", 0))
        except (TypeError, ValueError):
            continue

        if fw <= 0 or fh <= 0 or x2 <= x1 or y2 <= y1:
            continue

        # Guard against metadata orientation mismatch if EXIF swapped axes relative to face DTO
        if (fw > fh) != (img_width > img_height) and abs(fw - img_height) < abs(fw - img_width):
            continue

        sx = img_width / fw
        sy = img_height / fh
        nx1 = max(0.0, min(float(img_width), x1 * sx))
        ny1 = max(0.0, min(float(img_height), y1 * sy))
        nx2 = max(0.0, min(float(img_width), x2 * sx))
        ny2 = max(0.0, min(float(img_height), y2 * sy))
        if nx2 > nx1 and ny2 > ny1:
            boxes.append(FaceBox(x1=nx1, y1=ny1, x2=nx2, y2=ny2))
    return boxes


def _compute_saliency_map(img: Image.Image, max_dim: int = 256) -> tuple[np.ndarray, float]:
    """Compute a lightweight edge + contrast saliency grid on a downsampled image."""
    scale = min(1.0, max_dim / max(img.width, img.height))
    sw = max(8, int(round(img.width * scale)))
    sh = max(8, int(round(img.height * scale)))
    gray = np.asarray(
        img.resize((sw, sh), Image.Resampling.BILINEAR).convert("L"),
        dtype=np.float32,
    )

    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    local_contrast = np.abs(gray - float(gray.mean())) * 0.25
    sal = gx + gy + local_contrast
    total = float(sal.sum()) or 1.0
    return sal / total, scale


def _intersection_area(
    ax1: float, ay1: float, ax2: float, ay2: float,
    bx1: float, by1: float, bx2: float, by2: float,
) -> float:
    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    return (ix2 - ix1) * (iy2 - iy1)


def compute_smart_crop(
    img: Image.Image,
    target_aspect: float,
    faces_raw: list[dict[str, Any]] | None = None,
    headroom_ratio: float = 0.25,
) -> CropResult:
    """Compute an optimal crop rectangle preserving faces, headroom, and visual saliency."""
    w, h = img.size
    faces = scale_face_boxes(faces_raw or [], w, h)
    src_aspect = w / h

    if abs(src_aspect - target_aspect) <= 0.015:
        return CropResult(box=(0, 0, w, h), fit_fallback=False, faces=faces)

    if src_aspect > target_aspect:
        # Image is wider than target -> crop horizontally
        crop_h = h
        crop_w = max(1, min(w, int(round(h * target_aspect))))
        max_x = w - crop_w
        candidates_xy = [(int(round(max_x * i / 60)), 0) for i in range(61)]
    else:
        # Image is taller than target -> crop vertically
        crop_w = w
        crop_h = max(1, min(h, int(round(w / target_aspect))))
        max_y = h - crop_h
        candidates_xy = [(0, int(round(max_y * i / 60))) for i in range(61)]

    # Expand faces with headroom & lateral padding for framing comfort
    padded_faces: list[FaceBox] = []
    for f in faces:
        pad_top = f.height * headroom_ratio
        pad_bottom = f.height * 0.15
        pad_side = f.width * 0.12
        padded_faces.append(
            FaceBox(
                x1=max(0.0, f.x1 - pad_side),
                y1=max(0.0, f.y1 - pad_top),
                x2=min(float(w), f.x2 + pad_side),
                y2=min(float(h), f.y2 + pad_bottom),
            )
        )

    # Add exact candidate alignments around face top/center so edge faces aren't clipped
    for pf in padded_faces:
        if src_aspect > target_aspect:
            max_x = w - crop_w
            cx = int(round(max(0.0, min(float(max_x), (pf.x1 + pf.x2) / 2 - crop_w / 2))))
            candidates_xy.append((cx, 0))
            candidates_xy.append((int(round(max(0.0, min(float(max_x), pf.x1)))), 0))
            candidates_xy.append((int(round(max(0.0, min(float(max_x), pf.x2 - crop_w)))), 0))
        else:
            max_y = h - crop_h
            cy = int(round(max(0.0, min(float(max_y), (pf.y1 + pf.y2) / 2 - crop_h / 2))))
            candidates_xy.append((0, cy))
            candidates_xy.append((0, int(round(max(0.0, min(float(max_y), pf.y1))))))
            candidates_xy.append((0, int(round(max(0.0, min(float(max_y), pf.y2 - crop_h))))))

    sal_map, sal_scale = _compute_saliency_map(img)
    sal_h, sal_w = sal_map.shape

    total_face_area = sum(f.area for f in faces) or 1.0
    total_padded_area = sum(pf.area for pf in padded_faces) or 1.0

    best_score = float("-inf")
    best_xy = candidates_xy[0]
    best_all_faces_intact = True

    seen_xy = set()
    for x, y in candidates_xy:
        if (x, y) in seen_xy:
            continue
        seen_xy.add((x, y))
        x2 = x + crop_w
        y2 = y + crop_h

        # Face coverage & edge cut check
        covered_face = 0.0
        missed_face = 0.0
        all_intact = True
        for f in faces:
            inter = _intersection_area(x, y, x2, y2, f.x1, f.y1, f.x2, f.y2)
            covered_face += inter
            missed = max(0.0, f.area - inter)
            missed_face += missed
            if missed > f.area * 0.02:
                all_intact = False

        covered_padded = sum(
            _intersection_area(x, y, x2, y2, pf.x1, pf.y1, pf.x2, pf.y2) for pf in padded_faces
        )

        # Saliency mass inside candidate box
        sx1 = max(0, min(sal_w - 1, int(round(x * sal_scale))))
        sy1 = max(0, min(sal_h - 1, int(round(y * sal_scale))))
        sx2 = max(sx1 + 1, min(sal_w, int(round(x2 * sal_scale))))
        sy2 = max(sy1 + 1, min(sal_h, int(round(y2 * sal_scale))))
        sal_score = float(sal_map[sy1:sy2, sx1:sx2].sum())

        # Slight preference toward center/upper-third balance when scores tie
        cx_dist = abs(((x + x2) / 2.0) - (w / 2.0)) / max(1.0, w / 2.0)
        cy_dist = abs(((y + y2) / 2.0) - (h * 0.45)) / max(1.0, h / 2.0)
        center_penalty = (cx_dist + cy_dist) * 0.25

        score = (
            120.0 * (covered_face / total_face_area)
            - 500.0 * (missed_face / total_face_area)
            + 35.0 * (covered_padded / total_padded_area)
            + 8.0 * sal_score
            - center_penalty
        )

        if score > best_score:
            best_score = score
            best_xy = (x, y)
            best_all_faces_intact = all_intact

    bx, by = best_xy
    fit_fallback = bool(faces) and not best_all_faces_intact
    return CropResult(
        box=(bx, by, bx + crop_w, by + crop_h),
        fit_fallback=fit_fallback,
        faces=faces,
    )
