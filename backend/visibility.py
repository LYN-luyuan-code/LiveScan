"""Preview-only directions. Two octahedral samples per voxel, never exported."""

import numpy as np


class Preview(np.ndarray):
    """A renderer snapshot. Ordinary slicing drops metadata unless reattached."""

    observed = None


def with_observations(data, observed):
    if observed is None:
        return data
    directions = np.ascontiguousarray(observed, dtype=np.uint32)
    if directions.shape != (len(data),):
        raise ValueError("one direction pair per preview row required")
    result = data.view(Preview)
    result.observed = directions
    directions.flags.writeable = False
    return result


def _fold(xy):
    return (1 - np.abs(xy[:, ::-1])) * np.where(xy < 0, np.float32(-1), np.float32(1))


def encode(vectors):
    """One read direction in 16 bits, using 1..255 per axis. Zero is missing."""
    v = np.asarray(vectors, np.float32)
    size = np.abs(v).sum(axis=1)
    ok = (size > 1e-7) & np.isfinite(size)
    xy = np.zeros((len(v), 2), "f")
    np.divide(v[:, :2], size[:, None], out=xy, where=ok[:, None])
    negative = v[:, 2] < 0
    xy[negative] = _fold(xy[negative])
    q = np.clip(np.floor(128.5 + 127 * xy), 1, 255).astype("u4")
    return (q[:, 0] | (q[:, 1] << 8)) * ok


def decode(packed):
    code = np.asarray(packed, "u4") & 65535
    v = np.empty((len(code), 3), "f")
    v[:, 0] = code & 255
    v[:, 1] = code >> 8
    xy = v[:, :2]
    xy -= 128
    xy /= 127
    v[:, 2] = 1 - np.abs(xy[:, 0]) - np.abs(xy[:, 1])
    negative = v[:, 2] < 0
    xy[negative] = _fold(xy[negative])
    v /= np.linalg.norm(v, axis=1)[:, None]
    v[code == 0] = 0
    return v


def _dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def _include(previous, extra):
    dest = np.asarray(previous, "u4").copy()
    extra = np.asarray(extra, "u4") & 65535
    first, second = dest & 65535, dest >> 16
    dest[first == 0] = extra[first == 0]
    different = (first != 0) & (extra != 0) & (first != extra) & (second != extra)
    select = np.flatnonzero(different & (second != 0))
    if len(select):
        ref = decode(first[select])
        different[select] = _dot(ref, decode(extra[select])) < _dot(
            ref, decode(second[select])
        )
    dest[different] = first[different] | (extra[different] << 16)
    return dest


def observe(previous, to_eye):
    return _include(previous, encode(to_eye))


def combine(previous, added):
    added = np.asarray(added, "u4")
    dest = _include(previous, added)
    has_second = (added >> 16) != 0
    if has_second.any():
        dest[has_second] = _include(dest[has_second], added[has_second] >> 16)
    return dest


def facing(normal, to_eye, observed=None):
    """Mirror shader opacity for CPU hit tests, after broad-phase culling."""
    n = np.asarray(normal, "f")
    ray = np.asarray(to_eye, "f")
    ray = ray / np.maximum(np.linalg.norm(ray, axis=1)[:, None], 1e-7)
    size = np.linalg.norm(n, axis=1)
    n = n / np.maximum(size[:, None], 1e-7)
    geom = _dot(n, ray)
    value = np.where(size > 0.01, geom, 0)
    if observed is not None:
        codes = np.asarray(observed, "u4")
        a, b = decode(codes), decode(codes >> 16)
        da, db = _dot(n, a), _dot(n, b)
        coverage = np.maximum(_dot(ray, a), _dot(ray, b))
        # Thin surfaces may contain measurements from both sides of one voxel.
        both = (
            (_dot(a, b) < -0.5)
            & (np.minimum(da, db) < -0.15)
            & (np.maximum(da, db) > 0.15)
        )
        aligned = np.where(both, abs(geom), geom)
        bound = np.where(size > 0.01, np.minimum(aligned, coverage), coverage)
        value = np.where(codes != 0, bound, value)
    fade = np.clip(value / 0.17364818, 0, 1)
    return fade * fade * (3 - 2 * fade)


GLSL = """
vec3 decodeSight(uint code) {
    if (code == 0u) return vec3(0.);
    vec2 xy = (vec2(float(code & 255u),float(code >> 8u))-128.)/127.;
    float z = 1.-abs(xy.x)-abs(xy.y);
    if(z<0.) xy = (1.-abs(xy.yx))*mix(vec2(1.),vec2(-1.),lessThan(xy,vec2(0.)));
    return normalize(vec3(xy,z));
}
float facing(vec3 normal, vec3 toEye, uint observed) {
    float mag=length(normal);
    vec3 ray=toEye/max(length(toEye),1.e-7);
    vec3 n=normal/max(mag,1.e-7);
    float geom=dot(n,ray);
    float value=mag>.01 ? geom : 0.;
    if(observed!=0u) {
        vec3 a=decodeSight(observed & 65535u);
        vec3 b=decodeSight(observed >> 16u);
        float da=dot(n,a), db=dot(n,b);
        float coverage=max(dot(ray,a),dot(ray,b));
        bool both=dot(a,b)<-.5 && min(da,db)<-.15 && max(da,db)>.15;
        float aligned=both ? abs(geom) : geom;
        value=mag>.01 ? min(aligned,coverage) : coverage;
    }
    return smoothstep(0.,.17364818,value);
}
"""
