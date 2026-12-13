"""Frame TV CRUD, discovery, pairing, Art Mode control, and rotation endpoints."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..curation.selector import NoEligibleAssetsError
from ..database import get_db_session
from ..immich.client import ImmichClientError
from ..immich.connections import clear_stale_overrides, get_sources_by_tv, get_sources_for_tv
from ..models import (
    FrameTV,
    FrameTVAllowedConnection,
    ImmichConnection,
    TVQueuedArtwork,
    TVUploadLedger,
)
from ..schemas import (
    ArtModeToggleRequest,
    DiscoveredTV,
    FrameTVCreate,
    FrameTVRead,
    FrameTVUpdate,
    LedgerRestoreRequest,
    PairRequest,
    PairResult,
    QueuedArtworkRead,
    QueueNextRequest,
    RotateRequest,
    RotateResult,
    SourceOverrideRequest,
    TVStatusResult,
    UploadLedgerRead,
)
from ..tv.protocol import discover_samsung_tvs

router = APIRouter(prefix="/api/tvs", tags=["tvs"])


def ledger_to_schema(entry: TVUploadLedger) -> UploadLedgerRead:
    if entry.preview_filename:
        preview_url: str | None = f"/api/previews/{entry.preview_filename}"
    elif entry.layout_mode == "tv_photo" and entry.content_id:
        preview_url = f"/api/tvs/{entry.tv_id}/tv-photos/{entry.content_id}/thumbnail"
    else:
        preview_url = None
    return UploadLedgerRead(
        id=entry.id,
        tv_id=entry.tv_id,
        content_id=entry.content_id,
        asset_ids=entry.asset_ids,
        layout_mode=entry.layout_mode,
        source_id=entry.source_id,
        source_name=entry.source_name,
        preview_url=preview_url,
        asset_summary=entry.asset_summary,
        uploaded_at=entry.uploaded_at,
        is_managed_upload=entry.is_managed_upload,
        immich_connection_id=entry.immich_connection_id,
        immich_connection_name=entry.immich_connection_name,
        presentation=entry.presentation,
        deleted_from_tv_at=entry.deleted_from_tv_at,
    )


def queued_to_schema(entry: TVQueuedArtwork) -> QueuedArtworkRead:
    if entry.preview_filename:
        preview_url: str | None = f"/api/previews/{entry.preview_filename}"
    elif entry.layout_mode == "tv_photo" and entry.tv_photo and entry.tv_photo.get("content_id"):
        cid = entry.tv_photo["content_id"]
        preview_url = f"/api/tvs/{entry.tv_id}/tv-photos/{cid}/thumbnail"
    else:
        preview_url = None
    return QueuedArtworkRead(
        id=entry.id,
        tv_id=entry.tv_id,
        immich_connection_id=entry.immich_connection_id,
        immich_connection_name=entry.immich_connection_name,
        asset_ids=entry.asset_ids,
        layout_mode=entry.layout_mode,
        source_id=entry.source_id,
        source_name=entry.source_name,
        preview_url=preview_url,
        asset_summary=entry.asset_summary,
        presentation=entry.presentation,
        queued_at=entry.queued_at,
    )


def tv_to_schema(tv: FrameTV, sources_count: int | None = None) -> FrameTVRead:
    active_uploads = [u for u in tv.uploads if u.deleted_from_tv_at is None]
    latest = active_uploads[0] if active_uploads else (tv.uploads[0] if tv.uploads else None)
    return FrameTVRead(
        id=tv.id,
        name=tv.name,
        ip_address=tv.ip_address,
        port=tv.port,
        mac_address=tv.mac_address,
        model_year=tv.model_year,
        transport_type=tv.transport_type,
        paired=tv.paired,
        enabled=tv.enabled,
        paused=tv.paused,
        rotation_interval_minutes=tv.rotation_interval_minutes,
        keep_uploads=tv.keep_uploads,
        active_hours_start=tv.active_hours_start,
        active_hours_end=tv.active_hours_end,
        landscape_matte_mode=tv.landscape_matte_mode,
        samsung_matte_id=tv.samsung_matte_id,
        matte_color=tv.matte_color,
        matte_size_pct=tv.matte_size_pct,
        portrait_pairing_enabled=tv.portrait_pairing_enabled,
        active_source_override_id=tv.active_source_override_id,
        restrict_connections=tv.restrict_connections,
        allowed_connection_ids=tv.allowed_connection_ids,
        last_rotated_at=tv.last_rotated_at,
        last_status=tv.last_status,
        last_error=tv.last_error,
        created_at=tv.created_at,
        updated_at=tv.updated_at,
        current_upload=ledger_to_schema(latest) if latest else None,
        queued_artwork=queued_to_schema(tv.queued_artwork) if tv.queued_artwork else None,
        sources_count=len(tv.sources) if sources_count is None else sources_count,
        snapshots_count=len(tv.snapshots),
    )


async def _validate_allowed_connection_ids(
    session: AsyncSession, connection_ids: list[str]
) -> list[str]:
    unique_ids = list(dict.fromkeys(cid.strip() for cid in connection_ids if cid.strip()))
    for cid in unique_ids:
        if await session.get(ImmichConnection, cid) is None:
            raise HTTPException(status_code=404, detail=f"Immich connection {cid} not found")
    return unique_ids


async def _load_tv_or_404(session: AsyncSession, tv_id: str) -> FrameTV:
    res = await session.execute(
        select(FrameTV)
        .options(
            selectinload(FrameTV.sources),
            selectinload(FrameTV.uploads),
            selectinload(FrameTV.snapshots),
            selectinload(FrameTV.queued_artwork),
            selectinload(FrameTV.allowed_connection_links),
        )
        .where(FrameTV.id == tv_id)
    )
    tv = res.scalar_one_or_none()
    if tv is None:
        raise HTTPException(status_code=404, detail="Frame TV not found")
    return tv


@router.get("", response_model=list[FrameTVRead])
async def list_tvs(session: AsyncSession = Depends(get_db_session)) -> list[FrameTVRead]:
    res = await session.execute(
        select(FrameTV)
        .options(
            selectinload(FrameTV.sources),
            selectinload(FrameTV.uploads),
            selectinload(FrameTV.snapshots),
            selectinload(FrameTV.queued_artwork),
            selectinload(FrameTV.allowed_connection_links),
        )
        .order_by(FrameTV.created_at)
    )
    tvs = list(res.scalars().all())
    by_tv = await get_sources_by_tv(session, tvs)
    return [tv_to_schema(tv, sources_count=len(by_tv[tv.id])) for tv in tvs]


@router.post("", response_model=FrameTVRead, status_code=status.HTTP_201_CREATED)
async def create_tv(
    payload: FrameTVCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> FrameTVRead:
    settings = request.app.state.settings
    if payload.transport_type == "mock" and not settings.allow_mock_tv:
        raise HTTPException(
            status_code=400,
            detail="Simulated mock TVs are disabled (set ALLOW_MOCK_TV=true to enable)",
        )

    tv_id = str(uuid.uuid4())
    token_file = (
        str(settings.tokens_dir / f"tv_{tv_id}.token")
        if payload.transport_type == "samsung"
        else None
    )
    allowed_ids = (
        await _validate_allowed_connection_ids(session, payload.allowed_connection_ids)
        if payload.allowed_connection_ids
        else []
    )
    tv = FrameTV(
        id=tv_id,
        name=payload.name.strip(),
        ip_address=payload.ip_address.strip(),
        port=payload.port,
        mac_address=payload.mac_address.strip() if payload.mac_address else None,
        model_year=payload.model_year,
        transport_type=payload.transport_type,
        token_file=token_file,
        paired=(payload.transport_type == "mock"),
        enabled=payload.enabled,
        paused=payload.paused,
        rotation_interval_minutes=payload.rotation_interval_minutes,
        keep_uploads=payload.keep_uploads,
        active_hours_start=payload.active_hours_start,
        active_hours_end=payload.active_hours_end,
        landscape_matte_mode=payload.landscape_matte_mode,
        samsung_matte_id=payload.samsung_matte_id,
        matte_color=payload.matte_color,
        matte_size_pct=payload.matte_size_pct,
        portrait_pairing_enabled=payload.portrait_pairing_enabled,
        restrict_connections=payload.restrict_connections,
        last_status="paired" if payload.transport_type == "mock" else "unpaired",
    )
    if allowed_ids:
        tv.allowed_connection_links = [
            FrameTVAllowedConnection(tv_id=tv_id, connection_id=cid) for cid in allowed_ids
        ]
    session.add(tv)
    await session.commit()

    tv = await _load_tv_or_404(session, tv_id)
    await request.app.state.scheduler.sync_tv_job(tv)
    await request.app.state.ha_service.publish_tv_discovery_and_state(tv.id)
    return tv_to_schema(tv, sources_count=len(await get_sources_for_tv(session, tv)))


@router.post("/discover", response_model=list[DiscoveredTV])
async def discover_tvs() -> list[DiscoveredTV]:
    found = await discover_samsung_tvs()
    return [DiscoveredTV(**item) for item in found]


@router.get("/{tv_id}", response_model=FrameTVRead)
async def get_tv(tv_id: str, session: AsyncSession = Depends(get_db_session)) -> FrameTVRead:
    tv = await _load_tv_or_404(session, tv_id)
    return tv_to_schema(tv, sources_count=len(await get_sources_for_tv(session, tv)))


@router.put("/{tv_id}", response_model=FrameTVRead)
async def update_tv(
    tv_id: str,
    payload: FrameTVUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> FrameTVRead:
    tv = await _load_tv_or_404(session, tv_id)
    updates = payload.model_dump(exclude_unset=True)
    if (
        updates.get("transport_type") == "mock"
        and not request.app.state.settings.allow_mock_tv
    ):
        raise HTTPException(
            status_code=400,
            detail="Simulated mock TVs are disabled (set ALLOW_MOCK_TV=true to enable)",
        )

    allowed_ids_update = updates.pop("allowed_connection_ids", None)
    restrictions_changed = "restrict_connections" in updates or allowed_ids_update is not None

    for field, value in updates.items():
        if isinstance(value, str) and field in {"name", "ip_address", "mac_address"}:
            value = value.strip()
        setattr(tv, field, value)

    if allowed_ids_update is not None:
        validated_ids = await _validate_allowed_connection_ids(session, allowed_ids_update)
        tv.allowed_connection_links = [
            FrameTVAllowedConnection(tv_id=tv.id, connection_id=cid) for cid in validated_ids
        ]

    cleared_queue_files: tuple[str | None, str | None] | None = None
    if restrictions_changed:
        await session.flush()
        await clear_stale_overrides(session)
        if (
            tv.queued_artwork is not None
            and tv.queued_artwork.layout_mode != "tv_photo"
            and not tv.is_connection_allowed(tv.queued_artwork.immich_connection_id)
        ):
            cleared_queue_files = (
                tv.queued_artwork.jpeg_filename,
                tv.queued_artwork.preview_filename,
            )
            await session.delete(tv.queued_artwork)
            tv.queued_artwork = None

    await session.commit()
    if cleared_queue_files is not None:
        request.app.state.tv_manager.delete_queued_files(*cleared_queue_files)
    session.expire_all()
    tv = await _load_tv_or_404(session, tv_id)
    await request.app.state.scheduler.sync_tv_job(tv)
    await request.app.state.ha_service.publish_tv_discovery_and_state(tv.id)
    return tv_to_schema(tv, sources_count=len(await get_sources_for_tv(session, tv)))


@router.delete("/{tv_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tv(
    tv_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    tv = await _load_tv_or_404(session, tv_id)
    token_path = Path(tv.token_file) if tv.token_file else None
    preview_files = [
        request.app.state.settings.previews_dir / u.preview_filename
        for u in tv.uploads
        if u.preview_filename
    ]
    snapshot_ids = [s.id for s in tv.snapshots]
    queued_jpeg = tv.queued_artwork.jpeg_filename if tv.queued_artwork else None
    queued_preview = tv.queued_artwork.preview_filename if tv.queued_artwork else None

    request.app.state.scheduler.remove_tv_job(tv_id)
    await request.app.state.ha_service.remove_tv_discovery(tv_id)
    await session.delete(tv)
    await session.commit()

    if token_path and token_path.exists():
        token_path.unlink(missing_ok=True)
    for pf in preview_files:
        if pf.exists():
            pf.unlink(missing_ok=True)
    for sid in snapshot_ids:
        request.app.state.tv_manager.delete_snapshot_files(sid)
    request.app.state.tv_manager.delete_queued_files(queued_jpeg, queued_preview)


@router.post("/{tv_id}/pair", response_model=PairResult)
async def pair_tv(
    tv_id: str,
    request: Request,
    payload: PairRequest | None = None,
) -> PairResult:
    timeout = payload.timeout_seconds if payload else 35
    paired, art_supported, message = await request.app.state.tv_manager.pair_tv(
        tv_id, timeout=timeout
    )
    if message == "Frame TV not found":
        raise HTTPException(status_code=404, detail=message)
    return PairResult(ok=paired, paired=paired, art_supported=art_supported, message=message)


@router.get("/{tv_id}/status", response_model=TVStatusResult)
async def get_tv_status(
    tv_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> TVStatusResult:
    await _load_tv_or_404(session, tv_id)
    live_state = await request.app.state.tv_manager.sync_live_status_and_artwork(tv_id)
    session.expire_all()
    tv = await _load_tv_or_404(session, tv_id)

    active_uploads = [u for u in tv.uploads if u.deleted_from_tv_at is None]
    latest = active_uploads[0] if active_uploads else (tv.uploads[0] if tv.uploads else None)
    return TVStatusResult(
        tv_id=tv.id,
        power_state=live_state.value,
        last_status=tv.last_status,
        last_error=tv.last_error,
        last_rotated_at=tv.last_rotated_at,
        next_run_at=request.app.state.scheduler.get_next_run_time(tv.id),
        current_upload=ledger_to_schema(latest) if latest else None,
    )


@router.post("/{tv_id}/rotate", response_model=RotateResult)
async def rotate_tv_now(
    tv_id: str,
    request: Request,
    payload: RotateRequest | None = None,
) -> RotateResult:
    force_wake = payload.force_wake if payload else False
    outcome = await request.app.state.tv_manager.rotate_tv(
        tv_id=tv_id, manual=True, force_wake=force_wake
    )
    if outcome.status == "not_found":
        raise HTTPException(status_code=404, detail=outcome.message)
    return RotateResult(
        status=outcome.status,
        message=outcome.message,
        upload=ledger_to_schema(outcome.ledger_entry) if outcome.ledger_entry else None,
        cleaned_content_ids=outcome.cleaned_content_ids,
    )


@router.post("/{tv_id}/queue", response_model=QueuedArtworkRead)
async def queue_next_tv_artwork(
    tv_id: str,
    request: Request,
    payload: QueueNextRequest | None = None,
) -> QueuedArtworkRead:
    body = payload or QueueNextRequest()
    try:
        queued = await request.app.state.tv_manager.queue_next_artwork(
            tv_id=tv_id,
            asset_ids=body.asset_ids,
            layout_mode=body.layout_mode,
            source_id=body.source_id,
            source_name=body.source_name,
            asset_summary=body.asset_summary,
            immich_connection_id=body.immich_connection_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except NoEligibleAssetsError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ImmichClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return queued_to_schema(queued)


@router.delete("/{tv_id}/queue", status_code=status.HTTP_204_NO_CONTENT)
async def clear_queued_tv_artwork(
    tv_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await _load_tv_or_404(session, tv_id)
    await request.app.state.tv_manager.clear_queued_artwork(tv_id)


@router.post("/{tv_id}/pause", response_model=FrameTVRead)
async def pause_tv(
    tv_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> FrameTVRead:
    tv = await _load_tv_or_404(session, tv_id)
    tv.paused = True
    await session.commit()
    tv = await _load_tv_or_404(session, tv_id)
    await request.app.state.scheduler.sync_tv_job(tv)
    await request.app.state.ha_service.publish_tv_discovery_and_state(tv.id)
    return tv_to_schema(tv, sources_count=len(await get_sources_for_tv(session, tv)))


@router.post("/{tv_id}/resume", response_model=FrameTVRead)
async def resume_tv(
    tv_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> FrameTVRead:
    tv = await _load_tv_or_404(session, tv_id)
    tv.paused = False
    await session.commit()
    tv = await _load_tv_or_404(session, tv_id)
    await request.app.state.scheduler.sync_tv_job(tv)
    await request.app.state.ha_service.publish_tv_discovery_and_state(tv.id)
    return tv_to_schema(tv, sources_count=len(await get_sources_for_tv(session, tv)))


@router.post("/{tv_id}/source-override", response_model=FrameTVRead)
async def set_source_override(
    tv_id: str,
    payload: SourceOverrideRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> FrameTVRead:
    tv = await _load_tv_or_404(session, tv_id)
    eligible = await get_sources_for_tv(session, tv)
    if payload.source_id:
        if payload.source_id not in {s.id for s in eligible}:
            raise HTTPException(status_code=404, detail="Curation source not found for this TV")
        tv.active_source_override_id = payload.source_id
    else:
        tv.active_source_override_id = None

    await session.commit()
    tv = await _load_tv_or_404(session, tv_id)
    await request.app.state.ha_service.publish_tv_discovery_and_state(tv.id)
    return tv_to_schema(tv, sources_count=len(eligible))


@router.post("/{tv_id}/artmode")
async def toggle_art_mode(
    tv_id: str,
    payload: ArtModeToggleRequest,
    request: Request,
) -> dict[str, bool]:
    try:
        ok = await request.app.state.tv_manager.set_art_mode(tv_id, payload.enabled)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": ok, "enabled": payload.enabled}


@router.get("/{tv_id}/history", response_model=list[UploadLedgerRead])
async def get_tv_history(
    tv_id: str,
    limit: int = 25,
    session: AsyncSession = Depends(get_db_session),
) -> list[UploadLedgerRead]:
    await _load_tv_or_404(session, tv_id)
    res = await session.execute(
        select(TVUploadLedger)
        .where(TVUploadLedger.tv_id == tv_id)
        .order_by(TVUploadLedger.uploaded_at.desc())
        .limit(max(1, min(100, limit)))
    )
    return [ledger_to_schema(row) for row in res.scalars().all()]


@router.post("/{tv_id}/history/{ledger_id}/restore", response_model=RotateResult)
async def restore_tv_history_entry(
    tv_id: str,
    ledger_id: str,
    request: Request,
    payload: LedgerRestoreRequest | None = None,
    session: AsyncSession = Depends(get_db_session),
) -> RotateResult:
    body = payload or LedgerRestoreRequest()
    outcome = await request.app.state.tv_manager.restore_ledger_entry(
        tv_id=tv_id,
        ledger_id=ledger_id,
        force_wake=body.force_wake,
        pause_rotation=body.pause_rotation,
    )
    if outcome.status == "not_found":
        raise HTTPException(status_code=404, detail=outcome.message)

    if body.pause_rotation and outcome.status == "restored":
        tv = await _load_tv_or_404(session, tv_id)
        await request.app.state.scheduler.sync_tv_job(tv)
        await request.app.state.ha_service.publish_tv_discovery_and_state(tv.id)

    return RotateResult(
        status=outcome.status,
        message=outcome.message,
        upload=ledger_to_schema(outcome.ledger_entry) if outcome.ledger_entry else None,
        cleaned_content_ids=outcome.cleaned_content_ids,
    )
