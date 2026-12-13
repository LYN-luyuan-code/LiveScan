"""Connection hints use only transient outcomes, never a key or peer identity."""

import asyncio
from types import SimpleNamespace

import pytest
from aiohttp import WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer

from backend.server import Pairing, create_app


def test_probe_expiry_and_local_exclusion():
    p = Pairing()
    req = SimpleNamespace(path="/health", remote="127.0.0.1", transport=None)
    p.observe(req, "health")
    assert p.status() == {"probe_s": None, "app_s": None, "event": "none"}
    req.remote = "192.168.0.2"
    req.transport = SimpleNamespace(get_extra_info=lambda _: ("192.168.0.2", 8765))
    p.observe(req, "health")
    assert p.status()["probe_s"] is None
    req.transport = None
    p.observe(req, "health")
    assert p.status()["probe_s"] == 0
    req.path = "/ws/scan"
    p.observe(req, "unauthorized")
    assert p.status()["event"] == "unauthorized"
    p.probe -= 121
    p.attempt -= 121
    assert p.status() == {"probe_s": None, "app_s": None, "event": "none"}


async def scenario():
    @web.middleware
    async def simulated_lan(request, handler):
        return await handler(request.clone(remote="192.168.0.2"))

    key = "pairtest"
    headers = {"X-Scan-Key": key}
    app = create_app(key)
    app.middlewares.insert(0, simulated_lan)
    async with TestClient(TestServer(app)) as c:

        async def link():
            return (await (await c.get("/api/desktop", headers=headers)).json())["link"]

        assert (await c.get("/api/desktop")).status == 401
        assert (await link())["event"] == "none"
        assert (await c.get("/health")).status == 200
        assert (await link())["probe_s"] == 0
        with pytest.raises(WSServerHandshakeError) as wrong:
            await c.ws_connect("/ws/scan", headers={"X-Scan-Key": "wrong-code"})
        assert wrong.value.status == 401
        assert (await link())["event"] == "unauthorized"
        scan = await c.ws_connect("/ws/scan", headers=headers)
        await scan.receive_json()
        assert (await link())["event"] == "online"
        with pytest.raises(WSServerHandshakeError) as busy:
            await c.ws_connect("/ws/scan", headers=headers)
        assert busy.value.status == 409 and (await link())["event"] == "busy"
        await scan.close()
        async with asyncio.timeout(2):
            while (await link())["event"] != "closed":
                await asyncio.sleep(0.01)


def test_lan_feedback(monkeypatch):
    # No live GPU, real service or user data required.
    monkeypatch.setattr(
        "backend.server.Renderer", lambda: SimpleNamespace(name="mock", gpu_order=False)
    )
    monkeypatch.setenv("RGSCAN_CPU_FILTER", "1")
    asyncio.run(scenario())
