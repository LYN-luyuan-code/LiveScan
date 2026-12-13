"""Optional Depth Anything v2 S inference. Never invent a metric scale for monocular RGB."""

import ctypes
import hashlib
import logging
import os
import sys
import time
import urllib.request
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image

MODEL = Path(__file__).resolve().parents[1] / "models" / "depth.onnx"
SHA = "afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c"
HALF = MODEL.with_name("depth-fp16.onnx")
HALF_SHA = "fd17ffcc890877559e70c5737af8897daf4f5710866208e72750c320094cad49"
URL = "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/4472b7362082ad9968fee890ca0f1e5aca36b93d/onnx/model.onnx"
DLLS = []


def verified(path, checksum=SHA):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == checksum


def prepare_fp16():
    """One-time conversion of the verified local network. Never fetch new weights."""
    if not verified(MODEL):
        raise ValueError("Invalid original model checksum")
    if HALF.is_file() and verified(HALF, HALF_SHA):
        return
    import onnx
    from onnxruntime.transformers.float16 import convert_float_to_float16

    model = convert_float_to_float16(onnx.load(str(MODEL)), keep_io_types=True)
    payload = model.SerializeToString()
    if hashlib.sha256(payload).hexdigest() != HALF_SHA:
        raise ValueError("Unexpected FP16 graph, keeping original model")
    tmp = HALF.with_suffix(".partial.onnx")
    tmp.write_bytes(payload)
    tmp.replace(HALF)


def fetch():
    MODEL.parent.mkdir(exist_ok=True)
    if MODEL.exists() and verified(MODEL):
        return
    tmp = MODEL.with_suffix(".part")
    urllib.request.urlretrieve(URL, tmp)
    if not verified(tmp):
        raise ValueError("Invalid model checksum")
    tmp.replace(MODEL)


def cuda_capability():
    """Query CUDA logical device 0, the same ordinal used by ORT (including visibility masks)."""
    try:
        runtime = ctypes.CDLL(
            "cudart64_12.dll" if os.name == "nt" else "libcudart.so.12"
        )
        query = runtime.cudaDeviceGetAttribute
        query.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int]
        query.restype = ctypes.c_int
        major, minor = ctypes.c_int(), ctypes.c_int()
        # cudaDevAttrComputeCapabilityMajor / Minor in CUDA 12 runtime_api.
        if (
            query(ctypes.byref(major), 75, 0) == 0
            and query(ctypes.byref(minor), 76, 0) == 0
        ):
            return major.value, minor.value
    except (OSError, AttributeError):
        pass
    return None


def prefer_half(capability):
    # Pascal GP104/GP102 has low FP16 throughput. Unknown devices stay conservative.
    return (
        capability is not None
        and capability >= (7, 5)
        and os.getenv("RGSCAN_FP32") != "1"
    )


class Depth:
    def __init__(self, cuda=True):
        if not verified(MODEL):
            raise ValueError("Invalid model checksum")
        if cuda and os.name == "nt":
            for path in (Path(sys.prefix) / "Lib/site-packages/nvidia").glob("*/bin"):
                DLLS.append(os.add_dll_directory(str(path)))
        import onnxruntime as ort

        if cuda:
            ort.preload_dlls(directory="")
        self.provider = "CUDAExecutionProvider" if cuda else "CPUExecutionProvider"
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        opts.intra_op_num_threads = 3
        self.capability = cuda_capability() if cuda else None
        if cuda and prefer_half(self.capability) and HALF.is_file():
            try:
                if verified(HALF, HALF_SHA):
                    self._initialize(ort, opts, HALF, "FP16")
                    return
            except Exception as exc:  # noqa: BLE001 - ORT backends raise distinct native exceptions
                self.session = None
                logging.getLogger(__name__).warning(
                    "FP16 self-test failed (%s), retrying CUDA FP32", type(exc).__name__
                )
        self._initialize(ort, opts, MODEL, "FP32")

    def _initialize(self, ort, opts, path, precision):
        from .demo import packet
        from .protocol import decode

        self.session = ort.InferenceSession(str(path), opts, providers=[self.provider])
        self.session.disable_fallback()
        if self.session.get_providers()[0] != self.provider:
            raise RuntimeError("Requested provider not available: " + self.provider)
        # Some kernels load only on the first run. Reject driver/kernel failures,
        # silent CPU fallback and degenerate output before accepting any scans.
        out = self.infer(decode(packet(raw=True))[1].rgb)
        if (
            out.ndim != 2
            or not out.size
            or not np.isfinite(out).all()
            or np.ptp(out) <= 0
        ):
            raise RuntimeError("Invalid depth self-test result")
        self.precision = precision

    def infer(self, rgb):
        h, w = rgb.shape[:2]
        size = tuple(max(14, round(i * 28 / max(h, w)) * 14) for i in (w, h))
        image = Image.fromarray(rgb).resize(size, Image.Resampling.BICUBIC)
        data = np.asarray(image, dtype=np.float32) / 255.0
        data = (data - np.array([0.485, 0.456, 0.406], "f")) / np.array(
            [0.229, 0.224, 0.225], "f"
        )
        feeds = {"pixel_values": np.ascontiguousarray(data.transpose(2, 0, 1)[None])}
        return self.session.run(None, feeds)[0][0]

    def fill(self, f):
        if f.depth is None or f.confidence is None:
            return f, 0
        reliable = (f.depth >= 300) & (f.depth <= 6500) & (f.confidence >= 160)
        if (
            reliable.sum() < 150
            or np.count_nonzero(f.depth == 0) < max(100, f.depth.size * 0.03)
            or min(f.rgb.shape[:2]) < 32
        ):
            return f, 0
        pred = self.infer(f.rgb)
        h, w = f.rgb.shape[:2]
        rx, ry, px, py = f.kr
        fx, fy, cx, cy = f.kd
        j, i = np.indices(f.depth.shape, dtype="f")
        u = np.rint(((i - cx) * rx / fx + px + 0.5) * pred.shape[1] / w - 0.5).astype(
            int
        )
        v = np.rint(((j - cy) * ry / fy + py + 0.5) * pred.shape[0] / h - 0.5).astype(
            int
        )
        inside = (u >= 0) & (u < pred.shape[1]) & (v >= 0) & (v < pred.shape[0])
        aligned = pred[v.clip(0, pred.shape[0] - 1), u.clip(0, pred.shape[1] - 1)]
        return fill_metric(f, aligned, reliable & inside, inside)


def fill_metric(f, aligned, valid, inside):
    # Fit inverse metres to observed reliable raw measurements and reject inconsistent frames.
    x = aligned[valid].astype(np.float64, copy=False)
    y = 1000.0 / f.depth[valid]
    if len(x) < 150 or np.std(x) < 1e-4 or not np.isfinite(x).all():
        return f, 0
    # The fit is a straight line. Centred 64-bit sums avoid allocating and
    # decomposing three full least-squares matrices for every depth frame.
    xx, yy = x, y
    for _ in range(3):
        center = xx.mean()
        dx = xx - center
        denom = np.einsum("i,i->", dx, dx)
        if denom <= 1e-12:
            return f, 0
        a = np.einsum("i,i->", dx, yy - yy.mean()) / denom
        b = yy.mean() - a * center
        keep = np.abs((x * a + b) / y - 1) < 0.12
        if a <= 0 or not np.isfinite(a + b) or keep.mean() < 0.65:
            return f, 0
        if np.all(keep):
            if len(xx) == len(x):
                break
            xx, yy = x, y
        else:
            xx, yy = x[keep], y[keep]
    inv = aligned * a + b
    ok = (
        inside
        & (inv > max(0.15, y.min()))
        & (inv < min(3.34, y.max()))
        & (f.depth == 0)
    )
    # Only bridge small holes near consistent raw measurements.
    safe = np.zeros_like(ok)
    source = np.where(valid, 1000.0 / np.maximum(1, f.depth), -1)
    padded = np.pad(source, 2, constant_values=-1)
    h, w = ok.shape
    for j, i in ((0, 2), (4, 2), (2, 0), (2, 4), (1, 1), (3, 3), (1, 3), (3, 1)):
        safe |= np.abs(padded[j : j + h, i : i + w] - inv) < 0.08 * inv
    ok &= safe
    d = f.depth.copy()
    c = f.confidence.copy()
    d[ok] = np.rint(1000.0 / inv[ok]).astype("<u2")
    c[ok] = 96
    return replace(f, depth=d, confidence=c), int(ok.sum())


if __name__ == "__main__":
    from .demo import packet
    from .protocol import decode

    fetch()
    if "--prepare-fp16" in sys.argv:
        try:
            prepare_fp16()
        except Exception:
            logging.getLogger(__name__).exception("Optional FP16 conversion failed")
    engine = Depth("--cpu" not in sys.argv)
    frame = decode(packet(raw=True))[1]
    start = time.perf_counter()
    for _ in range(10):
        out = engine.infer(frame.rgb)
    assert np.isfinite(out).all() and np.std(out) > 0
    print(
        engine.provider,
        "compute_capability",
        engine.capability,
        engine.precision,
        out.shape,
        "mean_ms",
        round((time.perf_counter() - start) * 100, 2),
        "range",
        float(out.min()),
        float(out.max()),
    )
