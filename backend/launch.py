"""Local interactive Windows launcher."""

import argparse
import json
import sys
import threading
import time
import urllib.request
import webbrowser

from .server import ROOT, main


def open_running(port=8765):
    try:
        key = (ROOT / ".scan-key").read_text().strip()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/status", headers={"X-Scan-Key": key}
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
        entry = "?input=1" if port == 8766 and info.get("pc_controls") == 1 else ""
        if not info.get("pc_controls"):
            print("Earlier service detected. Run Start-Inputs.cmd to use port 8766.")
        webbrowser.open(f"http://127.0.0.1:{port}/{entry}")
        return True
    except (OSError, ValueError):
        return False


def wait_open(port):
    for _ in range(60):
        time.sleep(0.5)
        if open_running(port):
            break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--port", type=int, default=8765)
    args, _ = parser.parse_known_args()
    if open_running(args.port):
        sys.exit(0)
    threading.Thread(target=wait_open, args=(args.port,), daemon=True).start()
    sys.argv.extend(["--host", "0.0.0.0"])
    main()
