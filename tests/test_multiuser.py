"""Regression tests for multi-user Immich connections, TV targeting, and account locks."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from PIL import Image
from sqlalchemy import select, text

from app.config import Settings
from app.database import create_engine_and_sessionmaker, init_db
from app.homeassistant.service import ALL_SOURCES_OPTION, build_discovery_payloads
from app.main import create_app
from app.models import CurationSource, FrameTV, ImmichConnection
from app.tv.protocol import MockFrameTransport, TVPowerState


def _jpeg(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _multi_user_immich(seen_keys: list[tuple[str, str]]) -> httpx.MockTransport:
    """Mock Immich server returning distinct albums/assets depending on x-api-key."""
    alice_jpg = _jpeg((220, 80, 80))
    bob_jpg = _jpeg((80, 140, 220))

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        api_key = request.headers.get("x-api-key", "")
        seen_keys.append((api_key, path))

        if path == "/api/server/ping":
            return httpx.Response(200, json={"res": "pong"})
        if path == "/api/server/version":
            return httpx.Response(200, json={"major": 1, "minor": 135, "patch": 0})
        if path == "/api/api-keys/me":
            return httpx.Response(200, json={"permissions": ["all"]})
        if path == "/api/users/me":
            if api_key == "alice-key":
                return httpx.Response(200, json={"name": "Alice", "email": "alice@example.com"})
            if api_key == "bob-key":
                return httpx.Response(200, json={"name": "Bob", "email": "bob@example.com"})
            return httpx.Response(401, json={"message": "Unauthorized"})
        if path == "/api/albums":
            if api_key == "alice-key":
                return httpx.Response(
                    200, json=[{"id": "alb-alice", "albumName": "Alice Trips", "assetCount": 1}]
                )
            if api_key == "bob-key":
                return httpx.Response(
                    200, json=[{"id": "alb-bob", "albumName": "Bob Art", "assetCount": 1}]
                )
            return httpx.Response(401, json={})
        if path == "/api/albums/alb-alice" and api_key == "alice-key":
            return httpx.Response(
                200,
                json={
                    "id": "alb-alice",
                    "assets": [
                        {
                            "id": "alice-asset-1",
                            "type": "IMAGE",
                            "originalFileName": "alice.jpg",
                            "exifInfo": {"exifImageWidth": 1920, "exifImageHeight": 1080},
                        }
                    ],
                },
            )
        if path == "/api/albums/alb-bob" and api_key == "bob-key":
            return httpx.Response(
                200,
                json={
                    "id": "alb-bob",
                    "assets": [
                        {
                            "id": "bob-asset-1",
                            "type": "IMAGE",
                            "originalFileName": "bob.jpg",
                            "exifInfo": {"exifImageWidth": 1920, "exifImageHeight": 1080},
                        }
                    ],
                },
            )
        if path == "/api/people":
            return httpx.Response(200, json={"people": []})
        if path == "/api/faces":
            return httpx.Response(200, json=[])
        if path == "/api/assets/alice-asset-1":
            if api_key != "alice-key":
                return httpx.Response(404, json={})
            return httpx.Response(
                200,
                json={
                    "id": "alice-asset-1",
                    "type": "IMAGE",
                    "originalFileName": "alice.jpg",
                    "exifInfo": {"exifImageWidth": 1920, "exifImageHeight": 1080},
                },
            )
        if path == "/api/assets/bob-asset-1":
            if api_key != "bob-key":
                return httpx.Response(404, json={})
            return httpx.Response(
                200,
                json={
                    "id": "bob-asset-1",
                    "type": "IMAGE",
                    "originalFileName": "bob.jpg",
                    "exifInfo": {"exifImageWidth": 1920, "exifImageHeight": 1080},
                },
            )
        if path == "/api/assets/alice-asset-1/original" and api_key == "alice-key":
            return httpx.Response(200, content=alice_jpg)
        if path == "/api/assets/bob-asset-1/original" and api_key == "bob-key":
            return httpx.Response(200, content=bob_jpg)
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_connections_crud_masking_and_secret_isolation(tmp_path: Path) -> None:
    seen: list[tuple[str, str]] = []
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=_multi_user_immich(seen))

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Create Alice (auto-default) and Bob
            r1 = await client.post(
                "/api/immich/connections",
                json={
                    "name": "Alice",
                    "base_url": "http://immich.local:2283/api/",
                    "api_key": "alice-key",
                },
            )
            assert r1.status_code == 201
            alice = r1.json()
            assert alice["is_default"] is True
            assert alice["base_url"] == "http://immich.local:2283"
            assert "alice-key" not in json.dumps(alice)

            r2 = await client.post(
                "/api/immich/connections",
                json={
                    "name": "Bob",
                    "base_url": "http://immich.local:2283",
                    "api_key": "bob-key",
                },
            )
            assert r2.status_code == 201
            bob = r2.json()
            assert bob["is_default"] is False

            # Test saved connection caches user profile
            t1 = await client.post(f"/api/immich/connections/{alice['id']}/test", json={})
            assert t1.status_code == 200 and t1.json()["ok"] is True
            assert t1.json()["user_name"] == "Alice"

            # Changing base_url without new api_key is rejected (400)
            bad_upd = await client.put(
                f"/api/immich/connections/{alice['id']}",
                json={"base_url": "http://evil.test"},
            )
            assert bad_upd.status_code == 400

            # Testing saved connection against a different URL never sends stored key
            seen.clear()
            bad_test = await client.post(
                f"/api/immich/connections/{alice['id']}/test",
                json={"immich_url": "http://evil.test"},
            )
            assert bad_test.json()["ok"] is False
            assert seen == []

            # Deleting default promotes remaining connection
            del_res = await client.delete(f"/api/immich/connections/{alice['id']}")
            assert del_res.status_code == 204
            listed = (await client.get("/api/immich/connections")).json()
            assert len(listed) == 1
            assert listed[0]["id"] == bob["id"]
            assert listed[0]["is_default"] is True


@pytest.mark.asyncio
async def test_legacy_single_user_db_migration_is_lossless(tmp_path: Path) -> None:
    db_path = tmp_path / "frame_the_immich.db"
    con = sqlite3.connect(str(db_path))
    con.executescript(
        """
        CREATE TABLE app_settings (
            key VARCHAR(100) PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at DATETIME
        );
        CREATE TABLE frame_tvs (
            id VARCHAR(36) PRIMARY KEY,
            name VARCHAR(120) NOT NULL,
            ip_address VARCHAR(255) NOT NULL,
            port INTEGER NOT NULL DEFAULT 8002,
            mac_address VARCHAR(32),
            model_year VARCHAR(32) NOT NULL DEFAULT 'auto',
            transport_type VARCHAR(32) NOT NULL DEFAULT 'mock',
            token_file VARCHAR(512),
            paired BOOLEAN NOT NULL DEFAULT 1,
            enabled BOOLEAN NOT NULL DEFAULT 1,
            paused BOOLEAN NOT NULL DEFAULT 0,
            rotation_interval_minutes INTEGER NOT NULL DEFAULT 30,
            keep_uploads INTEGER NOT NULL DEFAULT 3,
            active_hours_start VARCHAR(8),
            active_hours_end VARCHAR(8),
            landscape_matte_mode VARCHAR(32) NOT NULL DEFAULT 'none',
            samsung_matte_id VARCHAR(64) NOT NULL DEFAULT 'none',
            matte_color VARCHAR(16) NOT NULL DEFAULT '#F4F1EA',
            matte_size_pct FLOAT NOT NULL DEFAULT 6.0,
            portrait_pairing_enabled BOOLEAN NOT NULL DEFAULT 1,
            last_rotated_at DATETIME,
            last_status VARCHAR(64) NOT NULL DEFAULT 'paired',
            last_error TEXT,
            created_at DATETIME,
            updated_at DATETIME
        );
        CREATE TABLE curation_sources (
            id VARCHAR(36) PRIMARY KEY,
            tv_id VARCHAR(36) NOT NULL REFERENCES frame_tvs(id) ON DELETE CASCADE,
            name VARCHAR(120) NOT NULL,
            source_type VARCHAR(32) NOT NULL,
            weight INTEGER NOT NULL DEFAULT 1,
            enabled BOOLEAN NOT NULL DEFAULT 1,
            config_json TEXT NOT NULL DEFAULT '{}',
            created_at DATETIME,
            updated_at DATETIME
        );
        CREATE INDEX ix_curation_sources_tv_id ON curation_sources(tv_id);
        CREATE TABLE tv_upload_ledger (
            id VARCHAR(36) PRIMARY KEY,
            tv_id VARCHAR(36) NOT NULL REFERENCES frame_tvs(id) ON DELETE CASCADE,
            content_id VARCHAR(128) NOT NULL,
            asset_ids_json TEXT NOT NULL DEFAULT '[]',
            layout_mode VARCHAR(32) NOT NULL DEFAULT 'landscape',
            source_id VARCHAR(36),
            source_name VARCHAR(120),
            preview_filename VARCHAR(255),
            asset_summary TEXT,
            uploaded_at DATETIME,
            deleted_from_tv_at DATETIME
        );
        CREATE TABLE tv_favorite_assets (
            id VARCHAR(36) PRIMARY KEY,
            tv_id VARCHAR(36) NOT NULL REFERENCES frame_tvs(id) ON DELETE CASCADE,
            asset_id VARCHAR(64) NOT NULL,
            asset_summary TEXT,
            preview_filename VARCHAR(255),
            created_at DATETIME,
            UNIQUE(tv_id, asset_id)
        );
        INSERT INTO app_settings (key, value) VALUES
            ('immich_url', 'http://immich.local:2283'),
            ('immich_api_key', 'legacy-key');
        INSERT INTO frame_tvs (id, name, ip_address) VALUES ('tv-legacy', 'Old TV', '192.168.1.9');
        INSERT INTO curation_sources (id, tv_id, name, source_type, config_json) VALUES
            ('src-alb', 'tv-legacy', 'Legacy Album', 'album', '{"album_ids": ["a1"]}'),
            ('src-tvp', 'tv-legacy', 'Legacy TV Photos', 'tv_photos', '{}');
        INSERT INTO tv_upload_ledger (id, tv_id, content_id, asset_ids_json, layout_mode) VALUES
            ('led-1', 'tv-legacy', 'MY_1', '["asset-1"]', 'landscape');
        INSERT INTO tv_favorite_assets (id, tv_id, asset_id) VALUES
            ('fav-1', 'tv-legacy', 'asset-1');
        """
    )
    con.commit()
    con.close()

    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    # Backup file was created before migrating
    assert list(tmp_path.glob("frame_the_immich.db.pre-multiuser-*.bak"))

    async with session_factory() as session:
        conns = list((await session.execute(select(ImmichConnection))).scalars().all())
        assert len(conns) == 1
        default_conn = conns[0]
        assert default_conn.base_url == "http://immich.local:2283"
        assert default_conn.api_key == "legacy-key"
        assert default_conn.is_default is True

        alb = await session.get(CurationSource, "src-alb")
        tvp = await session.get(CurationSource, "src-tvp")
        assert alb is not None and alb.immich_connection_id == default_conn.id
        assert tvp is not None and tvp.immich_connection_id is None

        fk_issues = (await session.execute(text("PRAGMA foreign_key_check"))).all()
        assert fk_issues == []

        led_conn = (
            await session.execute(
                text("SELECT immich_connection_id FROM tv_upload_ledger WHERE id='led-1'")
            )
        ).scalar()
        fav_conn = (
            await session.execute(
                text("SELECT immich_connection_id FROM tv_favorite_assets WHERE id='fav-1'")
            )
        ).scalar()
        assert led_conn == default_conn.id
        assert fav_conn == default_conn.id

    await engine.dispose()


@pytest.mark.asyncio
async def test_multi_user_targeting_tv_lock_fail_closed_and_queue_cleanup(tmp_path: Path) -> None:
    seen: list[tuple[str, str]] = []
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=_multi_user_immich(seen))

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            alice = (
                await client.post(
                    "/api/immich/connections",
                    json={
                        "name": "Alice",
                        "base_url": "http://immich.local:2283",
                        "api_key": "alice-key",
                    },
                )
            ).json()
            bob = (
                await client.post(
                    "/api/immich/connections",
                    json={
                        "name": "Bob",
                        "base_url": "http://immich.local:2283",
                        "api_key": "bob-key",
                    },
                )
            ).json()

            # Shared TV (Living Room) + Locked TV (Alice's Bedroom)
            tv_shared = (
                await client.post(
                    "/api/tvs",
                    json={
                        "name": "Living Room",
                        "ip_address": "192.168.1.50",
                        "transport_type": "mock",
                    },
                )
            ).json()
            tv_alice = (
                await client.post(
                    "/api/tvs",
                    json={
                        "name": "Alice Bedroom",
                        "ip_address": "192.168.1.51",
                        "transport_type": "mock",
                        "restrict_connections": True,
                        "allowed_connection_ids": [alice["id"]],
                    },
                )
            ).json()
            app.state.tv_manager.register_mock_transport(
                tv_shared["id"], MockFrameTransport(initial_state=TVPowerState.ART_MODE)
            )
            app.state.tv_manager.register_mock_transport(
                tv_alice["id"], MockFrameTransport(initial_state=TVPowerState.ART_MODE)
            )

            # Bob source targeting ALL TVs -> only appears on Living Room, NOT Alice's Bedroom
            src_bob = (
                await client.post(
                    "/api/sources",
                    json={
                        "name": "Bob All TVs",
                        "source_type": "album",
                        "immich_connection_id": bob["id"],
                        "target_all_tvs": True,
                        "config": {"album_ids": ["alb-bob"]},
                    },
                )
            ).json()
            assert src_bob["immich_connection_name"] == "Bob"

            # Explicitly targeting Alice's locked TV from Bob's source is rejected
            bad_target = await client.post(
                "/api/sources",
                json={
                    "name": "Bob Sneak",
                    "source_type": "album",
                    "immich_connection_id": bob["id"],
                    "target_all_tvs": False,
                    "target_tv_ids": [tv_alice["id"]],
                    "config": {"album_ids": ["alb-bob"]},
                },
            )
            assert bad_target.status_code == 400

            # Alice source targeting Alice's Bedroom only
            src_alice = (
                await client.post(
                    "/api/sources",
                    json={
                        "name": "Alice Room",
                        "source_type": "album",
                        "immich_connection_id": alice["id"],
                        "target_all_tvs": False,
                        "target_tv_ids": [tv_alice["id"]],
                        "config": {"album_ids": ["alb-alice"]},
                    },
                )
            ).json()

            # Effective sources respect both targeting and TV lock
            shared_srcs = (await client.get(f"/api/tvs/{tv_shared['id']}/sources")).json()
            alice_srcs = (await client.get(f"/api/tvs/{tv_alice['id']}/sources")).json()
            assert [s["id"] for s in shared_srcs] == [src_bob["id"]]
            assert [s["id"] for s in alice_srcs] == [src_alice["id"]]

            # Rotate both TVs and assert each used the owning user's API key
            seen.clear()
            rot_shared = (await client.post(f"/api/tvs/{tv_shared['id']}/rotate", json={})).json()
            assert rot_shared["status"] == "rotated"
            assert rot_shared["upload"]["immich_connection_id"] == bob["id"]
            assert rot_shared["upload"]["immich_connection_name"] == "Bob"
            assert rot_shared["upload"]["asset_ids"] == ["bob-asset-1"]
            assert all(k == "bob-key" for k, _ in seen)

            seen.clear()
            rot_alice = (await client.post(f"/api/tvs/{tv_alice['id']}/rotate", json={})).json()
            assert rot_alice["status"] == "rotated"
            assert rot_alice["upload"]["immich_connection_id"] == alice["id"]
            assert rot_alice["upload"]["asset_ids"] == ["alice-asset-1"]
            assert all(k == "alice-key" for k, _ in seen)

            # Queue Bob art on Shared TV, then lock to Alice -> queue & override cleared
            await client.post(
                f"/api/tvs/{tv_shared['id']}/source-override", json={"source_id": src_bob["id"]}
            )
            q_res = await client.post(f"/api/tvs/{tv_shared['id']}/queue", json={})
            assert q_res.status_code == 200
            upd = (
                await client.put(
                    f"/api/tvs/{tv_shared['id']}",
                    json={"restrict_connections": True, "allowed_connection_ids": [alice["id"]]},
                )
            ).json()
            assert upd["active_source_override_id"] is None
            assert upd["queued_artwork"] is None

            # Delete Alice -> Alice's TV stays restricted (fail-closed) and gets 0 sources from Bob
            await client.delete(f"/api/immich/connections/{alice['id']}")
            after_del_srcs = (await client.get(f"/api/tvs/{tv_alice['id']}/sources")).json()
            assert after_del_srcs == []
            rot_after = (await client.post(f"/api/tvs/{tv_alice['id']}/rotate", json={})).json()
            assert rot_after["status"] == "no_assets"


def test_ha_discovery_disambiguates_duplicate_source_names() -> None:
    tv = FrameTV(id="tv-dup", name="Shared", ip_address="192.168.1.60")
    sources = [
        CurationSource(
            id="s1", name="Favorites", source_type="favorites", immich_connection_id="c1"
        ),
        CurationSource(
            id="s2", name="Favorites", source_type="favorites", immich_connection_id="c2"
        ),
        CurationSource(id="s3", name="Landscapes", source_type="album", immich_connection_id="c1"),
    ]
    payloads = build_discovery_payloads(
        tv, sources, connection_names={"c1": "Alice", "c2": "Bob"}
    )
    select_cfg = next(
        p for t, p in payloads if "/select/frame_the_immich_tv-dup/curation_source/config" in t
    )
    assert select_cfg["options"] == [
        ALL_SOURCES_OPTION,
        "Favorites (Alice)",
        "Favorites (Bob)",
        "Landscapes",
    ]
