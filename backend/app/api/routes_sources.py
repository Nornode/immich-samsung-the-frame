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
    if not immich_url or not immich_api_key:
        raise HTTPException(
            status_code=400,
            detail="Immich URL and API key must be configured in Settings first",
        )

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

    try:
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
            )
            raw_pairs = []
            for asset, faces in zip(batch.assets, batch.faces_per_asset, strict=True):
                raw_bytes = await immich.download_best_image(asset)
                raw_pairs.append((raw_bytes, faces))
    except NoEligibleAssetsError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ImmichClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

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
