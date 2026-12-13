"""In-app 'Favorites of Favorites' CRUD endpoints per Frame TV."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session
from ..immich.connections import default_connection_id
from ..models import FrameTV, ImmichConnection, TVFavoriteAsset, TVUploadLedger
from ..schemas import TVFavoriteCreate, TVFavoriteRead

router = APIRouter(prefix="/api", tags=["favorites"])


def favorite_to_schema(
    fav: TVFavoriteAsset, connection_names: dict[str, str] | None = None
) -> TVFavoriteRead:
    names = connection_names or {}
    return TVFavoriteRead(
        id=fav.id,
        tv_id=fav.tv_id,
        immich_connection_id=fav.immich_connection_id,
        immich_connection_name=names.get(fav.immich_connection_id or ""),
        asset_id=fav.asset_id,
        asset_summary=fav.asset_summary,
        preview_url=f"/api/previews/{fav.preview_filename}" if fav.preview_filename else None,
        presentation=fav.presentation,
        created_at=fav.created_at,
    )


async def _connection_names(session: AsyncSession) -> dict[str, str]:
    res = await session.execute(select(ImmichConnection.id, ImmichConnection.name))
    return {row[0]: row[1] for row in res.all()}


def _persist_favorite_preview(
    previews_dir: Path,
    tv_id: str,
    asset_id: str,
    source_filename: str | None,
) -> str | None:
    if not source_filename:
        return None
    safe_name = Path(source_filename).name
    src_path = previews_dir / safe_name
    if not src_path.is_file():
        return None
    previews_dir.mkdir(parents=True, exist_ok=True)
    ext = src_path.suffix or ".webp"
    dest_name = f"fav_{tv_id[:8]}_{asset_id[:16]}_{uuid.uuid4().hex[:6]}{ext}"
    shutil.copy2(src_path, previews_dir / dest_name)
    return dest_name


@router.get("/tvs/{tv_id}/favorites", response_model=list[TVFavoriteRead])
async def list_tv_favorites(
    tv_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> list[TVFavoriteRead]:
    tv = await session.get(FrameTV, tv_id)
    if tv is None:
        raise HTTPException(status_code=404, detail="Frame TV not found")
    res = await session.execute(
        select(TVFavoriteAsset)
        .where(TVFavoriteAsset.tv_id == tv_id)
        .order_by(TVFavoriteAsset.created_at.desc())
    )
    names = await _connection_names(session)
    return [favorite_to_schema(fav, names) for fav in res.scalars().all()]


@router.post(
    "/tvs/{tv_id}/favorites",
    response_model=list[TVFavoriteRead],
    status_code=status.HTTP_201_CREATED,
)
async def add_tv_favorites(
    tv_id: str,
    payload: TVFavoriteCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> list[TVFavoriteRead]:
    tv = await session.get(FrameTV, tv_id)
    if tv is None:
        raise HTTPException(status_code=404, detail="Frame TV not found")

    previews_dir = request.app.state.settings.previews_dir
    unique_ids = list(dict.fromkeys(aid.strip() for aid in payload.asset_ids if aid.strip()))
    if not unique_ids:
        raise HTTPException(status_code=400, detail="At least one asset_id is required")

    conn_id = payload.immich_connection_id
    if conn_id is not None:
        if await session.get(ImmichConnection, conn_id) is None:
            raise HTTPException(status_code=404, detail="Immich connection not found")
    else:
        conn_id = await default_connection_id(session)
    if conn_id is not None and not tv.is_connection_allowed(conn_id):
        raise HTTPException(
            status_code=400,
            detail=f"TV '{tv.name}' is locked to other Immich accounts",
        )

    existing_res = await session.execute(
        select(TVFavoriteAsset).where(
            TVFavoriteAsset.tv_id == tv_id,
            TVFavoriteAsset.asset_id.in_(unique_ids),
        )
    )
    existing_by_asset = {fav.asset_id: fav for fav in existing_res.scalars().all()}

    summary_parts = (
        [p.strip() for p in payload.asset_summary.split(" + ") if p.strip()]
        if payload.asset_summary
        else []
    )

    saved: list[TVFavoriteAsset] = []
    for idx, asset_id in enumerate(unique_ids):
        per_asset_summary = (
            summary_parts[idx]
            if len(summary_parts) == len(unique_ids)
            else payload.asset_summary
        )
        pres_dict = payload.presentation
        if pres_dict is None:
            ledger_res = await session.execute(
                select(TVUploadLedger)
                .where(
                    TVUploadLedger.tv_id == tv_id,
                    TVUploadLedger.asset_ids_json.contains(asset_id),
                )
                .order_by(TVUploadLedger.uploaded_at.desc())
                .limit(1)
            )
            ledger_match = ledger_res.scalar_one_or_none()
            if ledger_match is not None and ledger_match.presentation:
                pres_dict = ledger_match.presentation
            if (
                payload.immich_connection_id is None
                and ledger_match is not None
                and ledger_match.immich_connection_id
            ):
                conn_id = ledger_match.immich_connection_id
        pres_json = json.dumps(pres_dict) if isinstance(pres_dict, dict) else None

        existing = existing_by_asset.get(asset_id)
        if existing is not None:
            if per_asset_summary and not existing.asset_summary:
                existing.asset_summary = per_asset_summary
            if payload.preview_filename and not existing.preview_filename:
                existing.preview_filename = _persist_favorite_preview(
                    previews_dir, tv_id, asset_id, payload.preview_filename
                )
            if conn_id is not None and (
                payload.immich_connection_id is not None or existing.immich_connection_id is None
            ):
                existing.immich_connection_id = conn_id
            if pres_json is not None:
                existing.presentation_json = pres_json
            saved.append(existing)
            continue

        copied_preview = _persist_favorite_preview(
            previews_dir, tv_id, asset_id, payload.preview_filename
        )
        fav = TVFavoriteAsset(
            id=str(uuid.uuid4()),
            tv_id=tv_id,
            immich_connection_id=conn_id,
            asset_id=asset_id,
            asset_summary=per_asset_summary,
            preview_filename=copied_preview,
            presentation_json=pres_json,
        )
        session.add(fav)
        saved.append(fav)

    await session.commit()
    for fav in saved:
        await session.refresh(fav)
    names = await _connection_names(session)
    return [favorite_to_schema(fav, names) for fav in saved]


@router.delete("/tvs/{tv_id}/favorites/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_tv_favorite(
    tv_id: str,
    asset_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    res = await session.execute(
        select(TVFavoriteAsset).where(
            TVFavoriteAsset.tv_id == tv_id,
            TVFavoriteAsset.asset_id == asset_id,
        )
    )
    fav = res.scalar_one_or_none()
    if fav is None:
        raise HTTPException(status_code=404, detail="TV favorite not found")

    preview_filename = fav.preview_filename
    await session.delete(fav)
    await session.commit()

    if preview_filename and preview_filename.startswith("fav_"):
        p = request.app.state.settings.previews_dir / Path(preview_filename).name
        if p.is_file():
            p.unlink(missing_ok=True)
