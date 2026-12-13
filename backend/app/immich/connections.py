"""Multi-account Immich connection resolution, client pooling, and source→TV targeting."""

from __future__ import annotations

from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_setting_map
from ..models import (
    TV_LOCAL_SOURCE_TYPES,
    CurationSource,
    FrameTV,
    ImmichConnection,
)
from .client import ImmichClient, ImmichClientError, normalize_immich_base_url


@dataclass(frozen=True, slots=True)
class ResolvedConnection:
    id: str
    name: str
    base_url: str
    api_key: str
    is_default: bool = False


async def ensure_default_connection(session: AsyncSession) -> None:
    """Create the default connection from legacy app_settings when none exists yet.

    Keeps databases that were seeded via the legacy single-account settings working
    (the row is flushed; the caller's commit persists it).
    """
    existing = (await session.execute(select(ImmichConnection.id).limit(1))).first()
    if existing is not None:
        return
    cfg = await get_setting_map(session)
    url = normalize_immich_base_url(cfg.get("immich_url", ""))
    key = cfg.get("immich_api_key", "").strip()
    if not url or not key:
        return
    session.add(ImmichConnection(name="Primary Immich", base_url=url, api_key=key, is_default=True))
    await session.flush()


async def load_connections(session: AsyncSession) -> list[ResolvedConnection]:
    """All Immich connections, default first."""
    await ensure_default_connection(session)
    res = await session.execute(
        select(ImmichConnection).order_by(
            ImmichConnection.is_default.desc(), ImmichConnection.created_at
        )
    )
    return [
        ResolvedConnection(
            id=c.id,
            name=c.name,
            base_url=c.base_url,
            api_key=c.api_key,
            is_default=c.is_default,
        )
        for c in res.scalars().all()
    ]


class ImmichClientPool:
    """Lazily opens and caches one ImmichClient per connection; closes them all on exit."""

    def __init__(
        self,
        connections: list[ResolvedConnection],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.connections = {c.id: c for c in connections}
        self.default_id: str | None = next(
            (c.id for c in connections if c.is_default), connections[0].id if connections else None
        )
        self._transport = transport
        self._clients: dict[str, ImmichClient] = {}
        self._stack = AsyncExitStack()

    async def __aenter__(self) -> ImmichClientPool:
        await self._stack.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._clients.clear()
        await self._stack.__aexit__(exc_type, exc, tb)

    @property
    def configured(self) -> bool:
        return bool(self.connections)

    def effective_id(self, connection_id: str | None) -> str | None:
        return connection_id or self.default_id

    def resolve(self, connection_id: str | None) -> ResolvedConnection | None:
        eff = self.effective_id(connection_id)
        return self.connections.get(eff) if eff else None

    async def client_for(self, connection_id: str | None) -> ImmichClient:
        conn = self.resolve(connection_id)
        if conn is None:
            raise ImmichClientError(
                "Immich account for this source is missing; add or reassign it in Immich Setup"
            )
        client = self._clients.get(conn.id)
        if client is None:
            client = await self._stack.enter_async_context(
                ImmichClient(conn.base_url, conn.api_key, transport=self._transport)
            )
            self._clients[conn.id] = client
        return client


def source_targets_tv(src: CurationSource, tv_id: str) -> bool:
    """Whether a source is attached to the TV (ignores account locks)."""
    if src.source_type in TV_LOCAL_SOURCE_TYPES:
        return src.tv_id == tv_id
    return bool(src.target_all_tvs or src.tv_id == tv_id or tv_id in src.target_tv_ids)


def source_allowed_on_tv(
    src: CurationSource, tv: FrameTV, default_connection_id: str | None
) -> bool:
    """Targeting plus the TV's account lock (fail-closed)."""
    if not source_targets_tv(src, tv.id):
        return False
    if src.source_type in TV_LOCAL_SOURCE_TYPES:
        return True
    return tv.is_connection_allowed(src.immich_connection_id or default_connection_id)


async def default_connection_id(session: AsyncSession) -> str | None:
    await ensure_default_connection(session)
    row = (
        await session.execute(
            select(ImmichConnection.id).order_by(
                ImmichConnection.is_default.desc(), ImmichConnection.created_at
            )
        )
    ).first()
    return row[0] if row else None


async def get_sources_by_tv(
    session: AsyncSession, tvs: list[FrameTV]
) -> dict[str, list[CurationSource]]:
    """Effective curation sources per TV (targeting + account locks), oldest first."""
    default_id = await default_connection_id(session)
    res = await session.execute(select(CurationSource).order_by(CurationSource.created_at))
    all_sources = list(res.scalars().all())
    return {
        tv.id: [s for s in all_sources if source_allowed_on_tv(s, tv, default_id)] for tv in tvs
    }


async def get_sources_for_tv(session: AsyncSession, tv: FrameTV) -> list[CurationSource]:
    return (await get_sources_by_tv(session, [tv]))[tv.id]


async def clear_stale_overrides(session: AsyncSession) -> list[str]:
    """Reset active-source overrides that no longer apply to their TV; returns changed TV ids."""
    tvs = list(
        (
            await session.execute(
                select(FrameTV).where(FrameTV.active_source_override_id.is_not(None))
            )
        )
        .scalars()
        .all()
    )
    if not tvs:
        return []
    by_tv = await get_sources_by_tv(session, tvs)
    changed: list[str] = []
    for tv in tvs:
        if tv.active_source_override_id not in {s.id for s in by_tv[tv.id]}:
            tv.active_source_override_id = None
            changed.append(tv.id)
    return changed
