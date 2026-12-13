import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(
        channel="msedge", headless=True, args=["--no-proxy-server"]
    )
    page = browser.new_page(viewport={"width": 1300, "height": 800})
    page.on("pageerror", lambda err: print(err))
    page.goto(
        "http://127.0.0.1:"
        + sys.argv[1]
        + "/#key="
        + Path(".scan-key").read_text().strip()
    )
    page.wait_for_function(
        "document.querySelector('img').naturalWidth===960", timeout=5000
    )
    page.click("#orbit")
    page.wait_for_timeout(400)
    before = page.locator("img").screenshot()
    page.mouse.move(400, 350)
    page.mouse.down()
    page.mouse.move(480, 385, steps=6)
    page.mouse.up()
    page.wait_for_timeout(500)
    assert page.locator("img").screenshot() != before
    print(page.locator("aside").inner_text())
    page.screenshot(path="builds/web.png")
    browser.close()
