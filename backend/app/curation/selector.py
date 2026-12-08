"""Runtime curation selector for choosing next artwork(s) from Immich."""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..immich.client import ImmichClient
from ..models import AssetHistory, CurationSource, TVFavoriteAsset, TVSnapshot

logger = logging.getLogger(__name__)

# EXIF orientation codes 5-8 represent 90/270 degree rotations that swap width and height
_EXIF_SWAP_ORIENTATIONS = {"5", "6", "7", "8"}


class NoEligibleAssetsError(RuntimeError):
    """Raised when none of the configured sources yield any eligible image assets."""


@dataclass(slots=True)
class SelectionBatch:
    """Selected asset(s) and their detected faces ready for 4K composition."""

    mode: str  # "landscape" | "diptych" | "matted_fit" | "tv_photo"
    source_id: str | None
    source_name: str
    assets: list[dict[str, Any]]
    faces_per_asset: list[list[dict[str, Any]]]
    source_config: dict[str, Any] = field(default_factory=dict)
    kind: str = "immich"  # "immich" | "tv_photo"
    tv_photo: dict[str, Any] | None = None


def is_screenshot_asset(asset: dict[str, Any]) -> bool:
    """Detect probable screenshots from filename/path hints."""
    name = str(asset.get("originalFileName") or "").lower()
    path = str(asset.get("originalPath") or "").lower()
    return "screenshot" in name or "screen shot" in name or "/screenshots/" in path


def get_asset_orientation(asset: dict[str, Any]) -> str | None:
    """Return 'landscape', 'portrait', or None when dimensions are unavailable."""
    exif = asset.get("exifInfo") or {}
    width = exif.get("exifImageWidth") or asset.get("width")
    height = exif.get("exifImageHeight") or asset.get("height")
    if not width or not height:
        return None
    w = int(width)
    h = int(height)
    if w <= 0 or h <= 0:
        return None
    orientation = str(exif.get("orientation") or "").strip()
    if orientation in _EXIF_SWAP_ORIENTATIONS:
        w, h = h, w
    return "landscape" if w >= h else "portrait"


def format_asset_summary(assets: list[dict[str, Any]]) -> str:
    """Create a concise human-readable caption summarizing selected assets."""
    parts: list[str] = []
    for asset in assets:
        exif = asset.get("exifInfo") or {}
        dt_raw = exif.get("dateTimeOriginal") or asset.get("fileCreatedAt") or ""
        date_str = str(dt_raw)[:10] if dt_raw else ""
        city = exif.get("city") or ""
        country = exif.get("country") or ""
        loc = ", ".join(x for x in (city, country) if x)
        filename = asset.get("originalFileName") or asset.get("id", "")[:8]
        details = " · ".join(x for x in (date_str, loc) if x)
        parts.append(f"{filename} ({details})" if details else str(filename))
    return " + ".join(parts)


def _weighted_source_order(
    sources: list[CurationSource], rng: random.Random
) -> list[CurationSource]:
    """Order sources via weighted sampling without replacement."""
    pool = list(sources)
    ordered: list[CurationSource] = []
    while pool:
        weights = [max(1, int(src.weight or 1)) for src in pool]
        chosen = rng.choices(pool, weights=weights, k=1)[0]
        ordered.append(chosen)
        pool.remove(chosen)
    return ordered


def _parse_asset_timestamp(asset: dict[str, Any]) -> float:
    exif = asset.get("exifInfo") or {}
    raw = exif.get("dateTimeOriginal") or asset.get("fileCreatedAt") or ""
    if not raw:
        return 0.0
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _parse_iso_date(value: Any) -> date | None:
    if not value:
        return None
    raw = str(value).strip()
    if len(raw) >= 10:
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            return None
    return None


def _on_this_day_window(year: int, today: date, window_days: int) -> tuple[date, date] | None:
    """Return inclusive (start_date, end_date) for `today`'s month/day in `year`."""
    try:
        center = date(year, today.month, today.day)
    except ValueError:
        # Feb 29 in a non-leap year: skip for exact-day mode, or center window on Feb 28 / Mar 1.
        if window_days <= 0:
            return None
        return (
            date(year, 2, 28) - timedelta(days=window_days - 1),
            date(year, 3, 1) + timedelta(days=window_days - 1),
        )
    delta = timedelta(days=window_days)
    return center - delta, center + delta


class CurationSelector:
    """Selects eligible single landscape, paired portrait, or TV snapshot assets for a Frame TV."""

    def __init__(self, immich: ImmichClient | None, rng: random.Random | None = None) -> None:
        self.immich = immich
        self.rng = rng or random.Random()

    def _require_immich(self) -> ImmichClient:
        if self.immich is None:
            raise RuntimeError("Immich client is required for Immich curation sources")
        return self.immich

    async def _fetch_favorites_of_favorites(
        self,
        session: AsyncSession,
        tv_id: str | None,
        config: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if not tv_id:
            return []
        res = await session.execute(
            select(TVFavoriteAsset.asset_id).where(TVFavoriteAsset.tv_id == tv_id)
        )
        asset_ids = [str(row[0]) for row in res.all() if row[0]]
        if not asset_ids:
            return []

        immich = self._require_immich()
        sem = asyncio.Semaphore(6)

        async def _load_one(aid: str) -> dict[str, Any] | None:
            async with sem:
                try:
                    return await immich.get_asset_details(aid)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Failed loading TV favorite asset %s: %s", aid, exc)
                    return None

        loaded = await asyncio.gather(*(_load_one(aid) for aid in asset_ids))
        require_immich_fav = bool(config.get("require_immich_favorite", False))
        exclude_screenshots = config.get("exclude_screenshots", True)
        deduped: dict[str, dict[str, Any]] = {}
        for asset in loaded:
            if not isinstance(asset, dict) or not asset.get("id"):
                continue
            if asset.get("type") and asset.get("type") != "IMAGE":
                continue
            if asset.get("isTrashed") or asset.get("isArchived"):
                continue
            if require_immich_fav and not asset.get("isFavorite"):
                continue
            if exclude_screenshots and is_screenshot_asset(asset):
                continue
            deduped[str(asset["id"])] = asset
        return list(deduped.values())

    async def _select_tv_photo_from_snapshot(
        self,
        session: AsyncSession,
        source_tv_id: str | None,
        history_tv_id: str | None,
        config: dict[str, Any],
    ) -> dict[str, Any] | None:
        if not source_tv_id:
            return None
        snapshot_id = config.get("snapshot_id")
        snap: TVSnapshot | None = None
        if snapshot_id:
            snap = await session.get(TVSnapshot, str(snapshot_id))
            if snap is not None and snap.tv_id != source_tv_id:
                snap = None
        if snap is None:
            res = await session.execute(
                select(TVSnapshot)
                .where(TVSnapshot.tv_id == source_tv_id)
                .order_by(TVSnapshot.is_baseline.desc(), TVSnapshot.created_at.desc())
                .limit(1)
            )
            snap = res.scalar_one_or_none()
        if snap is None:
            return None

        category_filter = str(config.get("tv_photo_category") or "my_photos")
        candidates: list[dict[str, Any]] = []
        for photo in snap.photos:
            cid = str(photo.get("content_id") or "").strip()
            if not cid or photo.get("is_app_upload"):
                continue
            if category_filter == "my_photos":
                cat = str(photo.get("category_id") or "")
                if cat != "MY-C0002" and not cid.startswith("MY_F"):
                    continue
            candidates.append(
                {
                    "id": f"tv_photo:{cid}",
                    "content_id": cid,
                    "category_id": photo.get("category_id"),
                    "matte_id": photo.get("matte_id"),
                    "portrait_matte_id": photo.get("portrait_matte_id"),
                    "image_date": photo.get("image_date"),
                    "width": photo.get("width"),
                    "height": photo.get("height"),
                    "thumb_filename": photo.get("thumb_filename"),
                    "snapshot_id": snap.id,
                    "snapshot_name": snap.name,
                }
            )
        if not candidates:
            return None
        prioritized = await self._prioritize_unseen(session, history_tv_id, candidates)
        return prioritized[0]

    async def fetch_candidates_for_source(
        self, source_type: str, config: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Query Immich for candidate image assets matching a curation source definition."""
        raw_assets: list[dict[str, Any]] = []
        if source_type == "album":
            album_ids = [str(a) for a in config.get("album_ids", []) if a]
            if not album_ids:
                return []
            # Pick across all configured albums in this source
            for album_id in album_ids:
                raw_assets.extend(await self.immich.get_album_assets(album_id))
        elif source_type == "favorites":
            fav_filters = {**config, "is_favorite": True}
            raw_assets = await self.immich.search_random(filters=fav_filters, size=50)
        elif source_type == "smart_search":
            query = str(config.get("query") or "").strip()
            if not query:
                return []
            if config.get("on_this_day"):
                raw_assets = await self._fetch_on_this_day_candidates(
                    "smart_search", config, query=query
                )
            else:
                raw_assets = await self.immich.search_smart(query, filters=config, size=50)
        elif source_type == "memories":
            query = str(config.get("query") or "").strip()
            has_metadata_filters = any(
                [
                    config.get("is_favorite") is not None,
                    bool(config.get("person_ids")),
                    config.get("rating_min") is not None,
                    bool(config.get("taken_after")),
                    bool(config.get("taken_before")),
                    bool(config.get("city")),
                    bool(config.get("country")),
                    int(config.get("on_this_day_window_days") or 0) > 0,
                ]
            )
            if query:
                raw_assets = await self._fetch_on_this_day_candidates(
                    "smart_search", config, query=query
                )
            elif has_metadata_filters:
                raw_assets = await self._fetch_on_this_day_candidates("random_filter", config)
            else:
                raw_assets = await self.immich.get_memories_for_today()
        elif source_type == "random_filter":
            if config.get("on_this_day"):
                raw_assets = await self._fetch_on_this_day_candidates("random_filter", config)
            else:
                raw_assets = await self.immich.search_random(filters=config, size=50)
        elif source_type == "recent":
            days = max(1, min(3650, int(config.get("recent_days") or 30)))
            cutoff = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            recent_filters = {**config, "taken_after": cutoff}
            raw_assets = await self.immich.search_random(filters=recent_filters, size=50)
        else:
            logger.warning("Unknown curation source_type: %s", source_type)
            return []

        exclude_screenshots = config.get("exclude_screenshots", True)
        deduped: dict[str, dict[str, Any]] = {}
        for asset in raw_assets:
            asset_id = asset.get("id")
            if not asset_id:
                continue
            if asset.get("type") and asset.get("type") != "IMAGE":
                continue
            if asset.get("isTrashed") or asset.get("isArchived"):
                continue
            if exclude_screenshots and is_screenshot_asset(asset):
                continue
            deduped[str(asset_id)] = asset
        return list(deduped.values())

    async def _fetch_on_this_day_candidates(
        self,
        source_type: str,
        config: dict[str, Any],
        query: str = "",
        today: date | None = None,
    ) -> list[dict[str, Any]]:
        """Query Immich across all past years for photos taken on `today`'s month/day."""
        target = today or date.today()
        if target.year <= 1:
            return []

        window_days = max(0, min(3, int(config.get("on_this_day_window_days") or 0)))
        after_bound = _parse_iso_date(config.get("taken_after"))
        before_bound = _parse_iso_date(config.get("taken_before"))

        end_year = target.year - 1
        if before_bound is not None and before_bound.year < end_year:
            end_year = before_bound.year

        if after_bound is not None:
            start_year = after_bound.year
        else:
            earliest_year = await self.immich.get_earliest_asset_year(config)
            start_year = earliest_year if earliest_year is not None else max(1970, target.year - 30)

        if start_year > end_year:
            return []

        windows: list[tuple[date, date]] = []
        for year in range(start_year, end_year + 1):
            win = _on_this_day_window(year, target, window_days)
            if win is None:
                continue
            start_d, end_d = win
            if after_bound is not None and end_d < after_bound:
                continue
            if before_bound is not None and start_d > before_bound:
                continue
            if after_bound is not None and start_d < after_bound:
                start_d = after_bound
            if before_bound is not None and end_d > before_bound:
                end_d = before_bound
            if start_d <= end_d:
                windows.append((start_d, end_d))

        if not windows:
            return []

        sem = asyncio.Semaphore(6)

        async def _query_window(start_d: date, end_d: date) -> list[dict[str, Any]]:
            win_filters = {
                **config,
                "taken_after": f"{start_d.isoformat()}T00:00:00Z",
                "taken_before": f"{end_d.isoformat()}T23:59:59Z",
            }
            async with sem:
                if source_type == "smart_search":
                    return await self.immich.search_smart(query, filters=win_filters, size=25)
                return await self.immich.search_random(filters=win_filters, size=25)

        batches = await asyncio.gather(*(_query_window(s, e) for s, e in windows))
        combined: list[dict[str, Any]] = []
        for batch in batches:
            combined.extend(batch)
        return combined

    async def _prioritize_unseen(
        self,
        session: AsyncSession,
        tv_id: str | None,
        candidates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Return unseen candidates shuffled first; reset pool history if all were shown."""
        if not tv_id:
            shuffled = list(candidates)
            self.rng.shuffle(shuffled)
            return shuffled

        res = await session.execute(
            select(AssetHistory.asset_id).where(AssetHistory.tv_id == tv_id)
        )
        seen_ids = {row[0] for row in res.all()}
        unseen = [c for c in candidates if str(c["id"]) not in seen_ids]
        if unseen:
            self.rng.shuffle(unseen)
            return unseen

        # All candidates in this pool were already shown: clear history for these IDs and reshuffle
        candidate_ids = [str(c["id"]) for c in candidates]
        if candidate_ids:
            await session.execute(
                delete(AssetHistory).where(
                    AssetHistory.tv_id == tv_id,
                    AssetHistory.asset_id.in_(candidate_ids),
                )
            )
            await session.flush()
        shuffled = list(candidates)
        self.rng.shuffle(shuffled)
        return shuffled

    async def _ensure_details(self, asset: dict[str, Any]) -> dict[str, Any]:
        """Fetch full asset metadata if EXIF dimensions are missing (common in smart search)."""
        if get_asset_orientation(asset) is not None and asset.get("exifInfo"):
            return asset
        try:
            details = await self.immich.get_asset_details(str(asset["id"]))
            if details:
                return details
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not enrich asset details for %s: %s", asset.get("id"), exc)
        return asset

    def _pick_companion_portrait(
        self, primary: dict[str, Any], pool: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        primary_id = str(primary["id"])
        primary_ts = _parse_asset_timestamp(primary)
        portraits = [
            cand
            for cand in pool
            if str(cand["id"]) != primary_id and get_asset_orientation(cand) == "portrait"
        ]
        if not portraits:
            return None
        if primary_ts > 0:
            # Prefer a companion photo taken close in time (e.g. same outing/event),
            # sampling randomly among top 5 closest matches for pleasant variety.
            portraits.sort(key=lambda c: abs(_parse_asset_timestamp(c) - primary_ts))
            top = portraits[: min(5, len(portraits))]
            return self.rng.choice(top)
        return self.rng.choice(portraits)

    async def select_for_tv(
        self,
        session: AsyncSession,
        tv_id: str | None,
        sources: list[CurationSource],
        portrait_pairing_enabled: bool = True,
        ad_hoc_source: tuple[str, str, dict[str, Any]] | None = None,
        source_tv_id: str | None = None,
    ) -> SelectionBatch:
        """Select next landscape, portrait-pair, or TV snapshot artwork from configured sources."""
        effective_tv_id = source_tv_id or tv_id
        if ad_hoc_source is not None:
            src_type, src_name, src_cfg = ad_hoc_source
            source_attempts: list[tuple[str | None, str, str, dict[str, Any]]] = [
                (None, src_name, src_type, src_cfg)
            ]
        else:
            enabled_sources = [s for s in sources if s.enabled]
            if not enabled_sources:
                raise NoEligibleAssetsError("No enabled curation sources configured for this TV")
            ordered = _weighted_source_order(enabled_sources, self.rng)
            source_attempts = [(s.id, s.name, s.source_type, s.config) for s in ordered]

        for source_id, source_name, src_type, src_cfg in source_attempts:
            if src_type == "tv_photos":
                chosen_tv_photo = await self._select_tv_photo_from_snapshot(
                    session=session,
                    source_tv_id=effective_tv_id,
                    history_tv_id=tv_id,
                    config=src_cfg,
                )
                if chosen_tv_photo is None:
                    logger.info("Source '%s' (tv_photos) returned 0 snapshot photos", source_name)
                    continue
                return SelectionBatch(
                    mode="tv_photo",
                    source_id=source_id,
                    source_name=source_name,
                    assets=[],
                    faces_per_asset=[],
                    source_config=src_cfg,
                    kind="tv_photo",
                    tv_photo=chosen_tv_photo,
                )

            if src_type == "favorites_of_favorites":
                candidates = await self._fetch_favorites_of_favorites(
                    session=session,
                    tv_id=effective_tv_id,
                    config=src_cfg,
                )
            else:
                candidates = await self.fetch_candidates_for_source(src_type, src_cfg)

            if not candidates:
                logger.info("Source '%s' (%s) returned 0 image candidates", source_name, src_type)
                continue

            prioritized = await self._prioritize_unseen(session, tv_id, candidates)
            primary = await self._ensure_details(prioritized[0])
            orientation = get_asset_orientation(primary)

            if orientation == "portrait":
                if portrait_pairing_enabled:
                    # Enrich up to 12 remaining candidates if orientation isn't already known
                    enriched_pool: list[dict[str, Any]] = []
                    for cand in prioritized[1:13]:
                        enriched_pool.append(await self._ensure_details(cand))
                    companion = self._pick_companion_portrait(primary, enriched_pool)
                    if companion is not None:
                        faces_left = await self.immich.get_asset_faces(str(primary["id"]))
                        faces_right = await self.immich.get_asset_faces(str(companion["id"]))
                        return SelectionBatch(
                            mode="diptych",
                            source_id=source_id,
                            source_name=source_name,
                            assets=[primary, companion],
                            faces_per_asset=[faces_left, faces_right],
                            source_config=src_cfg,
                        )

                faces = await self.immich.get_asset_faces(str(primary["id"]))
                return SelectionBatch(
                    mode="matted_fit",
                    source_id=source_id,
                    source_name=source_name,
                    assets=[primary],
                    faces_per_asset=[faces],
                    source_config=src_cfg,
                )

            # Landscape or unknown orientation -> compose as landscape
            faces = await self.immich.get_asset_faces(str(primary["id"]))
            return SelectionBatch(
                mode="landscape",
                source_id=source_id,
                source_name=source_name,
                assets=[primary],
                faces_per_asset=[faces],
                source_config=src_cfg,
            )

        raise NoEligibleAssetsError("All enabled curation sources returned zero eligible photos")
