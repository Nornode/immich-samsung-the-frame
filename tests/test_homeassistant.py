"""Tests for Home Assistant MQTT discovery, command dispatch, REST bridge, and YAML."""

from __future__ import annotations

import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app.config import Settings
from app.database import create_engine_and_sessionmaker, init_db, set_setting_value
from app.homeassistant.service import (
    ALL_SOURCES_OPTION,
    HomeAssistantService,
    build_discovery_payloads,
)
from app.main import create_app
from app.models import CurationSource, FrameTV
from app.scheduler import RotationScheduler
from app.tv.manager import FrameTVManager
from app.tv.protocol import MockFrameTransport, TVPowerState


def _mock_immich_for_ha() -> httpx.MockTransport:
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (90, 120, 80)).save(buf, format="JPEG", quality=90)
    jpeg = buf.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/albums/alb-ha":
            return httpx.Response(
                200,
                json={
                    "id": "alb-ha",
                    "assets": [
                        {
                            "id": "ha-asset-1",
                            "type": "IMAGE",
                            "originalFileName": "forest.jpg",
                            "exifInfo": {"exifImageWidth": 1920, "exifImageHeight": 1080},
                        }
                    ],
                },
            )
        if path == "/api/faces":
            return httpx.Response(200, json=[])
        if path.startswith("/api/assets/") and path.endswith("/original"):
            return httpx.Response(200, content=jpeg)
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


def test_build_discovery_payloads_creates_full_entity_set() -> None:
    tv = FrameTV(id="tv-ha-1", name="Living Room", ip_address="tv-1.example.invalid")
    sources = [
        CurationSource(id="s1", tv_id="tv-ha-1", name="Nature Album", source_type="album"),
        CurationSource(id="s2", tv_id="tv-ha-1", name="Memories", source_type="memories"),
    ]
    payloads = build_discovery_payloads(tv, sources)
    topics = [t for t, _ in payloads]
    assert len(payloads) == 11
    assert any("/button/frame_the_immich_tv-ha-1/next_artwork/config" in t for t in topics)
    assert any("/button/frame_the_immich_tv-ha-1/restore_baseline/config" in t for t in topics)
    assert any("/switch/frame_the_immich_tv-ha-1/auto_rotation/config" in t for t in topics)
    assert any("/image/frame_the_immich_tv-ha-1/artwork_preview/config" in t for t in topics)

    select_cfg = next(
        p for t, p in payloads if "/select/frame_the_immich_tv-ha-1/curation_source/config" in t
    )
    assert select_cfg["options"] == [ALL_SOURCES_OPTION, "Nature Album", "Memories"]


@pytest.mark.asyncio
async def test_mqtt_command_dispatch_and_ha_rest_bridge(tmp_path: Path) -> None:
    ha_requests: list[tuple[str, str, dict | None]] = []

    def ha_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        ha_requests.append((request.method, request.url.path, body))
        if request.url.path == "/api/":
            return httpx.Response(200, json={"message": "API running."})
        return httpx.Response(200, json={"entity_id": request.url.path})

    ha_transport = httpx.MockTransport(ha_handler)
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        await set_setting_value(session, "immich_url", "http://immich.local:2283")
        await set_setting_value(session, "immich_api_key", "key-ha")
        await set_setting_value(session, "ha_enabled", "true")
        await set_setting_value(session, "ha_url", "http://ha.local:8123")
        await set_setting_value(session, "ha_token", "llat-token-123")
        tv = FrameTV(
            id="tv-cmd",
            name="Lounge Frame",
            ip_address="tv-2.example.invalid",
            transport_type="mock",
            paired=True,
        )
        src = CurationSource(
            id="src-ha-1",
            tv_id="tv-cmd",
            name="Forest Art",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-ha"]}),
        )
        session.add_all([tv, src])
        await session.commit()

    manager = FrameTVManager(cfg, session_factory, immich_transport=_mock_immich_for_ha())
    mock_tv = MockFrameTransport(initial_state=TVPowerState.ART_MODE, preexisting_ids=["MY_F0001"])
    mock_tv.current_content_id = "MY_F0001"
    manager.register_mock_transport("tv-cmd", mock_tv)

    scheduler = RotationScheduler(manager)
    await scheduler.start()
    ha_svc = HomeAssistantService(
        cfg, session_factory, manager, scheduler=scheduler, ha_http_transport=ha_transport
    )
    manager.on_tv_changed = ha_svc.notify_tv_changed

    # Test HA REST ping
    ok, msg = await ha_svc.test_ha_api("http://ha.local:8123", "llat-token-123")
    assert ok is True
    assert "API running" in msg

    # MQTT command: source override -> Forest Art
    await ha_svc.handle_mqtt_command("tv-cmd", "source", "Forest Art")
    async with session_factory() as session:
        tv_db = await session.get(FrameTV, "tv-cmd")
        assert tv_db is not None
        assert tv_db.active_source_override_id == "src-ha-1"

    # MQTT command: rotate -> uploads image, auto-captures baseline, pushes state & event to HA REST
    await ha_svc.handle_mqtt_command("tv-cmd", "rotate", "PRESS")
    assert mock_tv.upload_counter == 1
    assert any(p == "/api/states/sensor.frame_the_immich_lounge_frame" for _, p, _ in ha_requests)
    assert any(p == "/api/events/frame_the_immich_rotated" for _, p, _ in ha_requests)

    # MQTT command: pause rotation via switch OFF
    await ha_svc.handle_mqtt_command("tv-cmd", "rotation", "OFF")
    async with session_factory() as session:
        tv_db = await session.get(FrameTV, "tv-cmd")
        assert tv_db is not None and tv_db.paused is True

    # MQTT command: restore_baseline -> restores MY_F0001 and fires HA event
    await ha_svc.handle_mqtt_command("tv-cmd", "restore_baseline", "PRESS")
    assert mock_tv.current_content_id == "MY_F0001"
    assert any(p == "/api/events/frame_the_immich_snapshot_restored" for _, p, _ in ha_requests)

    await scheduler.shutdown()
    await engine.dispose()


@pytest.mark.asyncio
async def test_ha_api_routes_and_yaml_generation(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            tv_res = await client.post(
                "/api/tvs",
                json={
                    "name": "Kitchen Frame",
                    "ip_address": "tv-3.example.invalid",
                    "transport_type": "mock",
                },
            )
            assert tv_res.status_code == 201
            tv_id = tv_res.json()["id"]

            yaml_res = await client.get("/api/home-assistant/yaml")
            assert yaml_res.status_code == 200
            yaml_body = yaml_res.json()["yaml"]
            assert f"/api/tvs/{tv_id}/rotate" in yaml_body
            assert f"/api/tvs/{tv_id}/restore-baseline" in yaml_body
            assert "frame_kitchen_frame_next_artwork:" in yaml_body

            cfg_res = await client.put(
                "/api/home-assistant/config",
                json={
                    "public_base_url": "http://frame-host.example.invalid:8095",
                    "mqtt_port": 1883,
                },
            )
            assert cfg_res.status_code == 200
            assert cfg_res.json()["public_base_url"] == "http://frame-host.example.invalid:8095"

            status_res = await client.get("/api/home-assistant/status")
            assert status_res.status_code == 200
            assert status_res.json()["mqtt_enabled"] is False
