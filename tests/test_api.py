"""End-to-end FastAPI endpoint tests for Frame the Immich."""

from __future__ import annotations

import base64
import io
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image

from app.config import Settings
from app.main import create_app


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
