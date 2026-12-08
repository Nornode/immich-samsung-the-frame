"""In-app 'Favorites of Favorites' CRUD endpoints per Frame TV."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session
from ..models import FrameTV, TVFavoriteAsset
from ..schemas import TVFavoriteCreate, TVFavoriteRead

router = APIRouter(prefix="/api", tags=["favorites"])


def favorite_to_schema(fav: TVFavoriteAsset) -> TVFavoriteRead:
    return TVFavoriteRead(
        id=fav.id,
        tv_id=fav.tv_id,
        asset_id=fav.asset_id,
        asset_summary=fav.asset_summary,
        preview_url=f"/api/previews/{fav.preview_filename}" if fav.preview_filename else None,
        created_at=fav.created_at,
    )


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
    return [favorite_to_schema(fav) for fav in res.scalars().all()]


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

    existing_res = await session.execute(
        select(TVFavoriteAsset).where(
            TVFavoriteAsset.tv_id == tv_id,
            TVFavoriteAsset.asset_id.in_(unique_ids),
        )
    )
    existing_by_asset = {fav.asset_id: fav for fav in existing_res.scalars().all()}

    saved: list[TVFavoriteAsset] = []
    for asset_id in unique_ids:
        existing = existing_by_asset.get(asset_id)
        if existing is not None:
            if payload.asset_summary and not existing.asset_summary:
                existing.asset_summary = payload.asset_summary
            if payload.preview_filename and not existing.preview_filename:
                existing.preview_filename = _persist_favorite_preview(
                    previews_dir, tv_id, asset_id, payload.preview_filename
                )
            saved.append(existing)
            continue

        copied_preview = _persist_favorite_preview(
            previews_dir, tv_id, asset_id, payload.preview_filename
        )
        fav = TVFavoriteAsset(
            id=str(uuid.uuid4()),
            tv_id=tv_id,
            asset_id=asset_id,
            asset_summary=payload.asset_summary,
            preview_filename=copied_preview,
        )
        session.add(fav)
        saved.append(fav)

    await session.commit()
    for fav in saved:
        await session.refresh(fav)
    return [favorite_to_schema(fav) for fav in saved]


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
