"""SQLAlchemy ORM models for Frame the Immich."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _uuid_str() -> str:
    return str(uuid.uuid4())


class AppSetting(Base):
    """Runtime key-value settings (Immich URL, API key, global defaults)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


IMMICH_SOURCE_TYPES = frozenset(
    {"album", "favorites", "smart_search", "memories", "random_filter", "recent"}
)
TV_LOCAL_SOURCE_TYPES = frozenset({"tv_photos", "favorites_of_favorites"})


class ImmichConnection(Base):
    """A named Immich account (server URL + API key) that curation sources can use."""

    __tablename__ = "immich_connections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_key: Mapped[str] = mapped_column(Text, nullable=False)
    user_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    user_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    server_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class FrameTVAllowedConnection(Base):
    """Join row: Immich connection allowed on a TV that has restrict_connections enabled."""

    __tablename__ = "tv_allowed_connections"

    tv_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("frame_tvs.id", ondelete="CASCADE"), primary_key=True
    )
    connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("immich_connections.id", ondelete="CASCADE"), primary_key=True
    )


class CurationSourceTV(Base):
    """Join row: an Immich curation source explicitly targeting a Frame TV."""

    __tablename__ = "curation_source_tvs"

    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("curation_sources.id", ondelete="CASCADE"), primary_key=True
    )
    tv_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("frame_tvs.id", ondelete="CASCADE"), primary_key=True
    )


class FrameTV(Base):
    """Registered Samsung The Frame TV configuration and runtime status."""

    __tablename__ = "frame_tvs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    ip_address: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=8002, nullable=False)
    mac_address: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model_year: Mapped[str] = mapped_column(String(32), default="auto", nullable=False)
    transport_type: Mapped[str] = mapped_column(String(32), default="samsung", nullable=False)
    token_file: Mapped[str | None] = mapped_column(String(512), nullable=True)
    paired: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    rotation_interval_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    keep_uploads: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    active_hours_start: Mapped[str | None] = mapped_column(String(8), nullable=True)
    active_hours_end: Mapped[str | None] = mapped_column(String(8), nullable=True)

    landscape_matte_mode: Mapped[str] = mapped_column(String(32), default="none", nullable=False)
    samsung_matte_id: Mapped[str] = mapped_column(String(64), default="none", nullable=False)
    matte_color: Mapped[str] = mapped_column(String(16), default="#F4F1EA", nullable=False)
    matte_size_pct: Mapped[float] = mapped_column(Float, default=6.0, nullable=False)
    portrait_pairing_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    active_source_override_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    restrict_connections: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    last_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    allowed_connection_links: Mapped[list[FrameTVAllowedConnection]] = relationship(
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    sources: Mapped[list[CurationSource]] = relationship(
        back_populates="tv",
        cascade="all, delete-orphan",
        order_by="CurationSource.created_at",
    )
    uploads: Mapped[list[TVUploadLedger]] = relationship(
        back_populates="tv",
        cascade="all, delete-orphan",
        order_by="TVUploadLedger.uploaded_at.desc()",
    )
    history: Mapped[list[AssetHistory]] = relationship(
        back_populates="tv",
        cascade="all, delete-orphan",
    )
    snapshots: Mapped[list[TVSnapshot]] = relationship(
        back_populates="tv",
        cascade="all, delete-orphan",
        order_by="TVSnapshot.created_at.desc()",
    )
    queued_artwork: Mapped[TVQueuedArtwork | None] = relationship(
        back_populates="tv",
        cascade="all, delete-orphan",
        uselist=False,
    )
    favorites: Mapped[list[TVFavoriteAsset]] = relationship(
        back_populates="tv",
        cascade="all, delete-orphan",
        order_by="TVFavoriteAsset.created_at.desc()",
    )

    @property
    def allowed_connection_ids(self) -> list[str]:
        return [link.connection_id for link in self.allowed_connection_links]

    def is_connection_allowed(self, connection_id: str | None) -> bool:
        """True if Immich content from this connection may be shown (fail-closed when locked)."""
        if not self.restrict_connections:
            return True
        return connection_id is not None and connection_id in self.allowed_connection_ids


class CurationSource(Base):
    """Runtime-configurable Immich photo source attached to a Frame TV."""

    __tablename__ = "curation_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tv_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("frame_tvs.id", ondelete="CASCADE"), index=True, nullable=True
    )
    immich_connection_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("immich_connections.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    target_all_tvs: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    weight: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    tv: Mapped[FrameTV | None] = relationship(back_populates="sources")
    target_tv_links: Mapped[list[CurationSourceTV]] = relationship(
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    @property
    def target_tv_ids(self) -> list[str]:
        return [link.tv_id for link in self.target_tv_links]

    @property
    def config(self) -> dict:
        try:
            data = json.loads(self.config_json or "{}")
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}


class TVUploadLedger(Base):
    """Tracks every image uploaded to a Frame TV for safe rolling cleanup."""

    __tablename__ = "tv_upload_ledger"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tv_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("frame_tvs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    content_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    asset_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    layout_mode: Mapped[str] = mapped_column(String(32), default="landscape", nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    preview_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    asset_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )
    is_managed_upload: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    immich_connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("immich_connections.id", ondelete="SET NULL"), nullable=True
    )
    immich_connection_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    presentation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    deleted_from_tv_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    tv: Mapped[FrameTV] = relationship(back_populates="uploads")

    @property
    def asset_ids(self) -> list[str]:
        try:
            data = json.loads(self.asset_ids_json or "[]")
            return [str(x) for x in data] if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    @property
    def presentation(self) -> dict | None:
        if not self.presentation_json:
            return None
        try:
            data = json.loads(self.presentation_json)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None


class AssetHistory(Base):
    """Records shown Immich asset IDs per TV to prevent near-term repeats."""

    __tablename__ = "asset_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tv_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("frame_tvs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    asset_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    shown_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)

    tv: Mapped[FrameTV] = relationship(back_populates="history")


class TVSnapshot(Base):
    """Captured snapshot of existing TV photos and Art Mode settings for push-back restore."""

    __tablename__ = "tv_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tv_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("frame_tvs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    current_artwork_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    artmode_settings_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    slideshow_status_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    photos_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    photo_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )

    tv: Mapped[FrameTV] = relationship(back_populates="snapshots")

    @property
    def current_artwork(self) -> dict:
        try:
            data = json.loads(self.current_artwork_json or "{}")
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    @property
    def artmode_settings(self) -> dict[str, str]:
        try:
            data = json.loads(self.artmode_settings_json or "{}")
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    @property
    def slideshow_status(self) -> dict:
        try:
            data = json.loads(self.slideshow_status_json or "{}")
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    @property
    def photos(self) -> list[dict]:
        try:
            data = json.loads(self.photos_json or "[]")
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
            return []
        except json.JSONDecodeError:
            return []


class TVQueuedArtwork(Base):
    """Next composed 4K artwork queued for delivery once a TV is reachable in Art Mode."""

    __tablename__ = "tv_queued_artworks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tv_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("frame_tvs.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    asset_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    layout_mode: Mapped[str] = mapped_column(String(32), default="landscape", nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    jpeg_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    preview_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    asset_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    tv_photo_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    immich_connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("immich_connections.id", ondelete="SET NULL"), nullable=True
    )
    immich_connection_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    presentation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )

    tv: Mapped[FrameTV] = relationship(back_populates="queued_artwork")

    @property
    def asset_ids(self) -> list[str]:
        try:
            data = json.loads(self.asset_ids_json or "[]")
            return [str(x) for x in data] if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    @property
    def tv_photo(self) -> dict | None:
        if not self.tv_photo_json:
            return None
        try:
            data = json.loads(self.tv_photo_json)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    @property
    def presentation(self) -> dict | None:
        if not self.presentation_json:
            return None
        try:
            data = json.loads(self.presentation_json)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None


class TVFavoriteAsset(Base):
    """Curated 'Favorites of Favorites' Immich assets starred in-app per Frame TV."""

    __tablename__ = "tv_favorite_assets"
    __table_args__ = (UniqueConstraint("tv_id", "asset_id", name="uq_tv_favorite_asset"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tv_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("frame_tvs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    asset_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    asset_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    preview_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    immich_connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("immich_connections.id", ondelete="SET NULL"), nullable=True
    )
    presentation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )

    tv: Mapped[FrameTV] = relationship(back_populates="favorites")

    @property
    def presentation(self) -> dict | None:
        if not self.presentation_json:
            return None
        try:
            data = json.loads(self.presentation_json)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None
