"""Loopback H.264/FLV ingestion using FFmpeg, generated video and synthetic depth."""

import argparse
import asyncio
import socket

from aiohttp.test_utils import TestClient, TestServer

from backend.pc_input import SPAWN, executable
from backend.server import create_app
from tests.test_vision import Plane


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def publish(url):
    return await asyncio.create_subprocess_exec(
        executable(),
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-filter_threads",
        "1",
        "-re",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=12",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-tune",
        "zerolatency",
        "-threads",
        "1",
        "-g",
        "12",
        "-progress",
        "pipe:1",
        "-t",
        "32",
        "-flush_packets",
        "1",
        "-f",
        "flv",
        url,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **SPAWN,
    )


async def run(relay=None):
    port = relay or free_port()
    url = f"rtmp://127.0.0.1:{port}/live/scan"
    source = "pull" if relay else "listen"
    async with TestClient(
        TestServer(create_app("testing123", vision=Plane()))
    ) as client:
        headers = {
            "Origin": str(client.make_url("/")).rstrip("/"),
            "X-Workbench": "local",
            "X-Scan-Key": "testing123",
        }

        async def post(action, **kw):
            r = await client.post(
                "/api/pc-input", headers=headers, json={"action": action, **kw}
            )
            assert r.status == 200, (r.status, await r.text())
            return await r.json()

        async def status():
            return await (await client.get("/api/status", headers=headers)).json()

        proc = None
        try:
            if not relay:
                waiting = await post(
                    "start", kind="listen", host="127.0.0.1", port=port
                )
                await asyncio.sleep(0.4)
                assert (await status())["pc_input"]["phase"] == "waiting"
                await asyncio.wait_for(post("stop", id=waiting["id"]), timeout=5)
                assert (await status())["source"] == "none"
                # The next listener must be able to reuse the port immediately.
            if relay:
                proc = await publish(url)
                # Pull only after the relay has received the first keyframe.
                async with asyncio.timeout(12):
                    while True:
                        line = await proc.stdout.readline()
                        assert line, "publisher exited before sending frames"
                        if (
                            line.startswith(b"frame=")
                            and int(line.split(b"=")[1]) >= 28
                        ):
                            break
            ident = (
                await post(
                    "start",
                    kind=source,
                    host="127.0.0.1",
                    port=port,
                    url=url,
                    fps=6,
                    fov=68,
                )
            )["id"]
            if not relay:
                await asyncio.sleep(0.8)
                proc = await publish(url)
            for _ in range(180):
                info = await status()
                if info["frames"] >= 5 and info["map_points"] > 0:
                    break
                assert proc.returncode is None, (await proc.stderr.read())[:300]
                assert info["pc_input"]["phase"] != "error", info["pc_input"]
                await asyncio.sleep(0.1)
            assert info["source"] == "rtmp" and info["pc_input"]["size"] == [320, 240]
            assert info["frames"] >= 5 and info["map_points"] > 0
            await post("pause", id=ident)
            paused = await status()
            await asyncio.sleep(0.6)
            assert paused["frames"] == (await status())["frames"]
            await post("resume", id=ident)
            for _ in range(70):
                if (await status())["frames"] > paused["frames"]:
                    break
                await asyncio.sleep(0.1)
            await post("stop", id=ident)
            final = await status()
            assert final["state"] == "stopped" and final["frames"] > paused["frames"]
            ply = await client.get("/api/model.ply", headers=headers)
            assert ply.status == 200 and (await ply.read()).startswith(b"ply")
            print(
                source,
                "H264 320x240 frames",
                final["frames"],
                "points",
                final["map_points"],
                "pause/resume/stop/PLY OK",
            )
        finally:
            if proc is not None:
                if proc.returncode is None:
                    proc.kill()
                await proc.communicate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--relay-port",
        type=int,
        help="An isolated loopback RTMP relay for pull testing",
    )
    asyncio.run(run(parser.parse_args().relay_port))
