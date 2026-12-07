"""Tests for ImmichClient and CurationSelector behavior."""

from __future__ import annotations

import json
import random
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.curation.selector import (
    CurationSelector,
    NoEligibleAssetsError,
    _on_this_day_window,
)
from app.database import create_engine_and_sessionmaker, init_db
from app.immich.client import ImmichClient
from app.models import AssetHistory, CurationSource, FrameTV


def _make_mock_immich_transport(state: dict) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/server/ping":
            return httpx.Response(200, json={"res": "pong"})
        if path == "/api/server/version":
            return httpx.Response(200, json={"major": 1, "minor": 132, "patch": 0})
        if path == "/api/users/me":
            return httpx.Response(200, json={"email": "user@example.com", "name": "Demo User"})
        if path == "/api/albums":
            return httpx.Response(
                200,
                json=[
                    {"id": "alb-1", "albumName": "Art Picks", "assetCount": 3},
                ],
            )
        if path == "/api/albums/alb-1":
            return httpx.Response(200, json={"id": "alb-1", "assets": state["album_assets"]})
        if path == "/api/memories":
            return httpx.Response(200, json=state.get("memories", []))
        if path == "/api/search/smart":
            state.setdefault("smart_payloads", []).append(json.loads(request.content or b"{}"))
            return httpx.Response(200, json={"assets": {"items": state.get("smart_assets", [])}})
        if path == "/api/search/metadata":
            state.setdefault("metadata_payloads", []).append(json.loads(request.content or b"{}"))
            earliest = state.get("earliest_asset")
            items = [earliest] if earliest else []
            return httpx.Response(200, json={"assets": {"items": items}})
        if path == "/api/search/random":
            state.setdefault("random_payloads", []).append(json.loads(request.content or b"{}"))
            return httpx.Response(200, json=state.get("random_assets", []))
        if path == "/api/faces":
            return httpx.Response(200, json=[])
        if path.startswith("/api/assets/") and path.endswith("/original"):
            asset_id = path.split("/")[3]
            state["downloads"].append(("original", asset_id))
            return httpx.Response(200, content=b"ORIG-BYTES")
        if path.startswith("/api/assets/") and path.endswith("/thumbnail"):
            asset_id = path.split("/")[3]
            state["downloads"].append(("preview", asset_id))
            return httpx.Response(200, content=b"PREVIEW-BYTES")
        return httpx.Response(404, json={"message": "Not found"})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_immich_raw_fallback_and_memories_fallthrough(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    state = {
        "memories": [],  # Empty today -> should fall back to album source
        "album_assets": [
            {
                "id": "raw-1",
                "type": "IMAGE",
                "originalFileName": "DSC0001.ARW",
                "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
            },
            {
                "id": "scr-1",
                "type": "IMAGE",
                "originalFileName": "Screenshot_2026.png",
                "exifInfo": {"exifImageWidth": 1920, "exifImageHeight": 1080},
            },
        ],
        "downloads": [],
    }
    transport = _make_mock_immich_transport(state)

    async with session_factory() as session:
        tv = FrameTV(id="tv-1", name="Study", ip_address="tv-1.example.invalid")
        session.add(tv)
        mem_src = CurationSource(
            id="src-mem",
            tv_id="tv-1",
            name="Memories",
            source_type="memories",
            weight=10,
            enabled=True,
            config_json="{}",
        )
        alb_src = CurationSource(
            id="src-alb",
            tv_id="tv-1",
            name="Art Album",
            source_type="album",
            weight=1,
            enabled=True,
            config_json=json.dumps({"album_ids": ["alb-1"], "exclude_screenshots": True}),
        )
        session.add_all([mem_src, alb_src])
        await session.commit()

        async with ImmichClient(
            "http://immich.local:2283/api", "secret", transport=transport
        ) as immich:
            assert immich.base_url == "http://immich.local:2283"
            selector = CurationSelector(immich, rng=random.Random(42))
            batch = await selector.select_for_tv(session, tv_id="tv-1", sources=[mem_src, alb_src])
            assert batch.source_id == "src-alb"
            assert [a["id"] for a in batch.assets] == ["raw-1"]
            raw_bytes = await immich.download_best_image(batch.assets[0])
            assert raw_bytes == b"PREVIEW-BYTES"
            assert ("preview", "raw-1") in state["downloads"]

    await engine.dispose()


@pytest.mark.asyncio
async def test_portrait_pairing_and_anti_repeat_history_cycle(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path)
    engine, session_factory = create_engine_and_sessionmaker(cfg)
    await init_db(engine, session_factory, cfg)

    state = {
        "smart_assets": [
            {
                "id": "p-1",
                "type": "IMAGE",
                "originalFileName": "P1.jpg",
                "exifInfo": {
                    "exifImageWidth": 3000,
                    "exifImageHeight": 4000,
                    "dateTimeOriginal": "2025-08-10T10:00:00Z",
                },
            },
            {
                "id": "p-2",
                "type": "IMAGE",
                "originalFileName": "P2.jpg",
                # Raw width > height, EXIF orientation 6 rotates to portrait!
                "exifInfo": {
                    "exifImageWidth": 4000,
                    "exifImageHeight": 3000,
                    "orientation": "6",
                    "dateTimeOriginal": "2025-08-10T10:05:00Z",
                },
            },
        ],
        "downloads": [],
    }
    transport = _make_mock_immich_transport(state)

    async with session_factory() as session:
        tv = FrameTV(id="tv-2", name="Hallway", ip_address="tv-2.example.invalid")
        session.add(tv)
        smart_src = CurationSource(
            id="src-smart",
            tv_id="tv-2",
            name="Portraits",
            source_type="smart_search",
            weight=1,
            enabled=True,
            config_json=json.dumps({"query": "street photography"}),
        )
        # Mark both already shown once to test anti-repeat reset
        session.add_all(
            [
                smart_src,
                AssetHistory(tv_id="tv-2", asset_id="p-1"),
                AssetHistory(tv_id="tv-2", asset_id="p-2"),
            ]
        )
        await session.commit()

        async with ImmichClient(
            "http://immich.local:2283", "secret", transport=transport
        ) as immich:
            selector = CurationSelector(immich, rng=random.Random(7))
            batch = await selector.select_for_tv(
                session, tv_id="tv-2", sources=[smart_src], portrait_pairing_enabled=True
            )
            assert batch.mode == "diptych"
            assert {a["id"] for a in batch.assets} == {"p-1", "p-2"}

            # Also verify memories date matching helper
            state["memories"] = [
                {
                    "memoryAt": f"2022-{date.today().month:02d}-{date.today().day:02d}T00:00:00Z",
                    "assets": [state["smart_assets"][0]],
                }
            ]
            mem_assets = await immich.get_memories_for_today()
            assert [a["id"] for a in mem_assets] == ["p-1"]

            # Empty enabled sources raises NoEligibleAssetsError
            smart_src.enabled = False
            with pytest.raises(NoEligibleAssetsError):
                await selector.select_for_tv(session, tv_id="tv-2", sources=[smart_src])

    await engine.dispose()


@pytest.mark.asyncio
async def test_favorites_source_passes_is_favorite(tmp_path: Path) -> None:
    state: dict = {
        "album_assets": [],
        "random_assets": [
            {
                "id": "fav-1",
                "type": "IMAGE",
                "originalFileName": "Sunset.jpg",
                "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
            }
        ],
        "downloads": [],
    }
    transport = _make_mock_immich_transport(state)

    async with ImmichClient(
        "http://immich.local:2283", "secret", transport=transport
    ) as immich:
        selector = CurationSelector(immich, rng=random.Random(1))
        candidates = await selector.fetch_candidates_for_source(
            "favorites", {"exclude_screenshots": True}
        )
        assert [c["id"] for c in candidates] == ["fav-1"]
        assert state["random_payloads"][-1]["isFavorite"] is True


@pytest.mark.asyncio
async def test_memories_source_respects_exclude_screenshots() -> None:
    today_iso = f"2022-{date.today().month:02d}-{date.today().day:02d}T00:00:00Z"
    state: dict = {
        "memories": [
            {
                "memoryAt": today_iso,
                "assets": [
                    {
                        "id": "mem-photo",
                        "type": "IMAGE",
                        "originalFileName": "IMG_2022.jpg",
                        "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
                    },
                    {
                        "id": "mem-shot",
                        "type": "IMAGE",
                        "originalFileName": "Screenshot_2022.png",
                        "exifInfo": {"exifImageWidth": 1080, "exifImageHeight": 2400},
                    },
                ],
            }
        ],
        "downloads": [],
    }
    transport = _make_mock_immich_transport(state)

    async with ImmichClient(
        "http://immich.local:2283", "secret", transport=transport
    ) as immich:
        selector = CurationSelector(immich, rng=random.Random(1))
        filtered = await selector.fetch_candidates_for_source(
            "memories", {"exclude_screenshots": True}
        )
        assert [c["id"] for c in filtered] == ["mem-photo"]

        unfiltered = await selector.fetch_candidates_for_source(
            "memories", {"exclude_screenshots": False}
        )
        assert {c["id"] for c in unfiltered} == {"mem-photo", "mem-shot"}


@pytest.mark.asyncio
async def test_recent_source_passes_taken_after_and_excludes_screenshots() -> None:
    state: dict = {
        "random_assets": [
            {
                "id": "rec-1",
                "type": "IMAGE",
                "originalFileName": "Recent.jpg",
                "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
            },
            {
                "id": "rec-shot",
                "type": "IMAGE",
                "originalFileName": "Screenshot_recent.png",
                "exifInfo": {"exifImageWidth": 1080, "exifImageHeight": 2400},
            },
        ],
        "downloads": [],
    }
    transport = _make_mock_immich_transport(state)

    async with ImmichClient(
        "http://immich.local:2283", "secret", transport=transport
    ) as immich:
        selector = CurationSelector(immich, rng=random.Random(1))
        candidates = await selector.fetch_candidates_for_source(
            "recent", {"recent_days": 14, "exclude_screenshots": True}
        )
        assert [c["id"] for c in candidates] == ["rec-1"]
        payload = state["random_payloads"][-1]
        assert "takenAfter" in payload
        assert payload["takenAfter"].endswith("Z")


@pytest.mark.asyncio
async def test_smart_search_on_this_day_queries_all_past_years() -> None:
    today = date.today()
    start_year = today.year - 2
    state: dict = {
        "earliest_asset": {
            "id": "old-1",
            "type": "IMAGE",
            "exifInfo": {"dateTimeOriginal": f"{start_year}-03-15T12:00:00Z"},
        },
        "smart_assets": [
            {
                "id": "otd-1",
                "type": "IMAGE",
                "originalFileName": "Memory.jpg",
                "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
            }
        ],
    }
    transport = _make_mock_immich_transport(state)

    async with ImmichClient(
        "http://immich.local:2283", "secret", transport=transport
    ) as immich:
        selector = CurationSelector(immich, rng=random.Random(1))
        candidates = await selector.fetch_candidates_for_source(
            "smart_search",
            {
                "query": "photos of people and landscapes",
                "on_this_day": True,
                "on_this_day_window_days": 0,
            },
        )
        assert [c["id"] for c in candidates] == ["otd-1"]
        assert len(state["metadata_payloads"]) == 1
        assert state["metadata_payloads"][0]["order"] == "asc"
        assert len(state["smart_payloads"]) == 2
        queried_years = sorted(p["takenAfter"][:4] for p in state["smart_payloads"])
        assert queried_years == [str(start_year), str(today.year - 1)]
        for p in state["smart_payloads"]:
            assert p["query"] == "photos of people and landscapes"
            assert p["takenAfter"].endswith(f"-{today.month:02d}-{today.day:02d}T00:00:00Z")
            assert p["takenBefore"].endswith(f"-{today.month:02d}-{today.day:02d}T23:59:59Z")


@pytest.mark.asyncio
async def test_random_filter_on_this_day_window_and_bounds() -> None:
    today = date.today()
    state: dict = {
        "random_assets": [
            {
                "id": "win-1",
                "type": "IMAGE",
                "originalFileName": "Window.jpg",
                "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
            }
        ],
    }
    transport = _make_mock_immich_transport(state)

    async with ImmichClient(
        "http://immich.local:2283", "secret", transport=transport
    ) as immich:
        selector = CurationSelector(immich, rng=random.Random(1))
        candidates = await selector.fetch_candidates_for_source(
            "random_filter",
            {
                "on_this_day": True,
                "on_this_day_window_days": 2,
                "taken_after": f"{today.year - 1}-01-01",
            },
        )
        assert [c["id"] for c in candidates] == ["win-1"]
        assert len(state["random_payloads"]) == 1
        payload = state["random_payloads"][0]
        assert payload["takenAfter"].startswith(f"{today.year - 1}-")
        assert payload["takenBefore"].startswith(f"{today.year - 1}-")


def test_on_this_day_window_handles_leap_day() -> None:
    leap_today = date(2024, 2, 29)
    assert _on_this_day_window(2023, leap_today, 0) is None
    assert _on_this_day_window(2020, leap_today, 0) == (date(2020, 2, 29), date(2020, 2, 29))
    assert _on_this_day_window(2023, leap_today, 1) == (date(2023, 2, 28), date(2023, 3, 1))


@pytest.mark.asyncio
async def test_memories_source_with_smart_query_uses_on_this_day_search() -> None:
    today = date.today()
    state: dict = {
        "earliest_asset": {
            "id": "old-1",
            "type": "IMAGE",
            "exifInfo": {"dateTimeOriginal": f"{today.year - 1}-05-01T12:00:00Z"},
        },
        "smart_assets": [
            {
                "id": "mem-smart-1",
                "type": "IMAGE",
                "originalFileName": "Landscape.jpg",
                "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000},
            }
        ],
    }
    transport = _make_mock_immich_transport(state)

    async with ImmichClient(
        "http://immich.local:2283", "secret", transport=transport
    ) as immich:
        selector = CurationSelector(immich, rng=random.Random(1))
        candidates = await selector.fetch_candidates_for_source(
            "memories",
            {"query": "photos of people and landscapes"},
        )
        assert [c["id"] for c in candidates] == ["mem-smart-1"]
        assert len(state["smart_payloads"]) == 1
        assert state["smart_payloads"][0]["query"] == "photos of people and landscapes"
