"""Browser integration using a disposable camera double with no physical devices."""

import asyncio
import secrets
from unittest.mock import patch

from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright, expect

from backend import pc_input
from backend.server import create_app
from tests.test_pc_input import jpeg
from tests.test_vision import Plane


class Virtual:
    def __init__(self, args):
        self.args = args
        self.sample = jpeg()

    async def open(self):
        pass

    async def read(self):
        await asyncio.sleep(0.15)
        return self.sample

    async def close(self):
        pass


async def run():
    with (
        patch.object(pc_input, "Video", Virtual),
        patch.object(pc_input, "devices", return_value=[("USB Test", 0)]),
        patch.object(pc_input, "executable", return_value="ffmpeg"),
    ):
        app = create_app(secrets.token_hex(6), vision=Plane())
        async with TestServer(app) as server, async_playwright() as p:
            browser = await p.chromium.launch(
                channel="msedge",
                headless=True,
                args=["--no-proxy-server", "--disable-gpu"],
            )
            try:
                page = await browser.new_page(viewport={"width": 1000, "height": 680})
                page.set_default_timeout(12000)
                failures = []
                page.on("pageerror", lambda e: failures.append(type(e).__name__))
                await page.goto(str(server.make_url("/?input=1")))
                modal = page.locator("#pcDialog")
                await modal.wait_for()
                await expect(page.locator("#pcDevice")).to_contain_text("USB Test")
                await page.locator('[data-kind="listen"]').click()
                await expect(page.locator("#pcAddress")).to_have_text(
                    "rtmp://127.0.0.1:1935/live"
                )
                await page.locator("#pcDismiss").click()
                await page.locator("#demo").click()
                await page.locator("#pcButton").click()
                await expect(page.locator("#pcClear")).to_have_text("清空模拟场景")
                page.once("dialog", lambda dialog: dialog.accept())
                await page.locator("#pcClear").click()
                await expect(page.locator("#pcStart")).to_be_enabled()
                await page.locator('[data-kind="pull"]').click()
                await page.locator("#pcUrl").fill("http://localhost/invalid")
                await page.locator("#pcStart").click()
                await expect(page.locator("#pcNote")).to_contain_text("请检查")
                await page.locator('[data-kind="usb"]').click()
                await page.locator("#pcStart").click()
                await page.wait_for_function(
                    "document.querySelector('#pcPicture').naturalWidth===256"
                )
                await expect(page.locator("#pcPhase")).to_contain_text("采集中")
                assert await modal.evaluate(
                    "(el)=>el.scrollWidth<=el.clientWidth && el.scrollHeight<=el.clientHeight"
                )
                await page.locator("#pcPause").click()
                await expect(page.locator("#pcPause")).to_have_text("继续建模")
                await page.locator("#pcDismiss").click()
                await page.locator("#pcButton").click()
                await page.locator("#pcPause").click()
                await expect(page.locator("#pcPause")).to_have_text("暂停")
                await expect(page.locator("#save")).to_be_enabled()
                await page.locator("#pcStop").click()
                await expect(page.locator("#pcClear")).to_be_visible()
                await expect(page.locator("#pcPicture")).not_to_be_visible()
                page.once("dialog", lambda dialog: dialog.dismiss())
                await page.locator("#pcClear").click()
                await expect(page.locator("#pcClear")).to_be_visible()
                page.once("dialog", lambda dialog: dialog.accept())
                await page.locator("#pcClear").click()
                await expect(page.locator("#pcStart")).to_be_visible()
                await page.set_viewport_size({"width": 390, "height": 844})
                await page.locator('[data-kind="listen"]').click()
                assert await modal.evaluate("(el)=>el.scrollWidth<=el.clientWidth")
                assert not failures, failures
                print(
                    "PC input panel OK: local entry, source selection, URL rejection, preview, pause, resume, stop and explicit clear"
                )
            finally:
                await browser.close()


if __name__ == "__main__":
    asyncio.run(run())
