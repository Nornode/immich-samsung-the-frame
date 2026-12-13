"""FastAPI application factory and entrypoint for Frame the Immich."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api.routes_favorites import router as favorites_router
from .api.routes_homeassistant import router as ha_router
from .api.routes_immich import router as immich_router
from .api.routes_settings import router as settings_router
from .api.routes_snapshots import router as snapshots_router
from .api.routes_sources import router as sources_router
from .api.routes_tvs import router as tvs_router
from .config import Settings, get_settings
from .database import create_engine_and_sessionmaker, get_setting_map, init_db
from .homeassistant.service import HomeAssistantService
from .scheduler import RotationScheduler
from .security import host_from_url, install_origin_protection
from .tv.manager import FrameTVManager


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def create_app(
    settings: Settings | None = None,
    immich_transport=None,
    ha_http_transport=None,
) -> FastAPI:
    """Create and wire the Frame the Immich FastAPI application."""
    cfg = settings or get_settings()
    _configure_logging(cfg.log_level)

    engine, session_factory = create_engine_and_sessionmaker(cfg)
    tv_manager = FrameTVManager(
        settings=cfg,
        session_factory=session_factory,
        immich_transport=immich_transport,
    )
    scheduler = RotationScheduler(tv_manager)
    ha_service = HomeAssistantService(
        settings=cfg,
        session_factory=session_factory,
        tv_manager=tv_manager,
        scheduler=scheduler,
        ha_http_transport=ha_http_transport,
    )
    tv_manager.on_tv_changed = ha_service.notify_tv_changed

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await init_db(engine, session_factory, cfg)
        async with session_factory() as session:
            saved = (await get_setting_map(session)).get("public_base_url", "")
        if saved_host := host_from_url(saved):
            app.state.trusted_hosts.add(saved_host)
        await scheduler.start()
        await ha_service.start()
        try:
            yield
        finally:
            await ha_service.stop()
            await scheduler.shutdown()
            await engine.dispose()

    app = FastAPI(
        title="Frame the Immich",
        version=__version__,
        description="Self-hosted Immich artwork curator for Samsung The Frame TVs",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.tv_manager = tv_manager
    app.state.scheduler = scheduler
    app.state.ha_service = ha_service
    app.state.immich_transport = immich_transport

    extra_hosts = {h.strip().lower() for h in cfg.allowed_hosts.split(",") if h.strip()}
    if public_host := host_from_url(cfg.public_base_url):
        extra_hosts.add(public_host)
    install_origin_protection(app, extra_hosts)

    app.include_router(settings_router)
    app.include_router(immich_router)
    app.include_router(tvs_router)
    app.include_router(sources_router)
    app.include_router(favorites_router)
    app.include_router(snapshots_router)
    app.include_router(ha_router)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "app": "Frame the Immich",
            "version": __version__,
        }

    @app.get("/api/previews/{filename}")
    async def get_preview_image(filename: str) -> FileResponse:
        if Path(filename).name != filename or not filename.endswith(".webp"):
            raise HTTPException(status_code=400, detail="Invalid preview filename")
        previews_root = cfg.previews_dir.resolve()
        candidate = (previews_root / filename).resolve()
        if not candidate.is_relative_to(previews_root) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Preview not found")
        return FileResponse(candidate, media_type="image/webp")

    dist_dir = cfg.frontend_dist_dir
    index_html = dist_dir / "index.html"
    if dist_dir.is_dir() and index_html.is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            requested = (dist_dir / full_path).resolve()
            if (
                full_path
                and requested.is_relative_to(dist_dir.resolve())
                and requested.is_file()
            ):
                return FileResponse(requested)
            return FileResponse(index_html)

    return app


app = create_app()
