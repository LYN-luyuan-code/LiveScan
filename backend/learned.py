"""Optional XFeat local features for long-baseline visual localization."""

import logging
import os
import tempfile
import urllib.request

import cv2
import numpy as np

from .depth import MODEL, verified

MODEL_PATH = MODEL.with_name("xfeat-backbone.onnx")
URL = "https://raw.githubusercontent.com/Kazuhito00/XFeat-Image-Matching-ONNX-Sample/6eb24aad8997243881f275a5963acc5d19f7c332/onnx_model/xfeat_512x512.onnx"
SHA256 = "1fd5874d8503836452a2317cd90c93dabf599df77d35a24bf23cdcda8039fd29"


def fetch():
    if MODEL_PATH.is_file() and verified(MODEL_PATH, SHA256):
        return
    MODEL_PATH.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=MODEL_PATH.parent, suffix=".part", delete=False
    ) as f:
        from pathlib import Path

        temp = Path(f.name)
    try:
        urllib.request.urlretrieve(URL, temp)
        if not verified(temp, SHA256):
            raise ValueError("XFeat model checksum mismatch")
        temp.replace(MODEL_PATH)
    finally:
        temp.unlink(missing_ok=True)


class LearnedFeatures:
    def __init__(self, provider):
        import onnxruntime as ort

        if not MODEL_PATH.is_file() or not verified(MODEL_PATH, SHA256):
            raise ValueError("XFeat weights unavailable")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(str(MODEL_PATH), opts, providers=[provider])
        self.session.disable_fallback()
        self.provider = self.session.get_providers()[0]
        probe = np.random.default_rng(31).integers(0, 256, (384, 512), dtype="u1")
        self.extract(probe)

    def extract(self, gray):
        # Use the raw network heads, because a third-party sparse export can
        # bake incompatible pixel scaling into its dynamic-shape postprocess.
        # Letterbox at a fixed inference resolution; invert exactly once.
        h, w = gray.shape
        factor = 512 / max(h, w)
        nw, nh = max(1, round(w * factor)), max(1, round(h * factor))
        left, top = (512 - nw) // 2, (512 - nh) // 2
        resized = cv2.resize(gray, (nw, nh), interpolation=cv2.INTER_LINEAR)
        padded = cv2.copyMakeBorder(
            resized, top, 512 - nh - top, left, 512 - nw - left, cv2.BORDER_REPLICATE
        )
        tensor = np.repeat(padded[None, None], 3, axis=1).astype("f") / 255.0
        maps, logits, reliability = self.session.run(None, {"input": tensor})
        logits = logits[0]
        probs = np.exp(logits - logits.max(axis=0))
        probs /= probs.sum(axis=0)
        heat = (
            probs[:64]
            .transpose(1, 2, 0)
            .reshape(64, 64, 8, 8)
            .transpose(0, 2, 1, 3)
            .reshape(512, 512)
        )
        maxima = (heat >= cv2.dilate(heat, np.ones((5, 5), "u1"))) & (heat > 0.05)
        maxima[: top + 5] = False
        maxima[top + nh - 5 :] = False
        maxima[:, : left + 5] = False
        maxima[:, left + nw - 5 :] = False
        y, x = np.nonzero(maxima)
        if not len(x):
            return np.empty((0, 2), "f"), np.empty((0, 64), "f")
        px = ((x + 0.5) / 8 - 0.5).astype("f").reshape(-1, 1)
        py = ((y + 0.5) / 8 - 0.5).astype("f").reshape(-1, 1)
        scores = (
            heat[y, x] * cv2.remap(reliability[0, 0], px, py, cv2.INTER_LINEAR).ravel()
        )
        order = np.argsort(-scores, kind="stable")[:1200]
        points = np.column_stack(
            (
                (x[order] - left + 0.5) * w / nw - 0.5,
                (y[order] - top + 0.5) * h / nh - 0.5,
            )
        )
        descriptor_map = np.ascontiguousarray(maps[0].transpose(1, 2, 0))
        descriptor_map /= np.maximum(
            1e-6, np.linalg.norm(descriptor_map, axis=2, keepdims=True)
        )
        u = np.clip(px[order, 0], 0, 63)
        v = np.clip(py[order, 0], 0, 63)
        x0, y0 = np.floor(u).astype(int), np.floor(v).astype(int)
        x1, y1 = np.minimum(x0 + 1, 63), np.minimum(y0 + 1, 63)
        a, b = (u - x0).astype("f")[:, None], (v - y0).astype("f")[:, None]
        desc = (descriptor_map[y0, x0] * (1 - a) + descriptor_map[y0, x1] * a) * (
            1 - b
        ) + (descriptor_map[y1, x0] * (1 - a) + descriptor_map[y1, x1] * a) * b
        desc /= np.maximum(1e-6, np.linalg.norm(desc, axis=1, keepdims=True))
        valid = np.isfinite(desc).all(axis=1) & np.isfinite(points).all(axis=1)
        return points[valid].astype("f"), np.ascontiguousarray(desc[valid], "f")


def learned_matches(reference, current):
    a, d = reference
    b, e = current
    if len(d) < 24 or len(e) < 24:
        return None
    cosine = d @ e.T
    best = np.argmax(cosine, axis=1)
    reverse = np.argmax(cosine, axis=0)
    ids = np.arange(len(d))
    similarity = cosine[ids, best].copy()
    cosine[ids, best] = -1
    runner_up = cosine.max(axis=1)
    good = (
        (reverse[best] == ids)
        & (similarity > 0.68)
        & ((1 - similarity) < 0.7744 * (1 - runner_up))
    )
    if good.sum() < 24:
        return None
    return a[good], b[best[good]]


def similar_views(keys, current, limit=3):
    """Rank older views by mutually consistent learned descriptors, independent of pose."""
    if not keys or len(current[1]) < 64:
        return []
    keys = [key for key in keys if len(key.learned[1]) >= 64]
    if not keys:
        return []
    query = current[1][np.linspace(0, min(899, len(current[1]) - 1), 128, dtype=int)]
    bank = np.stack(
        [
            key.learned[1][
                np.linspace(0, min(899, len(key.learned[1]) - 1), 96, dtype=int)
            ]
            for key in keys
        ]
    )
    scores = (bank.reshape(-1, 64) @ query.T).reshape(len(keys), 96, -1)
    best = scores.argmax(axis=2)
    reciprocal = scores.argmax(axis=1)
    ids = np.arange(96)[None]
    same = np.take_along_axis(reciprocal, best, axis=1) == ids
    confidence = np.take_along_axis(scores, best[:, :, None], axis=2).squeeze(2)
    rating = (same * (confidence > 0.76)).sum(axis=1)
    return [
        keys[i] for i in np.argsort(-rating, kind="stable")[:limit] if rating[i] >= 6
    ]


def load(provider):
    if os.getenv("RGSCAN_NO_XFEAT") == "1":
        return None
    try:
        return LearnedFeatures(provider)
    except Exception as exc:  # noqa: BLE001 - optional provider/model failures must not disable depth
        logging.getLogger(__name__).warning("XFeat unavailable: %s", type(exc).__name__)
        return None
