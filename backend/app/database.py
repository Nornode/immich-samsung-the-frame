"""Async SQLAlchemy engine, session management, and database initialization."""

import logging
import sqlite3
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Request
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from .config import Settings

logger = logging.getLogger(__name__)

_LEGACY_SOURCES_TABLE = "curation_sources_legacy"


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def create_engine_and_sessionmaker(
    settings: Settings,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Build an async SQLite engine configured for safe concurrent WAL access."""
    settings.ensure_directories()
    engine = create_async_engine(
        settings.database_url,
        echo=False,
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory


def _backup_before_multiuser_migration(db_path: Path) -> None:
    """Take a consistent SQLite backup before the first multi-user schema migration."""
    if not db_path.is_file():
        return
    try:
        probe = sqlite3.connect(str(db_path))
        try:
            has_conn_table = probe.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='immich_connections'"
            ).fetchone()
            has_any_table = probe.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='frame_tvs'"
            ).fetchone()
            if has_conn_table or not has_any_table:
                return
            stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
            dest = db_path.with_name(f"{db_path.name}.pre-multiuser-{stamp}.bak")
            target = sqlite3.connect(str(dest))
            try:
                probe.backup(target)
            finally:
                target.close()
            logger.info("Backed up database to %s before multi-user migration", dest)
        finally:
            probe.close()
    except sqlite3.Error as exc:  # pragma: no cover - best effort safety net
        logger.warning("Pre-migration database backup failed: %s", exc)


async def _table_columns(conn, table: str) -> list[tuple[str, bool]]:
    """Return [(column_name, is_not_null)] for a table (empty if missing)."""
    res = await conn.execute(text(f"PRAGMA table_info({table})"))
    return [(row[1], bool(row[3])) for row in res.all()]


async def _add_column_if_missing(conn, table: str, column: str, ddl: str) -> None:
    cols = {name for name, _ in await _table_columns(conn, table)}
    if cols and column not in cols:
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))


async def _prepare_curation_sources_rebuild(conn) -> None:
    """Rename a legacy curation_sources table (tv_id NOT NULL) so it can be recreated."""
    legacy_exists = bool(await _table_columns(conn, _LEGACY_SOURCES_TABLE))
    if legacy_exists:
        return  # resume an interrupted migration
    cols = await _table_columns(conn, "curation_sources")
    if not cols:
        return
    tv_not_null = any(name == "tv_id" and not_null for name, not_null in cols)
    if not tv_not_null:
        return
    await conn.execute(text(f"ALTER TABLE curation_sources RENAME TO {_LEGACY_SOURCES_TABLE}"))
    await conn.execute(text("DROP INDEX IF EXISTS ix_curation_sources_tv_id"))


async def _finish_curation_sources_rebuild(conn) -> None:
    if not await _table_columns(conn, _LEGACY_SOURCES_TABLE):
        return
    await conn.execute(
        text(
            "INSERT OR IGNORE INTO curation_sources "
            "(id, tv_id, name, source_type, weight, enabled, config_json, "
            "created_at, updated_at, target_all_tvs) "
            "SELECT id, tv_id, name, source_type, weight, enabled, config_json, "
            "COALESCE(created_at, CURRENT_TIMESTAMP), COALESCE(updated_at, CURRENT_TIMESTAMP), 0 "
            f"FROM {_LEGACY_SOURCES_TABLE}"
        )
    )
    await conn.execute(text(f"DROP TABLE {_LEGACY_SOURCES_TABLE}"))


async def _seed_default_connection(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Create the default Immich connection from legacy settings (one-time, lossless)."""
    from .models import ImmichConnection

    async with session_factory() as session:
        existing = (await session.execute(select(ImmichConnection.id).limit(1))).first()
        if existing is not None:
            return
        cfg = await get_setting_map(session)
        url = cfg.get("immich_url", "").strip()
        key = cfg.get("immich_api_key", "").strip()
        if not url or not key:
            return
        conn_row = ImmichConnection(
            name="Primary Immich", base_url=url, api_key=key, is_default=True
        )
        session.add(conn_row)
        await session.flush()
        params = {"cid": conn_row.id, "cname": conn_row.name}
        await session.execute(
            text(
                "UPDATE curation_sources SET immich_connection_id = :cid "
                "WHERE immich_connection_id IS NULL "
                "AND source_type NOT IN ('tv_photos', 'favorites_of_favorites')"
            ),
            params,
        )
        await session.execute(
            text("UPDATE tv_favorite_assets SET immich_connection_id = :cid "
                 "WHERE immich_connection_id IS NULL"),
            params,
        )
        for table in ("tv_upload_ledger", "tv_queued_artworks"):
            await session.execute(
                text(
                    f"UPDATE {table} SET immich_connection_id = :cid, "
                    "immich_connection_name = :cname "
                    "WHERE immich_connection_id IS NULL AND layout_mode != 'tv_photo' "
                    "AND (asset_ids_json IS NOT NULL AND asset_ids_json != '[]')"
                ),
                params,
            )
        await session.commit()


async def init_db(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    """Create tables and seed optional Immich settings from environment variables."""
    from . import models  # noqa: F401  # ensure models are registered on Base.metadata

    _backup_before_multiuser_migration(settings.db_path)

    async with engine.begin() as conn:
        await _prepare_curation_sources_rebuild(conn)
        await conn.run_sync(Base.metadata.create_all)
        await _finish_curation_sources_rebuild(conn)
        await _add_column_if_missing(
            conn, "frame_tvs", "restrict_connections", "BOOLEAN NOT NULL DEFAULT 0"
        )
        await _add_column_if_missing(
            conn, "curation_sources", "target_all_tvs", "BOOLEAN NOT NULL DEFAULT 0"
        )
        fk_conn = "VARCHAR(36) REFERENCES immich_connections(id) ON DELETE SET NULL"
        await _add_column_if_missing(conn, "curation_sources", "immich_connection_id", fk_conn)
        for table in ("tv_upload_ledger", "tv_queued_artworks"):
            await _add_column_if_missing(conn, table, "immich_connection_id", fk_conn)
            await _add_column_if_missing(conn, table, "immich_connection_name", "VARCHAR(120)")
        await _add_column_if_missing(conn, "tv_favorite_assets", "immich_connection_id", fk_conn)
        cols_res = await conn.execute(text("PRAGMA table_info(frame_tvs)"))
        existing_cols = {row[1] for row in cols_res.all()}
        if "active_source_override_id" not in existing_cols:
            await conn.execute(
                text("ALTER TABLE frame_tvs ADD COLUMN active_source_override_id VARCHAR(36)")
            )

        ledger_cols_res = await conn.execute(text("PRAGMA table_info(tv_upload_ledger)"))
        ledger_cols = {row[1] for row in ledger_cols_res.all()}
        if "is_managed_upload" not in ledger_cols:
            await conn.execute(
                text(
                    "ALTER TABLE tv_upload_ledger "
                    "ADD COLUMN is_managed_upload BOOLEAN NOT NULL DEFAULT 1"
                )
            )
        if "presentation_json" not in ledger_cols:
            await conn.execute(
                text("ALTER TABLE tv_upload_ledger ADD COLUMN presentation_json TEXT")
            )

        queued_cols_res = await conn.execute(text("PRAGMA table_info(tv_queued_artworks)"))
        queued_cols = {row[1] for row in queued_cols_res.all()}
        if "tv_photo_json" not in queued_cols:
            await conn.execute(
                text("ALTER TABLE tv_queued_artworks ADD COLUMN tv_photo_json TEXT")
            )
        if "presentation_json" not in queued_cols:
            await conn.execute(
                text("ALTER TABLE tv_queued_artworks ADD COLUMN presentation_json TEXT")
            )

        fav_cols_res = await conn.execute(text("PRAGMA table_info(tv_favorite_assets)"))
        fav_cols = {row[1] for row in fav_cols_res.all()}
        if "presentation_json" not in fav_cols:
            await conn.execute(
                text("ALTER TABLE tv_favorite_assets ADD COLUMN presentation_json TEXT")
            )

    async with session_factory() as session:
        await _seed_setting_if_empty(session, "immich_url", settings.immich_url.strip())
        await _seed_setting_if_empty(session, "immich_api_key", settings.immich_api_key.strip())
        await _seed_setting_if_empty(session, "jpeg_quality", "92")
        await _seed_setting_if_empty(
            session, "mqtt_enabled", "true" if settings.mqtt_enabled else "false"
        )
        await _seed_setting_if_empty(session, "mqtt_host", settings.mqtt_host.strip())
        await _seed_setting_if_empty(session, "mqtt_port", str(settings.mqtt_port))
        await _seed_setting_if_empty(session, "mqtt_username", settings.mqtt_username.strip())
        await _seed_setting_if_empty(session, "mqtt_password", settings.mqtt_password)
        await _seed_setting_if_empty(
            session,
            "mqtt_discovery_prefix",
            settings.mqtt_discovery_prefix.strip() or "homeassistant",
        )
        await _seed_setting_if_empty(
            session,
            "mqtt_base_topic",
            settings.mqtt_base_topic.strip() or "frame_the_immich",
        )
        await _seed_setting_if_empty(
            session, "ha_enabled", "true" if settings.ha_enabled else "false"
        )
        await _seed_setting_if_empty(session, "ha_url", settings.ha_url.strip().rstrip("/"))
        await _seed_setting_if_empty(session, "ha_token", settings.ha_token.strip())
        await _seed_setting_if_empty(
            session, "public_base_url", settings.public_base_url.strip().rstrip("/")
        )
        await session.commit()

    await _seed_default_connection(session_factory)


async def _seed_setting_if_empty(session: AsyncSession, key: str, value: str) -> None:
    if not value:
        return
    existing = await session.get(AppSettingModel(), key)
    if existing is None:
        session.add(
            AppSettingModel()(
                key=key,
                value=value,
                updated_at=datetime.now(UTC),
            )
        )


def AppSettingModel():
    from .models import AppSetting

    return AppSetting


async def get_setting_map(session: AsyncSession) -> dict[str, str]:
    """Load all application settings as a dictionary."""
    from .models import AppSetting

    result = await session.execute(select(AppSetting))
    return {row.key: row.value for row in result.scalars().all()}


async def set_setting_value(session: AsyncSession, key: str, value: str) -> None:
    """Upsert a single key/value setting."""
    from .models import AppSetting

    now = datetime.now(UTC)
    existing = await session.get(AppSetting, key)
    if existing is None:
        session.add(AppSetting(key=key, value=value, updated_at=now))
    else:
        existing.value = value
        existing.updated_at = now


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async database session."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with session_factory() as session:
        yield session
