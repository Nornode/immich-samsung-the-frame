"""Multi-account Immich connection management endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session, set_setting_value
from ..immich.client import ImmichClient, ImmichClientError, normalize_immich_base_url
from ..immich.connections import ensure_default_connection
from ..models import CurationSource, FrameTV, ImmichConnection
from ..schemas import (
    ImmichAlbumSummary,
    ImmichConnectionCreate,
    ImmichConnectionRead,
    ImmichConnectionUpdate,
    ImmichPersonSummary,
    ImmichTestRequest,
    ImmichTestResult,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/immich", tags=["immich"])


def connection_to_schema(conn: ImmichConnection, sources_count: int = 0) -> ImmichConnectionRead:
    return ImmichConnectionRead(
        id=conn.id,
        name=conn.name,
        base_url=conn.base_url,
        user_name=conn.user_name,
        user_email=conn.user_email,
        server_version=conn.server_version,
        is_default=conn.is_default,
        sources_count=sources_count,
        created_at=conn.created_at,
        updated_at=conn.updated_at,
    )


async def mirror_default_to_settings(session: AsyncSession) -> None:
    """Keep legacy app_settings (immich_url/immich_api_key) in sync with the default account."""
    row = (
        await session.execute(
            select(ImmichConnection).order_by(
                ImmichConnection.is_default.desc(), ImmichConnection.created_at
            )
        )
    ).scalars().first()
    if row is not None:
        await set_setting_value(session, "immich_url", row.base_url)
        await set_setting_value(session, "immich_api_key", row.api_key)


async def sync_default_from_settings(session: AsyncSession) -> None:
    """Apply legacy single-account settings (immich_url/immich_api_key) to the default account."""
    from ..database import get_setting_map

    cfg = await get_setting_map(session)
    url = normalize_immich_base_url(cfg.get("immich_url", ""))
    key = cfg.get("immich_api_key", "").strip()
    if not url or not key:
        return
    conn = (
        await session.execute(
            select(ImmichConnection).order_by(
                ImmichConnection.is_default.desc(), ImmichConnection.created_at
            )
        )
    ).scalars().first()
    if conn is None:
        session.add(
            ImmichConnection(name="Primary Immich", base_url=url, api_key=key, is_default=True)
        )
    elif conn.base_url != url or conn.api_key != key:
        conn.base_url = url
        conn.api_key = key
        conn.user_name = conn.user_email = conn.server_version = None


async def _get_or_404(session: AsyncSession, connection_id: str) -> ImmichConnection:
    conn = await session.get(ImmichConnection, connection_id)
    if conn is None:
        raise HTTPException(status_code=404, detail="Immich connection not found")
    return conn


async def _make_default(session: AsyncSession, conn: ImmichConnection) -> None:
    others = (
        await session.execute(
            select(ImmichConnection).where(
                ImmichConnection.id != conn.id, ImmichConnection.is_default.is_(True)
            )
        )
    ).scalars()
    for other in others:
        other.is_default = False
    conn.is_default = True


async def _source_counts(session: AsyncSession) -> dict[str, int]:
    res = await session.execute(
        select(CurationSource.immich_connection_id, func.count(CurationSource.id))
        .where(CurationSource.immich_connection_id.is_not(None))
        .group_by(CurationSource.immich_connection_id)
    )
    return {row[0]: int(row[1]) for row in res.all()}


async def _publish_all_tvs(request: Request, session: AsyncSession) -> None:
    tv_ids = [row[0] for row in (await session.execute(select(FrameTV.id))).all()]
    for tv_id in tv_ids:
        await request.app.state.ha_service.publish_tv_discovery_and_state(tv_id)


@router.get("/connections", response_model=list[ImmichConnectionRead])
async def list_connections(
    session: AsyncSession = Depends(get_db_session),
) -> list[ImmichConnectionRead]:
    await ensure_default_connection(session)
    await session.commit()
    counts = await _source_counts(session)
    res = await session.execute(
        select(ImmichConnection).order_by(
            ImmichConnection.is_default.desc(), ImmichConnection.created_at
        )
    )
    return [connection_to_schema(c, counts.get(c.id, 0)) for c in res.scalars().all()]


@router.post(
    "/connections", response_model=ImmichConnectionRead, status_code=status.HTTP_201_CREATED
)
async def create_connection(
    payload: ImmichConnectionCreate,
    session: AsyncSession = Depends(get_db_session),
) -> ImmichConnectionRead:
    await ensure_default_connection(session)
    existing = (await session.execute(select(func.count(ImmichConnection.id)))).scalar() or 0
    conn = ImmichConnection(
        name=payload.name.strip(),
        base_url=normalize_immich_base_url(payload.base_url),
        api_key=payload.api_key.strip(),
    )
    session.add(conn)
    await session.flush()
    if existing == 0 or payload.is_default:
        await _make_default(session, conn)
    await mirror_default_to_settings(session)
    await session.commit()
    await session.refresh(conn)
    return connection_to_schema(conn)


@router.put("/connections/{connection_id}", response_model=ImmichConnectionRead)
async def update_connection(
    connection_id: str,
    payload: ImmichConnectionUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> ImmichConnectionRead:
    conn = await _get_or_404(session, connection_id)
    new_key = (payload.api_key or "").strip()
    if payload.base_url is not None:
        new_url = normalize_immich_base_url(payload.base_url)
        if new_url != normalize_immich_base_url(conn.base_url) and not new_key:
            raise HTTPException(
                status_code=400,
                detail="Re-enter the Immich API key when changing the server URL",
            )
        conn.base_url = new_url
    if new_key:
        conn.api_key = new_key
    if payload.name is not None:
        conn.name = payload.name.strip()
    if payload.is_default:
        await _make_default(session, conn)
    # Identity info is re-verified on the next test.
    if payload.base_url is not None or new_key:
        conn.user_name = conn.user_email = conn.server_version = None
    await session.flush()
    await mirror_default_to_settings(session)
    await session.commit()
    await session.refresh(conn)
    counts = await _source_counts(session)
    return connection_to_schema(conn, counts.get(conn.id, 0))


@router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(
    connection_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    conn = await _get_or_404(session, connection_id)
    was_default = conn.is_default
    await session.delete(conn)
    await session.flush()
    if was_default:
        nxt = (
            await session.execute(select(ImmichConnection).order_by(ImmichConnection.created_at))
        ).scalars().first()
        if nxt is not None:
            await _make_default(session, nxt)
    await mirror_default_to_settings(session)

    # Sources of the deleted account are removed by the DB cascade; drop dangling overrides.
    live_ids = {row[0] for row in (await session.execute(select(CurationSource.id))).all()}
    tvs = (await session.execute(select(FrameTV))).scalars().all()
    for tv in tvs:
        if tv.active_source_override_id and tv.active_source_override_id not in live_ids:
            tv.active_source_override_id = None
    await session.commit()
    await _publish_all_tvs(request, session)


async def _run_test(
    request: Request,
    url: str,
    api_key: str,
) -> ImmichTestResult:
    if not url or not api_key:
        return ImmichTestResult(
            ok=False,
            error="Please provide both an Immich server URL and an API key "
            "(a saved key is only used for its saved server URL).",
        )
    try:
        async with ImmichClient(
            url, api_key, transport=request.app.state.immich_transport
        ) as client:
            result = await client.ping_and_validate()
        return ImmichTestResult(**result)
    except ImmichClientError as exc:
        return ImmichTestResult(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Immich connection test failed unexpectedly: %s", exc)
        return ImmichTestResult(ok=False, error="Unexpected error while contacting Immich")


async def _test_connection(
    request: Request,
    session: AsyncSession,
    conn: ImmichConnection | None,
    payload: ImmichTestRequest,
) -> ImmichTestResult:
    stored_url = normalize_immich_base_url(conn.base_url) if conn else ""
    url = normalize_immich_base_url(payload.immich_url) if payload.immich_url else stored_url
    api_key = (payload.immich_api_key or "").strip()
    if not api_key and conn is not None and url == stored_url:
        # A stored key is only ever sent to its own stored server URL.
        api_key = conn.api_key.strip()
    result = await _run_test(request, url, api_key)
    if conn is not None and result.ok and url == stored_url and api_key == conn.api_key.strip():
        conn.user_name = result.user_name
        conn.user_email = result.user_email
        conn.server_version = result.server_version
        await session.commit()
    return result


@router.post("/connections/test", response_model=ImmichTestResult)
async def test_new_connection(
    payload: ImmichTestRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> ImmichTestResult:
    conn = (
        await session.get(ImmichConnection, payload.connection_id)
        if payload.connection_id
        else None
    )
    return await _test_connection(request, session, conn, payload)


@router.post("/connections/{connection_id}/test", response_model=ImmichTestResult)
async def test_saved_connection(
    connection_id: str,
    request: Request,
    payload: ImmichTestRequest | None = None,
    session: AsyncSession = Depends(get_db_session),
) -> ImmichTestResult:
    conn = await _get_or_404(session, connection_id)
    return await _test_connection(request, session, conn, payload or ImmichTestRequest())


async def _client_for_connection(
    request: Request, session: AsyncSession, connection_id: str
) -> tuple[ImmichClient, ImmichConnection]:
    conn = await _get_or_404(session, connection_id)
    client = ImmichClient(conn.base_url, conn.api_key, transport=request.app.state.immich_transport)
    return client, conn


@router.get("/connections/{connection_id}/albums", response_model=list[ImmichAlbumSummary])
async def list_connection_albums(
    connection_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> list[ImmichAlbumSummary]:
    client, _ = await _client_for_connection(request, session, connection_id)
    try:
        async with client as immich:
            albums = await immich.list_albums()
        return [ImmichAlbumSummary(**a) for a in albums]
    except ImmichClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/connections/{connection_id}/people", response_model=list[ImmichPersonSummary])
async def list_connection_people(
    connection_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> list[ImmichPersonSummary]:
    client, _ = await _client_for_connection(request, session, connection_id)
    try:
        async with client as immich:
            people = await immich.list_people()
        return [ImmichPersonSummary(**p) for p in people]
    except ImmichClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
