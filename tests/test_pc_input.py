"""PC capture wire, source exclusivity and local API, using isolated video frames."""

import asyncio
import io

import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from backend import pc_input
from backend.protocol import decode
from backend.server import create_app
from tests.test_vision import Plane, texture


def jpeg():
    out = io.BytesIO()
    Image.fromarray(texture()).save(out, format="JPEG", quality=90)
    return out.getvalue()


def test_pc_rgb_calibration():
    seq, f = decode(pc_input.packet(jpeg(), 9, 1234567, 90))
    assert seq == 9 and f.time == 1234567 and f.mode == "vision" and f.depth is None
    assert tuple(f.kr) == pytest.approx((128, 128, 127.5, 95.5))


def test_camera_list_and_input_validation(monkeypatch):
    monkeypatch.setattr(pc_input, "executable", lambda: "ffmpeg")
    names = pc_input.cameras(
        '[dshow @ 1] "UVC Capture" (video)\n[dshow @ 1] "Mic" (audio)\n[dshow @ 1] "UVC Capture" (video)'
    )
    assert names == [("UVC Capture", 0), ("UVC Capture", 1)]
    for bad in (
        "file:///tmp/file",
        "rtmp://8.8.8.8/live/test",
        "rtmp://user:pass@127.0.0.1/a/b",
        "http://localhost/s",
        "rtmp://localhost:99999/a/b",
        "rtmp://127.0.0.1",
        "rtmp://127.0.0.1/a/b\n",
    ):
        with pytest.raises(ValueError):
            pc_input.pull_url(bad)
    assert (
        pc_input.pull_url("rtmp://localhost:1935/live/demo")
        == "rtmp://127.0.0.1:1935/live/demo"
    )
    args = pc_input.command({"kind": "usb", "device": 1}, names, [])
    assert (
        "video=UVC Capture" in args
        and args[args.index("-video_device_number") + 1] == "1"
    )
    with pytest.raises(ValueError):
        pc_input.command(
            {"kind": "listen", "host": "0.0.0.0", "port": 1935}, [], ["127.0.0.1"]
        )


def test_local_control_and_no_cross_source_fusion(monkeypatch):
    async def run():
        frames = asyncio.Queue()

        class Source:
            def __init__(self, args):
                self.args = args

            async def open(self):
                pass

            async def read(self):
                return await frames.get()

            async def close(self):
                pass

        monkeypatch.setattr(pc_input, "Video", Source)
        monkeypatch.setattr(pc_input, "executable", lambda: "ffmpeg")
        monkeypatch.setattr(pc_input, "devices", lambda: [("camera", 0)])
        async with TestClient(
            TestServer(create_app("testing123", vision=Plane()))
        ) as client:
            url = "/api/pc-input"
            auth = {"X-Scan-Key": "testing123"}
            local = {
                **auth,
                "Origin": str(client.make_url("/")).rstrip("/"),
                "X-Workbench": "local",
            }

            async def post(action, code=200, **options):
                r = await client.post(
                    url, headers=local, json={"action": action, **options}
                )
                assert r.status == code, (r.status, await r.text())
                if code == 200 and action != "preview":
                    return await r.json()
                return await r.read()

            async def status():
                return await (await client.get("/api/status", headers=auth)).json()

            assert (await client.post(url, headers=auth, json={})).status == 403
            assert (
                await client.post(
                    url, headers={**local, "Origin": "http://example.org"}, json={}
                )
            ).status == 403
            assert (await post("devices"))["devices"] == ["camera"]
            ws = await client.ws_connect("/ws/scan?key=testing123")
            await ws.receive_json()
            await post("start", 409, kind="usb", device=0)
            await ws.close()
            await asyncio.sleep(0.03)
            assert (await client.post("/api/demo", headers=auth)).status == 200
            demo = (await status())["pc_input"]["id"]
            await post("start", 409, kind="usb", device=0)
            await post("clear", 409, id=demo, confirm=True)
            await post("clear", id=demo, confirm=True, demo=True)
            assert (await status())["source"] == "none"
            await post("start", 400, kind="usb", device=0, fov=False)
            result = await post("start", kind="usb", device=0)
            n = result["id"]
            await post("start", 409, kind="listen", host="127.0.0.1", port=1935)
            await post("stop", 409, id=n - 1)
            assert (await client.get("/ws/scan", headers=auth)).status == 409
            image = jpeg()

            async def feed(num):
                await frames.put(image)
                for _ in range(180):
                    if (await status())["frames"] >= num:
                        return
                    await asyncio.sleep(0.02)
                raise AssertionError(await status())

            for i in range(1, 5):
                await feed(i)
            info = await status()
            assert (
                info["source"] == "usb"
                and info["map_points"] > 0
                and info["frame_version"] == 3
            )
            assert await post("preview", id=n) == image
            await post("pause", id=n)
            await frames.put(image)
            await asyncio.sleep(0.06)
            paused = await status()
            assert paused["frames"] == 4 and paused["state"] == "paused"
            await post("resume", id=n)
            await feed(5)
            await post("stop", id=n)
            stopped = await status()
            assert stopped["map_points"] and stopped["state"] == "stopped"
            await post("start", 409, kind="usb", device=0)
            assert (await client.get("/ws/scan", headers=auth)).status == 409
            await post("clear", 409, id=n)
            await post("clear", id=n, confirm=True)
            assert (await status())["map_points"] == 0
            ws = await client.ws_connect("/ws/scan?key=testing123")
            await ws.receive_json()
            await ws.send_json({"type": "start"})
            await ws.receive_json()
            await ws.send_bytes(pc_input.packet(image, 1, 1000000, 65))
            assert (await ws.receive_json())["type"] == "ack"
            await ws.close()
            await asyncio.sleep(0.03)
            await post("start", 409, kind="usb", device=0)
            await post("clear", 409, id=n, confirm=True)
            assert (await status())["source"] == "phone"

    asyncio.run(run())
