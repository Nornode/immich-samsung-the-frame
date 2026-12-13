"""Multi-TV manager handling pairing, state-guarded rotation, and rolling cleanup."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import shutil
import time as _time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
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
from ..config import Settings
from ..curation.selector import CurationSelector, NoEligibleAssetsError, format_asset_summary
from ..database import get_setting_map
from ..immich.connections import ImmichClientPool, get_sources_for_tv, load_connections
from ..models import (
    AssetHistory,
    CurationSource,
    FrameTV,
    TVQueuedArtwork,
    TVSnapshot,
    TVUploadLedger,
)
from .protocol import (
    FrameTVTransport,
    FrameTVTransportError,
    MockFrameTransport,
    SamsungWSFrameTransport,
    TVPowerState,
    TVSnapshotData,
)

logger = logging.getLogger(__name__)

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def safe_thumb_filename(content_id: str) -> str:
    """Sanitize a Samsung TV content_id into a safe thumbnail filename."""
    cleaned = _SAFE_ID_RE.sub("_", content_id).strip("._") or "artwork"
    return f"{cleaned}.jpg"


@dataclass(slots=True)
class RotateOutcome:
    """Result returned after attempting a rotation on a Frame TV."""

    status: str
    message: str
    ledger_entry: TVUploadLedger | None = None
    cleaned_content_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RestoreOutcome:
    """Result returned after restoring a TV snapshot."""

    ok: bool
    snapshot_id: str
    snapshot_name: str
    restored_content_id: str | None = None
    applied_steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    cleaned_content_ids: list[str] = field(default_factory=list)
    paused_rotation: bool = False


def is_within_active_hours(
    start_hhmm: str | None,
    end_hhmm: str | None,
    now_time: time | None = None,
) -> bool:
    """Return True if current local time falls within optional active hours window."""
    if not start_hhmm or not end_hhmm or start_hhmm == end_hhmm:
        return True
    try:
        sh, sm = (int(p) for p in start_hhmm.split(":"))
        eh, em = (int(p) for p in end_hhmm.split(":"))
        start = time(sh, sm)
        end = time(eh, em)
    except ValueError:
        return True

    current = now_time or datetime.now().time().replace(second=0, microsecond=0)
    if start < end:
        return start <= current <= end
    # Overnight window (e.g., 08:00 to 01:00)
    return current >= start or current <= end


class FrameTVManager:
    """Coordinates pairing, live status checks, art rotation, and safe storage cleanup."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        immich_transport=None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self._immich_transport = immich_transport
        self._locks: dict[str, asyncio.Lock] = {}
        self._mock_transports: dict[str, MockFrameTransport] = {}
        self._tv_photo_list_cache: dict[str, tuple[float, list[dict]]] = {}
        self._tv_photo_thumb_cache: dict[str, tuple[float, dict[str, bytes]]] = {}
        self.on_tv_changed: Callable[[str, str, dict], Awaitable[None]] | None = None

    async def _emit_tv_changed(
        self, tv_id: str, event_type: str, details: dict | None = None
    ) -> None:
        if self.on_tv_changed is None:
            return
        try:
            await self.on_tv_changed(tv_id, event_type, details or {})
        except Exception as exc:  # noqa: BLE001
            logger.debug("on_tv_changed callback error (%s/%s): %s", tv_id, event_type, exc)

    def get_lock(self, tv_id: str) -> asyncio.Lock:
        lock = self._locks.get(tv_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[tv_id] = lock
        return lock

    def register_mock_transport(self, tv_id: str, transport: MockFrameTransport) -> None:
        """Attach an explicit MockFrameTransport instance for testing/simulation."""
        self._mock_transports[tv_id] = transport

    def get_transport(self, tv: FrameTV) -> FrameTVTransport:
        if tv.transport_type == "mock":
            if tv.id not in self._mock_transports:
                if not self.settings.allow_mock_tv:
                    raise RuntimeError(
                        "Mock TV transport is disabled (set ALLOW_MOCK_TV=true to enable)"
                    )
                self._mock_transports[tv.id] = MockFrameTransport()
            return self._mock_transports[tv.id]

        token_path = (
            Path(tv.token_file)
            if tv.token_file
            else (self.settings.tokens_dir / f"tv_{tv.id}.token")
        )
        return SamsungWSFrameTransport(
            host=tv.ip_address,
            port=tv.port,
            token_file=token_path,
        )

    async def get_live_state(self, tv: FrameTV) -> TVPowerState:
        transport = self.get_transport(tv)
        return await transport.get_state()

    async def sync_live_status_and_artwork(self, tv_id: str) -> TVPowerState:
        """Probe TV power state and reconcile current_upload with art.get_current() in Art Mode."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    raise ValueError("Frame TV not found")
                transport = self.get_transport(tv)
                power_state = await transport.get_state()
                tv.last_status = power_state.value

                if power_state == TVPowerState.ART_MODE:
                    try:
                        cur = await transport.get_current_artwork()
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("sync_live_status get_current_artwork failed: %s", exc)
                        cur = {}

                    cur_cid = str(cur.get("content_id") or "").strip()
                    if cur_cid:
                        latest_res = await session.execute(
                            select(TVUploadLedger)
                            .where(
                                TVUploadLedger.tv_id == tv.id,
                                TVUploadLedger.deleted_from_tv_at.is_(None),
                            )
                            .order_by(TVUploadLedger.uploaded_at.desc())
                            .limit(1)
                        )
                        latest = latest_res.scalar_one_or_none()
                        if latest is None or latest.content_id != cur_cid:
                            match_res = await session.execute(
                                select(TVUploadLedger)
                                .where(
                                    TVUploadLedger.tv_id == tv.id,
                                    TVUploadLedger.content_id == cur_cid,
                                    TVUploadLedger.deleted_from_tv_at.is_(None),
                                )
                                .order_by(TVUploadLedger.uploaded_at.desc())
                                .limit(1)
                            )
                            existing = match_res.scalar_one_or_none()
                            now = datetime.now(UTC)
                            if existing is not None:
                                existing.uploaded_at = now
                                tv.last_rotated_at = now
                            else:
                                snap_photo = await self._find_snapshot_photo_by_cid(
                                    session, tv.id, cur_cid
                                )
                                matte_id = (
                                    str(cur.get("matte_id") or "")
                                    or (snap_photo or {}).get("matte_id")
                                    or "none"
                                )
                                preview_name = (
                                    self._compose_tv_photo_preview(
                                        tv.id,
                                        snap_photo.get("snapshot_id"),
                                        snap_photo.get("thumb_filename"),
                                        matte_id=matte_id,
                                    )
                                    if snap_photo
                                    else None
                                )
                                snap_label = (
                                    snap_photo.get("snapshot_name") if snap_photo else "TV"
                                )
                                session.add(
                                    TVUploadLedger(
                                        tv_id=tv.id,
                                        content_id=cur_cid,
                                        asset_ids_json="[]",
                                        layout_mode="tv_photo",
                                        source_id=None,
                                        source_name="TV Display",
                                        preview_filename=preview_name,
                                        asset_summary=f"TV Photo · {cur_cid} ({snap_label})",
                                        uploaded_at=now,
                                        is_managed_upload=False,
                                    )
                                )
                                tv.last_rotated_at = now

                await session.commit()
                return power_state

    async def pair_tv(self, tv_id: str, timeout: int = 35) -> tuple[bool, bool, str]:
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    return False, False, "Frame TV not found"
                if not tv.token_file and tv.transport_type == "samsung":
                    tv.token_file = str(self.settings.tokens_dir / f"tv_{tv.id}.token")

                transport = self.get_transport(tv)
                paired, art_supported, message = await transport.pair(timeout=timeout)
                tv.paired = paired
                tv.last_error = None if paired else message
                if paired:
                    tv.last_status = "paired"
                await session.commit()

                if paired:
                    count_res = await session.execute(
                        select(func.count(TVSnapshot.id)).where(TVSnapshot.tv_id == tv.id)
                    )
                    if (count_res.scalar() or 0) == 0:
                        try:
                            await self._capture_snapshot_locked(
                                session,
                                tv,
                                transport,
                                name="Initial TV Baseline",
                                is_baseline=True,
                                include_thumbnails=True,
                            )
                            await session.commit()
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("Auto-baseline snapshot after pair skipped: %s", exc)
                    await self._emit_tv_changed(tv.id, "paired", {"art_supported": art_supported})
                return paired, art_supported, message

    async def set_art_mode(self, tv_id: str, enabled: bool) -> bool:
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    raise ValueError("Frame TV not found")
                transport = self.get_transport(tv)
                ok = await transport.set_art_mode(enabled)
                if ok:
                    tv.last_status = (
                        TVPowerState.ART_MODE.value if enabled else TVPowerState.WATCHING_TV.value
                    )
                    await session.commit()
                    await self._emit_tv_changed(
                        tv.id, "art_mode_changed", {"art_mode": enabled}
                    )
                return ok

    async def _check_or_wake_tv(
        self,
        session: AsyncSession,
        tv: FrameTV,
        transport: FrameTVTransport,
        force_wake: bool,
        action: str = "rotation",
    ) -> RotateOutcome | None:
        """Verify TV power state or wake from standby if force_wake is enabled."""
        power_state = await transport.get_state()

        if power_state == TVPowerState.WATCHING_TV and not force_wake:
            tv.last_status = TVPowerState.WATCHING_TV.value
            await session.commit()
            return RotateOutcome(
                status="skipped_watching_tv",
                message=f"TV is currently playing video/HDMI; skipping {action}",
            )

        if power_state == TVPowerState.STANDBY_OFF:
            if not force_wake:
                tv.last_status = TVPowerState.STANDBY_OFF.value
                await session.commit()
                return RotateOutcome(
                    status="skipped_standby",
                    message=f"TV is in standby/off; skipping {action}",
                )
            woke = await transport.set_art_mode(True)
            if not woke:
                tv.last_status = TVPowerState.STANDBY_OFF.value
                await session.commit()
                return RotateOutcome(
                    status="skipped_standby",
                    message="Unable to wake TV into Art Mode",
                )

        if power_state == TVPowerState.UNREACHABLE:
            tv.last_status = TVPowerState.UNREACHABLE.value
            await session.commit()
            return RotateOutcome(
                status="unreachable",
                message=f"TV {tv.name} ({tv.ip_address}) is unreachable on the network",
            )

        return None

    async def _effective_sources(self, session: AsyncSession, tv: FrameTV) -> list[CurationSource]:
        """Sources that apply to this TV (targeting + account lock + active-source override)."""
        sources = await get_sources_for_tv(session, tv)
        if tv.active_source_override_id:
            matched = [s for s in sources if s.id == tv.active_source_override_id]
            if matched:
                return matched
        return sources

    @staticmethod
    def _allowed_connection_filter(tv: FrameTV) -> set[str] | None:
        return set(tv.allowed_connection_ids) if tv.restrict_connections else None

    async def rotate_tv(
        self,
        tv_id: str,
        manual: bool = False,
        force_wake: bool = False,
    ) -> RotateOutcome:
        """Select, compose, upload, display, and clean up rolling artwork for one TV."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                res = await session.execute(
                    select(FrameTV)
                    .options(
                        selectinload(FrameTV.sources),
                        selectinload(FrameTV.queued_artwork),
                    )
                    .where(FrameTV.id == tv_id)
                )
                tv = res.scalar_one_or_none()
                if tv is None:
                    return RotateOutcome(status="not_found", message="Frame TV not found")

                if not manual and (not tv.enabled or tv.paused):
                    return RotateOutcome(status="skipped_paused", message="TV rotation is paused")

                if not manual and not is_within_active_hours(
                    tv.active_hours_start, tv.active_hours_end
                ):
                    return RotateOutcome(
                        status="skipped_quiet_hours",
                        message="Outside configured active hours",
                    )

                transport = self.get_transport(tv)

                if tv.queued_artwork is not None:
                    guard_outcome = await self._check_or_wake_tv(
                        session, tv, transport, force_wake=force_wake, action="rotation"
                    )
                    if guard_outcome is not None:
                        return guard_outcome
                    try:
                        return await self._deliver_queued_locked(
                            session, tv, transport, tv.queued_artwork
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.exception(
                            "Delivering queued artwork failed for TV %s (%s)", tv.name, tv.id
                        )
                        tv.last_error = str(exc)
                        await session.commit()
                        return RotateOutcome(status="error", message=str(exc))

                settings_map = await get_setting_map(session)
                jpeg_quality = int(settings_map.get("jpeg_quality", "92") or 92)
                connections = await load_connections(session)

                active_sources = await self._effective_sources(session, tv)

                needs_immich = any(
                    s.enabled and s.source_type != "tv_photos" for s in active_sources
                )
                if not connections and needs_immich:
                    msg = "Immich URL and API key must be configured in Settings"
                    tv.last_error = msg
                    await session.commit()
                    return RotateOutcome(status="error", message=msg)

                guard_outcome = await self._check_or_wake_tv(
                    session, tv, transport, force_wake=force_wake, action="rotation"
                )
                if guard_outcome is not None:
                    return guard_outcome

                try:
                    # Capture an automatic baseline snapshot before our very first upload
                    snap_count_res = await session.execute(
                        select(func.count(TVSnapshot.id)).where(TVSnapshot.tv_id == tv.id)
                    )
                    if (snap_count_res.scalar() or 0) == 0:
                        try:
                            await self._capture_snapshot_locked(
                                session,
                                tv,
                                transport,
                                name="Initial TV Baseline",
                                is_baseline=True,
                                include_thumbnails=True,
                            )
                            await session.flush()
                        except Exception as snap_exc:  # noqa: BLE001
                            logger.debug("Pre-rotation baseline capture skipped: %s", snap_exc)

                    async with ImmichClientPool(
                        connections, transport=self._immich_transport
                    ) as pool:
                        selector = CurationSelector(
                            None,
                            tv_photo_fetcher=lambda: self._list_tv_photos_locked(
                                session, tv, transport
                            ),
                            pool=pool,
                        )
                        batch = await selector.select_for_tv(
                            session=session,
                            tv_id=tv.id,
                            sources=active_sources,
                            portrait_pairing_enabled=tv.portrait_pairing_enabled,
                            allowed_connection_ids=self._allowed_connection_filter(tv),
                        )
                        raw_pairs = []
                        conn_id: str | None = None
                        conn_name: str | None = None
                        if batch.kind == "immich":
                            immich = await pool.client_for(batch.immich_connection_id)
                            resolved = pool.resolve(batch.immich_connection_id)
                            conn_id = resolved.id if resolved else None
                            conn_name = resolved.name if resolved else None
                            for asset, faces in zip(
                                batch.assets, batch.faces_per_asset, strict=True
                            ):
                                raw_bytes = await immich.download_best_image(asset)
                                raw_pairs.append((raw_bytes, faces))

                    now = datetime.now(UTC)
                    if batch.kind == "tv_photo" and batch.tv_photo is not None:
                        photo = batch.tv_photo
                        content_id = str(photo["content_id"])
                        await transport.display_existing_photo(
                            content_id=content_id,
                            category_id=photo.get("category_id"),
                            matte_id=photo.get("matte_id"),
                        )
                        preview_name = self._compose_tv_photo_preview(
                            tv.id,
                            photo.get("snapshot_id"),
                            photo.get("thumb_filename"),
                            matte_id=photo.get("matte_id"),
                        )
                        snap_label = photo.get("snapshot_name")
                        asset_summary = (
                            f"TV Photo · {content_id} ({snap_label})"
                            if snap_label
                            else f"TV Photo · {content_id}"
                        )
                        ledger = TVUploadLedger(
                            tv_id=tv.id,
                            content_id=content_id,
                            asset_ids_json="[]",
                            layout_mode="tv_photo",
                            source_id=batch.source_id,
                            source_name=batch.source_name,
                            preview_filename=preview_name,
                            asset_summary=asset_summary,
                            uploaded_at=now,
                            is_managed_upload=False,
                        )
                        session.add(ledger)
                        session.add(
                            AssetHistory(
                                tv_id=tv.id,
                                asset_id=f"tv_photo:{content_id}",
                                shown_at=now,
                            )
                        )
                        tv.last_rotated_at = now
                        tv.last_status = TVPowerState.ART_MODE.value
                        tv.last_error = None
                        await session.flush()

                        cleaned_ids = await self._cleanup_expired_uploads(
                            session, tv, transport, now
                        )
                        await session.commit()
                        await session.refresh(ledger)
                        await self._emit_tv_changed(
                            tv.id,
                            "rotated",
                            {
                                "content_id": content_id,
                                "layout_mode": "tv_photo",
                                "source_name": batch.source_name,
                                "asset_summary": ledger.asset_summary,
                            },
                        )
                        return RotateOutcome(
                            status="rotated",
                            message=f"Displayed existing TV photo ({content_id})",
                            ledger_entry=ledger,
                            cleaned_content_ids=cleaned_ids,
                        )

                    base_style = StyleConfig(
                        landscape_matte_mode=tv.landscape_matte_mode,
                        samsung_matte_id=tv.samsung_matte_id,
                        matte_color=tv.matte_color,
                        matte_size_pct=tv.matte_size_pct,
                        jpeg_quality=jpeg_quality,
                        edits=PhotoEditConfig.from_source_config(batch.source_config),
                    )
                    style = style_from_presentation(batch.presentation, base_style)
                    composed = await asyncio.to_thread(
                        compose_frame_artwork,
                        raw_pairs,
                        batch.mode,
                        style,
                    )

                    tv_matte = (
                        style.samsung_matte_id
                        if style.landscape_matte_mode == "samsung"
                        and composed.layout_mode == "landscape"
                        else "none"
                    )
                    content_id = await transport.upload_image(composed.jpeg_bytes, matte=tv_matte)
                    await transport.select_image(content_id, show=True)

                    preview_name = f"{tv.id}_{uuid.uuid4().hex[:12]}.webp"
                    preview_path = self.settings.previews_dir / preview_name
                    self.settings.previews_dir.mkdir(parents=True, exist_ok=True)
                    preview_path.write_bytes(composed.preview_webp_bytes)

                    asset_ids = [str(a["id"]) for a in batch.assets]
                    presentation_data = build_presentation_snapshot(
                        style, composed.layout_mode, tv.portrait_pairing_enabled
                    )
                    ledger = TVUploadLedger(
                        tv_id=tv.id,
                        content_id=content_id,
                        asset_ids_json=json.dumps(asset_ids),
                        layout_mode=composed.layout_mode,
                        source_id=batch.source_id,
                        source_name=batch.source_name,
                        preview_filename=preview_name,
                        asset_summary=format_asset_summary(batch.assets),
                        uploaded_at=now,
                        is_managed_upload=True,
                        immich_connection_id=conn_id,
                        immich_connection_name=conn_name,
                        presentation_json=json.dumps(presentation_data),
                    )
                    session.add(ledger)
                    for asset_id in asset_ids:
                        session.add(AssetHistory(tv_id=tv.id, asset_id=asset_id, shown_at=now))

                    tv.last_rotated_at = now
                    tv.last_status = TVPowerState.ART_MODE.value
                    tv.last_error = None
                    await session.flush()

                    cleaned_ids = await self._cleanup_expired_uploads(session, tv, transport, now)
                    await session.commit()
                    await session.refresh(ledger)
                    await self._emit_tv_changed(
                        tv.id,
                        "rotated",
                        {
                            "content_id": content_id,
                            "layout_mode": composed.layout_mode,
                            "source_name": batch.source_name,
                            "asset_summary": ledger.asset_summary,
                        },
                    )
                    return RotateOutcome(
                        status="rotated",
                        message=f"Displayed {composed.layout_mode} artwork ({content_id})",
                        ledger_entry=ledger,
                        cleaned_content_ids=cleaned_ids,
                    )
                except NoEligibleAssetsError as exc:
                    tv.last_error = str(exc)
                    await session.commit()
                    return RotateOutcome(status="no_assets", message=str(exc))
                except Exception as exc:  # noqa: BLE001
                    logger.exception("Rotation failed for TV %s (%s)", tv.name, tv.id)
                    tv.last_error = str(exc)
                    await session.commit()
                    return RotateOutcome(status="error", message=str(exc))

    async def _find_snapshot_photo_by_cid(
        self,
        session: AsyncSession,
        tv_id: str,
        content_id: str,
    ) -> dict | None:
        res = await session.execute(
            select(TVSnapshot)
            .where(TVSnapshot.tv_id == tv_id)
            .order_by(TVSnapshot.created_at.desc())
        )
        for snap in res.scalars().all():
            for item in snap.photos:
                if str(item.get("content_id") or "") == content_id:
                    return {
                        **item,
                        "snapshot_id": snap.id,
                        "snapshot_name": snap.name,
                    }
        return None

    def _compose_tv_photo_preview(
        self,
        tv_id: str,
        snapshot_id: str | None,
        thumb_filename: str | None,
        matte_id: str | None = None,
        prefix: str = "tv",
    ) -> str | None:
        if not snapshot_id or not thumb_filename:
            return None
        src_path = self.settings.snapshots_dir / str(snapshot_id) / str(thumb_filename)
        if not src_path.is_file():
            return None
        self.settings.previews_dir.mkdir(parents=True, exist_ok=True)
        preview_name = f"{tv_id}_{prefix}_{uuid.uuid4().hex[:12]}.webp"
        try:
            img = normalize_image(src_path.read_bytes())
            rendered = render_samsung_matte_preview(img, matte_id, canvas_size=(960, 540))
            buf = io.BytesIO()
            rendered.save(buf, format="WEBP", quality=84, method=4)
            (self.settings.previews_dir / preview_name).write_bytes(buf.getvalue())
            return preview_name
        except Exception as exc:  # noqa: BLE001
            logger.debug("Falling back to raw thumbnail preview for %s: %s", src_path, exc)
            ext = src_path.suffix or ".jpg"
            fallback_name = f"{tv_id}_{prefix}_{uuid.uuid4().hex[:12]}{ext}"
            shutil.copy2(src_path, self.settings.previews_dir / fallback_name)
            return fallback_name

    def _copy_snapshot_thumb_to_preview(
        self,
        tv_id: str,
        snapshot_id: str | None,
        thumb_filename: str | None,
        prefix: str = "tv",
        matte_id: str | None = None,
    ) -> str | None:
        return self._compose_tv_photo_preview(
            tv_id, snapshot_id, thumb_filename, matte_id=matte_id, prefix=prefix
        )

    async def _cleanup_expired_uploads(
        self,
        session: AsyncSession,
        tv: FrameTV,
        transport: FrameTVTransport,
        now: datetime,
    ) -> list[str]:
        """Delete only app-uploaded content_ids exceeding keep_uploads from TV storage."""
        res = await session.execute(
            select(TVUploadLedger)
            .where(
                TVUploadLedger.tv_id == tv.id,
                TVUploadLedger.is_managed_upload.is_(True),
                TVUploadLedger.deleted_from_tv_at.is_(None),
            )
            .order_by(TVUploadLedger.uploaded_at.desc())
        )
        active_rows = list(res.scalars().all())
        keep = max(1, int(tv.keep_uploads or 3))
        expired_rows = active_rows[keep:]
        if not expired_rows:
            return []

        expired_ids = [row.content_id for row in expired_rows]
        try:
            await transport.delete_images(expired_ids)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Failed deleting expired uploads %s from %s: %s", expired_ids, tv.name, exc
            )
            return []

        for row in expired_rows:
            row.deleted_from_tv_at = now

        # Keep preview thumbnails for recent 50 ledger rows; prune older WebP files on disk
        all_res = await session.execute(
            select(TVUploadLedger)
            .where(TVUploadLedger.tv_id == tv.id)
            .order_by(TVUploadLedger.uploaded_at.desc())
        )
        for old_row in list(all_res.scalars().all())[50:]:
            if old_row.preview_filename:
                p = self.settings.previews_dir / old_row.preview_filename
                if p.exists():
                    p.unlink(missing_ok=True)
                old_row.preview_filename = None

        return expired_ids

    async def _capture_snapshot_locked(
        self,
        session: AsyncSession,
        tv: FrameTV,
        transport: FrameTVTransport,
        name: str | None = None,
        is_baseline: bool = False,
        include_thumbnails: bool = True,
    ) -> TVSnapshot:
        """Capture TV photos & Art Mode settings while already holding the TV lock."""
        raw_snap = await transport.capture_snapshot(include_thumbnails=include_thumbnails)

        ledger_res = await session.execute(
            select(TVUploadLedger.content_id).where(TVUploadLedger.tv_id == tv.id)
        )
        app_cids = {row[0] for row in ledger_res.all()}

        count_res = await session.execute(
            select(func.count(TVSnapshot.id)).where(TVSnapshot.tv_id == tv.id)
        )
        existing_count = count_res.scalar() or 0
        make_baseline = bool(is_baseline or existing_count == 0)

        if make_baseline:
            await session.execute(
                update(TVSnapshot).where(TVSnapshot.tv_id == tv.id).values(is_baseline=False)
            )

        snap_id = str(uuid.uuid4())
        snap_dir = self.settings.snapshots_dir / snap_id
        snap_dir.mkdir(parents=True, exist_ok=True)

        current_cid = str(raw_snap.current_artwork.get("content_id") or "")
        stored_photos: list[dict] = []
        for item in raw_snap.photos:
            cid = str(item.get("content_id") or "")
            if not cid:
                continue
            thumb_filename: str | None = None
            thumb_bytes = raw_snap.thumbnails.get(cid)
            if thumb_bytes:
                thumb_filename = safe_thumb_filename(cid)
                (snap_dir / thumb_filename).write_bytes(thumb_bytes)

            stored_photos.append(
                {
                    "content_id": cid,
                    "category_id": item.get("category_id"),
                    "matte_id": item.get("matte_id"),
                    "portrait_matte_id": item.get("portrait_matte_id"),
                    "image_date": item.get("image_date"),
                    "width": item.get("width"),
                    "height": item.get("height"),
                    "is_app_upload": cid in app_cids,
                    "is_current": cid == current_cid,
                    "thumb_filename": thumb_filename,
                }
            )

        now = datetime.now(UTC)
        snap_name = (name or "").strip() or f"Snapshot {now.strftime('%Y-%m-%d %H:%M UTC')}"
        snapshot = TVSnapshot(
            id=snap_id,
            tv_id=tv.id,
            name=snap_name,
            is_baseline=make_baseline,
            current_artwork_json=json.dumps(raw_snap.current_artwork),
            artmode_settings_json=json.dumps(raw_snap.artmode_settings),
            slideshow_status_json=json.dumps(raw_snap.slideshow_status),
            photos_json=json.dumps(stored_photos),
            photo_count=len(stored_photos),
            created_at=now,
        )
        session.add(snapshot)
        return snapshot

    async def capture_tv_snapshot(
        self,
        tv_id: str,
        name: str | None = None,
        is_baseline: bool = False,
        include_thumbnails: bool = True,
    ) -> TVSnapshot:
        """Pull existing photos and Art Mode settings from a TV into a saved snapshot."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    raise ValueError("Frame TV not found")
                transport = self.get_transport(tv)
                snapshot = await self._capture_snapshot_locked(
                    session,
                    tv,
                    transport,
                    name=name,
                    is_baseline=is_baseline,
                    include_thumbnails=include_thumbnails,
                )
                await session.commit()
                await session.refresh(snapshot)
                await self._emit_tv_changed(
                    tv.id,
                    "snapshot_captured",
                    {"snapshot_id": snapshot.id, "photo_count": snapshot.photo_count},
                )
                return snapshot

    async def restore_tv_snapshot(
        self,
        tv_id: str,
        snapshot_id: str | None = None,
        pause_rotation: bool = True,
        cleanup_app_uploads: bool = True,
        reupload_if_missing: bool = True,
    ) -> RestoreOutcome:
        """Push saved Art Mode settings and active artwork from a snapshot back to the TV."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    raise ValueError("Frame TV not found")

                snapshot: TVSnapshot | None = None
                if snapshot_id:
                    snapshot = await session.get(TVSnapshot, snapshot_id)
                    if snapshot is not None and snapshot.tv_id != tv_id:
                        snapshot = None
                else:
                    res = await session.execute(
                        select(TVSnapshot)
                        .where(TVSnapshot.tv_id == tv_id)
                        .order_by(TVSnapshot.is_baseline.desc(), TVSnapshot.created_at.desc())
                        .limit(1)
                    )
                    snapshot = res.scalar_one_or_none()

                if snapshot is None:
                    raise LookupError("No snapshot found for this TV")

                transport = self.get_transport(tv)
                current_art = snapshot.current_artwork
                target_cid = str(current_art.get("content_id") or "")

                reupload_bytes: bytes | None = None
                if reupload_if_missing and target_cid:
                    for item in snapshot.photos:
                        if str(item.get("content_id")) == target_cid and item.get("thumb_filename"):
                            thumb_path = (
                                self.settings.snapshots_dir
                                / snapshot.id
                                / str(item["thumb_filename"])
                            )
                            if thumb_path.is_file():
                                reupload_bytes = thumb_path.read_bytes()
                            break

                snap_data = TVSnapshotData(
                    current_artwork=current_art,
                    artmode_settings=snapshot.artmode_settings,
                    slideshow_status=snapshot.slideshow_status,
                    photos=snapshot.photos,
                )
                report = await transport.restore_snapshot(
                    snap_data, reupload_missing_bytes=reupload_bytes
                )

                cleaned_ids: list[str] = []
                if cleanup_app_uploads:
                    active_res = await session.execute(
                        select(TVUploadLedger).where(
                            TVUploadLedger.tv_id == tv.id,
                            TVUploadLedger.deleted_from_tv_at.is_(None),
                        )
                    )
                    to_delete = [
                        row
                        for row in active_res.scalars().all()
                        if row.content_id != report.restored_content_id
                    ]
                    if to_delete:
                        cids = [row.content_id for row in to_delete]
                        try:
                            await transport.delete_images(cids)
                            now = datetime.now(UTC)
                            for row in to_delete:
                                row.deleted_from_tv_at = now
                            cleaned_ids = cids
                        except Exception as exc:  # noqa: BLE001
                            report.warnings.append(
                                f"Could not clean app uploads {cids}: {exc}"
                            )

                if report.restored_content_id:
                    now = datetime.now(UTC)
                    restored_cid = report.restored_content_id
                    existing_res = await session.execute(
                        select(TVUploadLedger)
                        .where(
                            TVUploadLedger.tv_id == tv.id,
                            TVUploadLedger.content_id == restored_cid,
                            TVUploadLedger.deleted_from_tv_at.is_(None),
                        )
                        .order_by(TVUploadLedger.uploaded_at.desc())
                        .limit(1)
                    )
                    existing_entry = existing_res.scalar_one_or_none()
                    if existing_entry is not None:
                        existing_entry.uploaded_at = now
                    else:
                        matched_photo = next(
                            (
                                item
                                for item in snapshot.photos
                                if str(item.get("content_id") or "") == target_cid
                            ),
                            None,
                        )
                        matte_id = (
                            str(current_art.get("matte_id") or "")
                            or (matched_photo or {}).get("matte_id")
                            or "none"
                        )
                        preview_name = self._compose_tv_photo_preview(
                            tv.id,
                            snapshot.id,
                            (matched_photo or {}).get("thumb_filename"),
                            matte_id=matte_id,
                            prefix="snap",
                        )
                        session.add(
                            TVUploadLedger(
                                tv_id=tv.id,
                                content_id=restored_cid,
                                asset_ids_json="[]",
                                layout_mode="tv_photo",
                                source_id=None,
                                source_name="Snapshot Restore",
                                preview_filename=preview_name,
                                asset_summary=f"TV Photo · {restored_cid} ({snapshot.name})",
                                uploaded_at=now,
                                is_managed_upload=False,
                            )
                        )
                    tv.last_rotated_at = now
                    tv.last_status = TVPowerState.ART_MODE.value

                if pause_rotation:
                    tv.paused = True
                tv.last_error = None
                await session.commit()

                await self._emit_tv_changed(
                    tv.id,
                    "snapshot_restored",
                    {
                        "snapshot_id": snapshot.id,
                        "snapshot_name": snapshot.name,
                        "restored_content_id": report.restored_content_id,
                        "paused": tv.paused,
                    },
                )
                return RestoreOutcome(
                    ok=report.ok,
                    snapshot_id=snapshot.id,
                    snapshot_name=snapshot.name,
                    restored_content_id=report.restored_content_id,
                    applied_steps=report.applied_steps,
                    warnings=report.warnings,
                    cleaned_content_ids=cleaned_ids,
                    paused_rotation=tv.paused,
                )

    _TV_PHOTO_CACHE_TTL_SEC = 300.0

    async def _list_tv_photos_locked(
        self,
        session: AsyncSession,
        tv: FrameTV,
        transport: FrameTVTransport,
        refresh: bool = False,
    ) -> list[dict]:
        """Fetch existing artwork metadata directly from the TV (in-memory only)."""
        now_mono = _time.monotonic()
        if not refresh:
            cached = self._tv_photo_list_cache.get(tv.id)
            if cached is not None and cached[0] > now_mono:
                return [dict(p) for p in cached[1]]

        managed_res = await session.execute(
            select(TVUploadLedger.content_id).where(
                TVUploadLedger.tv_id == tv.id,
                TVUploadLedger.is_managed_upload.is_(True),
                TVUploadLedger.deleted_from_tv_at.is_(None),
            )
        )
        managed_ids = {row[0] for row in managed_res.all()}

        raw_photos = await transport.list_existing_photos()
        photos: list[dict] = []
        for p in raw_photos:
            cid = str(p.get("content_id") or "").strip()
            if not cid:
                continue
            item = dict(p)
            item["content_id"] = cid
            item["is_app_upload"] = cid in managed_ids
            photos.append(item)

        self._tv_photo_list_cache[tv.id] = (
            _time.monotonic() + self._TV_PHOTO_CACHE_TTL_SEC,
            photos,
        )
        if refresh:
            self._tv_photo_thumb_cache.pop(tv.id, None)
        return [dict(p) for p in photos]

    async def list_tv_photos(self, tv_id: str, refresh: bool = False) -> list[dict]:
        """List existing artwork stored on the TV without persisting anything to disk."""
        now_mono = _time.monotonic()
        if not refresh:
            cached = self._tv_photo_list_cache.get(tv_id)
            if cached is not None and cached[0] > now_mono:
                return [dict(p) for p in cached[1]]

        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    raise ValueError("Frame TV not found")
                transport = self.get_transport(tv)
                return await self._list_tv_photos_locked(
                    session, tv, transport, refresh=refresh
                )

    async def get_tv_photo_thumbnail(self, tv_id: str, content_id: str) -> bytes | None:
        """Fetch a TV photo thumbnail directly from the TV (in-memory TTL cache only)."""
        now_mono = _time.monotonic()
        cached = self._tv_photo_thumb_cache.get(tv_id)
        if cached is not None and cached[0] > now_mono and content_id in cached[1]:
            data = cached[1][content_id]
            return data or None

        async with self.get_lock(tv_id):
            now_mono = _time.monotonic()
            cached = self._tv_photo_thumb_cache.get(tv_id)
            if cached is not None and cached[0] > now_mono:
                if content_id in cached[1]:
                    data = cached[1][content_id]
                    return data or None
                thumb_map = cached[1]
            else:
                thumb_map = {}

            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    raise ValueError("Frame TV not found")
                transport = self.get_transport(tv)

            batch_ids = [content_id]
            list_cached = self._tv_photo_list_cache.get(tv_id)
            if list_cached is not None and list_cached[0] > now_mono:
                for item in list_cached[1]:
                    cid = item["content_id"]
                    if (
                        cid != content_id
                        and cid not in thumb_map
                        and not item.get("is_app_upload")
                    ):
                        batch_ids.append(cid)
                        if len(batch_ids) >= 10:
                            break

            fetched = await transport.get_photo_thumbnails(batch_ids)
            for cid in batch_ids:
                thumb_map[cid] = fetched.get(cid, b"")

            if len(thumb_map) > 150:
                excess = len(thumb_map) - 150
                for k in list(thumb_map.keys())[:excess]:
                    if k != content_id:
                        thumb_map.pop(k, None)

            self._tv_photo_thumb_cache[tv_id] = (
                _time.monotonic() + self._TV_PHOTO_CACHE_TTL_SEC,
                thumb_map,
            )
            data = thumb_map.get(content_id, b"")
            return data or None

    async def display_existing_tv_photo(
        self,
        tv_id: str,
        content_id: str,
        category_id: str | None = None,
        matte_id: str | None = None,
        pause_rotation: bool = True,
    ) -> bool:
        """Select an existing photo stored on the TV and optionally pause rotation."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    raise ValueError("Frame TV not found")
                transport = self.get_transport(tv)
                await transport.display_existing_photo(
                    content_id=content_id,
                    category_id=category_id,
                    matte_id=matte_id,
                )
                now = datetime.now(UTC)
                snap_photo = await self._find_snapshot_photo_by_cid(session, tv.id, content_id)
                resolved_matte = matte_id or (snap_photo or {}).get("matte_id") or "none"
                preview_name = (
                    self._compose_tv_photo_preview(
                        tv.id,
                        snap_photo.get("snapshot_id"),
                        snap_photo.get("thumb_filename"),
                        matte_id=resolved_matte,
                    )
                    if snap_photo
                    else None
                )
                snap_label = (snap_photo or {}).get("snapshot_name") or "TV Snapshot"
                session.add(
                    TVUploadLedger(
                        tv_id=tv.id,
                        content_id=content_id,
                        asset_ids_json="[]",
                        layout_mode="tv_photo",
                        source_id=None,
                        source_name="TV Snapshot",
                        preview_filename=preview_name,
                        asset_summary=f"TV Photo · {content_id} ({snap_label})",
                        uploaded_at=now,
                        is_managed_upload=False,
                    )
                )
                tv.last_rotated_at = now
                tv.last_status = TVPowerState.ART_MODE.value
                if pause_rotation:
                    tv.paused = True
                await session.commit()
                await self._emit_tv_changed(
                    tv.id,
                    "displayed_existing_photo",
                    {"content_id": content_id, "paused": tv.paused},
                )
                return tv.paused

    async def restore_ledger_entry(
        self,
        tv_id: str,
        ledger_id: str,
        force_wake: bool = False,
        pause_rotation: bool = False,
    ) -> RotateOutcome:
        """Restore a historical Upload Ledger entry onto the TV, re-uploading if needed."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                tv = await session.get(FrameTV, tv_id)
                if tv is None:
                    return RotateOutcome(status="not_found", message="Frame TV not found")

                entry = await session.get(TVUploadLedger, ledger_id)
                if entry is None or entry.tv_id != tv_id:
                    return RotateOutcome(
                        status="not_found", message="Upload ledger entry not found"
                    )

                transport = self.get_transport(tv)
                guard_outcome = await self._check_or_wake_tv(
                    session, tv, transport, force_wake=force_wake, action="restore"
                )
                if guard_outcome is not None:
                    return guard_outcome

                # Fast path: if still stored on the TV, switch to it directly.
                if entry.deleted_from_tv_at is None:
                    try:
                        await transport.select_image(entry.content_id, show=True)
                        now = datetime.now(UTC)
                        entry.uploaded_at = now
                        tv.last_rotated_at = now
                        tv.last_status = TVPowerState.ART_MODE.value
                        tv.last_error = None
                        if pause_rotation:
                            tv.paused = True
                        await session.commit()
                        await session.refresh(entry)
                        await self._emit_tv_changed(
                            tv.id,
                            "ledger_restored",
                            {
                                "content_id": entry.content_id,
                                "re_uploaded": False,
                                "asset_summary": entry.asset_summary,
                                "paused": tv.paused,
                            },
                        )
                        return RotateOutcome(
                            status="restored",
                            message=f"Displayed stored artwork ({entry.content_id})",
                            ledger_entry=entry,
                        )
                    except FrameTVTransportError as exc:
                        logger.info(
                            "Stored content_id %s unavailable on %s (%s); re-uploading from Immich",
                            entry.content_id,
                            tv.name,
                            exc,
                        )
                        entry.deleted_from_tv_at = datetime.now(UTC)

                # Fallback / cleaned path: re-fetch from Immich, compose, and upload.
                asset_ids = entry.asset_ids
                if not asset_ids:
                    return RotateOutcome(
                        status="error",
                        message="No Immich asset IDs recorded for this ledger entry",
                    )

                settings_map = await get_setting_map(session)
                jpeg_quality = int(settings_map.get("jpeg_quality", "92") or 92)
                connections = await load_connections(session)

                if not connections:
                    msg = "Immich URL and API key must be configured in Settings"
                    tv.last_error = msg
                    await session.commit()
                    return RotateOutcome(status="error", message=msg)

                restore_conn_id = entry.immich_connection_id
                if restore_conn_id is None and entry.source_id:
                    origin_src = await session.get(CurationSource, entry.source_id)
                    if origin_src is not None:
                        restore_conn_id = origin_src.immich_connection_id

                try:
                    async with ImmichClientPool(
                        connections, transport=self._immich_transport
                    ) as pool:
                        resolved_conn = pool.resolve(restore_conn_id)
                        if resolved_conn is None or not tv.is_connection_allowed(
                            resolved_conn.id
                        ):
                            msg = "This artwork's Immich account is not allowed on this TV"
                            tv.last_error = msg
                            await session.commit()
                            return RotateOutcome(status="error", message=msg)
                        immich = await pool.client_for(resolved_conn.id)
                        assets: list[dict] = []
                        raw_pairs: list[tuple[bytes, list[dict]]] = []
                        for asset_id in asset_ids:
                            asset = await immich.get_asset_details(asset_id)
                            if not asset or not asset.get("id"):
                                asset = {"id": asset_id}
                            faces = await immich.get_asset_faces(asset_id)
                            raw_bytes = await immich.download_best_image(asset)
                            assets.append(asset)
                            raw_pairs.append((raw_bytes, faces))

                    mode = entry.layout_mode
                    if mode not in {"landscape", "diptych", "matted_fit"}:
                        mode = "diptych" if len(raw_pairs) == 2 else "landscape"
                    if mode == "diptych" and len(raw_pairs) != 2:
                        mode = "landscape"

                    source_edits = PhotoEditConfig()
                    if entry.source_id:
                        src = await session.get(CurationSource, entry.source_id)
                        if src is not None:
                            source_edits = PhotoEditConfig.from_source_config(src.config)

                    base_style = StyleConfig(
                        landscape_matte_mode=tv.landscape_matte_mode,
                        samsung_matte_id=tv.samsung_matte_id,
                        matte_color=tv.matte_color,
                        matte_size_pct=tv.matte_size_pct,
                        jpeg_quality=jpeg_quality,
                        edits=source_edits,
                    )
                    style = style_from_presentation(entry.presentation, base_style)
                    composed = await asyncio.to_thread(
                        compose_frame_artwork,
                        raw_pairs,
                        mode,
                        style,
                    )

                    tv_matte = (
                        style.samsung_matte_id
                        if style.landscape_matte_mode == "samsung"
                        and composed.layout_mode == "landscape"
                        else "none"
                    )
                    content_id = await transport.upload_image(composed.jpeg_bytes, matte=tv_matte)
                    await transport.select_image(content_id, show=True)

                    preview_name = f"{tv.id}_{uuid.uuid4().hex[:12]}.webp"
                    preview_path = self.settings.previews_dir / preview_name
                    self.settings.previews_dir.mkdir(parents=True, exist_ok=True)
                    preview_path.write_bytes(composed.preview_webp_bytes)

                    now = datetime.now(UTC)
                    summary = entry.asset_summary or format_asset_summary(assets)
                    presentation_data = build_presentation_snapshot(
                        style, composed.layout_mode, tv.portrait_pairing_enabled
                    )
                    new_ledger = TVUploadLedger(
                        tv_id=tv.id,
                        content_id=content_id,
                        asset_ids_json=json.dumps(asset_ids),
                        layout_mode=composed.layout_mode,
                        source_id=entry.source_id,
                        source_name=entry.source_name,
                        preview_filename=preview_name,
                        asset_summary=summary,
                        uploaded_at=now,
                        presentation_json=json.dumps(presentation_data),
                        immich_connection_id=resolved_conn.id,
                        immich_connection_name=resolved_conn.name,
                    )
                    session.add(new_ledger)
                    for asset_id in asset_ids:
                        session.add(AssetHistory(tv_id=tv.id, asset_id=asset_id, shown_at=now))

                    tv.last_rotated_at = now
                    tv.last_status = TVPowerState.ART_MODE.value
                    tv.last_error = None
                    if pause_rotation:
                        tv.paused = True
                    await session.flush()

                    cleaned_ids = await self._cleanup_expired_uploads(session, tv, transport, now)
                    await session.commit()
                    await session.refresh(new_ledger)
                    await self._emit_tv_changed(
                        tv.id,
                        "ledger_restored",
                        {
                            "content_id": content_id,
                            "re_uploaded": True,
                            "layout_mode": composed.layout_mode,
                            "source_name": entry.source_name,
                            "asset_summary": new_ledger.asset_summary,
                            "paused": tv.paused,
                        },
                    )
                    return RotateOutcome(
                        status="restored",
                        message=(
                            f"Re-uploaded {composed.layout_mode} artwork from Immich ({content_id})"
                        ),
                        ledger_entry=new_ledger,
                        cleaned_content_ids=cleaned_ids,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.exception(
                        "Ledger restore failed for TV %s (%s), entry %s",
                        tv.name,
                        tv.id,
                        ledger_id,
                    )
                    tv.last_error = str(exc)
                    await session.commit()
                    return RotateOutcome(status="error", message=str(exc))

    def delete_snapshot_files(self, snapshot_id: str) -> None:
        snap_dir = self.settings.snapshots_dir / snapshot_id
        if snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)

    def delete_queued_files(
        self, jpeg_filename: str | None, preview_filename: str | None
    ) -> None:
        if jpeg_filename:
            jp = self.settings.queue_dir / jpeg_filename
            if jp.exists():
                jp.unlink(missing_ok=True)
        if preview_filename:
            pp = self.settings.previews_dir / preview_filename
            if pp.exists():
                pp.unlink(missing_ok=True)

    async def queue_next_artwork(
        self,
        tv_id: str,
        asset_ids: list[str] | None = None,
        layout_mode: str | None = None,
        source_id: str | None = None,
        source_name: str | None = None,
        asset_summary: str | None = None,
        immich_connection_id: str | None = None,
    ) -> TVQueuedArtwork:
        """Compose and stage the next 4K artwork for a TV without requiring the TV to be online."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                res = await session.execute(
                    select(FrameTV)
                    .options(
                        selectinload(FrameTV.sources),
                        selectinload(FrameTV.queued_artwork),
                    )
                    .where(FrameTV.id == tv_id)
                )
                tv = res.scalar_one_or_none()
                if tv is None:
                    raise LookupError("Frame TV not found")

                settings_map = await get_setting_map(session)
                jpeg_quality = int(settings_map.get("jpeg_quality", "92") or 92)
                connections = await load_connections(session)

                if not connections and asset_ids:
                    raise ValueError("Immich URL and API key must be configured in Settings")

                queue_conn_id: str | None = None
                queue_conn_name: str | None = None
                if asset_ids:
                    explicit_conn = immich_connection_id
                    if explicit_conn is None and source_id:
                        origin_src = await session.get(CurationSource, source_id)
                        if origin_src is not None:
                            explicit_conn = origin_src.immich_connection_id
                    async with ImmichClientPool(
                        connections, transport=self._immich_transport
                    ) as pool:
                        resolved_conn = pool.resolve(explicit_conn)
                        if resolved_conn is None:
                            raise ValueError("Immich account not found")
                        if not tv.is_connection_allowed(resolved_conn.id):
                            raise ValueError(
                                f"This TV only allows specific Immich accounts; "
                                f"'{resolved_conn.name}' is not allowed"
                            )
                        queue_conn_id = resolved_conn.id
                        queue_conn_name = resolved_conn.name
                        immich = await pool.client_for(resolved_conn.id)
                        assets: list[dict] = []
                        raw_pairs: list[tuple[bytes, list[dict]]] = []
                        for asset_id in asset_ids:
                            asset = await immich.get_asset_details(asset_id)
                            if not asset or not asset.get("id"):
                                asset = {"id": asset_id}
                            faces = await immich.get_asset_faces(asset_id)
                            raw_bytes = await immich.download_best_image(asset)
                            assets.append(asset)
                            raw_pairs.append((raw_bytes, faces))

                    mode = layout_mode or ("diptych" if len(raw_pairs) == 2 else "landscape")
                    if mode not in {"landscape", "diptych", "matted_fit"}:
                        mode = "diptych" if len(raw_pairs) == 2 else "landscape"
                    if mode == "diptych" and len(raw_pairs) != 2:
                        mode = "landscape"

                    source_edits = PhotoEditConfig()
                    resolved_source_name = source_name
                    if source_id:
                        src = await session.get(CurationSource, source_id)
                        if src is not None:
                            source_edits = PhotoEditConfig.from_source_config(src.config)
                            if not resolved_source_name:
                                resolved_source_name = src.name

                    resolved_asset_ids = [str(a["id"]) for a in assets]
                    resolved_source_id = source_id
                    resolved_summary = asset_summary or format_asset_summary(assets)
                else:
                    active_sources = await self._effective_sources(session, tv)

                    if not connections and any(
                        s.enabled and s.source_type != "tv_photos" for s in active_sources
                    ):
                        raise ValueError("Immich URL and API key must be configured in Settings")
                    async with ImmichClientPool(
                        connections, transport=self._immich_transport
                    ) as pool:
                        selector = CurationSelector(
                            None,
                            tv_photo_fetcher=lambda: self._list_tv_photos_locked(
                                session, tv, self.get_transport(tv)
                            ),
                            pool=pool,
                        )
                        batch = await selector.select_for_tv(
                            session=session,
                            tv_id=tv.id,
                            sources=active_sources,
                            portrait_pairing_enabled=tv.portrait_pairing_enabled,
                            allowed_connection_ids=self._allowed_connection_filter(tv),
                        )
                        raw_pairs = []
                        if batch.kind == "immich":
                            immich = await pool.client_for(batch.immich_connection_id)
                            resolved_conn = pool.resolve(batch.immich_connection_id)
                            queue_conn_id = resolved_conn.id if resolved_conn else None
                            queue_conn_name = resolved_conn.name if resolved_conn else None
                            for asset, faces in zip(
                                batch.assets, batch.faces_per_asset, strict=True
                            ):
                                raw_bytes = await immich.download_best_image(asset)
                                raw_pairs.append((raw_bytes, faces))

                    if batch.kind == "tv_photo" and batch.tv_photo is not None:
                        photo = batch.tv_photo
                        old_jpeg = tv.queued_artwork.jpeg_filename if tv.queued_artwork else None
                        old_preview = (
                            tv.queued_artwork.preview_filename if tv.queued_artwork else None
                        )
                        if tv.queued_artwork is not None:
                            await session.delete(tv.queued_artwork)
                            await session.flush()

                        preview_name = self._compose_tv_photo_preview(
                            tv.id,
                            photo.get("snapshot_id"),
                            photo.get("thumb_filename"),
                            matte_id=photo.get("matte_id"),
                            prefix="queue_tv",
                        )
                        snap_label = photo.get("snapshot_name")
                        asset_summary = (
                            f"TV Photo · {photo['content_id']} ({snap_label})"
                            if snap_label
                            else f"TV Photo · {photo['content_id']}"
                        )
                        now = datetime.now(UTC)
                        queued = TVQueuedArtwork(
                            tv_id=tv.id,
                            asset_ids_json="[]",
                            layout_mode="tv_photo",
                            source_id=batch.source_id,
                            source_name=batch.source_name,
                            jpeg_filename=None,
                            preview_filename=preview_name,
                            asset_summary=asset_summary,
                            tv_photo_json=json.dumps(photo),
                            queued_at=now,
                        )
                        session.add(queued)
                        await session.commit()
                        await session.refresh(queued)
                        self.delete_queued_files(old_jpeg, old_preview)
                        await self._emit_tv_changed(
                            tv.id,
                            "artwork_queued",
                            {
                                "layout_mode": queued.layout_mode,
                                "source_name": queued.source_name,
                                "asset_summary": queued.asset_summary,
                            },
                        )
                        return queued

                    mode = batch.mode
                    source_edits = PhotoEditConfig.from_source_config(batch.source_config)
                    resolved_asset_ids = [str(a["id"]) for a in batch.assets]
                    resolved_source_id = batch.source_id
                    resolved_source_name = batch.source_name
                    resolved_summary = format_asset_summary(batch.assets)

                saved_pres = None
                if asset_ids:
                    saved_pres = None
                else:
                    saved_pres = batch.presentation

                base_style = StyleConfig(
                    landscape_matte_mode=tv.landscape_matte_mode,
                    samsung_matte_id=tv.samsung_matte_id,
                    matte_color=tv.matte_color,
                    matte_size_pct=tv.matte_size_pct,
                    jpeg_quality=jpeg_quality,
                    edits=source_edits,
                )
                style = style_from_presentation(saved_pres, base_style)
                composed = await asyncio.to_thread(
                    compose_frame_artwork,
                    raw_pairs,
                    mode,
                    style,
                )

                self.settings.queue_dir.mkdir(parents=True, exist_ok=True)
                self.settings.previews_dir.mkdir(parents=True, exist_ok=True)

                token = uuid.uuid4().hex[:12]
                jpeg_name = f"{tv.id}_{token}.jpg"
                preview_name = f"{tv.id}_queue_{token}.webp"
                (self.settings.queue_dir / jpeg_name).write_bytes(composed.jpeg_bytes)
                (self.settings.previews_dir / preview_name).write_bytes(
                    composed.preview_webp_bytes
                )

                old_jpeg: str | None = None
                old_preview: str | None = None
                if tv.queued_artwork is not None:
                    old_jpeg = tv.queued_artwork.jpeg_filename
                    old_preview = tv.queued_artwork.preview_filename
                    await session.delete(tv.queued_artwork)
                    await session.flush()

                now = datetime.now(UTC)
                presentation_data = build_presentation_snapshot(
                    style, composed.layout_mode, tv.portrait_pairing_enabled
                )
                queued = TVQueuedArtwork(
                    tv_id=tv.id,
                    asset_ids_json=json.dumps(resolved_asset_ids),
                    layout_mode=composed.layout_mode,
                    source_id=resolved_source_id,
                    source_name=resolved_source_name,
                    jpeg_filename=jpeg_name,
                    preview_filename=preview_name,
                    asset_summary=resolved_summary,
                    presentation_json=json.dumps(presentation_data),
                    immich_connection_id=queue_conn_id,
                    immich_connection_name=queue_conn_name,
                    queued_at=now,
                )
                session.add(queued)
                await session.commit()
                await session.refresh(queued)

                self.delete_queued_files(old_jpeg, old_preview)
                await self._emit_tv_changed(
                    tv.id,
                    "artwork_queued",
                    {
                        "layout_mode": queued.layout_mode,
                        "source_name": queued.source_name,
                        "asset_summary": queued.asset_summary,
                    },
                )
                return queued

    async def clear_queued_artwork(self, tv_id: str) -> bool:
        """Remove any queued next artwork for a TV and clean up its staged files."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                res = await session.execute(
                    select(TVQueuedArtwork).where(TVQueuedArtwork.tv_id == tv_id)
                )
                queued = res.scalar_one_or_none()
                if queued is None:
                    return False

                old_jpeg = queued.jpeg_filename
                old_preview = queued.preview_filename
                await session.delete(queued)
                await session.commit()

                self.delete_queued_files(old_jpeg, old_preview)
                await self._emit_tv_changed(tv_id, "queue_cleared", {})
                return True

    async def _deliver_queued_locked(
        self,
        session: AsyncSession,
        tv: FrameTV,
        transport: FrameTVTransport,
        queued: TVQueuedArtwork,
    ) -> RotateOutcome:
        """Upload and display a previously queued artwork while holding the TV lock."""
        tv_photo = queued.tv_photo
        if queued.layout_mode == "tv_photo" and tv_photo is not None:
            content_id = str(tv_photo["content_id"])
            await transport.display_existing_photo(
                content_id=content_id,
                category_id=tv_photo.get("category_id"),
                matte_id=tv_photo.get("matte_id"),
            )
            now = datetime.now(UTC)
            ledger = TVUploadLedger(
                tv_id=tv.id,
                content_id=content_id,
                asset_ids_json="[]",
                layout_mode="tv_photo",
                source_id=queued.source_id,
                source_name=queued.source_name,
                preview_filename=queued.preview_filename,
                asset_summary=queued.asset_summary,
                uploaded_at=now,
                is_managed_upload=False,
            )
            session.add(ledger)
            session.add(
                AssetHistory(tv_id=tv.id, asset_id=f"tv_photo:{content_id}", shown_at=now)
            )
            tv.last_rotated_at = now
            tv.last_status = TVPowerState.ART_MODE.value
            tv.last_error = None
            await session.delete(queued)
            await session.flush()
            cleaned_ids = await self._cleanup_expired_uploads(session, tv, transport, now)
            await session.commit()
            await session.refresh(ledger)
            await self._emit_tv_changed(
                tv.id,
                "rotated",
                {
                    "content_id": content_id,
                    "layout_mode": "tv_photo",
                    "source_name": ledger.source_name,
                    "asset_summary": ledger.asset_summary,
                    "from_queue": True,
                },
            )
            return RotateOutcome(
                status="rotated",
                message=f"Displayed queued TV photo ({content_id})",
                ledger_entry=ledger,
                cleaned_content_ids=cleaned_ids,
            )

        if not tv.is_connection_allowed(queued.immich_connection_id):
            old_jpeg, old_preview = queued.jpeg_filename, queued.preview_filename
            await session.delete(queued)
            await session.commit()
            self.delete_queued_files(old_jpeg, old_preview)
            return RotateOutcome(
                status="error",
                message="Queued artwork was discarded: its Immich account is not allowed "
                "on this TV",
            )

        jpeg_path = self.settings.queue_dir / (queued.jpeg_filename or "")
        if not queued.jpeg_filename or not jpeg_path.is_file():
            old_preview = queued.preview_filename
            await session.delete(queued)
            await session.commit()
            self.delete_queued_files(None, old_preview)
            return RotateOutcome(
                status="error",
                message="Queued artwork file was missing on disk and has been cleared",
            )

        # Capture an automatic baseline snapshot before our very first upload
        snap_count_res = await session.execute(
            select(func.count(TVSnapshot.id)).where(TVSnapshot.tv_id == tv.id)
        )
        if (snap_count_res.scalar() or 0) == 0:
            try:
                await self._capture_snapshot_locked(
                    session,
                    tv,
                    transport,
                    name="Initial TV Baseline",
                    is_baseline=True,
                    include_thumbnails=True,
                )
                await session.flush()
            except Exception as snap_exc:  # noqa: BLE001
                logger.debug("Pre-rotation baseline capture skipped: %s", snap_exc)

        jpeg_bytes = jpeg_path.read_bytes()
        q_pres = queued.presentation
        q_matte_mode = (
            str(q_pres.get("landscape_matte_mode"))
            if q_pres and q_pres.get("landscape_matte_mode")
            else tv.landscape_matte_mode
        )
        q_samsung_matte = (
            str(q_pres.get("samsung_matte_id"))
            if q_pres and q_pres.get("samsung_matte_id")
            else tv.samsung_matte_id
        )
        tv_matte = (
            q_samsung_matte
            if q_matte_mode == "samsung" and queued.layout_mode == "landscape"
            else "none"
        )
        content_id = await transport.upload_image(jpeg_bytes, matte=tv_matte)
        await transport.select_image(content_id, show=True)

        now = datetime.now(UTC)
        asset_ids = queued.asset_ids
        ledger = TVUploadLedger(
            tv_id=tv.id,
            content_id=content_id,
            asset_ids_json=json.dumps(asset_ids),
            layout_mode=queued.layout_mode,
            source_id=queued.source_id,
            source_name=queued.source_name,
            preview_filename=queued.preview_filename,
            asset_summary=queued.asset_summary,
            presentation_json=queued.presentation_json,
            immich_connection_id=queued.immich_connection_id,
            immich_connection_name=queued.immich_connection_name,
            uploaded_at=now,
        )
        session.add(ledger)
        for asset_id in asset_ids:
            session.add(AssetHistory(tv_id=tv.id, asset_id=asset_id, shown_at=now))

        tv.last_rotated_at = now
        tv.last_status = TVPowerState.ART_MODE.value
        tv.last_error = None
        await session.delete(queued)
        await session.flush()

        cleaned_ids = await self._cleanup_expired_uploads(session, tv, transport, now)
        await session.commit()
        await session.refresh(ledger)

        jpeg_path.unlink(missing_ok=True)
        await self._emit_tv_changed(
            tv.id,
            "rotated",
            {
                "content_id": content_id,
                "layout_mode": ledger.layout_mode,
                "source_name": ledger.source_name,
                "asset_summary": ledger.asset_summary,
                "from_queue": True,
            },
        )
        return RotateOutcome(
            status="rotated",
            message=f"Displayed queued {ledger.layout_mode} artwork ({content_id})",
            ledger_entry=ledger,
            cleaned_content_ids=cleaned_ids,
        )

    async def deliver_queued_if_ready(self, tv_id: str) -> RotateOutcome:
        """Auto-deliver a TV's queued artwork if the TV is currently reachable in Art Mode."""
        async with self.get_lock(tv_id):
            async with self.session_factory() as session:
                res = await session.execute(
                    select(FrameTV)
                    .options(selectinload(FrameTV.queued_artwork))
                    .where(FrameTV.id == tv_id)
                )
                tv = res.scalar_one_or_none()
                if tv is None or tv.queued_artwork is None:
                    return RotateOutcome(status="no_queue", message="No queued artwork")

                if not tv.enabled:
                    return RotateOutcome(status="skipped_disabled", message="TV is disabled")

                transport = self.get_transport(tv)
                power_state = await transport.get_state()
                if power_state != TVPowerState.ART_MODE:
                    if tv.last_status != power_state.value:
                        tv.last_status = power_state.value
                        await session.commit()
                    return RotateOutcome(
                        status="waiting",
                        message=f"TV is {power_state.value}; queued artwork waiting",
                    )

                try:
                    return await self._deliver_queued_locked(
                        session, tv, transport, tv.queued_artwork
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.exception(
                        "Queued artwork auto-delivery failed for TV %s (%s)", tv.name, tv.id
                    )
                    tv.last_error = str(exc)
                    await session.commit()
                    return RotateOutcome(status="error", message=str(exc))
