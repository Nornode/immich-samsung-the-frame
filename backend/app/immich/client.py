"""Async Immich REST API client."""

from __future__ import annotations

import asyncio
import logging
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

MAX_DOWNLOAD_BYTES = 120 * 1024 * 1024
# Bounds concurrent full-size downloads (each is held in memory and decoded).
_DOWNLOAD_SEMAPHORE = asyncio.Semaphore(3)


def _seg(value: object) -> str:
    """Escape a value for use as a single URL path segment."""
    return quote(str(value), safe="")


RAW_EXTENSIONS = frozenset(
    {
        ".dng",
        ".arw",
        ".cr2",
        ".cr3",
        ".nef",
        ".raf",
        ".orf",
        ".rw2",
        ".pef",
        ".srw",
        ".dcr",
        ".x3f",
        ".raw",
        ".iiq",
        ".3fr",
    }
)

RECOMMENDED_PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("asset.read", "Search, filter, and read photo metadata & EXIF orientation"),
    ("asset.download", "Download full-resolution originals for 4K rendering"),
    ("asset.view", "Fetch tone-mapped previews for RAW photos and fallbacks"),
    ("album.read", "List and sync your Immich albums"),
    ("face.read", "Read face bounding boxes so smart crop never cuts faces"),
    ("person.read", "Filter photos by recognized people in Curation Studio"),
    ("memory.read", "Power the 'On This Day' Memories curation source"),
    ("user.read", "Read account profile info during connection test"),
)


def _scope_granted(granted_scopes: set[str], scope: str) -> bool:
    if "all" in granted_scopes or "*" in granted_scopes or scope in granted_scopes:
        return True
    prefix = scope.split(".", 1)[0]
    return f"{prefix}.*" in granted_scopes or f"{prefix}.all" in granted_scopes


def normalize_immich_base_url(url: str) -> str:
    """Normalize an Immich server URL to its root without trailing / or /api."""
    cleaned = url.strip().rstrip("/")
    if cleaned.lower().endswith("/api"):
        cleaned = cleaned[:-4].rstrip("/")
    return cleaned


class ImmichClientError(RuntimeError):
    """Raised when communicating with the Immich API fails."""


class ImmichClient:
    """Asynchronous client wrapping Immich REST API endpoints."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = normalize_immich_base_url(base_url)
        self.api_key = api_key.strip()
        self.timeout = timeout
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> ImmichClient:
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Accept": "application/json",
                "x-api-key": self.api_key,
            },
            timeout=self.timeout,
            follow_redirects=False,
            transport=self._transport,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("ImmichClient must be used inside an 'async with' block")
        return self._client

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not self.base_url:
            raise ImmichClientError("Immich URL is not configured")
        if not self.api_key:
            raise ImmichClientError("Immich API key is not configured")
        try:
            resp = await self.client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ImmichClientError(
                f"Failed connecting to Immich at {self.base_url}: {exc}"
            ) from exc

        if 300 <= resp.status_code < 400:
            raise ImmichClientError(
                f"Immich redirected the request (HTTP {resp.status_code}); "
                "set the final server URL in Settings"
            )
        if resp.status_code == 401:
            raise ImmichClientError("Immich rejected the API key (401 Unauthorized)")
        if resp.status_code == 403:
            raise ImmichClientError(
                f"Immich API key lacks required permission for {path} (403 Forbidden)"
            )
        if resp.status_code >= 400:
            raise ImmichClientError(
                f"Immich API error {resp.status_code} on {path}: {resp.text[:300]}"
            )
        return resp

    async def ping_and_validate(self) -> dict[str, Any]:
        """Validate connectivity, credentials, server version, album access, and API key scopes."""
        ping_resp = await self._request("GET", "/api/server/ping")
        ping_data = ping_resp.json()
        if ping_data.get("res") != "pong":
            raise ImmichClientError(f"Unexpected Immich ping response: {ping_data}")

        version = None
        try:
            ver_resp = await self.client.get("/api/server/version")
            if ver_resp.status_code == 200:
                v = ver_resp.json()
                version = f"{v.get('major', 0)}.{v.get('minor', 0)}.{v.get('patch', 0)}"
        except httpx.HTTPError:
            version = None

        perm_status: dict[str, str] = {scope: "unknown" for scope, _ in RECOMMENDED_PERMISSIONS}
        has_exact_key_scopes = False

        # Prefer Immich's /api/api-keys/me endpoint which directly lists granted scopes
        try:
            key_resp = await self.client.get("/api/api-keys/me")
            if key_resp.status_code == 401:
                raise ImmichClientError("Immich rejected the API key (401 Unauthorized)")
            if key_resp.status_code == 200:
                key_data = key_resp.json()
                raw_perms = key_data.get("permissions") if isinstance(key_data, dict) else None
                if isinstance(raw_perms, list):
                    granted_set = {str(p).strip() for p in raw_perms if isinstance(p, str)}
                    for scope, _ in RECOMMENDED_PERMISSIONS:
                        perm_status[scope] = (
                            "granted" if _scope_granted(granted_set, scope) else "missing"
                        )
                    has_exact_key_scopes = True
        except httpx.HTTPError:
            pass

        # Verify user profile (also acts as auth check when /api/api-keys/me is unavailable)
        user_email = None
        user_name = None
        try:
            me_resp = await self.client.get("/api/users/me")
        except httpx.HTTPError as exc:
            raise ImmichClientError(
                f"Failed connecting to Immich at {self.base_url}: {exc}"
            ) from exc

        if me_resp.status_code == 401:
            raise ImmichClientError("Immich rejected the API key (401 Unauthorized)")
        if me_resp.status_code == 200:
            me_data = me_resp.json()
            if isinstance(me_data, dict):
                user_email = me_data.get("email")
                user_name = me_data.get("name")
            if not has_exact_key_scopes:
                perm_status["user.read"] = "granted"
        elif me_resp.status_code == 403:
            perm_status["user.read"] = "missing"
        elif me_resp.status_code >= 400:
            raise ImmichClientError(
                f"Immich API error {me_resp.status_code} on /api/users/me: {me_resp.text[:300]}"
            )

        # Verify album access
        album_count = 0
        try:
            albums_resp = await self.client.get("/api/albums")
            if albums_resp.status_code == 401:
                raise ImmichClientError("Immich rejected the API key (401 Unauthorized)")
            if albums_resp.status_code == 200:
                albums_data = albums_resp.json()
                if isinstance(albums_data, list):
                    album_count = sum(
                        1 for item in albums_data if isinstance(item, dict) and item.get("id")
                    )
                if not has_exact_key_scopes:
                    perm_status["album.read"] = "granted"
            elif albums_resp.status_code == 403:
                perm_status["album.read"] = "missing"
        except httpx.HTTPError:
            pass

        # Fallback probing for older Immich servers without /api/api-keys/me
        if not has_exact_key_scopes:
            for probe_path, scope in (
                ("/api/people", "person.read"),
                ("/api/memories", "memory.read"),
            ):
                try:
                    p_resp = await self.client.get(probe_path)
                    if p_resp.status_code == 200:
                        perm_status[scope] = "granted"
                    elif p_resp.status_code == 403:
                        perm_status[scope] = "missing"
                except httpx.HTTPError:
                    pass

            try:
                s_resp = await self.client.post(
                    "/api/search/random",
                    json={"type": "IMAGE", "size": 1},
                )
                if s_resp.status_code == 200:
                    perm_status["asset.read"] = "granted"
                    s_data = s_resp.json()
                    items = (
                        s_data
                        if isinstance(s_data, list)
                        else s_data.get("items", [])
                        if isinstance(s_data, dict)
                        else []
                    )
                    sample_id = (
                        str(items[0]["id"])
                        if items and isinstance(items[0], dict) and items[0].get("id")
                        else None
                    )
                    if sample_id:
                        f_resp = await self.client.get("/api/faces", params={"id": sample_id})
                        if f_resp.status_code == 200:
                            perm_status["face.read"] = "granted"
                        elif f_resp.status_code == 403:
                            perm_status["face.read"] = "missing"
                elif s_resp.status_code == 403:
                    perm_status["asset.read"] = "missing"
            except httpx.HTTPError:
                pass

        permissions = [
            {"scope": scope, "status": perm_status[scope], "reason": reason}
            for scope, reason in RECOMMENDED_PERMISSIONS
        ]
        missing_permissions = [
            scope for scope, _ in RECOMMENDED_PERMISSIONS if perm_status[scope] == "missing"
        ]

        return {
            "ok": True,
            "server_version": version,
            "user_email": user_email,
            "user_name": user_name,
            "album_count": album_count,
            "permissions": permissions,
            "missing_permissions": missing_permissions,
        }

    async def list_albums(self) -> list[dict[str, Any]]:
        """List all albums visible to the API key."""
        resp = await self._request("GET", "/api/albums")
        data = resp.json()
        if not isinstance(data, list):
            return []
        return [
            {
                "id": str(item["id"]),
                "album_name": item.get("albumName", "Untitled Album"),
                "asset_count": int(item.get("assetCount", 0) or 0),
                "thumbnail_asset_id": item.get("albumThumbnailAssetId"),
                "updated_at": item.get("updatedAt"),
            }
            for item in data
            if isinstance(item, dict) and item.get("id")
        ]

    async def get_album_assets(self, album_id: str) -> list[dict[str, Any]]:
        """Fetch all assets inside a specific Immich album."""
        resp = await self._request("GET", f"/api/albums/{_seg(album_id)}")
        data = resp.json()
        assets = data.get("assets", []) if isinstance(data, dict) else []
        return [a for a in assets if isinstance(a, dict)]

    async def list_people(self) -> list[dict[str, Any]]:
        """List recognized people for smart/random filter selection."""
        resp = await self._request("GET", "/api/people")
        data = resp.json()
        raw_people = data.get("people", []) if isinstance(data, dict) else data
        if not isinstance(raw_people, list):
            return []
        result = []
        for person in raw_people:
            if not isinstance(person, dict) or not person.get("id"):
                continue
            if person.get("isHidden"):
                continue
            name = (person.get("name") or "").strip()
            if not name:
                continue
            result.append(
                {
                    "id": str(person["id"]),
                    "name": name,
                    "thumbnail_path": person.get("thumbnailPath"),
                }
            )
        return result

    @staticmethod
    def _build_common_filters(filters: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "IMAGE",
            "isArchived": False,
            "isTrashed": False,
            "withExif": True,
        }
        if filters.get("album_ids"):
            payload["albumIds"] = list(filters["album_ids"])
        if filters.get("is_favorite") is not None:
            payload["isFavorite"] = bool(filters["is_favorite"])
        if filters.get("person_ids"):
            payload["personIds"] = list(filters["person_ids"])
        if filters.get("rating_min") is not None:
            payload["rating"] = int(filters["rating_min"])
        if filters.get("taken_after"):
            payload["takenAfter"] = filters["taken_after"]
        if filters.get("taken_before"):
            payload["takenBefore"] = filters["taken_before"]
        if filters.get("city"):
            payload["city"] = filters["city"]
        if filters.get("country"):
            payload["country"] = filters["country"]
        return payload

    async def search_random(
        self, filters: dict[str, Any] | None = None, size: int = 40
    ) -> list[dict[str, Any]]:
        """Query Immich random asset search with metadata filters."""
        payload = self._build_common_filters(filters or {})
        payload["size"] = size
        resp = await self._request("POST", "/api/search/random", json=payload)
        data = resp.json()
        if isinstance(data, list):
            return [a for a in data if isinstance(a, dict)]
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return [a for a in data["items"] if isinstance(a, dict)]
        return []

    async def search_smart(
        self, query: str, filters: dict[str, Any] | None = None, size: int = 40
    ) -> list[dict[str, Any]]:
        """Run CLIP semantic search combined with optional metadata filters."""
        payload = self._build_common_filters(filters or {})
        payload["query"] = query.strip()
        payload["size"] = size
        resp = await self._request("POST", "/api/search/smart", json=payload)
        data = resp.json()
        if isinstance(data, dict):
            assets_block = data.get("assets")
            if isinstance(assets_block, dict) and isinstance(assets_block.get("items"), list):
                return [a for a in assets_block["items"] if isinstance(a, dict)]
            if isinstance(data.get("items"), list):
                return [a for a in data["items"] if isinstance(a, dict)]
        if isinstance(data, list):
            return [a for a in data if isinstance(a, dict)]
        return []

    async def get_earliest_asset_year(
        self, filters: dict[str, Any] | None = None
    ) -> int | None:
        """Return the earliest year of any matching image asset in Immich, or None."""
        payload = self._build_common_filters(filters or {})
        payload["order"] = "asc"
        payload["size"] = 1
        try:
            resp = await self.client.post("/api/search/metadata", json=payload)
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        data = resp.json()
        items: list[Any] = []
        if isinstance(data, dict):
            assets_block = data.get("assets")
            if isinstance(assets_block, dict) and isinstance(assets_block.get("items"), list):
                items = assets_block["items"]
            elif isinstance(data.get("items"), list):
                items = data["items"]
        elif isinstance(data, list):
            items = data
        if not items or not isinstance(items[0], dict):
            return None
        asset = items[0]
        exif = asset.get("exifInfo") or {}
        raw = exif.get("dateTimeOriginal") or asset.get("fileCreatedAt") or ""
        if len(str(raw)) >= 4:
            try:
                return int(str(raw)[:4])
            except ValueError:
                return None
        return None

    async def get_memories_for_today(self, today: date | None = None) -> list[dict[str, Any]]:
        """Fetch Immich 'On This Day' memory assets matching today's month and day."""
        target = today or date.today()
        resp = await self._request("GET", "/api/memories")
        data = resp.json()
        if not isinstance(data, list):
            return []

        matched_assets: list[dict[str, Any]] = []
        fallback_assets: list[dict[str, Any]] = []
        for memory in data:
            if not isinstance(memory, dict):
                continue
            assets = memory.get("assets") or []
            if not isinstance(assets, list) or not assets:
                continue

            memory_at = str(memory.get("memoryAt") or memory.get("showAt") or "")
            is_today_match = False
            if len(memory_at) >= 10:
                try:
                    mem_date = date.fromisoformat(memory_at[:10])
                    is_today_match = (mem_date.month, mem_date.day) == (target.month, target.day)
                except ValueError:
                    is_today_match = False

            for asset in assets:
                if isinstance(asset, dict):
                    if is_today_match:
                        matched_assets.append(asset)
                    else:
                        fallback_assets.append(asset)

        return matched_assets if matched_assets else fallback_assets

    async def get_asset_details(self, asset_id: str) -> dict[str, Any]:
        """Fetch full metadata for a single Immich asset."""
        resp = await self._request("GET", f"/api/assets/{_seg(asset_id)}")
        data = resp.json()
        return data if isinstance(data, dict) else {}

    async def get_asset_faces(self, asset_id: str) -> list[dict[str, Any]]:
        """Fetch detected face bounding boxes for an asset (graceful fallback if disallowed)."""
        try:
            resp = await self.client.get("/api/faces", params={"id": asset_id})
        except httpx.HTTPError as exc:
            logger.warning("Failed fetching faces for asset %s: %s", asset_id, exc)
            return []

        if resp.status_code == 403:
            logger.warning(
                "Immich API key lacks 'face.read' permission (403 on /api/faces for %s); "
                "falling back to saliency-only smart cropping",
                asset_id,
            )
            return []
        if resp.status_code == 404:
            logger.debug("Faces endpoint returned 404 for asset %s", asset_id)
            return []
        if resp.status_code >= 400:
            logger.warning("Faces endpoint error %s for asset %s", resp.status_code, asset_id)
            return []

        data = resp.json()
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    @staticmethod
    def is_raw_asset(asset: dict[str, Any]) -> bool:
        filename = str(asset.get("originalFileName") or asset.get("originalPath") or "")
        ext = Path(filename).suffix.lower()
        mime = str(asset.get("originalMimeType") or "").lower()
        return ext in RAW_EXTENSIONS or "raw" in mime or mime in {"image/x-adobe-dng"}

    async def download_best_image(self, asset: dict[str, Any]) -> bytes:
        """Download full-resolution original for standard photos or preview JPEG for RAW files."""
        asset_id = str(asset["id"])
        prefer_preview = self.is_raw_asset(asset)

        if not prefer_preview:
            try:
                content = await self._download(f"/api/assets/{_seg(asset_id)}/original")
                if content:
                    return content
            except ImmichClientError as exc:
                logger.warning(
                    "Original download failed for %s (%s), falling back to preview", asset_id, exc
                )

        content = await self._download(
            f"/api/assets/{_seg(asset_id)}/thumbnail", params={"size": "preview"}
        )
        if not content:
            raise ImmichClientError(f"Empty image bytes returned for asset {asset_id}")
        return content

    async def _download(self, path: str, **kwargs: Any) -> bytes:
        """Stream a binary download, enforcing a size cap and a global concurrency limit."""
        if not self.base_url or not self.api_key:
            raise ImmichClientError("Immich URL and API key must be configured")
        async with _DOWNLOAD_SEMAPHORE:
            try:
                async with self.client.stream("GET", path, **kwargs) as resp:
                    if resp.status_code >= 300:
                        raise ImmichClientError(
                            f"Immich download failed with HTTP {resp.status_code} on {path}"
                        )
                    declared = int(resp.headers.get("content-length") or 0)
                    if declared > MAX_DOWNLOAD_BYTES:
                        raise ImmichClientError("Immich asset exceeds the maximum download size")
                    buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        buf.extend(chunk)
                        if len(buf) > MAX_DOWNLOAD_BYTES:
                            raise ImmichClientError(
                                "Immich asset exceeds the maximum download size"
                            )
                    return bytes(buf)
            except httpx.HTTPError as exc:
                raise ImmichClientError(f"Failed downloading from Immich: {exc}") from exc
