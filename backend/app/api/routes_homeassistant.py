"""Home Assistant integration configuration, sync, diagnostics, and YAML endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session, get_setting_map, set_setting_value
from ..models import FrameTV
from ..schemas import (
    HomeAssistantConfigRead,
    HomeAssistantConfigUpdate,
    HomeAssistantStatusRead,
    HomeAssistantTestRequest,
    HomeAssistantTestResult,
    HomeAssistantYamlResponse,
)
from ..security import host_from_url

router = APIRouter(prefix="/api/home-assistant", tags=["home-assistant"])


def _mask(secret: str) -> str:
    return "••••••••" if secret else ""


def _build_ha_config_read(cfg: dict[str, str]) -> HomeAssistantConfigRead:
    mqtt_pw = cfg.get("mqtt_password", "")
    ha_tok = cfg.get("ha_token", "")
    return HomeAssistantConfigRead(
        mqtt_enabled=cfg.get("mqtt_enabled", "false").lower() == "true",
        mqtt_host=cfg.get("mqtt_host", ""),
        mqtt_port=int(cfg.get("mqtt_port", "1883") or 1883),
        mqtt_username=cfg.get("mqtt_username", ""),
        has_mqtt_password=bool(mqtt_pw),
        mqtt_password_masked=_mask(mqtt_pw),
        mqtt_discovery_prefix=cfg.get("mqtt_discovery_prefix", "homeassistant") or "homeassistant",
        mqtt_base_topic=cfg.get("mqtt_base_topic", "frame_the_immich") or "frame_the_immich",
        ha_enabled=cfg.get("ha_enabled", "false").lower() == "true",
        ha_url=cfg.get("ha_url", ""),
        has_ha_token=bool(ha_tok),
        ha_token_masked=_mask(ha_tok),
        public_base_url=cfg.get("public_base_url", ""),
    )


def _require_secret_for_new_target(
    current: dict[str, str], payload: HomeAssistantConfigUpdate
) -> None:
    """Stored secrets must never follow a changed destination; the new secret is required."""
    if (
        payload.ha_url is not None
        and payload.ha_url.strip().rstrip("/") != current.get("ha_url", "").rstrip("/")
        and current.get("ha_token")
        and not (payload.ha_token or "").strip()
    ):
        raise HTTPException(
            status_code=400, detail="Re-enter the Home Assistant token when changing its URL"
        )
    mqtt_moved = (
        payload.mqtt_host is not None
        and payload.mqtt_host.strip() != current.get("mqtt_host", "")
    ) or (
        payload.mqtt_port is not None
        and payload.mqtt_port != int(current.get("mqtt_port", "1883") or 1883)
    )
    if mqtt_moved and current.get("mqtt_password") and not (payload.mqtt_password or "").strip():
        raise HTTPException(
            status_code=400, detail="Re-enter the MQTT password when changing the broker"
        )


@router.get("/config", response_model=HomeAssistantConfigRead)
async def get_ha_config(
    session: AsyncSession = Depends(get_db_session),
) -> HomeAssistantConfigRead:
    cfg = await get_setting_map(session)
    return _build_ha_config_read(cfg)


@router.put("/config", response_model=HomeAssistantConfigRead)
async def update_ha_config(
    payload: HomeAssistantConfigUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> HomeAssistantConfigRead:
    current = await get_setting_map(session)
    _require_secret_for_new_target(current, payload)
    if payload.mqtt_enabled is not None:
        val = "true" if payload.mqtt_enabled else "false"
        await set_setting_value(session, "mqtt_enabled", val)
    if payload.mqtt_host is not None:
        await set_setting_value(session, "mqtt_host", payload.mqtt_host.strip())
    if payload.mqtt_port is not None:
        await set_setting_value(session, "mqtt_port", str(payload.mqtt_port))
    if payload.mqtt_username is not None:
        await set_setting_value(session, "mqtt_username", payload.mqtt_username.strip())
    if payload.mqtt_password is not None and payload.mqtt_password.strip():
        await set_setting_value(session, "mqtt_password", payload.mqtt_password)
    if payload.mqtt_discovery_prefix is not None:
        prefix = payload.mqtt_discovery_prefix.strip("/") or "homeassistant"
        await set_setting_value(session, "mqtt_discovery_prefix", prefix)
    if payload.mqtt_base_topic is not None:
        base = payload.mqtt_base_topic.strip("/") or "frame_the_immich"
        await set_setting_value(session, "mqtt_base_topic", base)
    if payload.ha_enabled is not None:
        await set_setting_value(session, "ha_enabled", "true" if payload.ha_enabled else "false")
    if payload.ha_url is not None:
        await set_setting_value(session, "ha_url", payload.ha_url.strip().rstrip("/"))
    if payload.ha_token is not None and payload.ha_token.strip():
        await set_setting_value(session, "ha_token", payload.ha_token.strip())
    if payload.public_base_url is not None:
        await set_setting_value(
            session, "public_base_url", payload.public_base_url.strip().rstrip("/")
        )

    await session.commit()
    if public_host := host_from_url(payload.public_base_url or ""):
        request.app.state.trusted_hosts.add(public_host)
    await request.app.state.ha_service.reload()
    cfg = await get_setting_map(session)
    return _build_ha_config_read(cfg)


@router.get("/status", response_model=HomeAssistantStatusRead)
async def get_ha_status(request: Request) -> HomeAssistantStatusRead:
    svc = request.app.state.ha_service
    return HomeAssistantStatusRead(
        mqtt_enabled=svc.mqtt_enabled,
        mqtt_connected=svc.mqtt_connected,
        mqtt_last_error=svc.mqtt_last_error,
        mqtt_last_sync_at=svc.mqtt_last_sync_at,
        discovered_entities_count=svc.discovered_entities_count,
        ha_enabled=svc.ha_enabled,
        ha_last_error=svc.ha_last_error,
        ha_last_sync_at=svc.ha_last_sync_at,
    )


@router.post("/test-mqtt", response_model=HomeAssistantTestResult)
async def test_mqtt_connection(
    payload: HomeAssistantTestRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> HomeAssistantTestResult:
    cfg = await get_setting_map(session)
    stored_host = cfg.get("mqtt_host", "").strip()
    stored_port = int(cfg.get("mqtt_port", "1883") or 1883)
    host = (payload.mqtt_host if payload.mqtt_host else stored_host).strip()
    port = payload.mqtt_port or stored_port
    same_target = host == stored_host and port == stored_port
    # Saved credentials are only ever sent to the saved broker.
    username = payload.mqtt_username
    if username is None:
        username = cfg.get("mqtt_username", "") if same_target else ""
    password = (payload.mqtt_password or "").strip() and payload.mqtt_password or ""
    if not password and same_target:
        password = cfg.get("mqtt_password", "")
    ok, message = await request.app.state.ha_service.test_mqtt(host, port, username, password)
    return HomeAssistantTestResult(ok=ok, message=message)


@router.post("/test-ha-api", response_model=HomeAssistantTestResult)
async def test_ha_api_connection(
    payload: HomeAssistantTestRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> HomeAssistantTestResult:
    cfg = await get_setting_map(session)
    stored_url = cfg.get("ha_url", "").strip().rstrip("/")
    url = (payload.ha_url.strip().rstrip("/") if payload.ha_url else stored_url)
    token = (payload.ha_token or "").strip()
    if not token and url == stored_url:
        # The saved token is only ever sent to the saved Home Assistant URL.
        token = cfg.get("ha_token", "").strip()
    ok, message = await request.app.state.ha_service.test_ha_api(url, token)
    return HomeAssistantTestResult(ok=ok, message=message)


@router.post("/sync")
async def sync_home_assistant(request: Request) -> dict:
    return await request.app.state.ha_service.sync_all()


@router.get("/yaml", response_model=HomeAssistantYamlResponse)
async def get_ha_yaml(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> HomeAssistantYamlResponse:
    cfg = await get_setting_map(session)
    public_url = cfg.get("public_base_url", "").strip().rstrip("/")
    inferred_base = public_url or str(request.base_url).rstrip("/")

    res = await session.execute(select(FrameTV).order_by(FrameTV.created_at))
    tvs = list(res.scalars().all())
    yaml_text = request.app.state.ha_service.generate_ha_yaml(inferred_base, tvs)
    return HomeAssistantYamlResponse(yaml=yaml_text, base_url=inferred_base)
