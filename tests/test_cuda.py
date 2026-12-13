"""No NVIDIA hardware or external model needed for precision and failure tests."""

import asyncio
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from backend import depth
from backend.demo import packet
from backend.server import Studio


@pytest.mark.parametrize(
    "cc,half",
    [
        (None, False),
        ((6, 1), False),
        ((7, 5), True),
        ((8, 6), True),
        ((8, 9), True),
        ((12, 0), True),
    ],
)
def test_precision_policy(monkeypatch, cc, half):
    monkeypatch.delenv("RGSCAN_FP32", raising=False)
    assert depth.prefer_half(cc) is half
    monkeypatch.setenv("RGSCAN_FP32", "1")
    assert not depth.prefer_half(cc)


@pytest.mark.parametrize("failure", ["provider", "kernel", "nan", "flat", "both"])
def test_probe_retries_before_scanning(tmp_path, monkeypatch, failure):
    calls = []
    half = tmp_path / "half.onnx"
    half.touch()
    monkeypatch.setattr(depth, "HALF", half)
    monkeypatch.setattr(depth, "verified", lambda *args: True)
    monkeypatch.setattr(depth, "cuda_capability", lambda: (12, 0))
    monkeypatch.delenv("RGSCAN_FP32", raising=False)

    class Session:
        def __init__(self, path, opts, providers):
            calls.append(path)
            self.providers = providers

        def disable_fallback(self):
            pass

        def get_providers(self):
            if failure == "both" or (len(calls) == 1 and failure == "provider"):
                return ["CPUExecutionProvider"]
            return self.providers

        def run(self, outputs, feeds):
            if len(calls) == 1:
                if failure == "kernel":
                    raise RuntimeError("kernel unavailable")
                return [np.full((1, 2, 2), np.nan if failure == "nan" else 0)]
            return [np.arange(4).reshape(1, 2, 2)]

    ort = SimpleNamespace(
        preload_dlls=lambda **kw: None,
        SessionOptions=SimpleNamespace,
        InferenceSession=Session,
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    if failure == "both":
        with pytest.raises(RuntimeError, match="Requested provider"):
            depth.Depth()
    else:
        assert depth.Depth().precision == "FP32"
    assert calls == [str(half), str(depth.MODEL)]


def test_failed_assistance_keeps_sensor_map():
    class Broken:
        def fill(self, frame):
            raise RuntimeError("CUDA unavailable")

    async def run():
        studio = Studio("isolated", Broken())
        try:
            studio.source = "phone"
            last, ack = await studio.accept(packet(raw=True), 0)
            assert ack["points"] and studio.filled == 0 and not studio.info()["ai"]
            _, ack = await studio.accept(packet(2, raw=True), last)
            assert ack["integrated"] == 2
        finally:
            await studio.close()

    asyncio.run(run())
