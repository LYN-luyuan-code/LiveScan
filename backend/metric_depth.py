"""Metric3D V2 small with focal-length de-canonicalization for RGS3."""

import tempfile
import urllib.request
from pathlib import Path
from shutil import copyfileobj

import cv2
import numpy as np

from .depth import MODEL, verified

WEIGHTS = MODEL.with_name("metric3d-small-fp16.onnx")
URL = "https://huggingface.co/onnx-community/metric3d-vit-small/resolve/ee63b95d92d2f629b3e019e88f57eea7c1e97d4b/onnx/model_fp16.onnx"
SHA256 = "4afcc0893dbb3c0c63e270f8bb24bfa63ccf2dc68ab9c0c3601fdae4f0aafd9b"
EDGES = {"fast": 336, "balanced": 448, "high": 504, "ultra": 560}


def fetch():
    if WEIGHTS.is_file() and verified(WEIGHTS, SHA256):
        return
    WEIGHTS.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=WEIGHTS.parent, suffix=".part", delete=False
    ) as handle:
        temporary = Path(handle.name)
    try:
        with (
            urllib.request.urlopen(URL, timeout=30) as response,
            temporary.open("wb") as target,
        ):
            copyfileobj(response, target)
        if not verified(temporary, SHA256):
            raise ValueError("Metric3D model checksum mismatch")
        temporary.replace(WEIGHTS)
    finally:
        temporary.unlink(missing_ok=True)


def focal_scale(intrinsics, shape, size):
    """Canonical focal length is 1000 pixels at the model input resolution."""
    height, width = shape
    target_width, target_height = size
    fx, fy = intrinsics[:2]
    return float((fx * target_width / width + fy * target_height / height) / 2000)


class MetricDepth:
    def __init__(self, options):
        import onnxruntime as ort

        if not WEIGHTS.is_file() or not verified(WEIGHTS, SHA256):
            raise ValueError("Verified Metric3D weights unavailable")
        self.session = ort.InferenceSession(
            str(WEIGHTS),
            options,
            providers=[
                ("CUDAExecutionProvider", {"cudnn_conv_use_max_workspace": "0"})
            ],
        )
        self.session.disable_fallback()
        if self.session.get_providers()[0] != "CUDAExecutionProvider":
            raise RuntimeError("Metric3D needs a CUDA FP16 provider")
        sample = np.random.default_rng(7).integers(
            0, 256, (320, 240, 3), dtype=np.uint8
        )
        if np.ptp(self.infer(sample, [255, 255], "balanced")) < 0.001:
            raise RuntimeError("Metric3D depth self-test failed")

    def infer(self, rgb, intrinsics, quality):
        h, w = rgb.shape[:2]
        edge = EDGES[quality] // 14
        size = tuple(14 * max(4, round(d * edge / max(h, w))) for d in (w, h))
        # Normalization is already inside this ONNX graph. Supply RGB [0,255].
        image = cv2.resize(rgb, size, interpolation=cv2.INTER_LINEAR)
        tensor = np.ascontiguousarray(image.transpose(2, 0, 1)[None], dtype=np.float16)
        depth = self.session.run(["predicted_depth"], {"pixel_values": tensor})[0][
            0
        ].astype("f")
        depth *= focal_scale(intrinsics, (h, w), size)
        if depth.ndim != 2 or not np.isfinite(depth).all() or depth.max() <= 0:
            raise ValueError("Invalid Metric3D prediction")
        return depth
