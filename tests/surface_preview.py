"""Edge and simulated phone share an isolated RGS3 texture result."""

import asyncio

import cv2
import numpy as np
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer
from playwright.async_api import async_playwright

from backend.server import create_app
from tests.test_vision import Plane, rgb_packet, texture


async def main():
    async with (
        TestClient(TestServer(create_app("testing123", vision=Plane()))) as c,
        async_playwright() as pw,
    ):
        browser = await pw.chromium.launch(
            channel="msedge", headless=True, args=["--no-proxy-server"]
        )
        page = await browser.new_page()
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        await page.goto(f"http://127.0.0.1:{c.port}/")
        await page.wait_for_function(
            "document.querySelector('#scene').naturalWidth===960"
        )
        ws = await c.ws_connect("/ws/scan?key=testing123")
        await ws.receive_json()
        await ws.send_json({"type": "start"})
        await ws.receive_json()
        im = texture()
        for i in range(23):
            await ws.send_bytes(rgb_packet(i, np.roll(im, -4 * i, axis=1)))
            assert (await ws.receive_json())["type"] == "ack"
        await ws.send_json({"type": "stop"})
        assert (await ws.receive_json())["surface_state"] == "refining"
        await page.wait_for_selector("#saveMesh:visible", timeout=18000)
        await page.locator("#orbit").click()
        async with page.expect_download() as pending:
            await page.locator("#saveMesh").click()
        download = await pending.value
        assert download.suggested_filename.endswith(".glb")
        assert (await download.path()).read_bytes()[:4] == b"glTF"
        mobile = await c.ws_connect("/ws/view?key=testing123")
        ready = await mobile.receive_json()
        assert ready["surface_state"] == "ready"

        async def frame():
            while True:
                msg = await mobile.receive(timeout=4)
                if msg.type == WSMsgType.BINARY:
                    return cv2.imdecode(np.frombuffer(msg.data, "u1"), 1)
                assert msg.type == WSMsgType.TEXT

        follow = await frame()
        await mobile.send_json(
            {"type": "view", "camera": "orbit", "yaw": 0, "pitch": 0, "zoom": 1.4}
        )
        front = await frame()
        assert front.std() > 20 and follow.std() > 10
        await mobile.send_json(
            {"type": "view", "camera": "orbit", "yaw": 180, "pitch": 0, "zoom": 1.4}
        )
        back = await frame()
        assert back.std() < 12
        await ws.send_json({"type": "reset"})
        await ws.receive_json()
        await page.wait_for_selector("#saveMesh", state="hidden")
        assert not errors, errors
        print(
            "Isolated Edge GLB and phone JPEG, front/back, reset OK",
            ready["surface_triangles"],
        )
        await mobile.close()
        await ws.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
