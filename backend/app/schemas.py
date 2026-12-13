"""Pydantic v2 API request and response schemas for Frame the Immich."""

from __future__ import annotations

import ipaddress
import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, PlainSerializer, field_validator


def _serialize_utc_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


UtcDatetime = Annotated[
    datetime,
    PlainSerializer(_serialize_utc_datetime, return_type=str, when_used="json"),
]

ModelYear = Literal["auto", "pre2022", "2022_2023", "2024_plus"]
TransportType = Literal["samsung", "mock"]
LandscapeMatteMode = Literal["none", "rendered", "samsung"]
SourceType = Literal[
    "album",
    "favorites",
    "favorites_of_favorites",
    "tv_photos",
    "smart_search",
    "memories",
    "random_filter",
    "recent",
]

_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _validate_hhmm(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not _HHMM_RE.match(value):
        raise ValueError("Time must be in HH:MM 24-hour format (e.g., 07:30)")
    return value


def _validate_hex_color(value: str) -> str:
    if not _HEX_COLOR_RE.match(value):
        raise ValueError("Matte color must be a 6-digit hex color like #F4F1EA")
    return value.upper()


_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)
_URL_UNSAFE_RE = re.compile(r"[\s\"'\\<>`]")


def _validate_tv_host(value: str) -> str:
    """Accept a bare LAN IP or hostname; reject URLs, loopback and link-local/metadata targets."""
    host = value.strip()
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        if not _HOSTNAME_RE.match(host) or host.lower().rstrip(".").split(".")[-1] == "localhost":
            raise ValueError("TV address must be a plain IP address or hostname") from None
        return host
    if (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
    ):
        raise ValueError("TV address must be a routable LAN address")
    return host


def _validate_http_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return value
    cleaned = value.strip()
    parts = urlsplit(cleaned)
    bad_scheme = parts.scheme not in {"http", "https"} or not parts.hostname
    if bad_scheme or _URL_UNSAFE_RE.search(cleaned):
        raise ValueError("Must be a valid http:// or https:// URL")
    return cleaned


class SettingsRead(BaseModel):
    immich_url: str = ""
    has_api_key: bool = False
    api_key_masked: str = ""
    jpeg_quality: int = 92
    allow_mock_tv: bool = False
    immich_connections_count: int = 0


class SettingsUpdate(BaseModel):
    immich_url: str | None = None
    immich_api_key: str | None = None
    jpeg_quality: int | None = Field(default=None, ge=70, le=100)

    @field_validator("immich_url")
    @classmethod
    def check_url(cls, v: str | None) -> str | None:
        return _validate_http_url(v)


class ImmichTestRequest(BaseModel):
    immich_url: str | None = None
    immich_api_key: str | None = None
    connection_id: str | None = None


class ImmichConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=1, max_length=512)
    api_key: str = Field(min_length=1)
    is_default: bool = False

    @field_validator("base_url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v) or v


class ImmichConnectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    base_url: str | None = Field(default=None, min_length=1, max_length=512)
    api_key: str | None = None
    is_default: bool | None = None

    @field_validator("base_url")
    @classmethod
    def check_url(cls, v: str | None) -> str | None:
        return _validate_http_url(v)


class ImmichConnectionRead(BaseModel):
    id: str
    name: str
    base_url: str
    has_api_key: bool = True
    api_key_masked: str = "••••••••"
    user_name: str | None = None
    user_email: str | None = None
    server_version: str | None = None
    is_default: bool = False
    sources_count: int = 0
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ImmichPermissionCheck(BaseModel):
    scope: str
    status: Literal["granted", "missing", "unknown"]
    reason: str


class ImmichTestResult(BaseModel):
    ok: bool
    server_version: str | None = None
    user_email: str | None = None
    user_name: str | None = None
    album_count: int = 0
    permissions: list[ImmichPermissionCheck] = Field(default_factory=list)
    missing_permissions: list[str] = Field(default_factory=list)
    error: str | None = None


class ImmichAlbumSummary(BaseModel):
    id: str
    album_name: str
    asset_count: int = 0
    thumbnail_asset_id: str | None = None
    updated_at: str | None = None


class ImmichPersonSummary(BaseModel):
    id: str
    name: str
    thumbnail_path: str | None = None


class CurationSourceConfig(BaseModel):
    album_ids: list[str] = Field(default_factory=list)
    query: str = ""
    is_favorite: bool | None = None
    person_ids: list[str] = Field(default_factory=list)
    rating_min: int | None = Field(default=None, ge=1, le=5)
    taken_after: str | None = None
    taken_before: str | None = None
    on_this_day: bool = False
    on_this_day_window_days: int = Field(default=0, ge=0, le=3)
    recent_days: int = Field(default=30, ge=1, le=3650)
    city: str | None = None
    country: str | None = None
    exclude_screenshots: bool = True
    require_immich_favorite: bool = False
    snapshot_id: str | None = None
    tv_photo_category: Literal["my_photos", "all"] = "my_photos"
    tv_photo_ids: list[str] = Field(default_factory=list)
    # Simple per-source photographic edits
    grayscale: bool = False
    grain_intensity: int = Field(default=0, ge=0, le=100)
    contrast: int = Field(default=0, ge=-50, le=50)
    brightness: int = Field(default=0, ge=-50, le=50)
    warmth: int = Field(default=0, ge=-50, le=50)
    vignette: int = Field(default=0, ge=0, le=100)


class CurationSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_type: SourceType
    weight: int = Field(default=1, ge=1, le=20)
    enabled: bool = True
    config: CurationSourceConfig = Field(default_factory=CurationSourceConfig)
    immich_connection_id: str | None = None
    # Immich sources only: show on every allowed TV, or only on target_tv_ids.
    target_all_tvs: bool = False
    target_tv_ids: list[str] = Field(default_factory=list)


class CurationSourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    source_type: SourceType | None = None
    weight: int | None = Field(default=None, ge=1, le=20)
    enabled: bool | None = None
    config: CurationSourceConfig | None = None
    immich_connection_id: str | None = None
    target_all_tvs: bool | None = None
    target_tv_ids: list[str] | None = None


class CurationSourceRead(BaseModel):
    id: str
    tv_id: str | None = None
    immich_connection_id: str | None = None
    immich_connection_name: str | None = None
    target_all_tvs: bool = False
    target_tv_ids: list[str] = Field(default_factory=list)
    name: str
    source_type: SourceType
    weight: int
    enabled: bool
    config: dict[str, Any]
    created_at: UtcDatetime
    updated_at: UtcDatetime


class FrameTVCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    ip_address: str = Field(min_length=1, max_length=255)
    port: int = Field(default=8002, ge=1, le=65535)
    mac_address: str | None = None
    model_year: ModelYear = "auto"
    transport_type: TransportType = "samsung"
    enabled: bool = True
    paused: bool = False
    rotation_interval_minutes: int = Field(default=30, ge=1, le=1440)
    keep_uploads: int = Field(default=3, ge=1, le=50)
    active_hours_start: str | None = None
    active_hours_end: str | None = None
    landscape_matte_mode: LandscapeMatteMode = "none"
    samsung_matte_id: str = "none"
    matte_color: str = "#F4F1EA"
    matte_size_pct: float = Field(default=6.0, ge=0.0, le=18.0)
    portrait_pairing_enabled: bool = True
    restrict_connections: bool = False
    allowed_connection_ids: list[str] = Field(default_factory=list)

    @field_validator("ip_address")
    @classmethod
    def check_host(cls, v: str) -> str:
        return _validate_tv_host(v)

    @field_validator("active_hours_start", "active_hours_end")
    @classmethod
    def check_hhmm(cls, v: str | None) -> str | None:
        return _validate_hhmm(v)

    @field_validator("matte_color")
    @classmethod
    def check_color(cls, v: str) -> str:
        return _validate_hex_color(v)


class FrameTVUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    ip_address: str | None = Field(default=None, min_length=1, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    mac_address: str | None = None
    model_year: ModelYear | None = None
    transport_type: TransportType | None = None
    enabled: bool | None = None
    paused: bool | None = None
    rotation_interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    keep_uploads: int | None = Field(default=None, ge=1, le=50)
    active_hours_start: str | None = None
    active_hours_end: str | None = None
    landscape_matte_mode: LandscapeMatteMode | None = None
    samsung_matte_id: str | None = None
    matte_color: str | None = None
    matte_size_pct: float | None = Field(default=None, ge=0.0, le=18.0)
    portrait_pairing_enabled: bool | None = None
    restrict_connections: bool | None = None
    allowed_connection_ids: list[str] | None = None

    @field_validator("ip_address")
    @classmethod
    def check_host(cls, v: str | None) -> str | None:
        return _validate_tv_host(v) if v is not None else None

    @field_validator("active_hours_start", "active_hours_end")
    @classmethod
    def check_hhmm(cls, v: str | None) -> str | None:
        return _validate_hhmm(v)

    @field_validator("matte_color")
    @classmethod
    def check_color(cls, v: str | None) -> str | None:
        return _validate_hex_color(v) if v is not None else None


class UploadLedgerRead(BaseModel):
    id: str
    tv_id: str
    content_id: str
    asset_ids: list[str]
    layout_mode: str
    source_id: str | None = None
    source_name: str | None = None
    preview_url: str | None = None
    asset_summary: str | None = None
    uploaded_at: UtcDatetime
    is_managed_upload: bool = True
    immich_connection_id: str | None = None
    immich_connection_name: str | None = None
    presentation: dict[str, Any] | None = None
    deleted_from_tv_at: UtcDatetime | None = None


class QueuedArtworkRead(BaseModel):
    id: str
    tv_id: str
    immich_connection_id: str | None = None
    immich_connection_name: str | None = None
    asset_ids: list[str]
    layout_mode: str
    source_id: str | None = None
    source_name: str | None = None
    preview_url: str | None = None
    asset_summary: str | None = None
    presentation: dict[str, Any] | None = None
    queued_at: UtcDatetime


class QueueNextRequest(BaseModel):
    immich_connection_id: str | None = None
    asset_ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]] | None = Field(
        default=None, max_length=4
    )
    layout_mode: str | None = None
    source_id: str | None = None
    source_name: str | None = None
    asset_summary: str | None = None


class FrameTVRead(BaseModel):
    id: str
    name: str
    ip_address: str
    port: int
    mac_address: str | None = None
    model_year: str
    transport_type: str
    paired: bool
    enabled: bool
    paused: bool
    rotation_interval_minutes: int
    keep_uploads: int
    active_hours_start: str | None = None
    active_hours_end: str | None = None
    landscape_matte_mode: str
    samsung_matte_id: str
    matte_color: str
    matte_size_pct: float
    portrait_pairing_enabled: bool
    active_source_override_id: str | None = None
    restrict_connections: bool = False
    allowed_connection_ids: list[str] = Field(default_factory=list)
    last_rotated_at: UtcDatetime | None = None
    last_status: str
    last_error: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime
    current_upload: UploadLedgerRead | None = None
    queued_artwork: QueuedArtworkRead | None = None
    sources_count: int = 0
    snapshots_count: int = 0


class DiscoveredTV(BaseModel):
    ip_address: str
    name: str
    model: str | None = None
    location: str | None = None


class PairRequest(BaseModel):
    timeout_seconds: int = Field(default=35, ge=5, le=90)


class PairResult(BaseModel):
    ok: bool
    paired: bool
    art_supported: bool = False
    message: str


class TVStatusResult(BaseModel):
    tv_id: str
    power_state: str
    last_status: str
    last_error: str | None = None
    last_rotated_at: UtcDatetime | None = None
    next_run_at: UtcDatetime | None = None
    current_upload: UploadLedgerRead | None = None


class RotateRequest(BaseModel):
    force_wake: bool = False


class LedgerRestoreRequest(BaseModel):
    force_wake: bool = False
    pause_rotation: bool = False


class RotateResult(BaseModel):
    status: str
    message: str
    upload: UploadLedgerRead | None = None
    cleaned_content_ids: list[str] = Field(default_factory=list)


class ArtModeToggleRequest(BaseModel):
    enabled: bool


class PreviewComposeRequest(BaseModel):
    immich_connection_id: str | None = None
    tv_id: str | None = None
    source_id: str | None = None
    source_type: SourceType | None = None
    config: CurationSourceConfig | None = None
    asset_ids: list[str] | None = None
    landscape_matte_mode: LandscapeMatteMode = "none"
    samsung_matte_id: str | None = None
    matte_color: str = "#F4F1EA"
    matte_size_pct: float = Field(default=6.0, ge=0.0, le=18.0)
    portrait_pairing_enabled: bool = True

    @field_validator("matte_color")
    @classmethod
    def check_color(cls, v: str) -> str:
        return _validate_hex_color(v)


class PreviewComposeResult(BaseModel):
    immich_connection_id: str | None = None
    immich_connection_name: str | None = None
    layout_mode: str
    preview_data_url: str
    source_id: str | None = None
    source_name: str
    asset_ids: list[str]
    asset_summary: str
    width: int = 3840
    height: int = 2160
    fit_fallback: bool = False
    presentation: dict[str, Any] | None = None


class SourceOverrideRequest(BaseModel):
    source_id: str | None = None


class TVPhotoEntry(BaseModel):
    content_id: str
    category_id: str | None = None
    matte_id: str | None = None
    portrait_matte_id: str | None = None
    image_date: str | None = None
    width: int | None = None
    height: int | None = None
    is_app_upload: bool = False
    is_current: bool = False
    thumbnail_url: str | None = None


class TVSnapshotSummary(BaseModel):
    id: str
    tv_id: str
    name: str
    is_baseline: bool
    current_artwork: dict[str, Any] = Field(default_factory=dict)
    artmode_settings: dict[str, str] = Field(default_factory=dict)
    slideshow_status: dict[str, Any] = Field(default_factory=dict)
    photo_count: int = 0
    created_at: UtcDatetime


class TVSnapshotDetail(TVSnapshotSummary):
    photos: list[TVPhotoEntry] = Field(default_factory=list)


class SnapshotCreateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    is_baseline: bool = False
    include_thumbnails: bool = True


class SnapshotRestoreRequest(BaseModel):
    pause_rotation: bool = True
    cleanup_app_uploads: bool = True
    reupload_if_missing: bool = True


class SnapshotRestoreResult(BaseModel):
    ok: bool
    snapshot_id: str
    snapshot_name: str
    restored_content_id: str | None = None
    applied_steps: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    cleaned_content_ids: list[str] = Field(default_factory=list)
    paused_rotation: bool = False


class DisplayTVPhotoRequest(BaseModel):
    category_id: str | None = None
    matte_id: str | None = None
    pause_rotation: bool = True


class TVFavoriteCreate(BaseModel):
    immich_connection_id: str | None = None
    asset_ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]] = Field(
        min_length=1, max_length=10
    )
    asset_summary: str | None = Field(default=None, max_length=500)
    preview_filename: str | None = Field(default=None, max_length=255)
    presentation: dict[str, Any] | None = None


class TVFavoriteRead(BaseModel):
    id: str
    tv_id: str
    immich_connection_id: str | None = None
    immich_connection_name: str | None = None
    asset_id: str
    asset_summary: str | None = None
    preview_url: str | None = None
    presentation: dict[str, Any] | None = None
    created_at: UtcDatetime


class HomeAssistantConfigRead(BaseModel):
    mqtt_enabled: bool = False
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_username: str = ""
    has_mqtt_password: bool = False
    mqtt_password_masked: str = ""
    mqtt_discovery_prefix: str = "homeassistant"
    mqtt_base_topic: str = "frame_the_immich"
    ha_enabled: bool = False
    ha_url: str = ""
    has_ha_token: bool = False
    ha_token_masked: str = ""
    public_base_url: str = ""


class HomeAssistantConfigUpdate(BaseModel):
    mqtt_enabled: bool | None = None
    mqtt_host: str | None = None
    mqtt_port: int | None = Field(default=None, ge=1, le=65535)
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    mqtt_discovery_prefix: str | None = None
    mqtt_base_topic: str | None = None
    ha_enabled: bool | None = None
    ha_url: str | None = None
    ha_token: str | None = None
    public_base_url: str | None = None

    @field_validator("ha_url", "public_base_url")
    @classmethod
    def check_url(cls, v: str | None) -> str | None:
        return _validate_http_url(v)


class HomeAssistantStatusRead(BaseModel):
    mqtt_enabled: bool
    mqtt_connected: bool
    mqtt_last_error: str | None = None
    mqtt_last_sync_at: UtcDatetime | None = None
    discovered_entities_count: int = 0
    ha_enabled: bool
    ha_last_error: str | None = None
    ha_last_sync_at: UtcDatetime | None = None


class HomeAssistantTestRequest(BaseModel):
    mqtt_host: str | None = None
    mqtt_port: int | None = None
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    ha_url: str | None = None
    ha_token: str | None = None


class HomeAssistantTestResult(BaseModel):
    ok: bool
    message: str


class HomeAssistantYamlResponse(BaseModel):
    yaml: str
    base_url: str
