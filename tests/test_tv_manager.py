"""Tests for FrameTVManager watch-guard, rolling cleanup, and multi-TV isolation."""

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
from app.tv.manager import FrameTVManager, is_within_active_hours
from app.tv.protocol import MockFrameTransport, TVPowerState


def _sample_jpeg_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1600, 900), color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _mock_immich_for_manager() -> httpx.MockTransport:
    assets = [
        {
            "id": f"asset-{i}",
            "type": "IMAGE",
            "originalFileName": f"photo_{i}.jpg",
            "exifInfo": {"exifImageWidth": 1600, "exifImageHeight": 900},
        }
        for i in range(1, 7)
    ]
    payloads = {f"asset-{i}": _sample_jpeg_bytes((20 * i, 80, 140)) for i in range(1, 7)}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/albums/alb-main":
            return httpx.Response(200, json={"id": "alb-main", "assets": assets})
        if path == "/api/faces":
            return httpx.Response(200, json=[])
        if path.startswith("/api/assets/") and path.endswith("/original"):
            aid = path.split("/")[3]
            return httpx.Response(200, content=payloads[aid])
        if path.startswith("/api/assets/"):
            aid = path.split("/")[3]
            for asset in assets:
                if asset["id"] == aid:
                    return httpx.Response(200, json=asset)
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_watch_guard_skips_when_watching_tv_or_standby(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        await set_setting_value(session, "immich_url", "http://immich.local:2283")
        await set_setting_value(session, "immich_api_key", "key-123")
        tv = FrameTV(
            id="tv-watch",
            name="Living Room",
            ip_address="tv-1.example.invalid",
            transport_type="mock",
            paired=True,
        )
        src = CurationSource(
            id="src-1",
            tv_id="tv-watch",
            name="Main",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-main"]}),
        )
        session.add_all([tv, src])
        await session.commit()

    manager = FrameTVManager(cfg, session_factory, immich_transport=_mock_immich_for_manager())
    mock_tv = MockFrameTransport(
        initial_state=TVPowerState.WATCHING_TV,
        preexisting_ids=["MY_F0001"],
    )
    manager.register_mock_transport("tv-watch", mock_tv)

    outcome_tv = await manager.rotate_tv("tv-watch", manual=False, force_wake=False)
    assert outcome_tv.status == "skipped_watching_tv"
    assert mock_tv.upload_counter == 0
    assert mock_tv.current_content_id == "MY_F0001"

    mock_tv.state = TVPowerState.STANDBY_OFF
    outcome_standby = await manager.rotate_tv("tv-watch", manual=False, force_wake=False)
    assert outcome_standby.status == "skipped_standby"
    assert mock_tv.upload_counter == 0

    await engine.dispose()


@pytest.mark.asyncio
async def test_rolling_cleanup_preserves_preexisting_user_art_and_multi_tv(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        await set_setting_value(session, "immich_url", "http://immich.local:2283")
        await set_setting_value(session, "immich_api_key", "key-123")
        tv1 = FrameTV(
            id="tv-living",
            name="Living Room",
            ip_address="tv-1.example.invalid",
            transport_type="mock",
            paired=True,
            keep_uploads=3,
        )
        tv2 = FrameTV(
            id="tv-bed",
            name="Bedroom",
            ip_address="tv-2.example.invalid",
            transport_type="mock",
            paired=True,
            keep_uploads=2,
        )
        src1 = CurationSource(
            id="src-living",
            tv_id="tv-living",
            name="Living Album",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-main"]}),
        )
        src2 = CurationSource(
            id="src-bed",
            tv_id="tv-bed",
            name="Bedroom Album",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-main"]}),
        )
        session.add_all([tv1, tv2, src1, src2])
        await session.commit()

    manager = FrameTVManager(cfg, session_factory, immich_transport=_mock_immich_for_manager())
    mock1 = MockFrameTransport(initial_state=TVPowerState.ART_MODE, preexisting_ids=["MY_F0001"])
    mock2 = MockFrameTransport(initial_state=TVPowerState.ART_MODE, preexisting_ids=["MY_F0099"])
    manager.register_mock_transport("tv-living", mock1)
    manager.register_mock_transport("tv-bed", mock2)

    # Rotate TV1 5 times with keep_uploads=3 -> 2 oldest app uploads deleted, MY_F0001 untouched
    uploaded_ids_1 = []
    for _ in range(5):
        res = await manager.rotate_tv("tv-living", manual=True)
        assert res.status == "rotated"
        assert res.ledger_entry is not None
        uploaded_ids_1.append(res.ledger_entry.content_id)

    assert "MY_F0001" in mock1.stored_images
    assert uploaded_ids_1[0] not in mock1.stored_images
    assert uploaded_ids_1[1] not in mock1.stored_images
    for kept in uploaded_ids_1[2:]:
        assert kept in mock1.stored_images
    assert len(mock1.stored_images) == 4  # 1 pre-existing + 3 kept

    # Rotate TV2 independently -> MY_F0099 stays intact
    res2 = await manager.rotate_tv("tv-bed", manual=True)
    assert res2.status == "rotated"
    assert "MY_F0099" in mock2.stored_images
    assert mock2.upload_counter == 1

    await engine.dispose()


def test_active_hours_window_handles_day_and_overnight() -> None:
    from datetime import time

    assert is_within_active_hours(None, None, now_time=time(3, 0)) is True
    assert is_within_active_hours("08:00", "22:00", now_time=time(12, 30)) is True
    assert is_within_active_hours("08:00", "22:00", now_time=time(23, 30)) is False
    # Overnight active window 18:00 -> 02:00
    assert is_within_active_hours("18:00", "02:00", now_time=time(23, 0)) is True
    assert is_within_active_hours("18:00", "02:00", now_time=time(1, 15)) is True
    assert is_within_active_hours("18:00", "02:00", now_time=time(10, 0)) is False


@pytest.mark.asyncio
async def test_ws_pair_does_not_mask_8002_timeout_with_8001_unauthorized(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from samsungframetv.exceptions import ChannelTimeoutError, UnauthorizedError

    from app.tv import protocol

    attempted_ports: list[int] = []

    class FakeRemote:
        def __init__(self, host: str, port: int, **kwargs: object) -> None:
            self.port = port
            attempted_ports.append(port)

        async def pair(self, timeout: float = 35.0) -> str | None:
            if self.port == 8002:
                raise ChannelTimeoutError({"event": "ms.channel.timeOut"})
            raise UnauthorizedError({"event": "ms.channel.unauthorized"})

        async def close(self) -> None:
            pass

    monkeypatch.setattr(protocol, "SamsungTVWSAsyncRemote", FakeRemote)

    transport = protocol.SamsungWSFrameTransport(
        host="tv-timeout.example.invalid",
        port=8002,
        token_file=tmp_path / "tv.token",
    )
    paired, art_supported, message = await transport.pair(timeout=10)

    assert paired is False
    assert art_supported is False
    assert attempted_ports == [8002]
    assert "Pairing timed out on tv-timeout.example.invalid:8002" in message
    assert "ms.channel.unauthorized" not in message


@pytest.mark.asyncio
async def test_restore_ledger_entry_stored_and_cleaned_from_tv(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        await set_setting_value(session, "immich_url", "http://immich.local:2283")
        await set_setting_value(session, "immich_api_key", "key-123")
        tv = FrameTV(
            id="tv-ledger",
            name="Studio",
            ip_address="tv-3.example.invalid",
            transport_type="mock",
            paired=True,
            keep_uploads=2,
        )
        src = CurationSource(
            id="src-ledger",
            tv_id="tv-ledger",
            name="Main",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-main"]}),
        )
        session.add_all([tv, src])
        await session.commit()

    manager = FrameTVManager(cfg, session_factory, immich_transport=_mock_immich_for_manager())
    mock_tv = MockFrameTransport(initial_state=TVPowerState.ART_MODE)
    manager.register_mock_transport("tv-ledger", mock_tv)

    # Rotate 4 times with keep_uploads=2 -> first 2 are cleaned, last 2 remain on TV
    entries = []
    for _ in range(4):
        res = await manager.rotate_tv("tv-ledger", manual=True)
        assert res.status == "rotated"
        assert res.ledger_entry is not None
        entries.append(res.ledger_entry)

    assert mock_tv.upload_counter == 4
    oldest = entries[0]
    older_stored = entries[2]
    assert oldest.content_id not in mock_tv.stored_images
    assert older_stored.content_id in mock_tv.stored_images

    # 1. Restore an entry that is still stored on TV -> switches without re-uploading
    stored_res = await manager.restore_ledger_entry("tv-ledger", older_stored.id)
    assert stored_res.status == "restored"
    assert mock_tv.upload_counter == 4
    assert mock_tv.current_content_id == older_stored.content_id
    assert stored_res.ledger_entry is not None
    assert stored_res.ledger_entry.id == older_stored.id

    # 2. Restore a cleaned entry -> re-uploads from Immich, cleans rolling buffer, pauses if asked
    cleaned_res = await manager.restore_ledger_entry(
        "tv-ledger", oldest.id, pause_rotation=True
    )
    assert cleaned_res.status == "restored"
    assert mock_tv.upload_counter == 5
    assert cleaned_res.ledger_entry is not None
    assert cleaned_res.ledger_entry.id != oldest.id
    assert cleaned_res.ledger_entry.content_id == mock_tv.current_content_id
    assert cleaned_res.ledger_entry.asset_ids == oldest.asset_ids
    assert len(cleaned_res.cleaned_content_ids) == 1

    async with session_factory() as session:
        refreshed_tv = await session.get(FrameTV, "tv-ledger")
        assert refreshed_tv is not None
        assert refreshed_tv.paused is True

    # 3. Standby guard respects force_wake
    mock_tv.state = TVPowerState.STANDBY_OFF
    standby_res = await manager.restore_ledger_entry("tv-ledger", older_stored.id, force_wake=False)
    assert standby_res.status == "skipped_standby"

    woke_res = await manager.restore_ledger_entry("tv-ledger", older_stored.id, force_wake=True)
    assert woke_res.status == "restored"
    assert mock_tv.state == TVPowerState.ART_MODE

    await engine.dispose()


@pytest.mark.asyncio
async def test_queue_next_artwork_while_unreachable_and_deliver_when_online(
    tmp_path: Path,
) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        await set_setting_value(session, "immich_url", "http://immich.local:2283")
        await set_setting_value(session, "immich_api_key", "key-123")
        tv = FrameTV(
            id="tv-queue",
            name="Living Room Frame",
            ip_address="tv-4.example.invalid",
            transport_type="mock",
            paired=True,
        )
        src = CurationSource(
            id="src-q1",
            tv_id="tv-queue",
            name="Main",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-main"]}),
        )
        session.add_all([tv, src])
        await session.commit()

    manager = FrameTVManager(cfg, session_factory, immich_transport=_mock_immich_for_manager())
    mock_tv = MockFrameTransport(initial_state=TVPowerState.UNREACHABLE)
    manager.register_mock_transport("tv-queue", mock_tv)

    # Rotate fails cleanly when unreachable
    rot_unreach = await manager.rotate_tv("tv-queue", manual=True)
    assert rot_unreach.status == "unreachable"

    # Queue next artwork works even while TV is unreachable
    queued = await manager.queue_next_artwork("tv-queue")
    assert queued.tv_id == "tv-queue"
    assert len(queued.asset_ids) == 1
    assert (cfg.queue_dir / queued.jpeg_filename).is_file()
    assert queued.preview_filename is not None
    assert (cfg.previews_dir / queued.preview_filename).is_file()

    # Auto-delivery waits silently while TV is unreachable or watching video
    wait_res = await manager.deliver_queued_if_ready("tv-queue")
    assert wait_res.status == "waiting"
    assert mock_tv.upload_counter == 0

    mock_tv.state = TVPowerState.WATCHING_TV
    wait_tv_res = await manager.deliver_queued_if_ready("tv-queue")
    assert wait_tv_res.status == "waiting"
    assert mock_tv.upload_counter == 0

    # Once TV enters Art Mode, auto-delivery uploads the queued artwork and clears the queue
    mock_tv.state = TVPowerState.ART_MODE
    delivered = await manager.deliver_queued_if_ready("tv-queue")
    assert delivered.status == "rotated"
    assert delivered.ledger_entry is not None
    assert delivered.ledger_entry.asset_ids == queued.asset_ids
    assert mock_tv.upload_counter == 1
    assert not (cfg.queue_dir / queued.jpeg_filename).exists()

    # Subsequent check reports no queued artwork
    after_res = await manager.deliver_queued_if_ready("tv-queue")
    assert after_res.status == "no_queue"

    await engine.dispose()


@pytest.mark.asyncio
async def test_sync_live_status_and_display_existing_photo_keep_current_upload_in_sync(
    tmp_path: Path,
) -> None:
    from sqlalchemy import select

    from app.models import TVUploadLedger

    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        await set_setting_value(session, "immich_url", "http://immich.local:2283")
        await set_setting_value(session, "immich_api_key", "key-123")
        tv = FrameTV(
            id="tv-sync",
            name="Sync TV",
            ip_address="tv-sync.example.invalid",
            transport_type="mock",
            paired=True,
            landscape_matte_mode="samsung",
            samsung_matte_id="modern_warm",
        )
        src = CurationSource(
            id="src-sync",
            tv_id="tv-sync",
            name="Main",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-main"]}),
        )
        session.add_all([tv, src])
        await session.commit()

    manager = FrameTVManager(cfg, session_factory, immich_transport=_mock_immich_for_manager())
    mock_tv = MockFrameTransport(
        initial_state=TVPowerState.ART_MODE, preexisting_ids=["MY_F0001"]
    )
    manager.register_mock_transport("tv-sync", mock_tv)

    # Capture baseline snapshot with MY_F0001, then rotate to an Immich upload
    await manager.capture_tv_snapshot("tv-sync", name="Baseline", is_baseline=True)
    rot = await manager.rotate_tv("tv-sync", manual=True)
    assert rot.status == "rotated"
    assert rot.ledger_entry is not None
    uploaded_cid = rot.ledger_entry.content_id

    # Display existing TV photo -> records tv_photo ledger entry so current_upload matches TV
    await manager.display_existing_tv_photo("tv-sync", "MY_F0001", matte_id="flexible_polar")
    async with session_factory() as session:
        res = await session.execute(
            select(TVUploadLedger)
            .where(TVUploadLedger.tv_id == "tv-sync")
            .order_by(TVUploadLedger.uploaded_at.desc())
        )
        latest = res.scalars().first()
        assert latest is not None
        assert latest.content_id == "MY_F0001"
        assert latest.layout_mode == "tv_photo"
        assert latest.preview_filename is not None

    # External switch back to uploaded_cid on TV -> sync_live_status_and_artwork reconciles it
    await mock_tv.select_image(uploaded_cid, show=True)
    state = await manager.sync_live_status_and_artwork("tv-sync")
    assert state == TVPowerState.ART_MODE
    async with session_factory() as session:
        res = await session.execute(
            select(TVUploadLedger)
            .where(TVUploadLedger.tv_id == "tv-sync")
            .order_by(TVUploadLedger.uploaded_at.desc())
        )
        latest = res.scalars().first()
        assert latest is not None
        assert latest.content_id == uploaded_cid

    await engine.dispose()


@pytest.mark.asyncio
async def test_favorite_preserves_presentation_and_replays_in_favorites_of_favorites(
    tmp_path: Path,
) -> None:
    from app.models import TVFavoriteAsset, TVUploadLedger

    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    async with session_factory() as session:
        await set_setting_value(session, "immich_url", "http://immich.local:2283")
        await set_setting_value(session, "immich_api_key", "key-123")
        tv = FrameTV(
            id="tv-fav-pres",
            name="Fav Pres TV",
            ip_address="tv-fav.example.invalid",
            transport_type="mock",
            paired=True,
            landscape_matte_mode="samsung",
            samsung_matte_id="modern_warm",
        )
        src = CurationSource(
            id="src-fav-bw",
            tv_id="tv-fav-pres",
            name="B&W",
            source_type="album",
            config_json=json.dumps({"album_ids": ["alb-main"], "grayscale": True}),
        )
        session.add_all([tv, src])
        await session.commit()

    manager = FrameTVManager(cfg, session_factory, immich_transport=_mock_immich_for_manager())
    mock_tv = MockFrameTransport(initial_state=TVPowerState.ART_MODE)
    manager.register_mock_transport("tv-fav-pres", mock_tv)

    # Rotate once -> records presentation_json with modern_warm + grayscale=True
    rot1 = await manager.rotate_tv("tv-fav-pres", manual=True)
    assert rot1.status == "rotated"
    assert rot1.ledger_entry is not None
    pres = rot1.ledger_entry.presentation
    assert pres is not None
    assert pres["landscape_matte_mode"] == "samsung"
    assert pres["samsung_matte_id"] == "modern_warm"
    assert pres["edits"]["grayscale"] is True

    # Star asset with its presentation, then change TV matte and switch to favorites_of_favorites
    async with session_factory() as session:
        tv = await session.get(FrameTV, "tv-fav-pres")
        assert tv is not None
        tv.landscape_matte_mode = "none"
        tv.samsung_matte_id = "none"
        old_src = await session.get(CurationSource, "src-fav-bw")
        assert old_src is not None
        old_src.enabled = False
        session.add(
            TVFavoriteAsset(
                id="fav-1",
                tv_id="tv-fav-pres",
                asset_id=rot1.ledger_entry.asset_ids[0],
                presentation_json=json.dumps(pres),
            )
        )
        session.add(
            CurationSource(
                id="src-fof",
                tv_id="tv-fav-pres",
                name="Best",
                source_type="favorites_of_favorites",
                config_json=json.dumps({"exclude_screenshots": False}),
            )
        )
        await session.commit()

    rot2 = await manager.rotate_tv("tv-fav-pres", manual=True)
    assert rot2.status == "rotated"
    assert rot2.ledger_entry is not None
    # Mock TV should have received modern_warm matte from the saved favorite presentation!
    assert mock_tv.matte_by_content_id[rot2.ledger_entry.content_id] == "modern_warm"
    async with session_factory() as session:
        ledger2 = await session.get(TVUploadLedger, rot2.ledger_entry.id)
        assert ledger2 is not None
        assert ledger2.presentation is not None
        assert ledger2.presentation["samsung_matte_id"] == "modern_warm"
        assert ledger2.presentation["edits"]["grayscale"] is True

    await engine.dispose()


