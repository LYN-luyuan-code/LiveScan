"""Bounded local event codes for the native console. Never serialize log arguments."""

import hashlib
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

_sink = None
_CODES = {
    "boot",
    "cpu",
    "cuda",
    "demo_only",
    "features_error",
    "start_error",
    "dependency",
    "bind_error",
    "render_error",
    "input_error",
    "surface_error",
    "depth_error",
    "metric_error",
    "runtime_error",
    "warning",
    "error",
}


def event(code):
    if _sink is not None and code in _CODES:
        _sink.info("%d %d %s", time.time_ns() // 1000000, os.getpid(), code)


class Summary(logging.Handler):
    def emit(self, record):
        template = str(record.msg)
        for prefix, code in (
            ("Surface refinement failed", "surface_error"),
            ("Depth assistance failed", "depth_error"),
            ("Metric3D unavailable", "metric_error"),
            ("XFeat unavailable", "features_error"),
            ("Indoor ", "runtime_error"),
        ):
            if template.startswith(prefix):
                event(code)
                return
        event("error" if record.levelno >= logging.ERROR else "warning")


def enable():
    global _sink
    port = os.environ.get("RGSCAN_DESKTOP_EVENTS")
    if _sink is not None or not port or not port.isdecimal() or len(port) > 5:
        return
    directory = Path(__file__).resolve().parents[1] / "builds" / "logs"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            directory / f"service-{int(port)}.events",
            maxBytes=128 * 1024,
            backupCount=1,
            encoding="ascii",
        )
    except OSError:
        return
    _sink = logging.getLogger("desktop.events")
    _sink.setLevel(logging.INFO)
    _sink.propagate = False
    _sink.addHandler(handler)
    logging.getLogger().addHandler(Summary(logging.WARNING))
    previous = sys.excepthook

    def failed(kind, value, trace):
        if issubclass(kind, ImportError):
            event("dependency")
        elif issubclass(kind, OSError):
            event("bind_error")
        elif "opengl" in str(value).lower():
            event("render_error")
        else:
            event("start_error")
        previous(kind, value, trace)

    sys.excepthook = failed
    event("boot")


def installer(root):
    """Use the checked side-by-side APK only on a newly launched desktop service."""
    folder = root / "builds"
    if os.environ.get("RGSCAN_DESKTOP_EVENTS"):
        candidate = folder / "LiveScan-3.7" / "LiveScan.apk"
        try:
            checksum = candidate.with_suffix(".apk.sha256").read_text(encoding="ascii")
            expected = checksum.split()[0].lower()
            if hashlib.sha256(candidate.read_bytes()).hexdigest() == expected:
                return candidate
        except (OSError, ValueError, IndexError):
            pass
    return folder / "LiveScan.apk"
