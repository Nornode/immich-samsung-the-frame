"""End-to-end FastAPI endpoint tests for Frame the Immich."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import get_args

import httpx
import numpy as np
import pytest
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.schemas import SourceType
from app.tv.protocol import MockFrameTransport, TVPowerState


def _make_mock_immich() -> httpx.MockTransport:
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (70, 110, 150)).save(buf, format="JPEG", quality=90)
    jpeg_bytes = buf.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/server/ping":
            return httpx.Response(200, json={"res": "pong"})
        if path == "/api/server/version":
            return httpx.Response(200, json={"major": 1, "minor": 133, "patch": 0})
        if path == "/api/users/me":
            return httpx.Response(200, json={"email": "user@example.com", "name": "Demo User"})
        if path == "/api/albums":
            return httpx.Response(
                200,
                json=[{"id": "alb-demo", "albumName": "Frame Art", "assetCount": 1}],
            )
        if path == "/api/albums/alb-demo":
            return httpx.Response(
                200,
                json={
                    "id": "alb-demo",
                    "assets": [
                        {
                            "id": "asset-demo-1",
                            "type": "IMAGE",
                            "originalFileName": "sunset.jpg",
                            "exifInfo": {"exifImageWidth": 1920, "exifImageHeight": 1080},
                        }
                    ],
                },
            )
        if path == "/api/people":
            return httpx.Response(200, json={"people": []})
        if path == "/api/faces":
            return httpx.Response(200, json=[])
        if path == "/api/assets/asset-demo-1/original":
            return httpx.Response(200, content=jpeg_bytes)
        if path == "/api/assets/asset-demo-1":
            return httpx.Response(
                200,
                json={
                    "id": "asset-demo-1",
                    "type": "IMAGE",
                    "originalFileName": "sunset.jpg",
                    "exifInfo": {"exifImageWidth": 1920, "exifImageHeight": 1080},
                },
            )
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_api_full_lifecycle(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=_make_mock_immich())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["app"] == "Frame the Immich"

            # Save settings & verify key masking
            put_res = await client.put(
                "/api/settings",
                json={
                    "immich_url": "http://immich.local:2283/api/",
                    "immich_api_key": "mysecretapikey123",
                },
            )
            assert put_res.status_code == 200
            s_data = put_res.json()
            assert s_data["immich_url"] == "http://immich.local:2283"
            assert s_data["has_api_key"] is True
            assert "mysecret" not in s_data["api_key_masked"]

            # Test Immich connection
            test_res = await client.post("/api/settings/test-immich", json={})
            assert test_res.status_code == 200
            assert test_res.json()["ok"] is True
            assert test_res.json()["album_count"] == 1

            # Create mock TV
            tv_res = await client.post(
                "/api/tvs",
                json={
                    "name": "Living Room Frame",
                    "ip_address": "tv-1.example.invalid",
                    "transport_type": "mock",
                    "rotation_interval_minutes": 15,
                    "keep_uploads": 3,
                },
            )
            assert tv_res.status_code == 201
            tv_id = tv_res.json()["id"]

            # Attach an album curation source
            src_res = await client.post(
                f"/api/tvs/{tv_id}/sources",
                json={
                    "name": "Frame Art Album",
                    "source_type": "album",
                    "weight": 2,
                    "enabled": True,
                    "config": {"album_ids": ["alb-demo"]},
                },
            )
            assert src_res.status_code == 201

            # Preview compose (non-destructive)
            prev_res = await client.post("/api/preview/compose", json={"tv_id": tv_id})
            assert prev_res.status_code == 200
            assert prev_res.json()["preview_data_url"].startswith("data:image/webp;base64,")

            # Rotate TV and verify preview endpoint works
            rot_res = await client.post(f"/api/tvs/{tv_id}/rotate", json={"force_wake": False})
            assert rot_res.status_code == 200
            rot_body = rot_res.json()
            assert rot_body["status"] == "rotated"
            preview_url = rot_body["upload"]["preview_url"]
            assert preview_url

            img_res = await client.get(preview_url)
            assert img_res.status_code == 200
            assert img_res.headers["content-type"] == "image/webp"

            # Pause & Resume webhook checks
            p_res = await client.post(f"/api/tvs/{tv_id}/pause")
            assert p_res.status_code == 200
            assert p_res.json()["paused"] is True

            r_res = await client.post(f"/api/tvs/{tv_id}/resume")
            assert r_res.status_code == 200
            assert r_res.json()["paused"] is False

            # Capture explicit snapshot & fetch thumbnail
            snap_res = await client.post(
                f"/api/tvs/{tv_id}/snapshots",
                json={"name": "Before Test", "include_thumbnails": True},
            )
            assert snap_res.status_code == 201
            snap_body = snap_res.json()
            assert snap_body["photo_count"] >= 1
            thumb_url = snap_body["photos"][0]["thumbnail_url"]
            assert thumb_url
            thumb_res = await client.get(thumb_url)
            assert thumb_res.status_code == 200
            assert thumb_res.headers["content-type"] == "image/jpeg"

            # Restore baseline snapshot via API
            rest_res = await client.post(
                f"/api/tvs/{tv_id}/restore-baseline",
                json={"pause_rotation": True, "cleanup_app_uploads": False},
            )
            assert rest_res.status_code == 200
            assert rest_res.json()["ok"] is True

            # Restore a historical Upload Ledger entry via API
            hist_res = await client.get(f"/api/tvs/{tv_id}/history")
            assert hist_res.status_code == 200
            ledger_id = hist_res.json()[0]["id"]

            ledger_rest_res = await client.post(
                f"/api/tvs/{tv_id}/history/{ledger_id}/restore",
                json={"force_wake": False, "pause_rotation": True},
            )
            assert ledger_rest_res.status_code == 200
            assert ledger_rest_res.json()["status"] == "restored"
            assert ledger_rest_res.json()["upload"] is not None

            missing_rest_res = await client.post(
                f"/api/tvs/{tv_id}/history/nonexistent-id/restore",
                json={},
            )
            assert missing_rest_res.status_code == 404

            # Delete TV cleanly
            del_res = await client.delete(f"/api/tvs/{tv_id}")
            assert del_res.status_code == 204


@pytest.mark.asyncio
async def test_source_photo_editing_persists_and_applies_in_preview(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=_make_mock_immich())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.put(
                "/api/settings",
                json={"immich_url": "http://immich.local:2283", "immich_api_key": "key123"},
            )
            tv_res = await client.post(
                "/api/tvs",
                json={
                    "name": "Studio Frame",
                    "ip_address": "tv-2.example.invalid",
                    "transport_type": "mock",
                },
            )
            tv_id = tv_res.json()["id"]

            src_res = await client.post(
                f"/api/tvs/{tv_id}/sources",
                json={
                    "name": "Monochrome Grain",
                    "source_type": "album",
                    "weight": 1,
                    "enabled": True,
                    "config": {
                        "album_ids": ["alb-demo"],
                        "grayscale": True,
                        "grain_intensity": 65,
                        "contrast": 15,
                        "brightness": -5,
                        "warmth": 0,
                        "vignette": 20,
                    },
                },
            )
            assert src_res.status_code == 201
            src = src_res.json()
            assert src["config"]["grayscale"] is True
            assert src["config"]["grain_intensity"] == 65
            assert src["config"]["contrast"] == 15
            assert src["config"]["brightness"] == -5
            assert src["config"]["vignette"] == 20

            prev_res = await client.post(
                "/api/preview/compose",
                json={"tv_id": tv_id, "source_id": src["id"]},
            )
            assert prev_res.status_code == 200
            data_url = prev_res.json()["preview_data_url"]
            raw_webp = base64.b64decode(data_url.split(",", 1)[1])
            preview_img = np.asarray(
                Image.open(io.BytesIO(raw_webp)).convert("RGB"),
                dtype=np.float32,
            )

            # Original mock photo is solid (70, 110, 150) — blue >> red.
            # After grayscale + grain, R and B channels match closely and have grain variance.
            assert float(np.abs(preview_img[:, :, 0] - preview_img[:, :, 2]).mean()) < 3.0
            assert float(preview_img[:, :, 0].std()) > 5.0


@pytest.mark.asyncio
async def test_api_queue_next_artwork_and_clear(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=_make_mock_immich())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.put(
                "/api/settings",
                json={"immich_url": "http://immich.local:2283", "immich_api_key": "key123"},
            )
            tv_res = await client.post(
                "/api/tvs",
                json={
                    "name": "Living Room Frame",
                    "ip_address": "tv-3.example.invalid",
                    "transport_type": "mock",
                },
            )
            assert tv_res.status_code == 201
            tv_id = tv_res.json()["id"]

            src_res = await client.post(
                f"/api/tvs/{tv_id}/sources",
                json={
                    "name": "Frame Art",
                    "source_type": "album",
                    "weight": 1,
                    "enabled": True,
                    "config": {"album_ids": ["alb-demo"]},
                },
            )
            assert src_res.status_code == 201

            # Queue next artwork
            q_res = await client.post(f"/api/tvs/{tv_id}/queue", json={})
            assert q_res.status_code == 200
            q_data = q_res.json()
            assert q_data["tv_id"] == tv_id
            assert q_data["asset_ids"] == ["asset-demo-1"]
            assert q_data["preview_url"] is not None

            # TV endpoint exposes queued_artwork
            tv_get = await client.get(f"/api/tvs/{tv_id}")
            assert tv_get.status_code == 200
            assert tv_get.json()["queued_artwork"]["id"] == q_data["id"]

            # Clear queue
            del_res = await client.delete(f"/api/tvs/{tv_id}/queue")
            assert del_res.status_code == 204
            tv_after_del = await client.get(f"/api/tvs/{tv_id}")
            assert tv_after_del.json()["queued_artwork"] is None

            # Queue again and verify rotate consumes the queued image
            q_res2 = await client.post(f"/api/tvs/{tv_id}/queue", json={})
            assert q_res2.status_code == 200
            rot_res = await client.post(f"/api/tvs/{tv_id}/rotate", json={"force_wake": False})
            assert rot_res.status_code == 200
            assert rot_res.json()["status"] == "rotated"
            assert "queued" in rot_res.json()["message"].lower()

            tv_after_rot = await client.get(f"/api/tvs/{tv_id}")
            assert tv_after_rot.json()["queued_artwork"] is None


@pytest.mark.asyncio
async def test_immich_test_surfaces_missing_permissions(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/server/ping":
            return httpx.Response(200, json={"res": "pong"})
        if path == "/api/server/version":
            return httpx.Response(200, json={"major": 1, "minor": 135, "patch": 0})
        if path == "/api/api-keys/me":
            return httpx.Response(
                200,
                json={
                    "id": "key-1",
                    "name": "Frame",
                    "permissions": ["asset.read", "asset.download", "album.read", "person.read"],
                },
            )
        if path == "/api/users/me":
            return httpx.Response(403, json={"message": "Missing required permission: user.read"})
        if path == "/api/albums":
            return httpx.Response(200, json=[{"id": "alb-1", "albumName": "Art", "assetCount": 2}])
        return httpx.Response(404, json={})

    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=httpx.MockTransport(handler))

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/api/settings/test-immich",
                json={"immich_url": "http://immich.local:2283", "immich_api_key": "scoped-key"},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["ok"] is True
            assert body["album_count"] == 1
            assert set(body["missing_permissions"]) == {
                "asset.view",
                "face.read",
                "memory.read",
                "user.read",
            }
            statuses = {p["scope"]: p["status"] for p in body["permissions"]}
            assert statuses["asset.read"] == "granted"
            assert statuses["face.read"] == "missing"
            assert statuses["user.read"] == "missing"


@pytest.mark.asyncio
async def test_immich_test_fallback_probing_when_api_keys_me_unavailable(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/server/ping":
            return httpx.Response(200, json={"res": "pong"})
        if path == "/api/server/version":
            return httpx.Response(200, json={"major": 1, "minor": 120, "patch": 0})
        if path == "/api/api-keys/me":
            return httpx.Response(404, json={})
        if path == "/api/users/me":
            return httpx.Response(200, json={"email": "user@example.com", "name": "Demo User"})
        if path == "/api/albums":
            return httpx.Response(200, json=[])
        if path == "/api/people":
            return httpx.Response(200, json={"people": []})
        if path == "/api/memories":
            return httpx.Response(403, json={"message": "Missing required permission: memory.read"})
        if path == "/api/search/random":
            return httpx.Response(200, json=[{"id": "asset-1"}])
        if path == "/api/faces":
            return httpx.Response(403, json={"message": "Missing required permission: face.read"})
        return httpx.Response(404, json={})

    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=httpx.MockTransport(handler))

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/api/settings/test-immich",
                json={"immich_url": "http://immich.local:2283", "immich_api_key": "old-key"},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["ok"] is True
            assert set(body["missing_permissions"]) == {"face.read", "memory.read"}
            statuses = {p["scope"]: p["status"] for p in body["permissions"]}
            assert statuses["asset.read"] == "granted"
            assert statuses["person.read"] == "granted"
            assert statuses["face.read"] == "missing"
            assert statuses["memory.read"] == "missing"
            assert statuses["asset.download"] == "unknown"


@pytest.mark.asyncio
async def test_tv_favorites_of_favorites_crud_preview_and_rotation(tmp_path: Path) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (70, 110, 150)).save(buf, format="JPEG", quality=90)
    sample_jpeg = buf.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/assets/fav-1":
            return httpx.Response(
                200,
                json={
                    "id": "fav-1",
                    "type": "IMAGE",
                    "originalFileName": "Sunset.jpg",
                    "isFavorite": True,
                    "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
                },
            )
        if path == "/api/assets/fav-2":
            return httpx.Response(
                200,
                json={
                    "id": "fav-2",
                    "type": "IMAGE",
                    "originalFileName": "UnstarredInImmich.jpg",
                    "isFavorite": False,
                    "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
                },
            )
        if path == "/api/faces":
            return httpx.Response(200, json=[])
        if path.endswith("/original"):
            return httpx.Response(200, content=sample_jpeg, headers={"content-type": "image/jpeg"})
        return httpx.Response(404, json={})

    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=httpx.MockTransport(handler))

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.put(
                "/api/settings",
                json={"immich_url": "http://immich.local:2283", "immich_api_key": "k"},
            )
            tv_res = await client.post(
                "/api/tvs",
                json={"name": "Den Frame", "ip_address": "192.168.1.55", "transport_type": "mock"},
            )
            tv_id = tv_res.json()["id"]
            mock_tv = MockFrameTransport(
                initial_state=TVPowerState.ART_MODE,
                preexisting_ids=["MY_F0001"],
            )
            app.state.tv_manager.register_mock_transport(tv_id, mock_tv)
            await client.post(f"/api/tvs/{tv_id}/pair", json={"timeout_seconds": 5})

            # Add two TV favorites
            add_res = await client.post(
                f"/api/tvs/{tv_id}/favorites",
                json={"asset_ids": ["fav-1", "fav-2"], "asset_summary": "Best Shots"},
            )
            assert add_res.status_code == 201
            assert len(add_res.json()) == 2

            # Create favorites_of_favorites source requiring Immich favorite -> only fav-1 eligible
            src_res = await client.post(
                f"/api/tvs/{tv_id}/sources",
                json={
                    "name": "Best of Best",
                    "source_type": "favorites_of_favorites",
                    "weight": 5,
                    "config": {"require_immich_favorite": True},
                },
            )
            assert src_res.status_code == 201
            src_id = src_res.json()["id"]

            prev_res = await client.post(
                "/api/preview/compose",
                json={"tv_id": tv_id, "source_id": src_id},
            )
            assert prev_res.status_code == 200
            assert prev_res.json()["asset_ids"] == ["fav-1"]

            rot_res = await client.post(f"/api/tvs/{tv_id}/rotate", json={"force_wake": False})
            assert rot_res.status_code == 200
            assert rot_res.json()["status"] == "rotated"
            assert rot_res.json()["upload"]["asset_ids"] == ["fav-1"]

            # Delete fav-1 from TV favorites
            del_res = await client.delete(f"/api/tvs/{tv_id}/favorites/fav-1")
            assert del_res.status_code == 204
            list_res = await client.get(f"/api/tvs/{tv_id}/favorites")
            assert [f["asset_id"] for f in list_res.json()] == ["fav-2"]


@pytest.mark.asyncio
async def test_tv_photos_snapshot_curation_never_deleted_by_cleanup(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            tv_res = await client.post(
                "/api/tvs",
                json={
                    "name": "Bedroom Frame",
                    "ip_address": "192.168.1.56",
                    "transport_type": "mock",
                    "keep_uploads": 1,
                },
            )
            tv_id = tv_res.json()["id"]
            mock_tv = MockFrameTransport(
                initial_state=TVPowerState.ART_MODE,
                preexisting_ids=["MY_F0001"],
            )
            app.state.tv_manager.register_mock_transport(tv_id, mock_tv)
            await client.post(f"/api/tvs/{tv_id}/pair", json={"timeout_seconds": 5})

            # Capture a snapshot of mock TV's existing photos (MY_F0001, SAM_0001)
            snap_res = await client.post(
                f"/api/tvs/{tv_id}/snapshots",
                json={"name": "Baseline TV Art", "is_baseline": True, "include_thumbnails": True},
            )
            assert snap_res.status_code == 201
            snap_id = snap_res.json()["id"]

            # Create tv_photos source filtered to MY-C0002
            src_res = await client.post(
                f"/api/tvs/{tv_id}/sources",
                json={
                    "name": "My Existing TV Art",
                    "source_type": "tv_photos",
                    "weight": 3,
                    "config": {"snapshot_id": snap_id, "tv_photo_category": "my_photos"},
                },
            )
            assert src_res.status_code == 201
            src_id = src_res.json()["id"]

            # Preview works even without Immich configured
            prev_res = await client.post(
                "/api/preview/compose",
                json={"tv_id": tv_id, "source_id": src_id},
            )
            assert prev_res.status_code == 200
            assert prev_res.json()["layout_mode"] == "tv_photo"
            assert prev_res.json()["preview_data_url"].startswith("data:image/webp;base64,")

            # Rotate displays existing TV photo and records non-managed ledger row
            rot1 = await client.post(f"/api/tvs/{tv_id}/rotate", json={"force_wake": False})
            assert rot1.status_code == 200
            assert rot1.json()["status"] == "rotated"
            upload = rot1.json()["upload"]
            assert upload["content_id"] == "MY_F0001"
            assert upload["is_managed_upload"] is False

            # Rotating again does not clean up MY_F0001
            rot2 = await client.post(f"/api/tvs/{tv_id}/rotate", json={"force_wake": False})
            assert rot2.status_code == 200
            assert rot2.json()["cleaned_content_ids"] == []


@pytest.mark.asyncio
async def test_list_tv_sources_supports_all_source_types(tmp_path: Path) -> None:
    """Ensure GET /api/tvs/{tv_id}/sources serializes every SourceType without 500s."""
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg, immich_transport=_make_mock_immich())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            tv_res = await client.post(
                "/api/tvs",
                json={
                    "name": "Studio Frame",
                    "ip_address": "192.168.1.56",
                    "transport_type": "mock",
                },
            )
            assert tv_res.status_code == 201
            tv_id = tv_res.json()["id"]

            expected_types = list(get_args(SourceType))
            assert "favorites_of_favorites" in expected_types
            assert "tv_photos" in expected_types

            for st in expected_types:
                create_res = await client.post(
                    f"/api/tvs/{tv_id}/sources",
                    json={"name": f"Source {st}", "source_type": st, "weight": 1, "config": {}},
                )
                assert create_res.status_code == 201, f"Failed creating {st}: {create_res.text}"

            list_res = await client.get(f"/api/tvs/{tv_id}/sources")
            assert list_res.status_code == 200
            returned_types = [item["source_type"] for item in list_res.json()]
            assert returned_types == expected_types


@pytest.mark.asyncio
async def test_live_tv_photos_listing_thumbnails_and_subset_curation(tmp_path: Path) -> None:
    """Existing TV Photos loads directly from TV without storing images in the container."""
    cfg = Settings(data_dir=tmp_path, allow_mock_tv=True)
    app = create_app(settings=cfg)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            tv_res = await client.post(
                "/api/tvs",
                json={
                    "name": "Gallery Frame",
                    "ip_address": "192.168.1.57",
                    "transport_type": "mock",
                },
            )
            assert tv_res.status_code == 201
            tv_id = tv_res.json()["id"]
            mock_tv = MockFrameTransport(
                initial_state=TVPowerState.ART_MODE,
                preexisting_ids=["MY_F0001", "MY_F0002", "SAM_0001"],
            )
            app.state.tv_manager.register_mock_transport(tv_id, mock_tv)
            await client.post(f"/api/tvs/{tv_id}/pair", json={"timeout_seconds": 5})

            before_snaps = (
                set(cfg.snapshots_dir.iterdir()) if cfg.snapshots_dir.exists() else set()
            )

            # List live TV photos without creating any snapshot
            photos_res = await client.get(f"/api/tvs/{tv_id}/tv-photos")
            assert photos_res.status_code == 200
            photos = photos_res.json()
            assert [p["content_id"] for p in photos] == ["MY_F0001", "MY_F0002", "SAM_0001"]
            assert photos[0]["thumbnail_url"] == f"/api/tvs/{tv_id}/tv-photos/MY_F0001/thumbnail"

            # Fetch live thumbnail directly from TV
            thumb_res = await client.get(photos[1]["thumbnail_url"])
            assert thumb_res.status_code == 200
            assert thumb_res.headers["content-type"] == "image/jpeg"
            assert thumb_res.content.startswith(b"\xff\xd8")

            # Verify nothing was persisted to snapshots or previews directories
            after_snaps = (
                set(cfg.snapshots_dir.iterdir()) if cfg.snapshots_dir.exists() else set()
            )
            assert after_snaps == before_snaps
            assert not cfg.previews_dir.exists() or list(cfg.previews_dir.iterdir()) == []

            # Create tv_photos source selecting only a subset (MY_F0002)
            src_res = await client.post(
                f"/api/tvs/{tv_id}/sources",
                json={
                    "name": "Selected TV Subset",
                    "source_type": "tv_photos",
                    "weight": 2,
                    "config": {
                        "tv_photo_category": "my_photos",
                        "tv_photo_ids": ["MY_F0002"],
                    },
                },
            )
            assert src_res.status_code == 201
            src_id = src_res.json()["id"]

            # Preview compose fetches thumbnail live from TV in memory
            prev_res = await client.post(
                "/api/preview/compose",
                json={"tv_id": tv_id, "source_id": src_id},
            )
            assert prev_res.status_code == 200
            prev_json = prev_res.json()
            assert prev_json["layout_mode"] == "tv_photo"
            assert "MY_F0002" in prev_json["asset_summary"]
            assert prev_json["preview_data_url"].startswith("data:image/webp;base64,")

            # Rotate displays only the selected subset photo without storing preview files
            rot_res = await client.post(f"/api/tvs/{tv_id}/rotate", json={"force_wake": False})
            assert rot_res.status_code == 200
            assert rot_res.json()["status"] == "rotated"
            upload = rot_res.json()["upload"]
            assert upload["content_id"] == "MY_F0002"
            assert upload["is_managed_upload"] is False
            assert upload["preview_url"] == f"/api/tvs/{tv_id}/tv-photos/MY_F0002/thumbnail"
            assert not cfg.previews_dir.exists() or list(cfg.previews_dir.iterdir()) == []
