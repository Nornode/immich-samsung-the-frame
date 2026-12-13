"""Samsung The Frame TV protocol transport abstraction, real WebSocket adapter, and mock TV."""

from __future__ import annotations

import asyncio
import io
import logging
import socket
import uuid
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from PIL import Image
from samsungframetv.async_art import SamsungTVAsyncArt
from samsungframetv.async_remote import SamsungTVWSAsyncRemote
from samsungframetv.exceptions import ChannelTimeoutError, UnauthorizedError

logger = logging.getLogger(__name__)

CLIENT_NAME = "FrameTheImmich"


class TVPowerState(StrEnum):
    """Normalized power and viewing mode of a Samsung Frame TV."""

    ART_MODE = "art_mode"
    WATCHING_TV = "watching_tv"
    STANDBY_OFF = "standby"
    UNREACHABLE = "unreachable"
    UNKNOWN = "unknown"


class FrameTVTransportError(RuntimeError):
    """Raised when communicating with a Frame TV fails."""


@dataclass(slots=True)
class TVSnapshotData:
    """In-memory representation of existing photos and settings pulled from a Frame TV."""

    current_artwork: dict[str, Any] = field(default_factory=dict)
    artmode_settings: dict[str, str] = field(default_factory=dict)
    slideshow_status: dict[str, Any] = field(default_factory=dict)
    photos: list[dict[str, Any]] = field(default_factory=list)
    thumbnails: dict[str, bytes] = field(default_factory=dict)


@dataclass(slots=True)
class TVRestoreReport:
    """Detailed outcome from pushing a snapshot back onto a Frame TV."""

    ok: bool
    applied_steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    restored_content_id: str | None = None


class FrameTVTransport(ABC):
    """Transport interface for controlling a Samsung The Frame TV."""

    @abstractmethod
    async def pair(self, timeout: int = 35) -> tuple[bool, bool, str]:
        """Run interactive pairing; returns (paired, art_supported, message)."""

    @abstractmethod
    async def get_state(self) -> TVPowerState:
        """Probe current TV power & Art Mode state without waking or interrupting."""

    @abstractmethod
    async def get_current_artwork(self) -> dict[str, Any]:
        """Return currently displayed artwork metadata (content_id, matte_id, etc.)."""

    @abstractmethod
    async def upload_image(self, jpeg_bytes: bytes, matte: str = "none") -> str:
        """Upload a 4K JPEG to TV Art Mode storage and return its content_id."""

    @abstractmethod
    async def select_image(self, content_id: str, show: bool = True) -> None:
        """Switch active displayed artwork on the Frame TV."""

    @abstractmethod
    async def delete_images(self, content_ids: list[str]) -> None:
        """Delete previously uploaded artwork IDs from TV storage."""

    @abstractmethod
    async def set_art_mode(self, enabled: bool) -> bool:
        """Explicitly turn Art Mode on or off."""

    @abstractmethod
    async def capture_snapshot(
        self, include_thumbnails: bool = True, max_thumbnails: int = 40
    ) -> TVSnapshotData:
        """Pull existing artwork metadata, thumbnails, and Art Mode settings from TV."""

    @abstractmethod
    async def restore_snapshot(
        self,
        snapshot: TVSnapshotData,
        reupload_missing_bytes: bytes | None = None,
    ) -> TVRestoreReport:
        """Push saved Art Mode settings, slideshow config, and active artwork back to TV."""

    @abstractmethod
    async def display_existing_photo(
        self,
        content_id: str,
        category_id: str | None = None,
        matte_id: str | None = None,
    ) -> None:
        """Switch the TV to display an existing photo already stored on it."""

    @abstractmethod
    async def list_existing_photos(self) -> list[dict[str, Any]]:
        """Return metadata for existing artwork currently stored on the TV."""

    @abstractmethod
    async def get_photo_thumbnails(self, content_ids: list[str]) -> dict[str, bytes]:
        """Fetch thumbnail JPEG bytes for the given content_ids directly from the TV."""


class SamsungWSFrameTransport(FrameTVTransport):
    """Async Samsung The Frame transport backed by samsungframetv."""

    def __init__(
        self,
        host: str,
        port: int = 8002,
        token_file: Path | None = None,
        client_name: str = CLIENT_NAME,
    ) -> None:
        self.host = host.strip()
        self.port = int(port or 8002)
        self.token_file = token_file
        self.client_name = client_name
        if self.token_file is not None:
            self.token_file.parent.mkdir(parents=True, exist_ok=True)

    def _candidate_ports(self) -> list[int]:
        alt = 8001 if self.port == 8002 else 8002
        return [self.port, alt]

    def _token_path_str(self) -> str | None:
        return str(self.token_file) if self.token_file is not None else None

    async def pair(self, timeout: int = 35) -> tuple[bool, bool, str]:
        last_err: Exception | None = None
        for port in self._candidate_ports():
            remote = SamsungTVWSAsyncRemote(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=timeout,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(
                    remote.pair(timeout=float(timeout)),
                    timeout=float(timeout) + 5.0,
                )
            except ChannelTimeoutError as exc:
                logger.warning("Pairing timed out on %s:%s: %s", self.host, port, exc)
                return (
                    False,
                    False,
                    (
                        f"Pairing timed out on {self.host}:{port} — the TV did not receive an "
                        "'Allow' confirmation in time. Make sure the TV is awake (exit Art Mode "
                        "to Home/TV if the prompt is hidden), set Settings → General → External "
                        "Device Manager → Device Connect Manager → Access Notification to "
                        "'First Time Only', remove any old 'FrameTheImmich' entry from Device "
                        "List, and try again."
                    ),
                )
            except UnauthorizedError as exc:
                logger.warning("Pairing unauthorized on %s:%s: %s", self.host, port, exc)
                if port == 8002:
                    return (
                        False,
                        False,
                        (
                            f"Pairing rejected by {self.host}:{port} (ms.channel.unauthorized). "
                            "On the TV, open Settings → General → External Device Manager → "
                            "Device Connect Manager → Device List, remove any 'FrameTheImmich' "
                            "entry (or set Access Notification to 'First Time Only'), "
                            "and try again."
                        ),
                    )
                last_err = exc
                continue
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("Pairing attempt on %s:%s failed: %s", self.host, port, exc)
                continue
            finally:
                try:
                    await remote.close()
                except Exception:  # noqa: BLE001
                    pass

            art_supported = False
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=10,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=10.0)
                art_supported = bool(await asyncio.wait_for(art.supported(), timeout=8.0))
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Art support probe after pairing on %s:%s failed: %s", self.host, port, exc
                )
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass

            has_token = bool(
                self.token_file and self.token_file.exists() and self.token_file.read_text().strip()
            )
            msg = (
                f"Paired with {self.host}:{port}"
                + (" (Art Mode verified)" if art_supported else " (Token saved)")
            )
            return has_token or True, art_supported, msg

        return False, False, f"Pairing failed for {self.host}: {last_err}"

    async def _probe_rest_power(self, port: int) -> str | None:
        scheme = "https" if port == 8002 else "http"
        url = f"{scheme}://{self.host}:{port}/api/v2/"
        try:
            async with httpx.AsyncClient(verify=False, timeout=4.0) as client:  # noqa: S501
                resp = await client.get(url)
                resp.raise_for_status()
                info = resp.json()
            device = info.get("device", {}) if isinstance(info, dict) else {}
            state = device.get("PowerState")
            return str(state).lower() if state else "on"
        except Exception:  # noqa: BLE001
            return None

    async def get_state(self) -> TVPowerState:
        rest_state: str | None = None
        active_port = self.port
        for port in self._candidate_ports():
            rest_state = await self._probe_rest_power(port)
            if rest_state is not None:
                active_port = port
                break

        if rest_state is None:
            return TVPowerState.UNREACHABLE
        if rest_state == "off":
            return TVPowerState.STANDBY_OFF

        art = SamsungTVAsyncArt(
            host=self.host,
            port=active_port,
            token_file=self._token_path_str(),
            timeout=8,
            name=self.client_name,
        )
        try:
            await asyncio.wait_for(art.start_listening(), timeout=8.0)
            power_state = await asyncio.wait_for(art.get_power_state(), timeout=8.0)
            normalized = str(power_state or "").lower()
            if normalized == "art":
                return TVPowerState.ART_MODE
            if normalized == "tv":
                return TVPowerState.WATCHING_TV
            if normalized in ("off", "standby"):
                return TVPowerState.STANDBY_OFF
            if normalized == "on":
                in_art = await asyncio.wait_for(art.in_artmode(), timeout=5.0)
                return TVPowerState.ART_MODE if in_art else TVPowerState.WATCHING_TV
            return TVPowerState.UNKNOWN
        except Exception as exc:  # noqa: BLE001
            logger.warning("Art state check failed on %s:%s (%s)", self.host, active_port, exc)
            # If REST reported standby and art channel failed, treat conservatively as standby
            if rest_state == "standby":
                return TVPowerState.STANDBY_OFF
            return TVPowerState.UNKNOWN
        finally:
            try:
                await art.close()
            except Exception:  # noqa: BLE001
                pass

    async def upload_image(self, jpeg_bytes: bytes, matte: str = "none") -> str:
        last_err: Exception | None = None
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=30,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=12.0)
                matte_arg = matte or "none"
                content_id = await asyncio.wait_for(
                    art.upload(
                        jpeg_bytes,
                        matte=matte_arg,
                        portrait_matte=matte_arg,
                        file_type="JPEG",
                        timeout=45,
                    ),
                    timeout=50.0,
                )
                if not content_id:
                    raise FrameTVTransportError("TV returned an empty content_id on upload")
                return str(content_id)
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("Upload failed on %s:%s: %s", self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass
        raise FrameTVTransportError(f"Failed uploading artwork to {self.host}: {last_err}")

    async def select_image(self, content_id: str, show: bool = True) -> None:
        last_err: Exception | None = None
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=12,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=10.0)
                await asyncio.wait_for(art.select_image(content_id, show=show), timeout=12.0)
                return
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("select_image failed on %s:%s: %s", self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass
        raise FrameTVTransportError(f"Failed selecting {content_id} on {self.host}: {last_err}")

    async def delete_images(self, content_ids: list[str]) -> None:
        if not content_ids:
            return
        last_err: Exception | None = None
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=15,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=10.0)
                await asyncio.wait_for(art.delete_list(content_ids), timeout=15.0)
                return
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("delete_list failed on %s:%s: %s", self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass
        raise FrameTVTransportError(
            f"Failed deleting expired artworks {content_ids} on {self.host}: {last_err}"
        )

    async def set_art_mode(self, enabled: bool) -> bool:
        mode = "on" if enabled else "off"
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=12,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=10.0)
                result = await asyncio.wait_for(art.set_artmode(mode), timeout=12.0)
                return bool(result)
            except Exception as exc:  # noqa: BLE001
                logger.warning("set_artmode(%s) failed on %s:%s: %s", mode, self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass
        return False

    @staticmethod
    def _normalize_artmode_settings(raw: Any) -> dict[str, str]:
        normalized: dict[str, str] = {}
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict) and entry.get("item") is not None:
                    normalized[str(entry["item"])] = str(entry.get("value", ""))
        elif isinstance(raw, dict):
            for key, val in raw.items():
                if key not in {"event", "id", "request_id"}:
                    normalized[str(key)] = str(val)
        return normalized

    @staticmethod
    def _normalize_photo_item(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "content_id": str(item.get("content_id", "")),
            "category_id": item.get("category_id"),
            "matte_id": item.get("matte_id"),
            "portrait_matte_id": item.get("portrait_matte_id"),
            "image_date": item.get("image_date"),
            "width": item.get("width"),
            "height": item.get("height"),
        }

    async def capture_snapshot(
        self, include_thumbnails: bool = True, max_thumbnails: int = 40
    ) -> TVSnapshotData:
        last_err: Exception | None = None
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=20,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=12.0)

                current_artwork: dict[str, Any] = {}
                try:
                    cur = await asyncio.wait_for(art.get_current(), timeout=10.0)
                    if isinstance(cur, dict):
                        current_artwork = {
                            k: v for k, v in cur.items() if k not in {"event", "id", "request_id"}
                        }
                except Exception as exc:  # noqa: BLE001
                    logger.warning("get_current failed during snapshot on %s: %s", self.host, exc)

                artmode_settings: dict[str, str] = {}
                try:
                    raw_cfg = await asyncio.wait_for(art.get_artmode_settings(), timeout=10.0)
                    artmode_settings = self._normalize_artmode_settings(raw_cfg)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "get_artmode_settings failed during snapshot on %s: %s", self.host, exc
                    )

                slideshow_status: dict[str, Any] = {}
                try:
                    ss = await asyncio.wait_for(art.get_slideshow_status(), timeout=10.0)
                    if isinstance(ss, dict):
                        slideshow_status = {
                            k: v for k, v in ss.items() if k not in {"event", "id", "request_id"}
                        }
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "get_slideshow_status failed during snapshot on %s: %s", self.host, exc
                    )

                photos: list[dict[str, Any]] = []
                try:
                    avail = await asyncio.wait_for(art.available(), timeout=15.0)
                    if isinstance(avail, list):
                        photos = [
                            self._normalize_photo_item(it)
                            for it in avail
                            if isinstance(it, dict) and it.get("content_id")
                        ]
                except Exception as exc:  # noqa: BLE001
                    logger.warning("available() failed during snapshot on %s: %s", self.host, exc)

                thumbnails: dict[str, bytes] = {}
                if include_thumbnails and photos:
                    cur_cid = str(current_artwork.get("content_id") or "")
                    ordered_ids = [
                        p["content_id"]
                        for p in sorted(
                            photos,
                            key=lambda p: (
                                0 if p["content_id"] == cur_cid else 1,
                                0
                                if p.get("category_id") == "MY-C0002"
                                or str(p["content_id"]).startswith("MY_F")
                                else 1,
                            ),
                        )
                    ][:max_thumbnails]
                    for idx in range(0, len(ordered_ids), 10):
                        chunk = ordered_ids[idx : idx + 10]
                        try:
                            thumbs = await asyncio.wait_for(
                                art.get_thumbnail(chunk, as_dict=True), timeout=20.0
                            )
                            if isinstance(thumbs, dict):
                                for cid, raw_bytes in thumbs.items():
                                    if isinstance(raw_bytes, (bytes, bytearray)) and raw_bytes:
                                        thumbnails[str(cid)] = bytes(raw_bytes)
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("Thumbnail batch failed on %s: %s", self.host, exc)

                return TVSnapshotData(
                    current_artwork=current_artwork,
                    artmode_settings=artmode_settings,
                    slideshow_status=slideshow_status,
                    photos=photos,
                    thumbnails=thumbnails,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("Snapshot capture failed on %s:%s: %s", self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass

        raise FrameTVTransportError(
            f"Failed capturing snapshot from {self.host}: {last_err}"
        )

    async def list_existing_photos(self) -> list[dict[str, Any]]:
        last_err: Exception | None = None
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=20,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=12.0)

                cur_cid = ""
                try:
                    cur = await asyncio.wait_for(art.get_current(), timeout=8.0)
                    if isinstance(cur, dict):
                        cur_cid = str(cur.get("content_id") or "")
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "get_current failed during list_existing_photos on %s: %s",
                        self.host,
                        exc,
                    )

                avail = await asyncio.wait_for(art.available(), timeout=15.0)
                photos: list[dict[str, Any]] = []
                if isinstance(avail, list):
                    for it in avail:
                        if isinstance(it, dict) and it.get("content_id"):
                            norm = self._normalize_photo_item(it)
                            norm["is_current"] = norm["content_id"] == cur_cid
                            photos.append(norm)
                return photos
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("list_existing_photos failed on %s:%s: %s", self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass

        raise FrameTVTransportError(
            f"Failed listing existing photos from {self.host}: {last_err}"
        )

    async def get_photo_thumbnails(self, content_ids: list[str]) -> dict[str, bytes]:
        if not content_ids:
            return {}
        last_err: Exception | None = None
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=20,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=12.0)
                thumbnails: dict[str, bytes] = {}
                for idx in range(0, len(content_ids), 10):
                    chunk = content_ids[idx : idx + 10]
                    try:
                        thumbs = await asyncio.wait_for(
                            art.get_thumbnail(chunk, as_dict=True), timeout=20.0
                        )
                        if isinstance(thumbs, dict):
                            for cid, raw_bytes in thumbs.items():
                                if isinstance(raw_bytes, (bytes, bytearray)) and raw_bytes:
                                    thumbnails[str(cid)] = bytes(raw_bytes)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Thumbnail batch failed on %s: %s", self.host, exc)
                return thumbnails
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("get_photo_thumbnails failed on %s:%s: %s", self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass

        raise FrameTVTransportError(
            f"Failed fetching thumbnails from {self.host}: {last_err}"
        )

    @staticmethod
    def _parse_category_num(category_id: Any) -> int:
        raw = str(category_id or "MY-C0002")
        digits = "".join(ch for ch in raw if ch.isdigit())
        return int(digits) if digits else 2

    async def restore_snapshot(
        self,
        snapshot: TVSnapshotData,
        reupload_missing_bytes: bytes | None = None,
    ) -> TVRestoreReport:
        last_err: Exception | None = None
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=20,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=12.0)
                applied: list[str] = []
                warnings: list[str] = []

                setters = [
                    ("brightness", art.set_brightness),
                    ("color_temperature", art.set_color_temperature),
                    ("brightness_sensor_setting", art.set_brightness_sensor_setting),
                    ("motion_timer", art.set_motion_timer),
                    ("motion_sensitivity", art.set_motion_sensitivity),
                ]
                for key, setter in setters:
                    val = snapshot.artmode_settings.get(key)
                    if val is None or val == "":
                        continue
                    try:
                        await asyncio.wait_for(setter(val), timeout=8.0)
                        applied.append(f"{key}={val}")
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(f"Could not restore {key}={val}: {exc}")

                if snapshot.slideshow_status:
                    raw_val = str(snapshot.slideshow_status.get("value", "off")).lower()
                    duration = 0 if raw_val in {"off", "0", ""} else int(raw_val)
                    is_shuffle = (
                        str(snapshot.slideshow_status.get("type", "")).lower()
                        == "shuffleslideshow"
                    )
                    cat_num = self._parse_category_num(
                        snapshot.slideshow_status.get("category_id")
                    )
                    try:
                        await asyncio.wait_for(
                            art.set_slideshow_status(
                                duration=duration, type=is_shuffle, category=cat_num
                            ),
                            timeout=10.0,
                        )
                        applied.append(f"slideshow={raw_val}")
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(f"Could not restore slideshow status: {exc}")

                restored_cid: str | None = None
                target_cid = snapshot.current_artwork.get("content_id")
                category_id = snapshot.current_artwork.get("category_id")
                matte_id = snapshot.current_artwork.get("matte_id")
                portrait_matte = snapshot.current_artwork.get("portrait_matte_id")

                if target_cid:
                    target_cid = str(target_cid)
                    try:
                        await asyncio.wait_for(
                            art.select_image(target_cid, category=category_id, show=True),
                            timeout=12.0,
                        )
                        restored_cid = target_cid
                        applied.append(f"artwork={target_cid}")
                    except Exception as exc:  # noqa: BLE001
                        if reupload_missing_bytes:
                            try:
                                new_cid = await asyncio.wait_for(
                                    art.upload(
                                        reupload_missing_bytes,
                                        matte=str(matte_id or "none"),
                                        portrait_matte=str(portrait_matte or matte_id or "none"),
                                        file_type="JPEG",
                                        timeout=45,
                                    ),
                                    timeout=50.0,
                                )
                                await asyncio.wait_for(
                                    art.select_image(new_cid, show=True), timeout=12.0
                                )
                                restored_cid = str(new_cid)
                                applied.append(f"reuploaded_artwork={restored_cid}")
                                warnings.append(
                                    f"Original {target_cid} was no longer on TV; "
                                    "re-uploaded cached thumbnail copy."
                                )
                            except Exception as re_exc:  # noqa: BLE001
                                warnings.append(
                                    f"Failed selecting or re-uploading {target_cid}: {re_exc}"
                                )
                        else:
                            warnings.append(f"Failed selecting artwork {target_cid}: {exc}")

                    if restored_cid and (matte_id or portrait_matte):
                        try:
                            await asyncio.wait_for(
                                art.change_matte(
                                    restored_cid,
                                    matte_id=matte_id,
                                    portrait_matte=portrait_matte,
                                ),
                                timeout=10.0,
                            )
                            applied.append(f"matte={matte_id or portrait_matte}")
                        except Exception as exc:  # noqa: BLE001
                            warnings.append(f"Could not restore matte: {exc}")

                return TVRestoreReport(
                    ok=bool(applied) or not target_cid,
                    applied_steps=applied,
                    warnings=warnings,
                    restored_content_id=restored_cid,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("Restore failed on %s:%s: %s", self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass

        raise FrameTVTransportError(f"Failed restoring snapshot on {self.host}: {last_err}")

    async def display_existing_photo(
        self,
        content_id: str,
        category_id: str | None = None,
        matte_id: str | None = None,
    ) -> None:
        last_err: Exception | None = None
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=12,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=10.0)
                await asyncio.wait_for(
                    art.select_image(content_id, category=category_id, show=True),
                    timeout=12.0,
                )
                if matte_id:
                    await asyncio.wait_for(
                        art.change_matte(content_id, matte_id=matte_id),
                        timeout=10.0,
                    )
                return
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass
        raise FrameTVTransportError(
            f"Failed displaying existing photo {content_id} on {self.host}: {last_err}"
        )

    async def get_current_artwork(self) -> dict[str, Any]:
        for port in self._candidate_ports():
            art = SamsungTVAsyncArt(
                host=self.host,
                port=port,
                token_file=self._token_path_str(),
                timeout=8,
                name=self.client_name,
            )
            try:
                await asyncio.wait_for(art.start_listening(), timeout=8.0)
                cur = await asyncio.wait_for(art.get_current(), timeout=8.0)
                if isinstance(cur, dict):
                    return {
                        k: v for k, v in cur.items() if k not in {"event", "id", "request_id"}
                    }
                return {}
            except Exception as exc:  # noqa: BLE001
                logger.debug("get_current_artwork failed on %s:%s: %s", self.host, port, exc)
            finally:
                try:
                    await art.close()
                except Exception:  # noqa: BLE001
                    pass
        return {}


def _make_mock_thumb_jpeg(label: str) -> bytes:
    seed = sum(ord(c) for c in label)
    img = Image.new("RGB", (320, 180), ((seed * 37) % 200 + 30, (seed * 67) % 180 + 40, 140))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


class MockFrameTransport(FrameTVTransport):
    """In-memory simulated Frame TV for testing and development preview."""

    def __init__(
        self,
        initial_state: TVPowerState = TVPowerState.ART_MODE,
        preexisting_ids: list[str] | None = None,
    ) -> None:
        self.state = initial_state
        self.stored_images: dict[str, bytes] = {
            cid: _make_mock_thumb_jpeg(cid) for cid in (preexisting_ids or [])
        }
        self.current_content_id: str | None = (
            preexisting_ids[0] if preexisting_ids else None
        )
        self.matte_by_content_id: dict[str, str] = {
            cid: "modern_warm" for cid in (preexisting_ids or [])
        }
        self.artmode_settings: dict[str, str] = {
            "brightness": "5",
            "color_temperature": "0",
            "brightness_sensor_setting": "on",
            "motion_timer": "15",
            "motion_sensitivity": "2",
        }
        self.slideshow_status: dict[str, Any] = {
            "value": "off",
            "type": "shuffleslideshow",
            "category_id": "MY-C0002",
        }
        self.upload_counter = 0
        self.select_history: list[str] = []
        self.deleted_batches: list[list[str]] = []
        self.paired_calls = 0

    async def pair(self, timeout: int = 35) -> tuple[bool, bool, str]:
        self.paired_calls += 1
        return True, True, "Mock Frame TV paired successfully"

    async def get_state(self) -> TVPowerState:
        return self.state

    async def get_current_artwork(self) -> dict[str, Any]:
        if not self.current_content_id:
            return {}
        matte = self.matte_by_content_id.get(self.current_content_id, "none")
        return {
            "content_id": self.current_content_id,
            "category_id": "MY-C0002",
            "matte_id": matte,
            "portrait_matte_id": matte,
        }

    async def upload_image(self, jpeg_bytes: bytes, matte: str = "none") -> str:
        self.upload_counter += 1
        content_id = f"MY_F{self.upload_counter:04d}_{uuid.uuid4().hex[:4].upper()}"
        self.stored_images[content_id] = jpeg_bytes
        self.matte_by_content_id[content_id] = matte or "none"
        return content_id

    async def select_image(self, content_id: str, show: bool = True) -> None:
        self.current_content_id = content_id
        self.select_history.append(content_id)

    async def delete_images(self, content_ids: list[str]) -> None:
        self.deleted_batches.append(list(content_ids))
        for cid in content_ids:
            self.stored_images.pop(cid, None)
            self.matte_by_content_id.pop(cid, None)

    async def set_art_mode(self, enabled: bool) -> bool:
        self.state = TVPowerState.ART_MODE if enabled else TVPowerState.WATCHING_TV
        return True

    async def capture_snapshot(
        self, include_thumbnails: bool = True, max_thumbnails: int = 40
    ) -> TVSnapshotData:
        cur_id = self.current_content_id
        current_artwork: dict[str, Any] = {}
        if cur_id:
            current_artwork = {
                "content_id": cur_id,
                "category_id": "MY-C0002",
                "matte_id": self.matte_by_content_id.get(cur_id, "none"),
                "portrait_matte_id": self.matte_by_content_id.get(cur_id, "none"),
            }
        photos = [
            {
                "content_id": cid,
                "category_id": "MY-C0002",
                "matte_id": self.matte_by_content_id.get(cid, "none"),
                "portrait_matte_id": self.matte_by_content_id.get(cid, "none"),
                "image_date": "2026:12:01 12:00:00",
                "width": 3840,
                "height": 2160,
            }
            for cid in self.stored_images
        ]
        thumbnails: dict[str, bytes] = {}
        if include_thumbnails:
            for cid in list(self.stored_images.keys())[:max_thumbnails]:
                raw = self.stored_images[cid]
                thumbnails[cid] = raw if raw.startswith(b"\xff\xd8") else _make_mock_thumb_jpeg(cid)

        return TVSnapshotData(
            current_artwork=current_artwork,
            artmode_settings=dict(self.artmode_settings),
            slideshow_status=dict(self.slideshow_status),
            photos=photos,
            thumbnails=thumbnails,
        )

    async def restore_snapshot(
        self,
        snapshot: TVSnapshotData,
        reupload_missing_bytes: bytes | None = None,
    ) -> TVRestoreReport:
        applied: list[str] = []
        warnings: list[str] = []

        for key, val in snapshot.artmode_settings.items():
            self.artmode_settings[key] = str(val)
            applied.append(f"{key}={val}")

        if snapshot.slideshow_status:
            self.slideshow_status = dict(snapshot.slideshow_status)
            applied.append(f"slideshow={snapshot.slideshow_status.get('value', 'off')}")

        restored_cid: str | None = None
        target_cid = snapshot.current_artwork.get("content_id")
        matte_id = snapshot.current_artwork.get("matte_id")
        if target_cid:
            target_cid = str(target_cid)
            if target_cid in self.stored_images:
                await self.select_image(target_cid, show=True)
                restored_cid = target_cid
                applied.append(f"artwork={target_cid}")
            elif reupload_missing_bytes:
                new_cid = await self.upload_image(
                    reupload_missing_bytes, matte=str(matte_id or "none")
                )
                await self.select_image(new_cid, show=True)
                restored_cid = new_cid
                applied.append(f"reuploaded_artwork={new_cid}")
                warnings.append(
                    f"Original {target_cid} was no longer on TV; re-uploaded cached thumbnail copy."
                )
            else:
                warnings.append(f"Artwork {target_cid} was not found on mock TV")

            if restored_cid and matte_id:
                self.matte_by_content_id[restored_cid] = str(matte_id)
                applied.append(f"matte={matte_id}")

        return TVRestoreReport(
            ok=True,
            applied_steps=applied,
            warnings=warnings,
            restored_content_id=restored_cid,
        )

    async def display_existing_photo(
        self,
        content_id: str,
        category_id: str | None = None,
        matte_id: str | None = None,
    ) -> None:
        if content_id not in self.stored_images:
            raise FrameTVTransportError(f"Photo {content_id} is not stored on TV")
        await self.select_image(content_id, show=True)
        if matte_id:
            self.matte_by_content_id[content_id] = matte_id

    async def list_existing_photos(self) -> list[dict[str, Any]]:
        return [
            {
                "content_id": cid,
                "category_id": "MY-C0002" if cid.startswith("MY_F") else "SAM-0001",
                "matte_id": self.matte_by_content_id.get(cid, "none"),
                "portrait_matte_id": self.matte_by_content_id.get(cid, "none"),
                "image_date": "2026:12:01 12:00:00",
                "width": 3840,
                "height": 2160,
                "is_current": cid == self.current_content_id,
            }
            for cid in self.stored_images
        ]

    async def get_photo_thumbnails(self, content_ids: list[str]) -> dict[str, bytes]:
        result: dict[str, bytes] = {}
        for cid in content_ids:
            raw = self.stored_images.get(cid)
            if raw is not None:
                result[cid] = raw if raw.startswith(b"\xff\xd8") else _make_mock_thumb_jpeg(cid)
        return result


def _ssdp_scan_sync(timeout: float = 2.5) -> list[dict[str, str]]:
    """Send UDP SSDP M-SEARCH to discover Samsung TVs on the local LAN."""
    msg = "\r\n".join(
        [
            "M-SEARCH * HTTP/1.1",
            "HOST: 239.255.255.250:1900",
            'MAN: "ssdp:discover"',
            "MX: 2",
            "ST: urn:samsung.com:device:RemoteControlReceiver:1",
            "",
            "",
        ]
    ).encode("utf-8")

    found: dict[str, dict[str, str]] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(timeout)
        sock.sendto(msg, ("239.255.255.250", 1900))
        while True:
            try:
                data, addr = sock.recvfrom(4096)
            except TimeoutError:
                break
            ip = addr[0]
            text = data.decode("utf-8", errors="ignore")
            location = ""
            for line in text.splitlines():
                if line.lower().startswith("location:"):
                    location = line.split(":", 1)[1].strip()
                    break
            if ip not in found:
                found[ip] = {"ip": ip, "location": location}
    except OSError as exc:
        logger.debug("SSDP discovery skipped/failed: %s", exc)
    finally:
        sock.close()
    return list(found.values())


async def discover_samsung_tvs(timeout: float = 2.5) -> list[dict[str, Any]]:
    """Discover Samsung TVs on the local network and enrich with device names via REST."""
    candidates = await asyncio.to_thread(_ssdp_scan_sync, timeout)
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=2.5) as client:
        for item in candidates:
            ip = item["ip"]
            name = f"Samsung TV ({ip})"
            model = None
            location = item.get("location") or None

            # Try Samsung REST endpoint first
            try:
                resp = await client.get(f"http://{ip}:8001/api/v2/")
                if resp.status_code == 200:
                    payload = resp.json()
                    dev = payload.get("device", {})
                    name = dev.get("name") or name
                    model = dev.get("modelName")
            except Exception:  # noqa: BLE001
                pass

            # Fallback to UPnP XML descriptor if available
            if location and model is None:
                try:
                    parsed = urlparse(location)
                    if parsed.scheme in ("http", "https"):
                        xml_resp = await client.get(location)
                        if xml_resp.status_code == 200:
                            root = ET.fromstring(xml_resp.text)
                            fn = root.find(".//{*}friendlyName")
                            mn = root.find(".//{*}modelName")
                            if fn is not None and fn.text:
                                name = fn.text.strip()
                            if mn is not None and mn.text:
                                model = mn.text.strip()
                except Exception:  # noqa: BLE001
                    pass

            results.append(
                {
                    "ip_address": ip,
                    "name": name,
                    "model": model,
                    "location": location,
                }
            )
    return results
