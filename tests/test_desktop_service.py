"""Desktop helper tests. Only mocks and a temporary loopback Python process."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from scripts import desktop_service as helper


@pytest.fixture
def process(tmp_path, monkeypatch):
    monkeypatch.setattr(helper, "ROOT", tmp_path)
    proc = SimpleNamespace(
        pid=101,
        name=lambda: "python.exe",
        info={"name": "python.exe"},
        cmdline=lambda: [
            "python.exe",
            "-m",
            "backend.server",
            "--port",
            "59999",
            "--ai",
        ],
        cwd=lambda: str(tmp_path),
        create_time=lambda: 12345.125,
        terminate=lambda: pytest.fail("Unexpected terminate"),
    )
    listener = SimpleNamespace(
        pid=proc.pid,
        status=helper.psutil.CONN_LISTEN,
        laddr=SimpleNamespace(ip="127.0.0.1", port=59999),
    )
    monkeypatch.setattr(helper.psutil, "net_connections", lambda kind: [listener])
    monkeypatch.setattr(helper.psutil, "process_iter", lambda *args: [proc])
    monkeypatch.setattr(helper.psutil, "Process", lambda pid: proc)
    return proc


def test_identity_and_warmup(process, monkeypatch):
    current = helper.probe(59999)
    assert current["kind"] == "owned" and current["ai"]
    assert current["identity"] == "101-12345125000"
    assert helper.start(59999, False) == current
    process.cmdline = lambda: ["python.exe", "-m", "backend.launch", "--port=59999"]
    assert helper.probe(59999)["kind"] == "owned"
    monkeypatch.setattr(helper.psutil, "net_connections", lambda kind: [])
    assert helper.start(59999, True)["kind"] == "starting"
    assert helper.probe(59998)["kind"] == "offline"


@pytest.mark.parametrize("case", ["directory", "port", "module", "interpreter"])
def test_never_control_another_program(case, process, tmp_path, monkeypatch):
    if case == "directory":
        process.cwd = lambda: str(tmp_path / "other")
    elif case == "port":
        process.cmdline = lambda: ["python.exe", "-m", "backend.server", "--port", "42"]
    elif case == "module":
        process.cmdline = lambda: ["python.exe", "demo.py", "-m", "backend.server"]
    else:
        process.name = lambda: "not-python.exe"
    monkeypatch.setattr(helper, "status", lambda *a: pytest.fail("Sent credentials"))
    assert helper.probe(59999)["kind"] == "foreign"
    assert helper.start(59999, True)["kind"] == "foreign"
    assert helper.stop(59999, helper.token(process), True)["kind"] == "error"


def test_start_uses_venv_and_detached_stdio(process, monkeypatch, tmp_path):
    monkeypatch.setattr(helper.psutil, "net_connections", lambda kind: [])
    monkeypatch.setattr(helper.psutil, "process_iter", lambda *args: [])
    assert helper.start(59999, True)["kind"] == "error"
    exe = tmp_path / ".venv/Scripts/python.exe"
    server = tmp_path / "backend/server.py"
    for file in (exe, server):
        file.parent.mkdir(parents=True)
        file.touch()

    def spawn(args, **options):
        assert args == [
            str(exe),
            "-m",
            "backend.server",
            "--host",
            "127.0.0.1",
            "--port",
            "59999",
            "--ai",
        ]
        assert options["cwd"] == tmp_path and options["close_fds"]
        for stream in ("stdin", "stdout", "stderr"):
            assert options[stream] == subprocess.DEVNULL
        if os.name == "nt":
            assert options["creationflags"] & subprocess.DETACHED_PROCESS
        return process

    monkeypatch.setattr(subprocess, "Popen", spawn)
    assert helper.start(59999, True)["kind"] == "starting"


def test_replaced_process_cancelled(process, monkeypatch):
    current = helper.probe(59999)
    monkeypatch.setattr(helper, "status", lambda *a: pytest.fail("Sent credentials"))
    process.create_time = lambda: 98765
    assert helper.stop(59999, current["identity"], True)["kind"] == "error"

    def change(*args):
        process.create_time = lambda: 99999
        return {"scanner": False, "state": "idle", "map_points": 0}

    monkeypatch.setattr(helper, "status", change)
    assert helper.stop(59999, helper.token(process), True)["kind"] == "error"


@pytest.mark.parametrize(
    "impact",
    [
        {"scanner": True},
        {"map_points": 1},
        {"state": "scanning"},
        {"source": "loading"},
        {"source": "usb", "state": "paused"},
        {"source": "rtmp", "state": "paused"},
    ],
)
def test_impact_needs_confirmation(process, monkeypatch, impact):
    state = {"scanner": False, "state": "idle", "map_points": 0, **impact}
    monkeypatch.setattr(helper, "status", lambda *args: state)
    assert helper.stop(59999, helper.token(process), False)["kind"] == "error"


def test_no_redirect_or_key_to_replaced_port(process, monkeypatch):
    def run(status):
        client = SimpleNamespace(
            request=lambda method, url: (
                None if url == "/health" else pytest.fail("unexpected request")
            ),
            getresponse=lambda: SimpleNamespace(
                status=status, read=lambda n: b'{"ok": true, "version":1}'
            ),
            sock=object(),
            close=lambda: None,
        )
        process.net_connections = lambda kind: []
        monkeypatch.setattr(
            helper.http.client, "HTTPConnection", lambda *a, **kw: client
        )
        assert helper.stop(59999, helper.token(process), True)["kind"] == "error"

    run(302)
    run(200)


FAKE = """
import http.server, json, os, sys, threading
from pathlib import Path
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def do_GET(self):
        if self.path == '/health':
            data = {'ok': True, 'version': 1}
        elif self.path == '/api/status' and self.headers.get('X-Scan-Key') == 'mockOnly123':
            data = {'type':'status', 'version':1, 'scanner':False, 'state':'paused', 'map_points':7}
        else:
            self.send_error(401)
            return
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
with http.server.ThreadingHTTPServer(('127.0.0.1', int(sys.argv[-1])), Handler) as app:
    timer = threading.Timer(20, app.shutdown)
    timer.daemon = True
    timer.start()
    Path('ready').write_text(str(os.getpid()))
    app.serve_forever()
"""


def test_cli_fake_loopback_only(tmp_path):
    # Include the actual module, port, cwd and identity checks. No project
    # credentials, production port, camera, shared geometry or GPU needed.
    script = tmp_path / "scripts" / "desktop_service.py"
    script.parent.mkdir()
    shutil.copyfile(helper.__file__, script)
    package = tmp_path / "backend"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "server.py").write_text(FAKE, encoding="utf8")
    key = tmp_path / ".scan-key"
    key.write_text("mockOnly123")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
        assert int(port) != helper.PORT

    def cli(*args, error=False):
        result = subprocess.run(
            [sys.executable, script, *args, "--port", port],
            cwd=tmp_path,
            check=False,
            capture_output=True,
            timeout=6,
        )
        assert result.returncode == int(error), result
        assert not result.stderr and b"mockOnly" not in result.stdout
        assert len(result.stdout.splitlines()) == 1
        return json.loads(result.stdout.decode("utf8"))

    child = subprocess.Popen(
        [sys.executable, "-m", "backend.server", "--port", port],
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        ready = tmp_path / "ready"
        until = time.monotonic() + 5
        while (
            not ready.exists() or not ready.stat().st_size
        ) and time.monotonic() < until:
            time.sleep(0.02)
        pid = int(ready.read_text())
        current = cli("probe")
        assert current["kind"] == "owned" and current["pid"] == pid
        assert cli("start") == current
        stop = ("stop", "--identity", current["identity"])
        assert cli(*stop, error=True)["kind"] == "error"
        key.write_text("mockOnlyWrong")
        assert cli(*stop, "--confirm-impact", error=True)["kind"] == "error"
        assert child.poll() is None
        key.write_text("mockOnly123")
        assert cli(*stop, "--confirm-impact")["kind"] == "stopped"
        child.wait(timeout=5)
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=5)
