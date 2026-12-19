"""Build and run the WPF smoke test against a disposable checkout and port."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "builds/desktop-test-artifacts"
RESULTS = ROOT / "builds/desktop-test-results"


def prepare(work, env):
    shutil.copytree(
        ROOT / "backend",
        work / "backend",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    for item in (
        "scripts/desktop_service.py",
        "scripts/desktop_tools.py",
        "frontend/app.js",
        "frontend/index.html",
        "frontend/style.css",
    ):
        target = work / item
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / item, target)
    (work / "builds").mkdir()
    # Exercise the production RGB-only startup using locally verified weights.
    # The temporary checkout never downloads or writes to the real map.
    model = ROOT / "models/indoor-model.onnx"
    if model.is_file():
        (work / "models").mkdir()
        shutil.copyfile(model, work / "models" / model.name)
    # Exercise the QR UI without binding a LAN interface or reusing a real APK.
    # Only the disposable copy advertises a test address on loopback.
    script = work / "backend/server.py"
    source = script.read_text(encoding="utf8")
    assert source.count("    lan = None") == 1
    script.write_text(
        source.replace("    lan = None", '    lan = f"127.0.0.1:{args.port}"'),
        encoding="utf8",
    )
    (work / "builds/LiveScan.apk").write_bytes(b"synthetic-test-only")
    # No camera or network input is opened by desktop tests. The real service still
    # receives JPEGs through its ordinary local capture API and RGB tracker.
    from tests.test_pc_input import jpeg

    (work / "builds/sample.jpg").write_bytes(jpeg())
    with (work / "backend/pc_input.py").open("a", encoding="utf8") as capture:
        capture.write("""
def devices():
    return [("Virtual USB", 0)]

def executable():
    return "isolated-fixture"

class Video:
    def __init__(self, args):
        self.waiting = "-listen" in args
        self.jpg = (ROOT / "builds/sample.jpg").read_bytes()
    async def open(self):
        pass
    async def read(self):
        await asyncio.sleep(30 if self.waiting else 0.25)
        return self.jpg
    async def close(self):
        pass
""")
    packages = ROOT / ".venv/Lib/site-packages"
    if not packages.is_dir():
        raise RuntimeError("Install project dependencies in .venv before testing")
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", ".venv"],
        cwd=work,
        env=env,
        check=True,
    )
    bridge = work / ".venv/Lib/site-packages/desktop-test.pth"
    bridge.write_text(f"{packages.resolve()}\n", encoding="utf-8")


def cleanup(work, port, env):
    # The test normally shuts down its server. If the runner times out during
    # startup, both a venv launcher and its Python child may still be alive.
    def helper(*args):
        result = subprocess.run(
            [
                work / ".venv/Scripts/python.exe",
                work / "scripts/desktop_service.py",
                *args,
                "--port",
                port,
            ],
            cwd=work,
            env=env,
            capture_output=True,
            timeout=15,
            check=False,
        )
        return json.loads(result.stdout)

    for _ in range(6):
        state = helper("probe")
        if state["kind"] in ("offline", "foreign"):
            return
        if state["kind"] not in ("owned", "starting"):
            raise RuntimeError("Failed to identify the disposable service")
        if state["kind"] == "owned":
            stopped = helper(
                "stop", "--identity", state["identity"], "--confirm-impact"
            )
            if stopped["kind"] == "stopped":
                continue
        # The managed stop requires a healthy service. A failed or incomplete
        # launch can only be reaped after independently matching the full args.
        try:
            process = psutil.Process(state["pid"])
            args = process.cmdline()[1:]
            expected = ["-m", "backend.server", "--host", "127.0.0.1", "--port", port]
            if (
                f"{process.pid}-{round(process.create_time() * 1e6)}"
                == state["identity"]
                and Path(process.cwd()).resolve() == work
                and args in (expected, [*expected, "--ai"])
            ):
                process.terminate()
                process.wait(timeout=5)
        except psutil.NoSuchProcess:
            pass
        time.sleep(0.15)
    raise RuntimeError("Could not verify shutdown of the isolated desktop test")


def main():
    subprocess.run(
        [
            "dotnet",
            "build",
            "tests/desktop/DesktopSmoke.csproj",
            "--artifacts-path",
            ARTIFACTS,
            "-c",
            "Release",
        ],
        cwd=ROOT,
        check=True,
    )
    runner = ARTIFACTS / "bin/DesktopSmoke/release/DesktopSmoke.dll"
    RESULTS.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "RGSCAN_NATIVE_PATH"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(prefix="rgs-desktop-") as directory:
        work = Path(directory).resolve()
        prepare(work, env)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            if port < 1024 or port in (8765, 8766):
                raise RuntimeError("Refusing to run on a reserved port")
        try:
            subprocess.run(
                ["dotnet", runner, work, str(port), RESULTS],
                cwd=work,
                env=env,
                timeout=165,
                check=True,
            )
        finally:
            cleanup(work, str(port), env)


if __name__ == "__main__":
    main()
