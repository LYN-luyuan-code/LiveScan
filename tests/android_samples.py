"""Validate Kotlin-generated packets against an isolated server and two JPEG clients."""

import asyncio
import struct
from pathlib import Path

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from backend.protocol import decode
from backend.server import create_app

from .test_system import picture


async def run():
    async with TestClient(TestServer(create_app("testing123"))) as c:
        a, b = [await c.ws_connect("/ws/view?key=testing123") for i in range(2)]
        await picture(a)
        await picture(b)
        ws = await c.ws_connect("/ws/scan?key=testing123")
        await ws.receive_json()
        await ws.send_json({"type": "start"})
        await ws.receive_json()
        for name in ("rgb", "depth", "raw"):
            data = Path(f"builds/android/sample-{name}.rgs1").read_bytes()
            seq, frame = decode(data)
            assert frame.mode == name
            await ws.send_bytes(data)
            ack = await ws.receive_json()
            print(ack)
            assert ack["seq"] == seq and ack["mode"] == name
            x, y = await asyncio.gather(picture(a), picture(b))
            assert np.array_equal(x, y)
            if name != "rgb":
                assert ack["points"] > 0 and x.std() > 10
        ply = await (await c.get("/api/model.ply?key=testing123")).read()
        assert f"element vertex {ack['points']}".encode() in ply[:500]
        await ws.send_json({"type": "reset"})
        assert (await ws.receive_json())["points"] == 0
        await asyncio.gather(picture(a), picture(b))
        await ws.send_json({"type": "start"})
        assert 2 in (await ws.receive_json())["frame_versions"]
        data = bytearray(Path("builds/android/sample-v2.rgs1").read_bytes())
        for i in range(3):
            if i:
                for offset in (8, 16, 24, 132):
                    stamp = struct.unpack_from("<Q", data, offset)[0]
                    struct.pack_into("<Q", data, offset, stamp + 100_000_000)
                struct.pack_into("<I", data, 4, 4 + i)
            if i == 2:
                # Move only the camera abruptly. A rejected frame must not alter the map.
                struct.pack_into("<f", data, 80, 5.0)
            await ws.send_bytes(data)
            info = await ws.receive_json()
            assert info["mode"] == "hybrid" and info["features"] == 48
            assert info["alignment"] == ("anchor", "features", "hold")[i]
            if i == 1:
                assert info["matches"] == 48
                saved = info["points"]
            x, y = await asyncio.gather(picture(a), picture(b))
            assert np.array_equal(x, y)
        assert (
            info["points"] == saved
            and info["rejected"] == 1
            and info["integrated"] == 2
        )
        await b.send_json(
            {"type": "view", "camera": "orbit", "yaw": 30, "pitch": 10, "zoom": 1.4}
        )
        assert np.mean(x != await picture(b)) > 0.1
        ply = await (await c.get("/api/model.ply?key=testing123")).read()
        assert f"element vertex {saved}".encode() in ply[:500]
        print("RGS2: 48 matches, camera jump rejected, two views and PLY OK")
        for sock in (a, b, ws):
            await sock.close()


if __name__ == "__main__":
    asyncio.run(run())
