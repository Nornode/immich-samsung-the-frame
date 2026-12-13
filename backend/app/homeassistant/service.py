"""Core Home Assistant integration: MQTT Auto-Discovery, REST state push, and YAML generator."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

import aiomqtt
import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from .. import __version__
from ..config import Settings
from ..database import get_setting_map
from ..immich.connections import get_sources_by_tv, get_sources_for_tv
from ..models import CurationSource, FrameTV, ImmichConnection
from ..tv.manager import FrameTVManager

logger = logging.getLogger(__name__)

ALL_SOURCES_OPTION = "All Enabled (Weighted)"
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify_tv_name(name: str) -> str:
    """Convert a TV display name to a Home Assistant entity-safe lowercase slug."""
    return _SLUG_RE.sub("_", name.strip().lower()).strip("_") or "frame_tv"


def _source_display_labels(
    sources: list[CurationSource],
    connection_names: dict[str, str] | None = None,
) -> list[tuple[str, CurationSource]]:
    """Return (label, source) pairs; disambiguate duplicate source names using account name."""
    counts: dict[str, int] = {}
    for s in sources:
        counts[s.name] = counts.get(s.name, 0) + 1
    names = connection_names or {}
    pairs: list[tuple[str, CurationSource]] = []
    for s in sources:
        if counts[s.name] > 1:
            conn_name = names.get(s.immich_connection_id or "")
            label = f"{s.name} ({conn_name})" if conn_name else s.name
        else:
            label = s.name
        pairs.append((label, s))
    return pairs


def build_discovery_payloads(
    tv: FrameTV,
    sources: list[CurationSource],
    base_topic: str = "frame_the_immich",
    discovery_prefix: str = "homeassistant",
    connection_names: dict[str, str] | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Generate Home Assistant MQTT Auto-Discovery topics and JSON configs for a TV."""
    prefix = discovery_prefix.strip("/") or "homeassistant"
    base = base_topic.strip("/") or "frame_the_immich"
    tv_topic = f"{base}/tv/{tv.id}"
    availability_topic = f"{base}/status"

    device = {
        "identifiers": [f"frame_the_immich_{tv.id}"],
        "name": f"Frame the Immich — {tv.name}",
        "manufacturer": "Frame the Immich",
        "model": f"Samsung The Frame ({tv.ip_address})",
        "sw_version": __version__,
    }

    def common(key: str, label: str, icon: str) -> dict[str, Any]:
        return {
            "name": label,
            "unique_id": f"fti_{tv.id}_{key}",
            "availability_topic": availability_topic,
            "payload_available": "online",
            "payload_not_available": "offline",
            "icon": icon,
            "device": device,
        }

    source_options = [ALL_SOURCES_OPTION] + [
        label for label, _ in _source_display_labels(sources, connection_names)
    ]

    entries: list[tuple[str, str, dict[str, Any]]] = [
        (
            "button",
            "next_artwork",
            {
                **common("next_artwork", "Next Artwork", "mdi:image-move"),
                "command_topic": f"{tv_topic}/cmd/rotate",
                "payload_press": "PRESS",
            },
        ),
        (
            "button",
            "wake_next_artwork",
            {
                **common("wake_next_artwork", "Wake & Next Artwork", "mdi:television-shimmer"),
                "command_topic": f"{tv_topic}/cmd/rotate_wake",
                "payload_press": "PRESS",
            },
        ),
        (
            "button",
            "capture_snapshot",
            {
                **common("capture_snapshot", "Capture TV Snapshot", "mdi:camera-iris"),
                "command_topic": f"{tv_topic}/cmd/snapshot",
                "payload_press": "PRESS",
            },
        ),
        (
            "button",
            "restore_baseline",
            {
                **common("restore_baseline", "Restore Original TV Settings", "mdi:backup-restore"),
                "command_topic": f"{tv_topic}/cmd/restore_baseline",
                "payload_press": "PRESS",
            },
        ),
        (
            "switch",
            "auto_rotation",
            {
                **common("auto_rotation", "Auto Rotation", "mdi:autorenew"),
                "state_topic": f"{tv_topic}/state/rotation",
                "command_topic": f"{tv_topic}/cmd/rotation",
                "payload_on": "ON",
                "payload_off": "OFF",
            },
        ),
        (
            "switch",
            "art_mode",
            {
                **common("art_mode", "Art Mode", "mdi:image-frame"),
                "state_topic": f"{tv_topic}/state/artmode",
                "command_topic": f"{tv_topic}/cmd/artmode",
                "payload_on": "ON",
                "payload_off": "OFF",
            },
        ),
        (
            "select",
            "curation_source",
            {
                **common("curation_source", "Curation Source", "mdi:folder-multiple-image"),
                "state_topic": f"{tv_topic}/state/source",
                "command_topic": f"{tv_topic}/cmd/source",
                "options": source_options,
            },
        ),
        (
            "sensor",
            "power_state",
            {
                **common("power_state", "TV State", "mdi:television"),
                "state_topic": f"{tv_topic}/state/power_state",
            },
        ),
        (
            "sensor",
            "current_artwork",
            {
                **common("current_artwork", "Current Artwork", "mdi:palette"),
                "state_topic": f"{tv_topic}/state/artwork",
                "json_attributes_topic": f"{tv_topic}/state/artwork_attrs",
            },
        ),
        (
            "sensor",
            "snapshots_count",
            {
                **common("snapshots_count", "Saved Snapshots", "mdi:content-save-all"),
                "state_topic": f"{tv_topic}/state/snapshots_count",
                "state_class": "measurement",
            },
        ),
        (
            "image",
            "artwork_preview",
            {
                **common("artwork_preview", "Current Preview", "mdi:wallpaper"),
                "image_topic": f"{tv_topic}/state/preview_image",
                "content_type": "image/webp",
            },
        ),
    ]

    return [
        (f"{prefix}/{component}/frame_the_immich_{tv.id}/{obj_id}/config", payload)
        for component, obj_id, payload in entries
    ]


class HomeAssistantService:
    """Manages Home Assistant MQTT Discovery, REST state/events, and YAML templates."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        tv_manager: FrameTVManager,
        scheduler=None,
        ha_http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.tv_manager = tv_manager
        self.scheduler = scheduler
        self._ha_http_transport = ha_http_transport

        self._mqtt_task: asyncio.Task | None = None
        self._mqtt_client: aiomqtt.Client | None = None
        self._stop_event = asyncio.Event()

        self.mqtt_enabled = False
        self.mqtt_connected = False
        self.mqtt_last_error: str | None = None
        self.mqtt_last_sync_at: datetime | None = None
        self.discovered_entities_count = 0

        self.ha_enabled = False
        self.ha_last_error: str | None = None
        self.ha_last_sync_at: datetime | None = None

    async def start(self) -> None:
        await self.reload()

    async def stop(self) -> None:
        self._stop_event.set()
        if self._mqtt_task is not None:
            self._mqtt_task.cancel()
            try:
                await self._mqtt_task
            except asyncio.CancelledError:
                pass
            self._mqtt_task = None
        self._mqtt_client = None
        self.mqtt_connected = False

    async def reload(self) -> None:
        """Stop existing MQTT worker and restart if MQTT is enabled in settings."""
        await self.stop()
        self._stop_event = asyncio.Event()

        async with self.session_factory() as session:
            cfg = await get_setting_map(session)

        self.mqtt_enabled = cfg.get("mqtt_enabled", "false").lower() == "true"
        self.ha_enabled = cfg.get("ha_enabled", "false").lower() == "true"
        mqtt_host = cfg.get("mqtt_host", "").strip()

        if self.mqtt_enabled and mqtt_host:
            self._mqtt_task = asyncio.create_task(self._mqtt_loop(cfg), name="fti-mqtt")
        else:
            self.mqtt_connected = False
            self.mqtt_last_error = None

        if self.ha_enabled and cfg.get("ha_url", "").strip() and cfg.get("ha_token", "").strip():
            await self.sync_ha_rest_all()

    async def _mqtt_loop(self, cfg: dict[str, str]) -> None:
        host = cfg.get("mqtt_host", "").strip()
        port = int(cfg.get("mqtt_port", "1883") or 1883)
        username = cfg.get("mqtt_username", "").strip() or None
        password = cfg.get("mqtt_password", "") or None
        base_topic = cfg.get("mqtt_base_topic", "frame_the_immich").strip("/") or "frame_the_immich"
        discovery_prefix = (
            cfg.get("mqtt_discovery_prefix", "homeassistant").strip("/") or "homeassistant"
        )

        backoff = 2.0
        while not self._stop_event.is_set():
            try:
                will = aiomqtt.Will(
                    topic=f"{base_topic}/status",
                    payload="offline",
                    qos=1,
                    retain=True,
                )
                async with aiomqtt.Client(
                    hostname=host,
                    port=port,
                    username=username,
                    password=password,
                    will=will,
                ) as client:
                    self._mqtt_client = client
                    self.mqtt_connected = True
                    self.mqtt_last_error = None
                    backoff = 2.0

                    await client.publish(f"{base_topic}/status", "online", qos=1, retain=True)
                    await client.subscribe(f"{base_topic}/tv/+/cmd/+")
                    await self._publish_all_mqtt(client, base_topic, discovery_prefix)

                    async for message in client.messages:
                        if self._stop_event.is_set():
                            break
                        topic_str = str(message.topic)
                        payload_str = (
                            message.payload.decode("utf-8", errors="ignore")
                            if isinstance(message.payload, (bytes, bytearray))
                            else str(message.payload or "")
                        )
                        parts = topic_str.split("/")
                        # Expected: <base_topic>/tv/<tv_id>/cmd/<command>
                        if len(parts) >= 5 and parts[-4] == "tv" and parts[-2] == "cmd":
                            tv_id = parts[-3]
                            command = parts[-1]
                            asyncio.create_task(
                                self.handle_mqtt_command(tv_id, command, payload_str)
                            )
            except asyncio.CancelledError:
                if self._mqtt_client is not None:
                    try:
                        await self._mqtt_client.publish(
                            f"{base_topic}/status", "offline", qos=1, retain=True
                        )
                    except Exception:  # noqa: BLE001
                        pass
                raise
            except Exception as exc:  # noqa: BLE001
                self.mqtt_connected = False
                self._mqtt_client = None
                self.mqtt_last_error = str(exc)
                logger.warning("MQTT connection error (%s); retrying in %.0fs", exc, backoff)
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except TimeoutError:
                    pass
                backoff = min(30.0, backoff * 1.5)

    async def handle_mqtt_command(self, tv_id: str, command: str, payload: str) -> None:
        """Dispatch an incoming Home Assistant MQTT command to FrameTVManager / Scheduler."""
        clean_payload = payload.strip()
        try:
            if command == "rotate":
                await self.tv_manager.rotate_tv(tv_id, manual=True, force_wake=False)
            elif command == "rotate_wake":
                await self.tv_manager.rotate_tv(tv_id, manual=True, force_wake=True)
            elif command == "snapshot":
                await self.tv_manager.capture_tv_snapshot(tv_id)
            elif command == "restore_baseline":
                await self.tv_manager.restore_tv_snapshot(
                    tv_id, snapshot_id=None, pause_rotation=True, cleanup_app_uploads=True
                )
                await self._sync_scheduler_for_tv(tv_id)
            elif command == "rotation":
                paused = clean_payload.upper() in {"OFF", "FALSE", "0", "PAUSE"}
                async with self.session_factory() as session:
                    tv = await session.get(FrameTV, tv_id)
                    if tv is not None:
                        tv.paused = paused
                        await session.commit()
                await self._sync_scheduler_for_tv(tv_id)
            elif command == "artmode":
                enabled = clean_payload.upper() in {"ON", "TRUE", "1"}
                await self.tv_manager.set_art_mode(tv_id, enabled)
            elif command == "source":
                async with self.session_factory() as session:
                    res = await session.execute(
                        select(FrameTV)
                        .options(selectinload(FrameTV.allowed_connection_links))
                        .where(FrameTV.id == tv_id)
                    )
                    tv = res.scalar_one_or_none()
                    if tv is not None:
                        if clean_payload == ALL_SOURCES_OPTION or not clean_payload:
                            tv.active_source_override_id = None
                        else:
                            eligible = await get_sources_for_tv(session, tv)
                            conn_names = await self._load_connection_names(session)
                            labeled = _source_display_labels(eligible, conn_names)
                            matched = next(
                                (s for label, s in labeled if label == clean_payload), None
                            )
                            if matched is None:
                                matched = next(
                                    (s for s in eligible if s.name == clean_payload), None
                                )
                            if matched is not None:
                                tv.active_source_override_id = matched.id
                        await session.commit()
            else:
                logger.debug("Unknown MQTT command '%s' for TV %s", command, tv_id)
                return

            await self.notify_tv_changed(tv_id, f"mqtt_{command}", {"payload": clean_payload})
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed executing MQTT command %s on %s: %s", command, tv_id, exc)

    async def _sync_scheduler_for_tv(self, tv_id: str) -> None:
        if self.scheduler is None:
            return
        async with self.session_factory() as session:
            tv = await session.get(FrameTV, tv_id)
            if tv is not None:
                await self.scheduler.sync_tv_job(tv)

    async def _load_connection_names(self, session: AsyncSession) -> dict[str, str]:
        res = await session.execute(select(ImmichConnection.id, ImmichConnection.name))
        return {row[0]: row[1] for row in res.all()}

    async def _load_tv_full(
        self, tv_id: str
    ) -> tuple[FrameTV | None, list[CurationSource], dict[str, str]]:
        async with self.session_factory() as session:
            res = await session.execute(
                select(FrameTV)
                .options(
                    selectinload(FrameTV.uploads),
                    selectinload(FrameTV.snapshots),
                    selectinload(FrameTV.allowed_connection_links),
                )
                .where(FrameTV.id == tv_id)
            )
            tv = res.scalar_one_or_none()
            if tv is None:
                return None, [], {}
            sources = await get_sources_for_tv(session, tv)
            conn_names = await self._load_connection_names(session)
            return tv, sources, conn_names

    async def _publish_all_mqtt(
        self, client: aiomqtt.Client, base_topic: str, discovery_prefix: str
    ) -> None:
        async with self.session_factory() as session:
            res = await session.execute(
                select(FrameTV)
                .options(
                    selectinload(FrameTV.uploads),
                    selectinload(FrameTV.snapshots),
                    selectinload(FrameTV.allowed_connection_links),
                )
                .order_by(FrameTV.created_at)
            )
            tvs = list(res.scalars().all())
            sources_by_tv = await get_sources_by_tv(session, tvs)
            conn_names = await self._load_connection_names(session)

        total = 0
        for tv in tvs:
            tv_sources = sources_by_tv[tv.id]
            configs = build_discovery_payloads(
                tv, tv_sources, base_topic, discovery_prefix, conn_names
            )
            for topic, cfg_payload in configs:
                await client.publish(topic, json.dumps(cfg_payload), qos=1, retain=True)
            total += len(configs)
            await self._publish_tv_state_mqtt(client, tv, base_topic, tv_sources, conn_names)

        self.discovered_entities_count = total
        self.mqtt_last_sync_at = datetime.now(UTC)

    async def _publish_tv_state_mqtt(
        self,
        client: aiomqtt.Client,
        tv: FrameTV,
        base_topic: str,
        sources: list[CurationSource] | None = None,
        connection_names: dict[str, str] | None = None,
    ) -> None:
        tv_topic = f"{base_topic}/tv/{tv.id}"
        active_uploads = [u for u in tv.uploads if u.deleted_from_tv_at is None]
        latest = active_uploads[0] if active_uploads else (tv.uploads[0] if tv.uploads else None)

        effective_sources = sources if sources is not None else list(tv.sources)
        source_label = ALL_SOURCES_OPTION
        if tv.active_source_override_id:
            labeled = _source_display_labels(effective_sources, connection_names)
            match = next((lbl for lbl, s in labeled if s.id == tv.active_source_override_id), None)
            if match is not None:
                source_label = match

        artwork_title = (
            (latest.asset_summary or latest.content_id) if latest else "None uploaded yet"
        )
        attrs = {
            "tv_id": tv.id,
            "tv_name": tv.name,
            "ip_address": tv.ip_address,
            "content_id": latest.content_id if latest else None,
            "layout_mode": latest.layout_mode if latest else None,
            "source_name": latest.source_name if latest else None,
            "immich_connection_name": latest.immich_connection_name if latest else None,
            "asset_ids": latest.asset_ids if latest else [],
            "last_rotated_at": tv.last_rotated_at.isoformat() if tv.last_rotated_at else None,
            "active_source_override": source_label,
        }

        await client.publish(
            f"{tv_topic}/state/rotation", "OFF" if tv.paused else "ON", qos=1, retain=True
        )
        await client.publish(
            f"{tv_topic}/state/artmode",
            "ON" if tv.last_status == "art_mode" else "OFF",
            qos=1,
            retain=True,
        )
        await client.publish(f"{tv_topic}/state/source", source_label, qos=1, retain=True)
        await client.publish(
            f"{tv_topic}/state/power_state", tv.last_status or "unknown", qos=1, retain=True
        )
        await client.publish(
            f"{tv_topic}/state/artwork", artwork_title[:255], qos=1, retain=True
        )
        await client.publish(
            f"{tv_topic}/state/artwork_attrs", json.dumps(attrs), qos=1, retain=True
        )
        await client.publish(
            f"{tv_topic}/state/snapshots_count", str(len(tv.snapshots)), qos=1, retain=True
        )

        if latest and latest.preview_filename:
            preview_path = self.settings.previews_dir / latest.preview_filename
            if preview_path.is_file():
                await client.publish(
                    f"{tv_topic}/state/preview_image",
                    preview_path.read_bytes(),
                    qos=0,
                    retain=True,
                )

    async def publish_tv_discovery_and_state(self, tv_id: str) -> None:
        """Publish discovery + state for a single TV to MQTT and HA REST (if configured)."""
        tv, tv_sources, conn_names = await self._load_tv_full(tv_id)
        if tv is None:
            return

        async with self.session_factory() as session:
            cfg = await get_setting_map(session)

        if self._mqtt_client is not None and self.mqtt_connected:
            base_topic = (
                cfg.get("mqtt_base_topic", "frame_the_immich").strip("/") or "frame_the_immich"
            )
            discovery_prefix = (
                cfg.get("mqtt_discovery_prefix", "homeassistant").strip("/") or "homeassistant"
            )
            try:
                configs = build_discovery_payloads(
                    tv, tv_sources, base_topic, discovery_prefix, conn_names
                )
                for topic, cfg_payload in configs:
                    await self._mqtt_client.publish(
                        topic, json.dumps(cfg_payload), qos=1, retain=True
                    )
                await self._publish_tv_state_mqtt(
                    self._mqtt_client, tv, base_topic, tv_sources, conn_names
                )
                self.mqtt_last_sync_at = datetime.now(UTC)
            except Exception as exc:  # noqa: BLE001
                logger.debug("MQTT publish failed for %s: %s", tv_id, exc)

        if cfg.get("ha_enabled", "false").lower() == "true":
            await self.push_tv_state_to_ha_rest(tv, cfg)

    async def remove_tv_discovery(self, tv_id: str) -> None:
        """Clear retained MQTT Auto-Discovery configs when a TV is deleted."""
        if self._mqtt_client is None or not self.mqtt_connected:
            return
        async with self.session_factory() as session:
            cfg = await get_setting_map(session)
        base_topic = cfg.get("mqtt_base_topic", "frame_the_immich").strip("/") or "frame_the_immich"
        discovery_prefix = (
            cfg.get("mqtt_discovery_prefix", "homeassistant").strip("/") or "homeassistant"
        )
        dummy_tv = FrameTV(id=tv_id, name="Removed", ip_address="0.0.0.0")
        for topic, _ in build_discovery_payloads(dummy_tv, [], base_topic, discovery_prefix):
            try:
                await self._mqtt_client.publish(topic, "", qos=1, retain=True)
            except Exception:  # noqa: BLE001
                pass

    async def sync_all(self) -> dict[str, Any]:
        """Force immediate MQTT discovery/state and HA REST sync for all TVs."""
        async with self.session_factory() as session:
            cfg = await get_setting_map(session)

        if self._mqtt_client is not None and self.mqtt_connected:
            base_topic = (
                cfg.get("mqtt_base_topic", "frame_the_immich").strip("/") or "frame_the_immich"
            )
            discovery_prefix = (
                cfg.get("mqtt_discovery_prefix", "homeassistant").strip("/") or "homeassistant"
            )
            await self._publish_all_mqtt(self._mqtt_client, base_topic, discovery_prefix)

        rest_synced = 0
        if cfg.get("ha_enabled", "false").lower() == "true":
            rest_synced = await self.sync_ha_rest_all()

        return {
            "mqtt_synced": self.mqtt_connected,
            "discovered_entities": self.discovered_entities_count,
            "ha_rest_synced_tvs": rest_synced,
        }

    async def notify_tv_changed(
        self, tv_id: str, event_type: str, details: dict[str, Any] | None = None
    ) -> None:
        """Called by FrameTVManager whenever a TV rotates, pairs, pauses, or restores."""
        if event_type == "snapshot_restored" and details and details.get("paused") is not None:
            await self._sync_scheduler_for_tv(tv_id)
        elif event_type == "displayed_existing_photo":
            await self._sync_scheduler_for_tv(tv_id)

        await self.publish_tv_discovery_and_state(tv_id)

        async with self.session_factory() as session:
            cfg = await get_setting_map(session)
        if cfg.get("ha_enabled", "false").lower() == "true":
            await self.fire_ha_event(event_type, {"tv_id": tv_id, **(details or {})}, cfg)

    async def sync_ha_rest_all(self) -> int:
        async with self.session_factory() as session:
            cfg = await get_setting_map(session)
            res = await session.execute(
                select(FrameTV)
                .options(
                    selectinload(FrameTV.sources),
                    selectinload(FrameTV.uploads),
                    selectinload(FrameTV.snapshots),
                )
            )
            tvs = list(res.scalars().all())

        count = 0
        for tv in tvs:
            if await self.push_tv_state_to_ha_rest(tv, cfg):
                count += 1
        return count

    async def push_tv_state_to_ha_rest(
        self, tv: FrameTV, cfg: dict[str, str] | None = None
    ) -> bool:
        if cfg is None:
            async with self.session_factory() as session:
                cfg = await get_setting_map(session)
        ha_url = cfg.get("ha_url", "").strip().rstrip("/")
        ha_token = cfg.get("ha_token", "").strip()
        if not ha_url or not ha_token:
            return False

        slug = slugify_tv_name(tv.name)
        entity_id = f"sensor.frame_the_immich_{slug}"
        active_uploads = [u for u in tv.uploads if u.deleted_from_tv_at is None]
        latest = active_uploads[0] if active_uploads else (tv.uploads[0] if tv.uploads else None)
        pub_base = cfg.get("public_base_url", "").strip().rstrip("/")
        if latest and latest.preview_filename:
            rel_preview = f"/api/previews/{latest.preview_filename}"
            preview_url = f"{pub_base}{rel_preview}" if pub_base else rel_preview
        else:
            preview_url = None

        state_value = "paused" if tv.paused else (tv.last_status or "unknown")
        payload = {
            "state": state_value,
            "attributes": {
                "friendly_name": f"Frame the Immich — {tv.name}",
                "icon": "mdi:image-frame",
                "tv_id": tv.id,
                "ip_address": tv.ip_address,
                "paired": tv.paired,
                "paused": tv.paused,
                "snapshots_count": len(tv.snapshots),
                "current_content_id": latest.content_id if latest else None,
                "current_artwork": latest.asset_summary if latest else None,
                "layout_mode": latest.layout_mode if latest else None,
                "source_name": latest.source_name if latest else None,
                "immich_connection_name": latest.immich_connection_name if latest else None,
                "preview_url": preview_url,
                "last_rotated_at": tv.last_rotated_at.isoformat() if tv.last_rotated_at else None,
            },
        }

        try:
            async with httpx.AsyncClient(
                timeout=8.0, transport=self._ha_http_transport
            ) as client:
                resp = await client.post(
                    f"{ha_url}/api/states/{entity_id}",
                    headers={"Authorization": f"Bearer {ha_token}"},
                    json=payload,
                )
                if resp.status_code >= 400:
                    self.ha_last_error = f"HA REST HTTP {resp.status_code}: {resp.text[:200]}"
                    return False
            self.ha_last_error = None
            self.ha_last_sync_at = datetime.now(UTC)
            return True
        except Exception as exc:  # noqa: BLE001
            self.ha_last_error = str(exc)
            logger.debug("Failed pushing HA state for %s: %s", tv.name, exc)
            return False

    async def fire_ha_event(
        self,
        event_name: str,
        event_data: dict[str, Any],
        cfg: dict[str, str] | None = None,
    ) -> bool:
        if cfg is None:
            async with self.session_factory() as session:
                cfg = await get_setting_map(session)
        ha_url = cfg.get("ha_url", "").strip().rstrip("/")
        ha_token = cfg.get("ha_token", "").strip()
        if not ha_url or not ha_token:
            return False

        try:
            async with httpx.AsyncClient(
                timeout=8.0, transport=self._ha_http_transport
            ) as client:
                resp = await client.post(
                    f"{ha_url}/api/events/frame_the_immich_{event_name}",
                    headers={"Authorization": f"Bearer {ha_token}"},
                    json=event_data,
                )
                return resp.status_code < 400
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed firing HA event %s: %s", event_name, exc)
            return False

    async def test_mqtt(
        self,
        host: str,
        port: int = 1883,
        username: str = "",
        password: str = "",
    ) -> tuple[bool, str]:
        if not host.strip():
            return False, "Please provide an MQTT broker host"
        try:
            async with aiomqtt.Client(
                hostname=host.strip(),
                port=int(port or 1883),
                username=username.strip() or None,
                password=password or None,
                timeout=5.0,
            ):
                return True, f"Connected to MQTT broker at {host.strip()}:{port}"
        except Exception as exc:  # noqa: BLE001
            return False, f"MQTT connection failed: {exc}"

    async def test_ha_api(self, url: str, token: str) -> tuple[bool, str]:
        cleaned_url = url.strip().rstrip("/")
        cleaned_token = token.strip()
        if not cleaned_url or not cleaned_token:
            return False, "Please provide both a Home Assistant URL and Long-Lived Access Token"
        try:
            async with httpx.AsyncClient(
                timeout=8.0, transport=self._ha_http_transport
            ) as client:
                resp = await client.get(
                    f"{cleaned_url}/api/",
                    headers={"Authorization": f"Bearer {cleaned_token}"},
                )
            if resp.status_code == 200:
                msg = resp.json().get("message", "API running")
                return True, f"Home Assistant reachable ({msg})"
            return False, f"Home Assistant returned HTTP {resp.status_code}"
        except Exception as exc:  # noqa: BLE001
            return False, f"Failed connecting to Home Assistant: {exc}"

    @staticmethod
    def generate_ha_yaml(base_url: str, tvs: list[FrameTV]) -> str:
        """Generate copy-ready Home Assistant REST commands & sensors for registered TVs."""
        clean_base = base_url.strip().rstrip("/") or "http://frame-the-immich:8095"
        def q(value: str) -> str:
            # JSON strings are valid YAML double-quoted scalars; escapes neutralize injection.
            return json.dumps(value, ensure_ascii=False)

        if not tvs:
            return (
                "# Add at least one Frame TV in Frame the Immich first,\n"
                "# or replace <TV_ID> below with your TV's UUID.\n"
                "rest_command:\n"
                "  frame_next_artwork:\n"
                f'    url: {q(f"{clean_base}/api/tvs/<TV_ID>/rotate")}\n'
                '    method: POST\n'
                '    content_type: "application/json"\n'
                '    payload: \'{"force_wake": false}\'\n'
            )

        lines = [
            "# Frame the Immich — Home Assistant configuration.yaml snippet",
            "# Note: If you enable MQTT Auto-Discovery, all buttons, switches, selects,",
            "# sensors, and live preview images appear automatically without any YAML!",
            "",
            "rest_command:",
        ]
        for tv in tvs:
            slug = slugify_tv_name(tv.name)
            lines.extend(
                [
                    f"  frame_{slug}_next_artwork:",
                    f'    url: {q(f"{clean_base}/api/tvs/{tv.id}/rotate")}',
                    "    method: POST",
                    '    content_type: "application/json"',
                    '    payload: \'{"force_wake": false}\'',
                    f"  frame_{slug}_wake_next_artwork:",
                    f'    url: {q(f"{clean_base}/api/tvs/{tv.id}/rotate")}',
                    "    method: POST",
                    '    content_type: "application/json"',
                    '    payload: \'{"force_wake": true}\'',
                    f"  frame_{slug}_capture_snapshot:",
                    f'    url: {q(f"{clean_base}/api/tvs/{tv.id}/snapshots")}',
                    "    method: POST",
                    '    content_type: "application/json"',
                    '    payload: \'{"include_thumbnails": true}\'',
                    f"  frame_{slug}_restore_original:",
                    f'    url: {q(f"{clean_base}/api/tvs/{tv.id}/restore-baseline")}',
                    "    method: POST",
                    '    content_type: "application/json"',
                    '    payload: \'{"pause_rotation": true, "cleanup_app_uploads": true}\'',
                    f"  frame_{slug}_pause:",
                    f'    url: {q(f"{clean_base}/api/tvs/{tv.id}/pause")}',
                    "    method: POST",
                    f"  frame_{slug}_resume:",
                    f'    url: {q(f"{clean_base}/api/tvs/{tv.id}/resume")}',
                    "    method: POST",
                ]
            )

        lines.extend(["", "sensor:"])
        for tv in tvs:
            slug = slugify_tv_name(tv.name)
            lines.extend(
                [
                    "  - platform: rest",
                    f"    name: {q(f'Frame the Immich {tv.name}')}",
                    f'    resource: {q(f"{clean_base}/api/tvs/{tv.id}")}',
                    "    scan_interval: 60",
                    '    value_template: "{{ value_json.last_status }}"',
                    "    json_attributes:",
                    "      - paused",
                    "      - paired",
                    "      - last_rotated_at",
                    "      - current_upload",
                    "      - snapshots_count",
                ]
            )
            _ = slug

        return "\n".join(lines) + "\n"
