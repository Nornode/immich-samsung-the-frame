"""Curation source CRUD and non-destructive 4K preview endpoints."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..composer.edits import PhotoEditConfig
from ..composer.pipeline import (
    StyleConfig,
    build_presentation_snapshot,
    compose_frame_artwork,
    style_from_presentation,
)
from ..composer.samsung_matte import render_samsung_matte_preview
from ..composer.smart_crop import normalize_image
from ..curation.selector import CurationSelector, NoEligibleAssetsError, format_asset_summary
from ..database import get_db_session, get_setting_map
from ..immich.client import ImmichClientError
from ..immich.connections import (
    ImmichClientPool,
    clear_stale_overrides,
    default_connection_id,
    get_sources_for_tv,
    load_connections,
)
from ..models import (
    IMMICH_SOURCE_TYPES,
    CurationSource,
    CurationSourceTV,
    FrameTV,
    ImmichConnection,
)
from ..schemas import (
    CurationSourceCreate,
    CurationSourceRead,
    CurationSourceUpdate,
    PreviewComposeRequest,
    PreviewComposeResult,
)
from ..tv.protocol import FrameTVTransportError

router = APIRouter(prefix="/api", tags=["sources"])


def source_to_schema(
    src: CurationSource, connection_names: dict[str, str] | None = None
) -> CurationSourceRead:
    names = connection_names or {}
    return CurationSourceRead(
        id=src.id,
        tv_id=src.tv_id,
        immich_connection_id=src.immich_connection_id,
        immich_connection_name=names.get(src.immich_connection_id or ""),
        target_all_tvs=src.target_all_tvs,
        target_tv_ids=src.target_tv_ids,
        name=src.name,
        source_type=src.source_type,  # type: ignore[arg-type]
        weight=src.weight,
        enabled=src.enabled,
        config=src.config,
        created_at=src.created_at,
        updated_at=src.updated_at,
    )


async def _connection_names(session: AsyncSession) -> dict[str, str]:
    res = await session.execute(select(ImmichConnection.id, ImmichConnection.name))
    return {row[0]: row[1] for row in res.all()}


async def _publish_all_tvs(request: Request, session: AsyncSession) -> None:
    for tv_id in [row[0] for row in (await session.execute(select(FrameTV.id))).all()]:
        await request.app.state.ha_service.publish_tv_discovery_and_state(tv_id)


async def _resolve_connection(
    session: AsyncSession, connection_id: str | None
) -> str | None:
    """Validate an explicit connection id, or fall back to the default account."""
    if connection_id:
        if await session.get(ImmichConnection, connection_id) is None:
            raise HTTPException(status_code=404, detail="Immich connection not found")
        return connection_id
    return await default_connection_id(session)


async def _apply_targeting(
    session: AsyncSession,
    src: CurationSource,
    *,
    home_tv_id: str | None,
    target_all_tvs: bool | None,
    target_tv_ids: list[str] | None,
) -> None:
    """Set where an Immich source shows up and validate TV account locks (fail-closed)."""
    if src.source_type not in IMMICH_SOURCE_TYPES:
        src.target_all_tvs = False
        src.target_tv_links = []
        src.tv_id = home_tv_id or src.tv_id
        return

    if target_all_tvs is not None:
        src.target_all_tvs = target_all_tvs
    if target_all_tvs or target_tv_ids is not None:
        ids = list(dict.fromkeys(target_tv_ids or []))
        if src.target_all_tvs:
            ids = []
        for tv_id in ids:
            if await session.get(FrameTV, tv_id) is None:
                raise HTTPException(status_code=404, detail=f"Frame TV {tv_id} not found")
        src.target_tv_links = [CurationSourceTV(source_id=src.id, tv_id=tv_id) for tv_id in ids]
        src.tv_id = None
    elif home_tv_id is not None and not src.target_all_tvs and not src.target_tv_links:
        src.tv_id = home_tv_id

    # Explicitly targeted TVs must accept this account.
    eff_conn = src.immich_connection_id
    explicit = set(src.target_tv_ids) | ({src.tv_id} if src.tv_id else set())
    for tv_id in explicit:
        tv = await session.get(FrameTV, tv_id)
        if tv is not None and not tv.is_connection_allowed(eff_conn):
            raise HTTPException(
                status_code=400,
                detail=f"TV '{tv.name}' is locked to other Immich accounts",
            )


@router.get("/sources", response_model=list[CurationSourceRead])
async def list_sources(
    connection_id: str | None = None,
    tv_id: str | None = None,
    session: AsyncSession = Depends(get_db_session),
) -> list[CurationSourceRead]:
    names = await _connection_names(session)
    if tv_id:
        tv = await session.get(FrameTV, tv_id)
        if tv is None:
            raise HTTPException(status_code=404, detail="Frame TV not found")
        sources = await get_sources_for_tv(session, tv)
    else:
        res = await session.execute(select(CurationSource).order_by(CurationSource.created_at))
        sources = list(res.scalars().all())
    if connection_id:
        sources = [s for s in sources if s.immich_connection_id == connection_id]
    return [source_to_schema(src, names) for src in sources]


@router.post(
    "/sources",
    response_model=CurationSourceRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_source(
    payload: CurationSourceCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> CurationSourceRead:
    if payload.source_type not in IMMICH_SOURCE_TYPES:
        raise HTTPException(
            status_code=400,
            detail="TV-specific sources must be created via /api/tvs/{tv_id}/sources",
        )
    return await _create_source(request, session, payload, home_tv_id=None)


async def _create_source(
    request: Request,
    session: AsyncSession,
    payload: CurationSourceCreate,
    home_tv_id: str | None,
) -> CurationSourceRead:
    is_immich = payload.source_type in IMMICH_SOURCE_TYPES
    conn_id = (
        await _resolve_connection(session, payload.immich_connection_id) if is_immich else None
    )
    src = CurationSource(
        id=str(uuid.uuid4()),
        tv_id=home_tv_id,
        immich_connection_id=conn_id,
        name=payload.name.strip(),
        source_type=payload.source_type,
        weight=payload.weight,
        enabled=payload.enabled,
        config_json=json.dumps(payload.config.model_dump()),
    )
    if is_immich:
        await _apply_targeting(
            session,
            src,
            home_tv_id=home_tv_id,
            target_all_tvs=payload.target_all_tvs,
            target_tv_ids=payload.target_tv_ids or None,
        )
    session.add(src)
    await session.commit()
    await session.refresh(src)
    await _publish_all_tvs(request, session)
    return source_to_schema(src, await _connection_names(session))


@router.get("/tvs/{tv_id}/sources", response_model=list[CurationSourceRead])
async def list_tv_sources(
    tv_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> list[CurationSourceRead]:
    tv = await session.get(FrameTV, tv_id)
    if tv is None:
        raise HTTPException(status_code=404, detail="Frame TV not found")
    names = await _connection_names(session)
    return [source_to_schema(src, names) for src in await get_sources_for_tv(session, tv)]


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
    return await _create_source(request, session, payload, home_tv_id=tv_id)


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
    if payload.immich_connection_id is not None and src.source_type in IMMICH_SOURCE_TYPES:
        src.immich_connection_id = await _resolve_connection(session, payload.immich_connection_id)

    if src.source_type in IMMICH_SOURCE_TYPES and (
        payload.target_all_tvs is not None
        or payload.target_tv_ids is not None
        or payload.immich_connection_id is not None
    ):
        await _apply_targeting(
            session,
            src,
            home_tv_id=None,
            target_all_tvs=payload.target_all_tvs,
            target_tv_ids=payload.target_tv_ids,
        )

    await session.flush()
    await clear_stale_overrides(session)
    await session.commit()
    await session.refresh(src)
    await _publish_all_tvs(request, session)
    return source_to_schema(src, await _connection_names(session))


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    src = await session.get(CurationSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Curation source not found")
    await session.delete(src)
    await session.flush()
    await clear_stale_overrides(session)
    await session.commit()
    await _publish_all_tvs(request, session)


@router.post("/preview/compose", response_model=PreviewComposeResult)
async def preview_compose(
    payload: PreviewComposeRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> PreviewComposeResult:
    """Preview a 4K-composed image or diptych in the Web UI without uploading to the TV."""
    settings_map = await get_setting_map(session)
    jpeg_quality = int(settings_map.get("jpeg_quality", "92") or 92)
    connections = await load_connections(session)

    tv: FrameTV | None = None
    if payload.tv_id:
        res = await session.execute(
            select(FrameTV)
            .options(selectinload(FrameTV.allowed_connection_links))
            .where(FrameTV.id == payload.tv_id)
        )
        tv = res.scalar_one_or_none()
        if tv is None:
            raise HTTPException(status_code=404, detail="Frame TV not found")

    ad_hoc_source = None
    ad_hoc_connection_id: str | None = payload.immich_connection_id
    sources: list[CurationSource] = []
    if payload.source_id:
        src = await session.get(CurationSource, payload.source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="Curation source not found")
        ad_hoc_source = (src.source_type, src.name, src.config)
        ad_hoc_connection_id = src.immich_connection_id
    elif payload.source_type:
        cfg = payload.config.model_dump() if payload.config else {}
        ad_hoc_source = (payload.source_type, f"Preview ({payload.source_type})", cfg)
    elif tv is not None:
        sources = await get_sources_for_tv(session, tv)
        if tv.active_source_override_id:
            matched = [s for s in sources if s.id == tv.active_source_override_id]
            if matched:
                sources = matched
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
    if not connections and needs_immich:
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
        samsung_matte_id=(
            payload.samsung_matte_id
            if "samsung_matte_id" in fields_set and payload.samsung_matte_id is not None
            else (tv.samsung_matte_id if tv is not None else "none")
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
    allowed_conn_filter = (
        set(tv.allowed_connection_ids) if (tv and tv.restrict_connections) else None
    )
    pinned_ids = [aid for aid in (payload.asset_ids or []) if aid]
    if pinned_ids:
        if not connections:
            raise HTTPException(
                status_code=400,
                detail="Immich URL and API key must be configured in Settings first",
            )
        try:
            async with ImmichClientPool(
                connections, transport=request.app.state.immich_transport
            ) as pool:
                resolved_conn = pool.resolve(ad_hoc_connection_id)
                if resolved_conn is None:
                    raise HTTPException(status_code=404, detail="Immich connection not found")
                if tv is not None and not tv.is_connection_allowed(resolved_conn.id):
                    raise HTTPException(
                        status_code=400,
                        detail=f"TV '{tv.name}' is locked to other Immich accounts",
                    )
                immich = await pool.client_for(resolved_conn.id)
                pinned_assets: list[dict] = []
                raw_pairs: list[tuple[bytes, list[dict]]] = []
                for aid in pinned_ids[:2]:
                    asset = await immich.get_asset_details(aid)
                    if not asset or not asset.get("id"):
                        asset = {"id": aid}
                    faces = await immich.get_asset_faces(aid)
                    raw_bytes = await immich.download_best_image(asset)
                    pinned_assets.append(asset)
                    raw_pairs.append((raw_bytes, faces))
        except ImmichClientError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        src_cfg = ad_hoc_source[2] if ad_hoc_source is not None else {}
        src_name = ad_hoc_source[1] if ad_hoc_source is not None else "Live Preview"
        mode = "diptych" if (len(raw_pairs) == 2 and pairing) else "landscape"
        if mode == "landscape" and len(raw_pairs) == 2:
            raw_pairs = [raw_pairs[0]]
            pinned_assets = [pinned_assets[0]]

        pinned_style = StyleConfig(
            landscape_matte_mode=style.landscape_matte_mode,
            samsung_matte_id=style.samsung_matte_id,
            matte_color=style.matte_color,
            matte_size_pct=style.matte_size_pct,
            jpeg_quality=style.jpeg_quality,
            edits=PhotoEditConfig.from_source_config(src_cfg),
        )
        composed = await asyncio.to_thread(
            compose_frame_artwork,
            raw_pairs,
            mode,
            pinned_style,
        )
        encoded_webp = base64.b64encode(composed.preview_webp_bytes).decode("ascii")
        return PreviewComposeResult(
            immich_connection_id=resolved_conn.id,
            immich_connection_name=resolved_conn.name,
            layout_mode=composed.layout_mode,
            preview_data_url=f"data:image/webp;base64,{encoded_webp}",
            source_id=payload.source_id,
            source_name=src_name,
            asset_ids=[str(a["id"]) for a in pinned_assets],
            asset_summary=format_asset_summary(pinned_assets),
            width=composed.width,
            height=composed.height,
            fit_fallback=composed.fit_fallback,
            presentation=build_presentation_snapshot(pinned_style, composed.layout_mode, pairing),
        )
    tv_photo_fetcher = (
        (lambda: request.app.state.tv_manager.list_tv_photos(tv.id))
        if tv is not None
        else None
    )
    resolved_conn_id: str | None = None
    resolved_conn_name: str | None = None
    try:
        async with ImmichClientPool(
            connections, transport=request.app.state.immich_transport
        ) as pool:
            selector = CurationSelector(None, tv_photo_fetcher=tv_photo_fetcher, pool=pool)
            batch = await selector.select_for_tv(
                session=session,
                tv_id=None,  # Previews never mutate AssetHistory
                sources=sources,
                portrait_pairing_enabled=pairing,
                ad_hoc_source=ad_hoc_source,
                source_tv_id=source_tv_id,
                ad_hoc_connection_id=ad_hoc_connection_id,
                allowed_connection_ids=allowed_conn_filter,
            )
            raw_pairs = []
            if batch.kind == "immich":
                immich = await pool.client_for(batch.immich_connection_id)
                resolved_conn = pool.resolve(batch.immich_connection_id)
                resolved_conn_id = resolved_conn.id if resolved_conn else None
                resolved_conn_name = resolved_conn.name if resolved_conn else None
                for asset, faces in zip(batch.assets, batch.faces_per_asset, strict=True):
                    raw_bytes = await immich.download_best_image(asset)
                    raw_pairs.append((raw_bytes, faces))
    except NoEligibleAssetsError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ImmichClientError, FrameTVTransportError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if batch.kind == "tv_photo" and batch.tv_photo is not None:
        photo = batch.tv_photo
        content_id = str(photo["content_id"])
        snap_id = str(photo.get("snapshot_id") or "")
        thumb_name = photo.get("thumb_filename")
        raw_thumb_bytes: bytes | None = None
        if snap_id and thumb_name:
            thumb_path = request.app.state.settings.snapshots_dir / snap_id / str(thumb_name)
            if thumb_path.is_file():
                raw_thumb_bytes = thumb_path.read_bytes()
        if raw_thumb_bytes is None and tv is not None:
            try:
                raw_thumb_bytes = await request.app.state.tv_manager.get_tv_photo_thumbnail(
                    tv.id, content_id
                )
            except FrameTVTransportError:
                raw_thumb_bytes = None

        data_url = ""
        if raw_thumb_bytes:
            try:
                img = normalize_image(raw_thumb_bytes)
                rendered = render_samsung_matte_preview(
                    img, photo.get("matte_id"), canvas_size=(960, 540)
                )
                buf = io.BytesIO()
                rendered.save(buf, format="WEBP", quality=84, method=4)
                encoded_webp = base64.b64encode(buf.getvalue()).decode("ascii")
                data_url = f"data:image/webp;base64,{encoded_webp}"
            except Exception:  # noqa: BLE001
                encoded_jpg = base64.b64encode(raw_thumb_bytes).decode("ascii")
                data_url = f"data:image/jpeg;base64,{encoded_jpg}"
        if not data_url:
            svg = (
                "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1920 1080'>"
                "<rect width='1920' height='1080' fill='#1c1b1f'/>"
                "<text x='960' y='520' fill='#e6e1e5' font-size='48' "
                f"font-family='sans-serif' text-anchor='middle'>TV Photo · {content_id}</text>"
                "<text x='960' y='590' fill='#cac4d0' font-size='28' "
                "font-family='sans-serif' text-anchor='middle'>"
                "Thumbnail not available from TV</text>"
                "</svg>"
            )
            encoded_svg = base64.b64encode(svg.encode("utf-8")).decode("ascii")
            data_url = f"data:image/svg+xml;base64,{encoded_svg}"
        snap_label = photo.get("snapshot_name")
        asset_summary = (
            f"TV Photo · {content_id} ({snap_label})"
            if snap_label
            else f"TV Photo · {content_id}"
        )
        return PreviewComposeResult(
            layout_mode="tv_photo",
            preview_data_url=data_url,
            source_id=batch.source_id,
            source_name=batch.source_name,
            asset_ids=[],
            asset_summary=asset_summary,
            width=int(photo.get("width") or 3840),
            height=int(photo.get("height") or 2160),
            fit_fallback=False,
        )

    effective_style = style_from_presentation(
        batch.presentation,
        StyleConfig(
            landscape_matte_mode=style.landscape_matte_mode,
            samsung_matte_id=style.samsung_matte_id,
            matte_color=style.matte_color,
            matte_size_pct=style.matte_size_pct,
            jpeg_quality=style.jpeg_quality,
            edits=PhotoEditConfig.from_source_config(batch.source_config),
        ),
    )
    composed = await asyncio.to_thread(
        compose_frame_artwork,
        raw_pairs,
        batch.mode,
        effective_style,
    )
    encoded_webp = base64.b64encode(composed.preview_webp_bytes).decode("ascii")
    return PreviewComposeResult(
        immich_connection_id=resolved_conn_id,
        immich_connection_name=resolved_conn_name,
        layout_mode=composed.layout_mode,
        preview_data_url=f"data:image/webp;base64,{encoded_webp}",
        source_id=batch.source_id,
        source_name=batch.source_name,
        asset_ids=[str(a["id"]) for a in batch.assets],
        asset_summary=format_asset_summary(batch.assets),
        width=composed.width,
        height=composed.height,
        fit_fallback=composed.fit_fallback,
        presentation=build_presentation_snapshot(effective_style, composed.layout_mode, pairing),
    )
