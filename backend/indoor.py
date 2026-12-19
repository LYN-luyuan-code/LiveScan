"""Depth Anything V2 small indoor. Outputs estimated optical depths, never sensor evidence."""

import logging
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

import cv2
import numpy as np

from .depth import DLLS, MODEL, cuda_capability, prefer_half, verified

URL = "https://huggingface.co/Rishabh12j/depth-anything-v2-metric-indoor-small-ONNX/resolve/9997d351b740748a0e9d6fa9ccd307a2d7553732/onnx/"
FULL = MODEL.with_name("indoor-model.onnx")
HALF = MODEL.with_name("indoor-model_fp16.onnx")
DIGEST = {
    FULL: "c030d091f7bc81d6ae984b932f69cef5a28d1056f6b3993a5cfbd28c298a7ed5",
    HALF: "1751b81d9546df5601ff3c78e3de99eaf143004d11c505b1b31f0db3d43c0ba7",
}


def fetch(path):
    if path.exists() and verified(path, DIGEST[path]):
        return
    path.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, suffix=".part", delete=False
    ) as fp:
        temp = Path(fp.name)
    try:
        urllib.request.urlretrieve(URL + path.name.removeprefix("indoor-"), temp)
        if not verified(temp, DIGEST[path]):
            raise ValueError("Invalid indoor model checksum")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class Indoor:
    def __init__(self, cuda=True):
        # Small RGB rasters do not benefit from spawning a worker per logical
        # core. Reserve CPU capacity for networking, fusion and JPEG encoding.
        cv2.setNumThreads(min(4, max(1, cv2.getNumThreads())))
        if cuda and os.name == "nt":
            for p in (Path(sys.prefix) / "Lib/site-packages/nvidia").glob("*/bin"):
                DLLS.append(os.add_dll_directory(str(p)))
        import onnxruntime as ort

        from .learned import load
        from .metric_depth import WEIGHTS, MetricDepth

        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        opts.intra_op_num_threads = 4
        configs = []
        self.metric = None
        self.model_name = "depth-anything-v2"
        if cuda and "CUDAExecutionProvider" in ort.get_available_providers():
            ort.preload_dlls(directory="")
            if prefer_half(cuda_capability()):
                if (
                    WEIGHTS.is_file()
                    and os.getenv("RGSCAN_DEPTH_MODEL") != "depth-anything"
                ):
                    try:
                        self.metric = MetricDepth(opts)
                        self.provider = "CUDAExecutionProvider"
                        self.precision = "FP16"
                        self.model_name = "metric3d-v2"
                        self.features = load(self.provider)
                        return
                    except Exception as exc:  # noqa: BLE001 - retain Depth Anything if startup fails
                        logging.getLogger(__name__).warning(
                            "Metric3D unavailable: %s", type(exc).__name__
                        )
                configs.append((HALF, "CUDAExecutionProvider"))
            configs.append((FULL, "CUDAExecutionProvider"))
        configs.append((FULL, "CPUExecutionProvider"))
        for path, provider in configs:
            if not path.is_file() or not verified(path, DIGEST[path]):
                continue
            try:
                self.provider = provider
                self.precision = "FP16" if path == HALF else "FP32"
                self.session = ort.InferenceSession(
                    str(path), opts, providers=[provider]
                )
                self.session.disable_fallback()
                if self.session.get_providers()[0] != provider:
                    raise RuntimeError("Provider unavailable")
                sample = np.random.default_rng(7).integers(
                    0, 256, (320, 240, 3), dtype=np.uint8
                )
                if np.ptp(self.infer(sample)) > 0.001:
                    self.features = load(self.provider)
                    return
            except Exception as exc:  # noqa: BLE001 - ORT raises provider-specific exceptions
                logging.getLogger(__name__).warning(
                    "Indoor %s failed: %s", provider, type(exc).__name__
                )
        raise RuntimeError("No verified indoor model. Run Start.cmd first.")

    def infer(self, rgb, *, quality="balanced"):
        if self.metric is not None:
            raise ValueError("RGB intrinsics are required for Metric3D")
        h, w = rgb.shape[:2]
        # The model uses 14-pixel patches. Increase actual inference detail
        # for fine presets instead of simply interpolating a small depth map.
        edge = (
            {"fast": 18, "balanced": 24, "high": 28, "ultra": 32}[quality]
            if self.provider == "CUDAExecutionProvider"
            else {"fast": 16, "balanced": 18, "high": 20, "ultra": 22}[quality]
        )
        size = tuple(14 * max(4, round(v * edge / max(h, w))) for v in (w, h))
        x = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA).astype("f")
        x = (x / 255.0 - np.array([0.485, 0.456, 0.406], "f")) / np.array(
            [0.229, 0.224, 0.225], "f"
        )
        z = self.session.run(
            None, {"pixel_values": np.ascontiguousarray(x.transpose(2, 0, 1)[None])}
        )[0][0]
        if z.shape != size[::-1] or not np.isfinite(z).all() or z.max() <= 0:
            raise ValueError("Invalid indoor prediction")
        return z

    def infer_calibrated(self, rgb, intrinsics, *, quality="balanced"):
        if self.metric is not None:
            return self.metric.infer(rgb, intrinsics, quality)
        return self.infer(rgb, quality=quality)


if __name__ == "__main__":
    from .learned import fetch as fetch_features
    from .metric_depth import fetch as fetch_metric

    fetch(FULL)
    if "--cuda" in sys.argv:
        fetch(HALF)
        if (
            prefer_half(cuda_capability())
            and os.getenv("RGSCAN_DEPTH_MODEL") != "depth-anything"
        ):
            try:
                fetch_metric()
            except (OSError, ValueError) as exc:
                logging.getLogger(__name__).warning(
                    "Metric3D download unavailable: %s", type(exc).__name__
                )
    try:
        fetch_features()
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning(
            "XFeat download unavailable: %s", type(exc).__name__
        )
    model = Indoor("--cuda" in sys.argv)
    print("RGB depth estimation", model.model_name, model.provider, model.precision)
    if "--cuda" in sys.argv and model.provider != "CUDAExecutionProvider":
        raise SystemExit("CUDA unavailable, use CPU mode")
