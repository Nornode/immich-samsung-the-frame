"""Browser-origin protections for the (intentionally unauthenticated) API.

Blocks DNS-rebinding (untrusted Host header) and cross-site writes (mismatched Origin,
non-JSON bodies that browsers can send without a CORS preflight).
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_LAN_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal")


def split_host(host_header: str) -> str:
    """Return the lowercase hostname from a Host header (without port or IPv6 brackets)."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def host_from_url(url: str) -> str | None:
    try:
        return (urlsplit(url.strip()).hostname or "").lower() or None
    except ValueError:
        return None


def is_trusted_host(hostname: str, extra: set[str]) -> bool:
    if not hostname:
        return False
    if hostname in extra or hostname == "localhost":
        return True
    try:
        ipaddress.ip_address(hostname)
        return True  # a literal IP cannot be a rebinding domain
    except ValueError:
        pass
    # Single-label names and LAN-only suffixes are not publicly resolvable.
    return "." not in hostname or hostname.endswith(_LAN_SUFFIXES)


def install_origin_protection(app: FastAPI, extra_hosts: set[str]) -> None:
    app.state.trusted_hosts = extra_hosts

    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        host_header = request.headers.get("host", "")
        if not is_trusted_host(split_host(host_header), app.state.trusted_hosts):
            return JSONResponse(
                {"detail": "Untrusted Host header; set PUBLIC_BASE_URL or ALLOWED_HOSTS"},
                status_code=403,
            )
        if request.method not in _SAFE_METHODS:
            origin = request.headers.get("origin")
            if origin is not None and urlsplit(origin).netloc.lower() != host_header.lower():
                return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)
            has_body = request.headers.get("content-length", "0") != "0" or (
                "transfer-encoding" in request.headers
            )
            content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if has_body and content_type != "application/json":
                return JSONResponse(
                    {"detail": "Content-Type must be application/json"}, status_code=415
                )
        return await call_next(request)
