"""Optional Windows x64 acceleration. NumPy remains the reference implementation."""

import ctypes
import os
from pathlib import Path

import numpy as np

default = Path(__file__).resolve().parents[1] / "builds" / "rgs_native.dll"
lib = None
if os.name == "nt" and os.environ.get("RGSCAN_NUMPY") != "1":
    try:
        lib = ctypes.CDLL(
            str(Path(os.environ.get("RGSCAN_NATIVE_PATH", default)).resolve())
        )
    except OSError:
        pass

ptr, integer = ctypes.c_void_p, ctypes.c_int


def _kernel(name, signature):
    fn = getattr(lib, name, None)
    if fn is not None:
        fn.argtypes = signature
        fn.restype = integer
    return fn


_project = _kernel(
    "project_rgbd", [ptr] * 3 + [integer] * 4 + [ptr, integer, ctypes.c_double, ptr]
)
_constrain = _kernel("constrain_depth", [ptr, integer, ptr, ptr, integer, integer, ptr])


def _compatible_depth(frame):
    d, c = frame.depth, frame.confidence
    return (
        d.dtype == np.uint16
        and d.ndim == 2
        and d.flags.c_contiguous
        and d.size < 2**30
        and (
            c is None
            or (c.shape == d.shape and c.dtype == np.uint8 and c.flags.c_contiguous)
        )
    )


def project(frame, limit, phase):
    rgb = frame.rgb
    if (
        _project is None
        or not _compatible_depth(frame)
        or rgb.dtype != np.uint8
        or not rgb.flags.c_contiguous
        or rgb.ndim != 3
        or rgb.shape[2] != 3
        or rgb.size >= 2**31
        or not 0 < limit < 2**27
    ):
        return None
    d, c = np.require(frame.depth, requirements="A"), frame.confidence
    params = np.array(
        [*frame.kd, *frame.kr, *frame.rotation.ravel(), *frame.translation], "f"
    )
    if params.shape != (20,):
        return None
    out = np.empty((min(d.size, limit), 11), "f")
    n = _project(
        d.ctypes.data,
        None if c is None else c.ctypes.data,
        rgb.ctypes.data,
        d.shape[1],
        d.shape[0],
        rgb.shape[1],
        rgb.shape[0],
        params.ctypes.data,
        limit,
        (phase * 0.61803398875) % 1,
        out.ctypes.data,
    )
    return out[:n]


def constrain(ref, frame, samples):
    if (
        _constrain is None
        or not _compatible_depth(ref)
        or samples.dtype != np.float32
        or not samples.flags.carray
        or samples.ndim != 2
        or samples.shape[1] != 11
        or samples.size >= 2**31
    ):
        return None
    d, c = np.require(ref.depth, requirements="A"), ref.confidence
    params = np.array(
        [*ref.kd, *ref.rotation.T.ravel(), *ref.translation, *frame.translation], "f"
    )
    if params.shape != (19,):
        return None
    return _constrain(
        samples.ctypes.data,
        len(samples),
        d.ctypes.data,
        None if c is None else c.ctypes.data,
        d.shape[1],
        d.shape[0],
        params.ctypes.data,
    )
