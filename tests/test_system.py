import asyncio
import io
import struct

import numpy as np
import pytest
from aiohttp import WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from backend.demo import packet
from backend.fusion import Map, project
from backend.protocol import HEADER, decode
from backend.server import create_app


def alter(data, offset, fmt, *values):
    b = bytearray(data)
    struct.pack_into("<" + fmt, b, offset, *values)
    return bytes(b)


def test_protocol():
    data = packet(raw=True)
    seq, f = decode(data)
    assert HEADER.size == 124 and f.mode == "raw" and seq == 1
    assert f.confidence.shape == f.depth.shape == (192, 256)
    assert f.confidence.min() == 220 and f.rgb.shape == (192, 256, 3)
    assert np.array_equal(f.rotation, np.eye(3))
    for bad in (
        data[:60],
        data[:-1],
        data + b"!",
        b"RGS2" + data[4:],
        alter(data, 16, "Q", 2),
        alter(data, 24, "Q", 1),
        alter(data, 32, "I", 1 << 25),
        alter(data, 48, "f", np.nan),
        alter(data, 64, "f", 0),
        alter(data, 104, "f", 0),
        alter(data, 120, "I", 1),
    ):
        with pytest.raises(ValueError):
            decode(bad)


def test_pose_units_and_alignment():
    d = alter(packet(raw=True), 80, "7f", 1, 2, 3, 0, 2**-0.5, 0, 2**-0.5)
    _, f = decode(d)
    f.depth = np.array([[1000, 1000], [2000, 0]], dtype="<u2")
    f.confidence = np.array([[255, 0], [128, 255]], np.uint8)
    f.kd = np.array([2, 2, 0, 0], np.float32)
    f.kr = np.array([2, 2, 10, 4], np.float32)
    pts = project(f)
    assert len(pts) == 2
    np.testing.assert_allclose(pts[:, :3], [[0, 2, 3], [-1, 1, 3]], atol=1e-6)
    np.testing.assert_allclose(pts[1, 3:6], f.rgb[5, 10] / 255)
    m = Map(capacity=2)
    m.integrate(pts)
    m.integrate(pts)
    assert len(m.data) == 2 and m.data[:, 7].min() > 1
    m.integrate(pts + 1)
    assert len(m.data) == 2


def test_rgb_only():
    d = packet()
    n = HEADER.unpack_from(d)[-4]
    d = alter(d[: 124 + n], 24, "Q", 0)
    d = alter(d, 40, "2I", 0, 0)
    d = alter(d, 64, "4f", 0, 0, 0, 0)
    _, frame = decode(alter(d, 112, "3I", 0, 0, 0))
    assert frame.mode == "rgb" and not len(project(frame))


async def picture(ws):
    async with asyncio.timeout(5):
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                im = Image.open(io.BytesIO(msg.data))
                assert im.size == (960, 640)
                return np.array(im)


async def exercise():
    async with TestClient(TestServer(create_app("testing123"))) as c:
        assert (await c.get("/health")).status == 200
        assert (await c.get("/api/status")).status == 401
        path = "/api/local-pairing"
        local = {"Origin": f"http://127.0.0.1:{c.port}", "X-Workbench": "local"}
        assert (await c.post(path)).status == 403
        assert (
            await c.post(path, headers={**local, "Origin": "http://example.org"})
        ).status == 403
        assert (
            await c.post(
                path,
                headers={
                    **local,
                    "Host": "example.org",
                    "Origin": "http://example.org",
                },
            )
        ).status == 403
        allowed = await c.post(path, headers=local)
        assert allowed.headers["Cache-Control"] == "no-store"
        assert await allowed.json() == {"key": "testing123"}
        with pytest.raises(WSServerHandshakeError):
            await c.ws_connect("/ws/scan?key=bad")
        headers = {"X-Scan-Key": "testing123"}
        a = await c.ws_connect("/ws/view", headers=headers)
        b = await c.ws_connect("/ws/view?key=testing123")
        blank = await picture(a)
        await picture(b)
        s = await c.ws_connect("/ws/scan", headers=headers)
        assert (await s.receive_json())["viewers"] == 2
        with pytest.raises(WSServerHandshakeError) as exc:
            await c.ws_connect("/ws/scan", headers=headers)
        assert exc.value.status == 409
        assert (await c.post("/api/demo", headers=headers)).status == 409

        async def control(cmd, state):
            await s.send_json({"type": cmd})
            assert (await s.receive_json())["state"] == state

        await control("start", "scanning")
        d = packet(123, True)
        await s.send_bytes(d)
        ack = await s.receive_json()
        assert ack["seq"] == 123 and ack["points"] > 10000 and ack["mode"] == "raw"
        first = await picture(a)
        np.testing.assert_array_equal(first, await picture(b))
        assert np.mean(first != blank) > 0.08
        await a.send_json({"type": "view", "pitch": 8, "yaw": 35, "zoom": 1.1})
        assert np.mean(first != await picture(a)) > 0.05
        await s.send_bytes(d)
        assert (await s.receive_json())["type"] == "error"
        await control("pause", "paused")
        await s.send_bytes(packet())
        assert (await s.receive_json())["type"] == "error"
        await control("start", "scanning")
        await s.close()
        await asyncio.sleep(0.08)
        s = await c.ws_connect("/ws/scan", headers=headers)
        reconnect = await s.receive_json()
        assert reconnect["points"] == ack["points"] and reconnect["state"] == "paused"
        await control("start", "scanning")
        await s.send_bytes(packet(124))
        assert (await s.receive_json())["mode"] == "depth"
        await control("stop", "stopped")
        await control("reset", "idle")
        assert (await (await c.get("/api/status", headers=headers)).json())[
            "points"
        ] == 0
        for ws in (a, b, s):
            await ws.close()


def test_full_duplex():
    asyncio.run(exercise())
