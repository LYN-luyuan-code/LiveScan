"""Local browser check of the pairing UI, QR code and LAN APK download."""

import argparse
import asyncio
import hashlib
import json
import secrets
import socket
import urllib.request
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import zxingcpp
from PIL import Image
from playwright.sync_api import sync_playwright


def check(key, port):
    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="msedge", headless=True, args=["--no-proxy-server"]
        )
        page = browser.new_page(viewport={"width": 996, "height": 680})
        page.goto(f"http://127.0.0.1:{port}/")
        page.wait_for_function(
            "document.querySelector('#scene').naturalWidth===960", timeout=8000
        )
        page.reload()
        page.wait_for_function(
            "location.hash==='' && document.querySelector('#scene').naturalWidth===960",
            timeout=8000,
        )
        page.click("#pair")
        qr = page.locator("#qr img")
        qr.wait_for(timeout=5000)
        result = zxingcpp.read_barcode(Image.open(BytesIO(qr.screenshot())))
        assert result and page.locator("#code").inner_text() == key
        assert page.locator("#pairing").evaluate(
            "(d) => d.scrollHeight <= d.clientHeight"
        )
        addr = (
            page.locator("#address").inner_text()
            + ":"
            + page.locator("#port").inner_text()
        )
        url = urlparse(result.text)
        assert url.netloc == addr and url.path == "/api/apk" and key not in result.text
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(result.text, timeout=8) as r:
            assert (
                r.headers.get_content_type()
                == "application/vnd.android.package-archive"
            )
            apk = r.read()
        assert apk == Path("builds/LiveScan.apk").read_bytes()
        print("QR and APK OK", addr, len(apk), hashlib.sha256(apk).hexdigest())
        page.click("#healthMode")
        page.get_by_text("扫码仅测试手机与电脑是否互通").wait_for(timeout=5000)
        health = zxingcpp.read_barcode(Image.open(BytesIO(qr.screenshot())))
        assert health and health.text == f"http://{addr}/health"
        with opener.open(health.text, timeout=5) as resp:
            assert b'"ok": true' in resp.read()
        print("Diagnostic QR OK")
        page.keyboard.press("Escape")
        status_url = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/status", headers={"X-Scan-Key": key}
        )
        with opener.open(status_url, timeout=5) as res:
            source = json.load(res)["source"]
        if source == "demo" and page.locator("#save").is_enabled():
            with page.expect_download() as transfer:
                page.click("#save")
            assert transfer.value.path().read_bytes().startswith(b"ply\n")
            print("PLY download OK")
        remote = browser.new_page(viewport={"width": 390, "height": 844})
        remote.goto("http://" + addr + "/")
        remote.locator("#key").wait_for(state="visible", timeout=5000)
        remote.locator("#key").fill("invalidCode")
        remote.locator("#login button").click()
        remote.get_by_text("配对码不正确，请重新输入").wait_for(timeout=4000)
        remote.locator("#key").fill(key)
        remote.locator("#login button").click()
        remote.wait_for_function(
            "document.querySelector('#scene').naturalWidth===960", timeout=6000
        )
        remote.reload()
        remote.wait_for_function(
            "document.querySelector('#scene').naturalWidth===960", timeout=6000
        )
        print("Login and reload OK")
        browser.close()


async def isolated():
    """Two loopback origins exercise local and remote pairing without a LAN."""
    from aiohttp import web

    from backend.server import create_app

    key = secrets.token_hex(5)
    with socket.socket() as local:
        local.bind(("127.0.0.1", 0))
        port = local.getsockname()[1]
        runner = web.AppRunner(
            create_app(key, lan=f"127.0.0.2:{port}"), access_log=None
        )
        await runner.setup()
        try:
            await web.SockSite(runner, local).start()
            await web.TCPSite(runner, "127.0.0.2", port).start()
            await asyncio.to_thread(check, key, port)
        finally:
            await runner.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--isolated", action="store_true")
    if parser.parse_args().isolated:
        asyncio.run(isolated())
    else:
        check(Path(".scan-key").read_text().strip(), 8765)
