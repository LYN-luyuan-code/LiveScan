"""Offline checks of native GUI setup, versioned installers and private event logs."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import desktop_events
from scripts import desktop_tools


def test_events_never_format_private_values(tmp_path):
    source = Path(desktop_events.__file__)
    folder = tmp_path / "backend"
    folder.mkdir()
    shutil.copyfile(source, folder / source.name)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """import logging
from backend import desktop_events as events
events.enable()
events.event('rtmp://private/secret')
logging.warning("XFeat unavailable: %s", "PRIVATE_SCAN_KEY")
logging.error("rtmp://192.168.1.1/private/path")
""",
        ],
        cwd=tmp_path,
        env={**os.environ, "RGSCAN_DESKTOP_EVENTS": "54321", "PYTHONPATH": ""},
        capture_output=True,
        check=True,
        timeout=10,
    )
    assert not result.stdout and not result.stderr
    raw = (tmp_path / "builds/logs/service-54321.events").read_text()
    rows = [line.split() for line in raw.splitlines()]
    assert [row[-1] for row in rows] == ["boot", "features_error", "error"]
    assert all(len(row) == 3 and row[0].isdigit() and row[1].isdigit() for row in rows)
    assert "PRIVATE" not in raw and "rtmp" not in raw


def test_side_by_side_apk_is_verified_and_opt_in(tmp_path, monkeypatch):
    current = tmp_path / "builds/LiveScan.apk"
    versioned = tmp_path / "builds/LiveScan-3.7/LiveScan.apk"
    versioned.parent.mkdir(parents=True)
    current.write_bytes(b"current")
    versioned.write_bytes(b"new")
    monkeypatch.setenv("RGSCAN_DESKTOP_EVENTS", "8766")
    assert desktop_events.installer(tmp_path) == current
    versioned.with_suffix(".apk.sha256").write_text(hashlib.sha256(b"new").hexdigest())
    assert desktop_events.installer(tmp_path) == versioned
    monkeypatch.delenv("RGSCAN_DESKTOP_EVENTS")
    assert desktop_events.installer(tmp_path) == current
    assert current.read_bytes() == b"current"


@pytest.mark.skipif(
    os.name != "nt", reason="Desktop setup uses the Windows service lock"
)
@pytest.mark.parametrize("task", ["base", "cuda"])
def test_install_never_modifies_running_environment(tmp_path, monkeypatch, task):
    monkeypatch.setattr(desktop_tools, "ROOT", tmp_path)
    monkeypatch.setattr(desktop_tools, "PYTHON", Path(sys.executable))

    def blocked(*args, **kwargs):
        assert args[0] == "-c" and "8766" in args[1]
        return "busy\n"

    monkeypatch.setattr(desktop_tools, "execute", blocked)
    assert desktop_tools.run(task) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows GUI")
@pytest.mark.parametrize("task", ["base", "cuda"])
def test_offline_setup_plan(tmp_path, monkeypatch, task):
    monkeypatch.setattr(desktop_tools, "ROOT", tmp_path)
    monkeypatch.setattr(desktop_tools, "PYTHON", Path(sys.executable))
    steps = []

    def simulate(*args, **kwargs):
        steps.append(args)
        return "onnxruntime==1.22.0\n" if "list" in args else ""

    monkeypatch.setattr(desktop_tools, "execute", simulate)
    assert desktop_tools.run(task) == 0
    assert steps[0][0] == "-c" and steps[-1][:2] == ("-m", "backend.indoor")
    if task == "cuda":
        download = next(i for i, cmd in enumerate(steps) if "download" in cmd)
        uninstall = next(i for i, cmd in enumerate(steps) if "uninstall" in cmd)
        assert download < uninstall
        assert steps[-1][-1] == "--cuda"
    else:
        assert not any("uninstall" in cmd for cmd in steps)


def test_process_output_is_sanitized(monkeypatch, capsys):
    def simulate(*args, **kwargs):
        return SimpleNamespace(
            returncode=1, stdout=b"ConnectionError rtmp://secret/PRIVATE_KEY"
        )

    monkeypatch.setattr(subprocess, "run", simulate)
    with pytest.raises(RuntimeError):
        desktop_tools.execute("-m", "backend.indoor")
    assert capsys.readouterr().out == "network\n"
