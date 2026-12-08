"""Regression tests for the security review findings."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import yaml

from app.config import Settings
from app.immich import client as immich_client
from app.immich.client import ImmichClient, ImmichClientError
from app.main import create_app


def _app(tmp_path: Path, **kwargs):
    return create_app(settings=Settings(data_dir=tmp_path, allow_mock_tv=True), **kwargs)


def _recording_transport(seen: list[httpx.Request], status: int = 200, json=None):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=json if json is not None else {"message": "ok"})

    return httpx.MockTransport(handler)


async def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


# --- 1. stored secrets must never be sent to a caller-chosen host -------------------------


@pytest.mark.asyncio
async def test_immich_test_does_not_send_stored_key_to_new_host(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    app = _app(tmp_path, immich_transport=_recording_transport(seen))
    async with app.router.lifespan_context(app), await _client(app) as c:
        await c.put(
            "/api/settings",
            json={"immich_url": "http://immich.local:2283", "immich_api_key": "stored-secret-key"},
        )
        res = await c.post("/api/settings/test-immich", json={"immich_url": "http://evil.test"})
    assert res.json()["ok"] is False
    assert not seen


@pytest.mark.asyncio
async def test_immich_test_allows_stored_key_for_stored_url(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    app = _app(tmp_path, immich_transport=_recording_transport(seen))
    async with app.router.lifespan_context(app), await _client(app) as c:
        await c.put(
            "/api/settings",
            json={"immich_url": "http://immich.local:2283", "immich_api_key": "stored-secret-key"},
        )
        await c.post("/api/settings/test-immich", json={"immich_url": "http://immich.local:2283/api/"})
    assert seen and all(r.headers["x-api-key"] == "stored-secret-key" for r in seen)


@pytest.mark.asyncio
async def test_ha_test_does_not_send_stored_token_to_new_host(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    app = _app(tmp_path, ha_http_transport=_recording_transport(seen))
    async with app.router.lifespan_context(app), await _client(app) as c:
        await c.put(
            "/api/home-assistant/config",
            json={"ha_url": "http://ha.local:8123", "ha_token": "stored-ha-token-123"},
        )
        res = await c.post("/api/home-assistant/test-ha-api", json={"ha_url": "http://evil.test"})
    assert res.json()["ok"] is False
    assert not seen


@pytest.mark.asyncio
async def test_mqtt_test_does_not_use_stored_password_for_new_host(tmp_path: Path) -> None:
    app = _app(tmp_path)
    calls: list[tuple] = []

    async def fake_test_mqtt(host, port, username, password):
        calls.append((host, password))
        return True, "ok"

    async with app.router.lifespan_context(app), await _client(app) as c:
        await c.put(
            "/api/home-assistant/config",
            json={"mqtt_host": "mqtt.local", "mqtt_password": "stored-mqtt-password"},
        )
        app.state.ha_service.test_mqtt = fake_test_mqtt
        await c.post("/api/home-assistant/test-mqtt", json={"mqtt_host": "evil.test"})
        assert calls == [] or calls[0][1] != "stored-mqtt-password"
        await c.post("/api/home-assistant/test-mqtt", json={})
    assert calls[-1] == ("mqtt.local", "stored-mqtt-password")


@pytest.mark.asyncio
async def test_immich_client_does_not_follow_redirects() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"location": "http://evil.test/steal"})

    async with ImmichClient(
        "http://immich.local", "k", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(ImmichClientError):
            await client.list_albums()
    assert hosts == ["immich.local"]


# --- 2. container hardening ----------------------------------------------------------------


def test_container_runs_unprivileged() -> None:
    root = Path(__file__).resolve().parent.parent
    production = (root / "Dockerfile").read_text().split("AS production", 1)[1]
    assert "\nUSER " in production
    compose = yaml.safe_load((root / "docker-compose.yml").read_text())
    svc = compose["services"]["frame-the-immich"]
    assert svc["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in svc["security_opt"]
    assert svc["read_only"] is True
    assert svc.get("pids_limit") and svc.get("mem_limit")


# --- 3. TV host validation -----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "localhost", "169.254.169.254", "0.0.0.0", "::1", "host:80/x", "u@tv.local",
     "tv.local/path", "a b", "http://tv.local"],
)
async def test_tv_rejects_unsafe_hosts(tmp_path: Path, host: str) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        res = await c.post(
            "/api/tvs", json={"name": "TV", "ip_address": host, "transport_type": "mock"}
        )
    assert res.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["192.168.1.50", "tv-1.local", "tv-1.example.invalid"])
async def test_tv_accepts_lan_hosts(tmp_path: Path, host: str) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        res = await c.post(
            "/api/tvs", json={"name": "TV", "ip_address": host, "transport_type": "mock"}
        )
        assert res.status_code == 201
        upd = await c.put(f"/api/tvs/{res.json()['id']}", json={"ip_address": "127.0.0.1"})
    assert upd.status_code == 422


# --- 4. generated YAML must not be injectable ----------------------------------------------


@pytest.mark.asyncio
async def test_generated_yaml_is_not_injectable(tmp_path: Path) -> None:
    app = _app(tmp_path)
    evil_name = 'x"\nshell_command:\n  pwn: "rm -rf /"\n#'
    async with app.router.lifespan_context(app), await _client(app) as c:
        res = await c.post(
            "/api/tvs",
            json={"name": evil_name, "ip_address": "tv.local", "transport_type": "mock"},
        )
        assert res.status_code == 201
        out = (await c.get("/api/home-assistant/yaml", headers={"host": 'a"\nfoo: bar'})).json()
    parsed = yaml.safe_load(out["yaml"])
    assert set(parsed) == {"rest_command", "sensor"}
    assert parsed["sensor"][0]["name"] == f"Frame the Immich {evil_name}"
    assert "\n" not in parsed["sensor"][0]["resource"]


@pytest.mark.asyncio
async def test_public_base_url_must_be_http_url(tmp_path: Path) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        for bad in ['http://x"\nfoo: bar', "javascript:alert(1)", "ftp://x"]:
            res = await c.put("/api/home-assistant/config", json={"public_base_url": bad})
            assert res.status_code == 422, bad
        ok = await c.put(
            "/api/home-assistant/config", json={"public_base_url": "https://frame.example.com/"}
        )
    assert ok.status_code == 200


# --- 5. input / resource limits ------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ids", [[f"a{i}" for i in range(100)], ["../albums"], ["a/b"], [""], ["x" * 200]]
)
async def test_queue_rejects_bad_asset_ids(tmp_path: Path, ids: list[str]) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        tv = await c.post(
            "/api/tvs", json={"name": "TV", "ip_address": "tv.local", "transport_type": "mock"}
        )
        res = await c.post(f"/api/tvs/{tv.json()['id']}/queue", json={"asset_ids": ids})
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_download_is_size_capped(monkeypatch) -> None:
    monkeypatch.setattr(immich_client, "MAX_DOWNLOAD_BYTES", 1000)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 5000)

    async with ImmichClient("http://i.local", "k", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ImmichClientError):
            await c.download_best_image({"id": "abc", "type": "IMAGE"})


@pytest.mark.asyncio
async def test_asset_id_is_path_escaped() -> None:
    raw: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        raw.append(request.url.raw_path)
        return httpx.Response(200, json={"id": "x"})

    async with ImmichClient("http://i.local", "k", transport=httpx.MockTransport(handler)) as c:
        await c.get_asset_details("x/../albums")
    assert raw == [b"/api/assets/x%2F..%2Falbums"]


# --- 6. secrets are not partially echoed ---------------------------------------------------


@pytest.mark.asyncio
async def test_secrets_are_fully_masked(tmp_path: Path) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        await c.put(
            "/api/settings",
            json={"immich_url": "http://i.local", "immich_api_key": "ABCDEFGHIJKLMN"},
        )
        await c.put(
            "/api/home-assistant/config",
            json={"ha_token": "TOKENabcdefTOKEN", "mqtt_password": "PASSWORDsecret1"},
        )
        s = (await c.get("/api/settings")).json()
        h = (await c.get("/api/home-assistant/config")).json()
    blob = str(s) + str(h)
    for fragment in ["ABCD", "KLMN", "TOKE", "OKEN", "PASS", "ret1"]:
        assert fragment not in blob
    assert s["has_api_key"] and h["has_ha_token"] and h["has_mqtt_password"]


# --- 7. saving a new target must not carry the stored secret along -------------------------


@pytest.mark.asyncio
async def test_changing_immich_url_requires_new_key(tmp_path: Path) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        await c.put(
            "/api/settings",
            json={"immich_url": "http://immich.local:2283", "immich_api_key": "stored-key-1"},
        )
        res = await c.put("/api/settings", json={"immich_url": "http://evil.test"})
        assert res.status_code == 400
        assert (await c.get("/api/settings")).json()["immich_url"] == "http://immich.local:2283"
        same = await c.put("/api/settings", json={"immich_url": "http://immich.local:2283/api"})
        assert same.status_code == 200
        moved = await c.put(
            "/api/settings", json={"immich_url": "http://new.local", "immich_api_key": "new-key-2"}
        )
        assert moved.status_code == 200


@pytest.mark.asyncio
async def test_changing_ha_targets_requires_new_secret(tmp_path: Path) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        url = "/api/home-assistant/config"
        await c.put(
            url,
            json={
                "ha_url": "http://ha.local:8123",
                "ha_token": "stored-ha-token-1",
                "mqtt_host": "mqtt.local",
                "mqtt_password": "stored-mqtt-pass",
            },
        )
        assert (await c.put(url, json={"ha_url": "http://evil.test"})).status_code == 400
        assert (await c.put(url, json={"mqtt_host": "evil.test"})).status_code == 400
        assert (await c.put(url, json={"mqtt_port": 9999})).status_code == 400
        assert (await c.put(url, json={"ha_url": "http://ha.local:8123/"})).status_code == 200
        same_broker = await c.put(url, json={"mqtt_host": "mqtt.local", "mqtt_port": 1883})
        assert same_broker.status_code == 200
        ok = await c.put(url, json={"ha_url": "http://ha2.local", "ha_token": "another-token-22"})
        assert ok.status_code == 200
        cfg = (await c.get(url)).json()
    assert cfg["ha_url"] == "http://ha2.local"
    assert cfg["mqtt_host"] == "mqtt.local"


# --- 8. DNS rebinding / cross-site request protection ---------------------------------------


@pytest.mark.asyncio
async def test_rebinding_host_is_rejected(tmp_path: Path) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        for host in ["evil.example.com", "frame.attacker.net:8095"]:
            assert (await c.get("/api/settings", headers={"host": host})).status_code == 403
        for host in ["localhost:8095", "192.168.1.5:8095", "[::1]:8095", "frame-the-immich:8080",
                     "nas.local", "test"]:
            assert (await c.get("/api/health", headers={"host": host})).status_code == 200, host


@pytest.mark.asyncio
async def test_public_base_url_host_is_trusted(tmp_path: Path) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        hdr = {"host": "frame.example.com"}
        assert (await c.get("/api/health", headers=hdr)).status_code == 403
        await c.put(
            "/api/home-assistant/config", json={"public_base_url": "https://frame.example.com"}
        )
        assert (await c.get("/api/health", headers=hdr)).status_code == 200


@pytest.mark.asyncio
async def test_cross_origin_writes_are_rejected(tmp_path: Path) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        body = {"jpeg_quality": 90}
        evil = await c.put("/api/settings", json=body, headers={"origin": "http://evil.test"})
        assert evil.status_code == 403
        same = await c.put("/api/settings", json=body, headers={"origin": "http://test"})
        assert same.status_code == 200
        # Reads and origin-less (curl / Home Assistant) writes keep working.
        read = await c.get("/api/settings", headers={"origin": "http://evil.test"})
        assert read.status_code == 200
        assert (await c.put("/api/settings", json=body)).status_code == 200


@pytest.mark.asyncio
async def test_non_json_bodies_are_rejected(tmp_path: Path) -> None:
    app = _app(tmp_path)
    async with app.router.lifespan_context(app), await _client(app) as c:
        res = await c.put(
            "/api/settings", content='{"jpeg_quality": 90}', headers={"content-type": "text/plain"}
        )
        assert res.status_code == 415
        empty = await c.post("/api/tvs/none/pause")
        assert empty.status_code == 404
