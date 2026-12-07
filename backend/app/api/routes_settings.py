"""Settings and Immich server integration endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session, get_setting_map, set_setting_value
from ..immich.client import ImmichClient, ImmichClientError, normalize_immich_base_url
from ..schemas import (
    ImmichAlbumSummary,
    ImmichPersonSummary,
    ImmichTestRequest,
    ImmichTestResult,
    SettingsRead,
    SettingsUpdate,
)

router = APIRouter(prefix="/api", tags=["settings"])


def _mask_secret(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "•" * len(secret)
    return f"{secret[:4]}••••{secret[-4:]}"


def _build_settings_read(settings_map: dict[str, str], allow_mock_tv: bool) -> SettingsRead:
    api_key = settings_map.get("immich_api_key", "")
    jpeg_quality = int(settings_map.get("jpeg_quality", "92") or 92)
    return SettingsRead(
        immich_url=settings_map.get("immich_url", ""),
        has_api_key=bool(api_key),
        api_key_masked=_mask_secret(api_key),
        jpeg_quality=jpeg_quality,
        allow_mock_tv=allow_mock_tv,
    )


async def _get_immich_credentials(session: AsyncSession) -> tuple[str, str]:
    settings_map = await get_setting_map(session)
    url = settings_map.get("immich_url", "").strip()
    key = settings_map.get("immich_api_key", "").strip()
    if not url or not key:
        raise HTTPException(
            status_code=400,
            detail="Immich server URL and API key must be configured in Settings first",
        )
    return url, key


@router.get("/settings", response_model=SettingsRead)
async def read_settings(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> SettingsRead:
    settings_map = await get_setting_map(session)
    return _build_settings_read(settings_map, request.app.state.settings.allow_mock_tv)


@router.put("/settings", response_model=SettingsRead)
async def update_settings(
    payload: SettingsUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> SettingsRead:
    if payload.immich_url is not None:
        normalized = normalize_immich_base_url(payload.immich_url)
        await set_setting_value(session, "immich_url", normalized)
    if payload.immich_api_key is not None and payload.immich_api_key.strip():
        await set_setting_value(session, "immich_api_key", payload.immich_api_key.strip())
    if payload.jpeg_quality is not None:
        await set_setting_value(session, "jpeg_quality", str(payload.jpeg_quality))

    await session.commit()
    settings_map = await get_setting_map(session)
    return _build_settings_read(settings_map, request.app.state.settings.allow_mock_tv)


@router.post("/settings/test-immich", response_model=ImmichTestResult)
async def test_immich_connection(
    payload: ImmichTestRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> ImmichTestResult:
    settings_map = await get_setting_map(session)
    url = normalize_immich_base_url(
        payload.immich_url if payload.immich_url else settings_map.get("immich_url", "")
    )
    api_key = (
        payload.immich_api_key.strip()
        if payload.immich_api_key and payload.immich_api_key.strip()
        else settings_map.get("immich_api_key", "").strip()
    )
    if not url or not api_key:
        return ImmichTestResult(
            ok=False,
            error="Please provide both an Immich server URL and an API key.",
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
        return ImmichTestResult(ok=False, error=f"Unexpected error: {exc}")


@router.get("/immich/albums", response_model=list[ImmichAlbumSummary])
async def list_immich_albums(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> list[ImmichAlbumSummary]:
    url, key = await _get_immich_credentials(session)
    try:
        async with ImmichClient(
            url, key, transport=request.app.state.immich_transport
        ) as client:
            albums = await client.list_albums()
        return [ImmichAlbumSummary(**a) for a in albums]
    except ImmichClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/immich/people", response_model=list[ImmichPersonSummary])
async def list_immich_people(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> list[ImmichPersonSummary]:
    url, key = await _get_immich_credentials(session)
    try:
        async with ImmichClient(
            url, key, transport=request.app.state.immich_transport
        ) as client:
            people = await client.list_people()
        return [ImmichPersonSummary(**p) for p in people]
    except ImmichClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
