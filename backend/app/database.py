"""Async SQLAlchemy engine, session management, and database initialization."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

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


async def init_db(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    """Create tables and seed optional Immich settings from environment variables."""
    from . import models  # noqa: F401  # ensure models are registered on Base.metadata

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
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

        queued_cols_res = await conn.execute(text("PRAGMA table_info(tv_queued_artworks)"))
        queued_cols = {row[1] for row in queued_cols_res.all()}
        if "tv_photo_json" not in queued_cols:
            await conn.execute(
                text("ALTER TABLE tv_queued_artworks ADD COLUMN tv_photo_json TEXT")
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
