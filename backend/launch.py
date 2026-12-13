"""Local interactive Windows launcher."""

import json
import sys
import threading
import time
import urllib.request
import webbrowser

from .server import ROOT, main


def open_running():
    try:
        key = (ROOT / ".scan-key").read_text().strip()
        req = urllib.request.Request(
            "http://127.0.0.1:8765/api/status", headers={"X-Scan-Key": key}
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=0.7) as f:
            info = json.load(f)
        if info.get("version") != 1 or info.get("type") != "status":
            return False
        print(
            "Service already running."
            if threading.current_thread() == threading.main_thread()
            else "Ready."
        )
        print("CUDA depth assistance:", info.get("ai", False))
        if "--ai" in sys.argv and not info.get("ai"):
            print("Stop the current server before switching to AI mode.")
        webbrowser.open("http://127.0.0.1:8765/")
        return True
    except (OSError, ValueError):
        return False


def wait_open():
    for _ in range(60):
        time.sleep(0.5)
        if open_running():
            break


if __name__ == "__main__" and not open_running():
    threading.Thread(target=wait_open, daemon=True).start()
    sys.argv.extend(["--host", "0.0.0.0"])
    main()
