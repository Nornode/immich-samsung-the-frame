"""TV photo pull, Art Mode settings snapshot, and push-back restore endpoints."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session
from ..models import FrameTV, TVSnapshot
from ..schemas import (
    DisplayTVPhotoRequest,
    SnapshotCreateRequest,
    SnapshotRestoreRequest,
    SnapshotRestoreResult,
    TVPhotoEntry,
    TVSnapshotDetail,
    TVSnapshotSummary,
)
from ..tv.protocol import FrameTVTransportError

router = APIRouter(prefix="/api", tags=["snapshots"])


def snapshot_to_summary(snap: TVSnapshot) -> TVSnapshotSummary:
    return TVSnapshotSummary(
        id=snap.id,
        tv_id=snap.tv_id,
        name=snap.name,
        is_baseline=snap.is_baseline,
        current_artwork=snap.current_artwork,
        artmode_settings=snap.artmode_settings,
        slideshow_status=snap.slideshow_status,
        photo_count=snap.photo_count,
        created_at=snap.created_at,
    )


def snapshot_to_detail(snap: TVSnapshot) -> TVSnapshotDetail:
    photos = [
        TVPhotoEntry(
            content_id=str(p.get("content_id", "")),
            category_id=p.get("category_id"),
            matte_id=p.get("matte_id"),
            portrait_matte_id=p.get("portrait_matte_id"),
            image_date=p.get("image_date"),
            width=p.get("width"),
            height=p.get("height"),
            is_app_upload=bool(p.get("is_app_upload", False)),
            is_current=bool(p.get("is_current", False)),
            thumbnail_url=(
                f"/api/snapshots/{snap.id}/thumbs/{p['thumb_filename']}"
                if p.get("thumb_filename")
                else None
            ),
        )
        for p in snap.photos
    ]
    return TVSnapshotDetail(
        **snapshot_to_summary(snap).model_dump(),
        photos=photos,
    )


@router.get("/tvs/{tv_id}/snapshots", response_model=list[TVSnapshotSummary])
async def list_tv_snapshots(
    tv_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> list[TVSnapshotSummary]:
    tv = await session.get(FrameTV, tv_id)
    if tv is None:
        raise HTTPException(status_code=404, detail="Frame TV not found")
    res = await session.execute(
        select(TVSnapshot)
        .where(TVSnapshot.tv_id == tv_id)
        .order_by(TVSnapshot.is_baseline.desc(), TVSnapshot.created_at.desc())
    )
    return [snapshot_to_summary(snap) for snap in res.scalars().all()]


@router.post(
    "/tvs/{tv_id}/snapshots",
    response_model=TVSnapshotDetail,
    status_code=status.HTTP_201_CREATED,
)
async def capture_tv_snapshot(
    tv_id: str,
    request: Request,
    payload: SnapshotCreateRequest | None = None,
) -> TVSnapshotDetail:
    body = payload or SnapshotCreateRequest()
    try:
        snap = await request.app.state.tv_manager.capture_tv_snapshot(
            tv_id=tv_id,
            name=body.name,
            is_baseline=body.is_baseline,
            include_thumbnails=body.include_thumbnails,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FrameTVTransportError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return snapshot_to_detail(snap)


@router.get("/tvs/{tv_id}/snapshots/{snapshot_id}", response_model=TVSnapshotDetail)
async def get_tv_snapshot(
    tv_id: str,
    snapshot_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> TVSnapshotDetail:
    snap = await session.get(TVSnapshot, snapshot_id)
    if snap is None or snap.tv_id != tv_id:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return snapshot_to_detail(snap)


@router.post(
    "/tvs/{tv_id}/snapshots/{snapshot_id}/set-baseline",
    response_model=TVSnapshotSummary,
)
async def set_baseline_snapshot(
    tv_id: str,
    snapshot_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> TVSnapshotSummary:
    snap = await session.get(TVSnapshot, snapshot_id)
    if snap is None or snap.tv_id != tv_id:
        raise HTTPException(status_code=404, detail="Snapshot not found")

    await session.execute(
        update(TVSnapshot).where(TVSnapshot.tv_id == tv_id).values(is_baseline=False)
    )
    snap.is_baseline = True
    await session.commit()
    await session.refresh(snap)
    return snapshot_to_summary(snap)


@router.post(
    "/tvs/{tv_id}/snapshots/{snapshot_id}/restore",
    response_model=SnapshotRestoreResult,
)
async def restore_snapshot(
    tv_id: str,
    snapshot_id: str,
    request: Request,
    payload: SnapshotRestoreRequest | None = None,
) -> SnapshotRestoreResult:
    body = payload or SnapshotRestoreRequest()
    try:
        outcome = await request.app.state.tv_manager.restore_tv_snapshot(
            tv_id=tv_id,
            snapshot_id=snapshot_id,
            pause_rotation=body.pause_rotation,
            cleanup_app_uploads=body.cleanup_app_uploads,
            reupload_if_missing=body.reupload_if_missing,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FrameTVTransportError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return SnapshotRestoreResult(
        ok=outcome.ok,
        snapshot_id=outcome.snapshot_id,
        snapshot_name=outcome.snapshot_name,
        restored_content_id=outcome.restored_content_id,
        applied_steps=outcome.applied_steps,
        warnings=outcome.warnings,
        cleaned_content_ids=outcome.cleaned_content_ids,
        paused_rotation=outcome.paused_rotation,
    )


@router.post("/tvs/{tv_id}/restore-baseline", response_model=SnapshotRestoreResult)
async def restore_baseline_snapshot(
    tv_id: str,
    request: Request,
    payload: SnapshotRestoreRequest | None = None,
) -> SnapshotRestoreResult:
    body = payload or SnapshotRestoreRequest()
    try:
        outcome = await request.app.state.tv_manager.restore_tv_snapshot(
            tv_id=tv_id,
            snapshot_id=None,
            pause_rotation=body.pause_rotation,
            cleanup_app_uploads=body.cleanup_app_uploads,
            reupload_if_missing=body.reupload_if_missing,
        )
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FrameTVTransportError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return SnapshotRestoreResult(
        ok=outcome.ok,
        snapshot_id=outcome.snapshot_id,
        snapshot_name=outcome.snapshot_name,
        restored_content_id=outcome.restored_content_id,
        applied_steps=outcome.applied_steps,
        warnings=outcome.warnings,
        cleaned_content_ids=outcome.cleaned_content_ids,
        paused_rotation=outcome.paused_rotation,
    )


@router.get("/tvs/{tv_id}/tv-photos", response_model=list[TVPhotoEntry])
async def list_live_tv_photos(
    tv_id: str,
    request: Request,
    refresh: bool = False,
) -> list[TVPhotoEntry]:
    """List photos currently stored on the TV without persisting anything in the container."""
    try:
        photos = await request.app.state.tv_manager.list_tv_photos(tv_id, refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FrameTVTransportError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return [
        TVPhotoEntry(
            content_id=str(p.get("content_id", "")),
            category_id=p.get("category_id"),
            matte_id=p.get("matte_id"),
            portrait_matte_id=p.get("portrait_matte_id"),
            image_date=p.get("image_date"),
            width=p.get("width"),
            height=p.get("height"),
            is_app_upload=bool(p.get("is_app_upload", False)),
            is_current=bool(p.get("is_current", False)),
            thumbnail_url=(
                f"/api/tvs/{tv_id}/tv-photos/{quote(str(p.get('content_id', '')), safe='')}"
                "/thumbnail"
            ),
        )
        for p in photos
        if p.get("content_id")
    ]


@router.get("/tvs/{tv_id}/tv-photos/{content_id}/thumbnail")
async def get_live_tv_photo_thumbnail(
    tv_id: str,
    content_id: str,
    request: Request,
) -> Response:
    """Proxy a TV photo thumbnail directly from the TV in memory."""
    try:
        raw_bytes = await request.app.state.tv_manager.get_tv_photo_thumbnail(tv_id, content_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FrameTVTransportError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not raw_bytes:
        raise HTTPException(status_code=404, detail="TV photo thumbnail not available")
    return Response(
        content=raw_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.post("/tvs/{tv_id}/tv-photos/{content_id}/display")
async def display_existing_tv_photo(
    tv_id: str,
    content_id: str,
    request: Request,
    payload: DisplayTVPhotoRequest | None = None,
) -> dict[str, str | bool]:
    body = payload or DisplayTVPhotoRequest()
    try:
        paused = await request.app.state.tv_manager.display_existing_tv_photo(
            tv_id=tv_id,
            content_id=content_id,
            category_id=body.category_id,
            matte_id=body.matte_id,
            pause_rotation=body.pause_rotation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FrameTVTransportError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "content_id": content_id, "paused": paused}


@router.delete("/tvs/{tv_id}/snapshots/{snapshot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_snapshot(
    tv_id: str,
    snapshot_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    snap = await session.get(TVSnapshot, snapshot_id)
    if snap is None or snap.tv_id != tv_id:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    await session.delete(snap)
    await session.commit()
    request.app.state.tv_manager.delete_snapshot_files(snapshot_id)


@router.get("/snapshots/{snapshot_id}/thumbs/{filename}")
async def get_snapshot_thumbnail(
    snapshot_id: str,
    filename: str,
    request: Request,
) -> FileResponse:
    if (
        Path(snapshot_id).name != snapshot_id
        or Path(filename).name != filename
        or not filename.endswith(".jpg")
    ):
        raise HTTPException(status_code=400, detail="Invalid snapshot thumbnail path")

    snaps_root = request.app.state.settings.snapshots_dir.resolve()
    candidate = (snaps_root / snapshot_id / filename).resolve()
    if not candidate.is_relative_to(snaps_root) or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Snapshot thumbnail not found")
    return FileResponse(candidate, media_type="image/jpeg")
