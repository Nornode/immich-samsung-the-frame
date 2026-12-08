"""Curation source CRUD and non-destructive 4K preview endpoints."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..composer.edits import PhotoEditConfig
from ..composer.pipeline import StyleConfig, compose_frame_artwork
from ..curation.selector import CurationSelector, NoEligibleAssetsError, format_asset_summary
from ..database import get_db_session, get_setting_map
from ..immich.client import ImmichClient, ImmichClientError
from ..models import CurationSource, FrameTV
from ..schemas import (
    CurationSourceCreate,
    CurationSourceRead,
    CurationSourceUpdate,
    PreviewComposeRequest,
    PreviewComposeResult,
)

router = APIRouter(prefix="/api", tags=["sources"])


def source_to_schema(src: CurationSource) -> CurationSourceRead:
    return CurationSourceRead(
        id=src.id,
        tv_id=src.tv_id,
        name=src.name,
        source_type=src.source_type,  # type: ignore[arg-type]
        weight=src.weight,
        enabled=src.enabled,
        config=src.config,
        created_at=src.created_at,
        updated_at=src.updated_at,
    )


@router.get("/tvs/{tv_id}/sources", response_model=list[CurationSourceRead])
async def list_tv_sources(
    tv_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> list[CurationSourceRead]:
    tv = await session.get(FrameTV, tv_id)
    if tv is None:
        raise HTTPException(status_code=404, detail="Frame TV not found")
    res = await session.execute(
        select(CurationSource)
        .where(CurationSource.tv_id == tv_id)
        .order_by(CurationSource.created_at)
    )
    return [source_to_schema(src) for src in res.scalars().all()]


@router.post(
    "/tvs/{tv_id}/sources",
    response_model=CurationSourceRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_tv_source(
    tv_id: str,
    payload: CurationSourceCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> CurationSourceRead:
    tv = await session.get(FrameTV, tv_id)
    if tv is None:
        raise HTTPException(status_code=404, detail="Frame TV not found")

    src = CurationSource(
        id=str(uuid.uuid4()),
        tv_id=tv_id,
        name=payload.name.strip(),
        source_type=payload.source_type,
        weight=payload.weight,
        enabled=payload.enabled,
        config_json=json.dumps(payload.config.model_dump()),
    )
    session.add(src)
    await session.commit()
    await session.refresh(src)
    await request.app.state.ha_service.publish_tv_discovery_and_state(tv_id)
    return source_to_schema(src)


@router.put("/sources/{source_id}", response_model=CurationSourceRead)
async def update_source(
    source_id: str,
    payload: CurationSourceUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> CurationSourceRead:
    src = await session.get(CurationSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Curation source not found")

    if payload.name is not None:
        src.name = payload.name.strip()
    if payload.source_type is not None:
        src.source_type = payload.source_type
    if payload.weight is not None:
        src.weight = payload.weight
    if payload.enabled is not None:
        src.enabled = payload.enabled
    if payload.config is not None:
        src.config_json = json.dumps(payload.config.model_dump())

    await session.commit()
    await session.refresh(src)
    await request.app.state.ha_service.publish_tv_discovery_and_state(src.tv_id)
    return source_to_schema(src)


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    src = await session.get(CurationSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Curation source not found")
    tv_id = src.tv_id
    await session.delete(src)
    await session.commit()
    await request.app.state.ha_service.publish_tv_discovery_and_state(tv_id)


@router.post("/preview/compose", response_model=PreviewComposeResult)
async def preview_compose(
    payload: PreviewComposeRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> PreviewComposeResult:
    """Preview a 4K-composed image or diptych in the Web UI without uploading to the TV."""
    settings_map = await get_setting_map(session)
    immich_url = settings_map.get("immich_url", "").strip()
    immich_api_key = settings_map.get("immich_api_key", "").strip()
    jpeg_quality = int(settings_map.get("jpeg_quality", "92") or 92)

    tv: FrameTV | None = None
    if payload.tv_id:
        res = await session.execute(
            select(FrameTV)
            .options(selectinload(FrameTV.sources))
            .where(FrameTV.id == payload.tv_id)
        )
        tv = res.scalar_one_or_none()
        if tv is None:
            raise HTTPException(status_code=404, detail="Frame TV not found")

    ad_hoc_source = None
    sources: list[CurationSource] = []
    if payload.source_id:
        src = await session.get(CurationSource, payload.source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="Curation source not found")
        ad_hoc_source = (src.source_type, src.name, src.config)
    elif payload.source_type:
        cfg = payload.config.model_dump() if payload.config else {}
        ad_hoc_source = (payload.source_type, f"Preview ({payload.source_type})", cfg)
    elif tv is not None:
        sources = list(tv.sources)
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide source_id, source_type, or tv_id with configured sources",
        )

    needs_immich = (
        ad_hoc_source[0] != "tv_photos"
        if ad_hoc_source is not None
        else any(s.enabled and s.source_type != "tv_photos" for s in sources)
    )
    if (not immich_url or not immich_api_key) and needs_immich:
        raise HTTPException(
            status_code=400,
            detail="Immich URL and API key must be configured in Settings first",
        )

    fields_set = payload.model_fields_set
    style = StyleConfig(
        landscape_matte_mode=(
            payload.landscape_matte_mode
            if "landscape_matte_mode" in fields_set or tv is None
            else tv.landscape_matte_mode
        ),
        matte_color=(
            payload.matte_color
            if "matte_color" in fields_set or tv is None
            else tv.matte_color
        ),
        matte_size_pct=(
            payload.matte_size_pct
            if "matte_size_pct" in fields_set or tv is None
            else tv.matte_size_pct
        ),
        jpeg_quality=jpeg_quality,
    )
    pairing = (
        payload.portrait_pairing_enabled
        if "portrait_pairing_enabled" in fields_set or tv is None
        else tv.portrait_pairing_enabled
    )

    source_tv_id = tv.id if tv is not None else None
    try:
        if immich_url and immich_api_key:
            async with ImmichClient(
                immich_url, immich_api_key, transport=request.app.state.immich_transport
            ) as immich:
                selector = CurationSelector(immich)
                batch = await selector.select_for_tv(
                    session=session,
                    tv_id=None,  # Previews never mutate AssetHistory
                    sources=sources,
                    portrait_pairing_enabled=pairing,
                    ad_hoc_source=ad_hoc_source,
                    source_tv_id=source_tv_id,
                )
                raw_pairs = []
                if batch.kind == "immich":
                    for asset, faces in zip(batch.assets, batch.faces_per_asset, strict=True):
                        raw_bytes = await immich.download_best_image(asset)
                        raw_pairs.append((raw_bytes, faces))
        else:
            selector = CurationSelector(None)
            batch = await selector.select_for_tv(
                session=session,
                tv_id=None,
                sources=sources,
                portrait_pairing_enabled=pairing,
                ad_hoc_source=ad_hoc_source,
                source_tv_id=source_tv_id,
            )
            raw_pairs = []
    except NoEligibleAssetsError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ImmichClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if batch.kind == "tv_photo" and batch.tv_photo is not None:
        photo = batch.tv_photo
        content_id = str(photo["content_id"])
        snap_id = str(photo.get("snapshot_id") or "")
        thumb_name = photo.get("thumb_filename")
        data_url = ""
        if snap_id and thumb_name:
            thumb_path = request.app.state.settings.snapshots_dir / snap_id / str(thumb_name)
            if thumb_path.is_file():
                encoded_jpg = base64.b64encode(thumb_path.read_bytes()).decode("ascii")
                data_url = f"data:image/jpeg;base64,{encoded_jpg}"
        if not data_url:
            svg = (
                "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1920 1080'>"
                "<rect width='1920' height='1080' fill='#1c1b1f'/>"
                "<text x='960' y='520' fill='#e6e1e5' font-size='48' "
                f"font-family='sans-serif' text-anchor='middle'>TV Photo · {content_id}</text>"
                "<text x='960' y='590' fill='#cac4d0' font-size='28' "
                "font-family='sans-serif' text-anchor='middle'>"
                "Thumbnail not captured in snapshot</text>"
                "</svg>"
            )
            encoded_svg = base64.b64encode(svg.encode("utf-8")).decode("ascii")
            data_url = f"data:image/svg+xml;base64,{encoded_svg}"
        snap_label = photo.get("snapshot_name") or "TV Snapshot"
        return PreviewComposeResult(
            layout_mode="tv_photo",
            preview_data_url=data_url,
            source_id=batch.source_id,
            source_name=batch.source_name,
            asset_ids=[],
            asset_summary=f"TV Photo · {content_id} ({snap_label})",
            width=int(photo.get("width") or 3840),
            height=int(photo.get("height") or 2160),
            fit_fallback=False,
        )

    composed = await asyncio.to_thread(
        compose_frame_artwork,
        raw_pairs,
        batch.mode,
        StyleConfig(
            landscape_matte_mode=style.landscape_matte_mode,
            matte_color=style.matte_color,
            matte_size_pct=style.matte_size_pct,
            jpeg_quality=style.jpeg_quality,
            edits=PhotoEditConfig.from_source_config(batch.source_config),
        ),
    )
    encoded_webp = base64.b64encode(composed.preview_webp_bytes).decode("ascii")
    return PreviewComposeResult(
        layout_mode=composed.layout_mode,
        preview_data_url=f"data:image/webp;base64,{encoded_webp}",
        source_id=batch.source_id,
        source_name=batch.source_name,
        asset_ids=[str(a["id"]) for a in batch.assets],
        asset_summary=format_asset_summary(batch.assets),
        width=composed.width,
        height=composed.height,
        fit_fallback=composed.fit_fallback,
    )
