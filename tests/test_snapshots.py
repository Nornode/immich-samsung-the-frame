"""Tests for pulling existing TV photos, capturing settings snapshots, and push-back restore."""

from __future__ import annotations

import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app.config import Settings
from app.database import create_engine_and_sessionmaker, init_db, set_setting_value
from app.models import CurationSource, FrameTV
from app.tv.manager import FrameTVManager
from app.tv.protocol import MockFrameTransport, TVPowerState


def _mock_immich() -> httpx.MockTransport:
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (45, 110, 175)).save(buf, format="JPEG", quality=90)
    jpeg = buf.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/albums/alb-snap":
            return httpx.Response(
                200,
                json={
                    "id": "alb-snap",
                    "assets": [
                        {
                            "id": "immich-1",
                            "type": "IMAGE",
                            "originalFileName": "immich_art.jpg",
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


@pytest.mark.asyncio
async def test_snapshot_capture_and_full_push_back_restore(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        await set_setting_value(session, "immich_url", "http://immich.local:2283")
        await set_setting_value(session, "immich_api_key", "key-xyz")
        tv = FrameTV(
            id="tv-snap",
            name="Living Room",
            ip_address="tv-1.example.invalid",
            transport_type="mock",
            paired=True,
        )
        src = CurationSource(
            id="src-snap",
            tv_id="tv-snap",
            name="Gallery",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-snap"]}),
        )
        session.add_all([tv, src])
        await session.commit()

    mock_tv = MockFrameTransport(
        initial_state=TVPowerState.ART_MODE,
        preexisting_ids=["MY_F0001", "MY_F0002"],
    )
    mock_tv.current_content_id = "MY_F0001"
    mock_tv.matte_by_content_id["MY_F0001"] = "flexible_polar"
    mock_tv.artmode_settings = {
        "brightness": "7",
        "color_temperature": "2",
        "brightness_sensor_setting": "off",
        "motion_timer": "30",
        "motion_sensitivity": "3",
    }
    mock_tv.slideshow_status = {
        "value": "15",
        "type": "shuffleslideshow",
        "category_id": "MY-C0002",
    }

    manager = FrameTVManager(cfg, session_factory, immich_transport=_mock_immich())
    manager.register_mock_transport("tv-snap", mock_tv)

    # First rotation automatically captures the Initial TV Baseline before uploading
    rot = await manager.rotate_tv("tv-snap", manual=True)
    assert rot.status == "rotated"
    assert rot.ledger_entry is not None
    app_cid = rot.ledger_entry.content_id
    assert mock_tv.current_content_id == app_cid

    # Verify baseline captured existing user photos + thumbnails on disk + original settings
    async with session_factory() as session:
        tv_db = await session.get(FrameTV, "tv-snap")
        assert tv_db is not None
        from sqlalchemy import select

        from app.models import TVSnapshot

        snaps = list(
            (await session.execute(select(TVSnapshot).where(TVSnapshot.tv_id == "tv-snap")))
            .scalars()
            .all()
        )
        assert len(snaps) == 1
        baseline = snaps[0]
        assert baseline.is_baseline is True
        assert baseline.current_artwork["content_id"] == "MY_F0001"
        assert baseline.artmode_settings["brightness"] == "7"
        assert baseline.photo_count == 2
        for p in baseline.photos:
            assert p["is_app_upload"] is False
            assert (cfg.snapshots_dir / baseline.id / p["thumb_filename"]).is_file()

    # Mutate TV settings while Immich mode is active
    mock_tv.artmode_settings["brightness"] = "2"
    mock_tv.slideshow_status["value"] = "off"

    # Push back original TV settings & artwork
    restored = await manager.restore_tv_snapshot(
        "tv-snap",
        snapshot_id=None,
        pause_rotation=True,
        cleanup_app_uploads=True,
        reupload_if_missing=True,
    )
    assert restored.ok is True
    assert restored.restored_content_id == "MY_F0001"
    assert restored.paused_rotation is True
    assert app_cid in restored.cleaned_content_ids
    assert app_cid not in mock_tv.stored_images
    assert mock_tv.current_content_id == "MY_F0001"
    assert mock_tv.matte_by_content_id["MY_F0001"] == "flexible_polar"
    assert mock_tv.artmode_settings["brightness"] == "7"
    assert mock_tv.artmode_settings["motion_timer"] == "30"
    assert mock_tv.slideshow_status["value"] == "15"

    # Display an existing TV photo directly
    paused = await manager.display_existing_tv_photo("tv-snap", "MY_F0002", pause_rotation=True)
    assert paused is True
    assert mock_tv.current_content_id == "MY_F0002"

    await engine.dispose()


@pytest.mark.asyncio
async def test_restore_reuploads_cached_thumbnail_when_original_missing(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        tv = FrameTV(
            id="tv-reup",
            name="Studio",
            ip_address="tv-2.example.invalid",
            transport_type="mock",
            paired=True,
        )
        session.add(tv)
        await session.commit()

    mock_tv = MockFrameTransport(
        initial_state=TVPowerState.ART_MODE,
        preexisting_ids=["MY_F0009"],
    )
    mock_tv.current_content_id = "MY_F0009"
    manager = FrameTVManager(cfg, session_factory)
    manager.register_mock_transport("tv-reup", mock_tv)

    snap = await manager.capture_tv_snapshot("tv-reup", name="Studio Saved", is_baseline=True)
    assert snap.photo_count == 1

    # Simulate user/TV deleting MY_F0009 externally
    mock_tv.stored_images.pop("MY_F0009")

    restored = await manager.restore_tv_snapshot(
        "tv-reup",
        snapshot_id=snap.id,
        pause_rotation=True,
        cleanup_app_uploads=False,
        reupload_if_missing=True,
    )
    assert restored.ok is True
    assert restored.restored_content_id is not None
    assert restored.restored_content_id != "MY_F0009"
    assert restored.restored_content_id in mock_tv.stored_images
    assert any("re-uploaded cached thumbnail copy" in w for w in restored.warnings)

    await engine.dispose()
