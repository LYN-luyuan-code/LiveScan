"""Isolated browser + second viewer with an RGS2 synthetic scan. No production map."""

import asyncio
import json
from pathlib import Path

from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer
from playwright.async_api import async_playwright

from backend.server import create_app
from tests.test_tracking import fixture


async def run():
    async with (
        TestClient(TestServer(create_app("preview123"))) as client,
        async_playwright() as playwright,
    ):
        browser = await playwright.chromium.launch(
            channel="msedge", headless=True, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 1300, "height": 800})
        errors = []
        quality_requests = []

        def sent(payload):
            if isinstance(payload, str):
                command = json.loads(payload)
                if command.get("type") == "quality":
                    quality_requests.append(command)

        async def quality(current, selected):
            await page.wait_for_selector(
                f'#qualityPanel button[value="{selected}"][aria-pressed="true"]:enabled'
            )
            assert await page.locator("#qualityCurrent").inner_text() == current

        async def choose(preset):
            await page.locator(f'#qualityPanel button[value="{preset}"]').click()

        page.on("websocket", lambda socket: socket.on("framesent", sent))
        page.on("pageerror", lambda err: errors.append(str(err)))
        await page.goto(f"http://127.0.0.1:{client.port}/")
        page.set_default_timeout(6500)
        await page.wait_for_function(
            "document.querySelector('#scene').naturalWidth===960"
        )
        await quality("当前 均衡 · 8 mm", "balanced")
        await choose("balanced")
        assert not quality_requests
        await choose("high")
        await quality("当前 高清 · 5 mm", "high")
        assert "立即" in await page.locator("#qualityHint").inner_text()
        await page.evaluate("ws.close()")
        await page.wait_for_selector("#qualityPanel", state="hidden")
        await quality("当前 高清 · 5 mm", "high")
        assert quality_requests == [{"type": "quality", "preset": "high"}]
        await choose("balanced")
        await quality("当前 均衡 · 8 mm", "balanced")
        await page.locator("#demo").click()
        await page.wait_for_function("document.querySelector('#save').disabled===false")
        await page.wait_for_function(
            "document.querySelector('#source').textContent.includes('模拟数据')"
        )
        await page.screenshot(path="builds/web.png")
        scan = await client.ws_connect("/ws/scan?key=preview123")
        await scan.receive_json()
        await scan.send_json({"type": "start"})
        assert (await scan.receive_json())["points"] == 0
        for i in range(14):
            await scan.send_bytes(
                fixture(
                    i,
                    world_yaw=i,
                    drift_yaw=0.1 * i,
                    drift=(0.003 * i, 0.0, 0.0),
                    shift=(i - 11) * 0.063,
                )
            )
            ack = await scan.receive_json()
            assert ack["integrated"] == i + 1 and not ack["rejected"]
        await page.wait_for_function(
            "document.querySelector('#lock').textContent==='特征对齐'"
        )
        assert await page.locator("#capacity").get_attribute("max") == "2000000"
        viewer = await client.ws_connect("/ws/view?key=preview123")
        async for msg in viewer:
            if msg.type == WSMsgType.BINARY:
                Path("builds/Follow-preview.jpg").write_bytes(msg.data)
                break

        # The same map remains active while either viewer changes the next preset.
        await choose("ultra")
        await quality("当前 均衡 · 8 mm", "ultra")
        hint = await page.locator("#qualityHint").inner_text()
        assert "精细" in hint and "取消" in hint
        status = await (await client.get("/api/status?key=preview123")).json()
        assert status["map_points"] == ack["points"] and status["quality"] == "balanced"
        assert status["next_quality"] == "ultra"
        await page.locator("#liveMode").click()
        assert "精细" in await page.locator("#liveImpact").inner_text()
        await viewer.send_json({"type": "quality", "preset": "fast"})
        await quality("当前 均衡 · 8 mm", "fast")
        assert await page.locator("#liveConfirm").is_hidden()
        assert "流畅" in await page.locator("#qualityHint").inner_text()
        await choose("balanced")
        await quality("当前 均衡 · 8 mm", "balanced")
        status = await (await client.get("/api/status?key=preview123")).json()
        assert (
            status["next_quality"] == "balanced"
            and status["map_points"] == ack["points"]
        )

        async def payload():
            # Get only the displayed model image. The overlaid live counters change.
            return await page.locator("#scene").evaluate(
                """async img => {
                    await img.decode()
                    const canvas = document.createElement('canvas')
                    canvas.width = img.naturalWidth
                    canvas.height = img.naturalHeight
                    canvas.getContext('2d').drawImage(img,0,0)
                    return canvas.toDataURL()
                }"""
            )

        async def switch(name):
            old = await page.locator("#scene").get_attribute("src")
            await page.locator("#" + name).click()
            await page.wait_for_function(
                "old=>document.querySelector('#scene').src!==old && document.querySelector('#scene').complete",
                arg=old,
            )
            return await payload()

        follow = await payload()
        assert "拖动" in await page.locator("#gestures").inner_text()
        await page.mouse.move(380, 340)
        await page.mouse.down()
        await page.mouse.move(495, 410, steps=6)
        await page.mouse.up()
        await page.wait_for_timeout(320)
        dragged = await payload()
        assert dragged != follow
        assert await page.locator("#follow").get_attribute("aria-pressed") == "true"
        assert await page.locator("#region").is_disabled()
        assert await page.evaluate("yaw < 0 && pitch > 0 && camera==='follow'")
        assert await switch("orbit") != dragged
        assert await switch("follow") == dragged
        assert await switch("home") == follow
        free = await switch("orbit")
        assert free != follow
        await page.screenshot(path="builds/Free-test.png")
        await page.mouse.move(380, 340)
        await page.mouse.down(button="right")
        await page.mouse.move(465, 380, steps=6)
        await page.mouse.up(button="right")
        await page.wait_for_timeout(220)
        shifted = await payload()
        assert shifted != free
        assert await switch("follow") == follow
        assert await switch("orbit") == shifted
        await page.mouse.move(430, 370)
        await page.mouse.wheel(0, -250)
        await page.wait_for_timeout(240)
        assert await payload() != shifted
        assert await switch("home") == free
        await page.mouse.dblclick(510, 430)
        await page.wait_for_timeout(300)
        selected = await payload()
        assert selected != free
        assert await switch("home") == free
        await page.locator("#pick").click()
        await page.mouse.click(510, 430)
        await page.wait_for_timeout(300)
        assert await payload() == selected
        total = await page.locator("#count").inner_text()
        await page.locator("#region").select_option("0.5")
        await page.wait_for_function(
            "prev=>document.querySelector('#count').textContent!==prev && document.querySelector('#countLabel').textContent==='选区高斯'",
            arg=total,
        )
        await page.locator("#distance").select_option("3")
        await page.wait_for_timeout(350)
        status = await (await client.get("/api/status?key=preview123")).json()
        assert status["radius_m"] == 0.5 and status["far_m"] == 3
        assert 0 < status["points"] < status["map_points"] == ack["points"]
        assert await payload() != selected
        await page.screenshot(path="builds/Region-test.png")
        await page.locator("#region").select_option("0")
        await page.wait_for_function(
            "prev=>document.querySelector('#count').textContent===prev", arg=total
        )
        await page.locator("#distance").select_option("5")
        await page.wait_for_timeout(240)
        assert await payload() == selected
        assert await switch("home") == free
        await page.mouse.move(380, 340)
        await page.mouse.down()
        await page.mouse.move(510, 380, steps=6)
        await page.mouse.up()
        await page.wait_for_timeout(340)
        assert await payload() != free
        assert await switch("home") == free
        assert await switch("follow") == follow
        radius = page.locator("#liveRadius")
        assert await radius.input_value() == "5"
        assert await page.evaluate("radiusChoices({}).join(',')") == "1,1.5,2,3,5,8"
        await radius.select_option("16")
        await page.wait_for_function(
            "document.querySelector('#liveRadius').value==='16'"
        )
        await page.locator("#liveMode").click()
        await page.locator("#liveCancel").click()
        status = await (await client.get("/api/status?key=preview123")).json()
        assert not status["live_mode"] and status["points"] == ack["points"]
        await page.locator("#liveMode").click()
        await page.locator("#liveEnable").click()
        await page.wait_for_selector('#liveMode[aria-checked="true"]')
        status = await (await client.get("/api/status?key=preview123")).json()
        assert status["live_mode"] and status["points"] == 0
        assert status["live_radius_m"] == 16
        assert "走动" in await page.locator("#filterNote").inner_text()
        await radius.select_option("2")
        await page.locator("#liveCancel").click()
        assert await radius.input_value() == "16"
        await radius.select_option("3")
        await page.locator("#liveEnable").click()
        await page.wait_for_function(
            "document.querySelector('#liveRadius').value==='3'"
        )
        assert await page.locator("#capacity").get_attribute("max") == "320000"
        for i in range(14, 32):
            await scan.send_bytes(fixture(i, shift=0.16 + (i - 14) * 0.04))
            ack = await scan.receive_json()
            assert ack["integrated"] == i + 1
        await page.wait_for_function(
            """() => parseInt(document.querySelector('#expired').textContent)>0 &&
                      document.querySelector('#save').disabled===false"""
        )
        status = await (await client.get("/api/status?key=preview123")).json()
        assert status["expired"] and status["points"] == ack["points"]
        assert 0 < status["live_reach_m"] <= 3
        await page.wait_for_function(
            "document.querySelector('#radiusHint').textContent.includes('最远点')"
        )
        assert status["gpu_clean"] == status["gpu_filter"]
        assert await payload() != follow
        await page.screenshot(path="builds/Live-test.png")
        await viewer.send_json({"type": "live_radius", "radius_m": 12})
        await page.wait_for_function(
            "document.querySelector('#liveRadius').value==='12'"
        )
        await viewer.send_json({"type": "live", "enabled": False})
        await page.wait_for_selector('#liveMode[aria-checked="false"]')
        status = await (await client.get("/api/status?key=preview123")).json()
        assert status["points"] == ack["points"] and not status["expired"]
        await choose("high")
        await quality("当前 均衡 · 8 mm", "high")
        await scan.send_json({"type": "reset"})
        assert (await scan.receive_json())["points"] == 0
        await page.wait_for_function(
            "document.querySelector('#qualityCurrent').textContent==='当前 高清 · 5 mm'"
        )
        await quality("当前 高清 · 5 mm", "high")
        assert quality_requests == [
            {"type": "quality", "preset": preset}
            for preset in ("high", "balanced", "ultra", "balanced", "high")
        ]
        assert not errors, errors
        print(
            "Edge synthetic RGS2",
            ack["points"],
            "points, camera, modes, distance pruning, radius, quality, reconnect and two viewers OK",
        )
        await viewer.close()
        await scan.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(run())
