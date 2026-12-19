"""Global RGB keyframe adjustment. No user map or reference trajectory is mutated."""

from dataclasses import dataclass, replace

import cv2
import numpy as np

from .tracking import rotation_angle
from .vision import AXES, flow, lens, sample, unproject


@dataclass
class View:
    gray: np.ndarray
    k: np.ndarray
    depth: np.ndarray
    rotation: np.ndarray
    translation: np.ndarray
    rgb: np.ndarray
    far: float
    group: int
    stamp: int = 0
    corners: np.ndarray = None
    corner_xyz: np.ndarray = None
    features: tuple = None
    mask: np.ndarray | None = None
    paired: bool = False

    def prepare(self):
        corners = cv2.goodFeaturesToTrack(self.gray, 480, 0.01, 7, blockSize=5)
        self.corners = (
            corners.reshape(-1, 2) if corners is not None else np.empty((0, 2), "f")
        )
        self.corner_xyz = (
            unproject(self.corners, sample(self.depth, self.corners), self.k)
            if len(self.corners)
            else np.empty((0, 3), "f")
        )
        # RootSIFT retrieval runs only during the detail pass.
        points, desc = cv2.SIFT_create(
            nfeatures=540, contrastThreshold=0.025
        ).detectAndCompute(self.gray, None)
        if desc is not None:
            self.features = (
                np.asarray([p.pt for p in points], "f"),
                np.sqrt(desc / np.maximum(1, desc.sum(1, keepdims=True))),
            )


def retrieve(views):
    """Find non-local candidates across the entire scan, including the first frame."""
    bank = [
        (i, v.features[1][:240]) for i, v in enumerate(views) if v.features is not None
    ]
    if len(bank) < 5:
        return
    labels = np.concatenate([np.full(len(d), i) for i, d in bank])
    desc = np.vstack([d for i, d in bank])
    index = cv2.flann_Index(desc, {"algorithm": 1, "trees": 4})
    for j, query in bank:
        if j < 5:
            continue
        nearest, dist = index.knnSearch(query, 8, params={"checks": 48})
        matches = labels[nearest]
        good = (matches <= j - 5) & (dist < 0.32)
        votes = np.bincount(matches[good], minlength=len(views))
        for i in np.argsort(-votes)[:3]:
            if votes[i] >= 10:
                yield int(i), j


def pnp(a, b, uv, pixels, minimum):
    if len(uv) < minimum:
        return
    xyz = unproject(uv, sample(a.depth, uv), a.k)
    valid = xyz[:, 2] > 0.2
    if valid.sum() < minimum:
        return
    xyz, pixels = xyz[valid], pixels[valid]
    ok, r, t, idx = cv2.solvePnPRansac(
        xyz,
        pixels,
        lens(b.k),
        None,
        iterationsCount=140,
        reprojectionError=3.2,
        flags=cv2.SOLVEPNP_EPNP,
    )
    if not ok or idx is None or len(idx) < max(minimum, 0.42 * len(xyz)):
        return
    idx = idx.ravel()
    if np.any(np.ptp(pixels[idx], axis=0) < np.asarray(b.gray.shape[::-1]) * 0.25):
        return
    r, t = cv2.solvePnPRefineLM(xyz[idx], pixels[idx], lens(b.k), None, r, t)
    rot, shift = cv2.Rodrigues(r)[0], t.ravel()
    if len(idx) >= 40 and minimum == 24:
        fit = refine_pair(xyz[idx], pixels[idx], b.k, rot, shift)
        if fit is not None:
            rot, shift = fit
    return rot, shift, len(idx)


def refine_pair(xyz, pixels, k, r, t):
    """Alternating pose and per-ray depth refinement, with a log-scale prior."""
    base = xyz.astype(float)
    xyz = base.copy()
    factor = np.ones(len(base))
    for _ in range(6):
        q = xyz @ r.T + t
        if q[:, 2].min() < 0.12:
            return
        invz = k[:2] / q[:, 2:]
        uv = q[:, :2] / q[:, 2:]
        residual = (pixels - k[2:]) - uv * k[:2]
        # Eliminate radial depth increments using a scalar Schur complement.
        J = np.zeros((len(q), 2, 6))
        J[:, 0, 0] = invz[:, 0]
        J[:, 1, 1] = invz[:, 1]
        J[:, :, 2] = -uv * invz
        J[:, 0, 3] = -uv[:, 0] * uv[:, 1] * k[0]
        J[:, 0, 4] = (1 + uv[:, 0] ** 2) * k[0]
        J[:, 0, 5] = -uv[:, 1] * k[0]
        J[:, 1, 3] = -(1 + uv[:, 1] ** 2) * k[1]
        J[:, 1, 4] = uv[:, 0] * uv[:, 1] * k[1]
        J[:, 1, 5] = uv[:, 0] * k[1]
        radial = (uv * t[2] - t[:2]) * invz
        weight = np.minimum(
            1, 1.25 / np.maximum(0.01, np.linalg.norm(residual, axis=1))
        )
        A = J.reshape(-1, 6)
        B = J.transpose(0, 2, 1) * weight[:, None, None]
        cross = (B @ radial[:, :, None])[:, :, 0]
        denom = 32 + weight * np.sum(radial**2, axis=1)
        target = weight * np.sum(residual * radial, axis=1) - 32 * np.log(factor)
        normal = A.T @ (J * weight[:, None, None]).reshape(-1, 6) - cross.T @ (
            cross / denom[:, None]
        )
        rhs = A.T @ (weight[:, None] * residual).ravel() - cross.T @ (target / denom)
        delta = np.linalg.solve(normal + np.eye(6) * 1e-5, rhs)
        if not np.isfinite(delta).all() or np.linalg.norm(delta) > 0.12:
            return
        turn = cv2.Rodrigues(delta[3:])[0]
        t = turn @ t + delta[:3]
        r = turn @ r
        factor = np.clip(
            factor * np.exp(np.clip((target - cross @ delta) / denom, -0.2, 0.2)),
            0.7,
            1.4,
        )
        xyz = base * factor[:, None]
    return r, t


def loop_guess(a, b):
    x, d = a.features
    y, e = b.features
    if min(len(d), len(e)) < 24:
        return
    pairs = cv2.BFMatcher().knnMatch(d, e, k=2)
    good = [m for m, n in pairs if m.distance < 0.76 * n.distance]
    if len(good) < 22:
        return
    uv = x[[m.queryIdx for m in good]]
    pixels = y[[m.trainIdx for m in good]]
    forward = pnp(a, b, uv, pixels, 18)
    reverse = pnp(b, a, pixels, uv, 18)
    if forward is None or reverse is None:
        return
    r, t, _ = forward
    rr, tt, _ = reverse
    if rotation_angle(rr @ r) > 4 or np.linalg.norm(
        rr @ t + tt
    ) > 0.1 + 0.18 * np.linalg.norm(t):
        return
    return r, t


@dataclass
class Edge:
    i: int
    j: int
    rotation: np.ndarray
    displacement: np.ndarray
    weight: float
    loop: bool = False


def measure(views, i, j, loop=False):
    a, b = views[i], views[j]
    if len(a.corners) < 32 or len(b.corners) < 32:
        return
    if loop:
        guess = loop_guess(a, b)
        if guess is None:
            return
        r, t = guess
        # Remove the measured relative rotation before independent patch tracking.
        warp = lens(b.k) @ r @ np.linalg.inv(lens(a.k))
        aligned = cv2.warpPerspective(
            b.gray,
            warp,
            a.gray.shape[::-1],
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
        )
        matches = flow(a, aligned, a.k, (a.rotation, pos_guess(a, guess)))
        if matches is not None and len(matches[1]):
            matches = (
                matches[0],
                cv2.perspectiveTransform(matches[1][:, None], warp)[:, 0],
            )
    else:
        matches = flow(a, b.gray, b.k, (b.rotation, b.translation))
    if matches is None:
        return
    x, y = matches[:2]
    minimum = 32 if loop else 24
    fwd = pnp(a, b, x, y, minimum)
    rev = pnp(b, a, y, x, minimum)
    if fwd is None or rev is None:
        return
    r, t, count = fwd
    rr, tt, n = rev
    if rotation_angle(rr @ r) > 3.5 or np.linalg.norm(
        rr @ t + tt
    ) > 0.075 + 0.22 * np.linalg.norm(t):
        return
    rot = cv2.Rodrigues(cv2.Rodrigues(rr @ r)[0] * -0.5)[0] @ rr
    pos = (tt - rot @ t) * 0.5
    rot = AXES @ rot @ AXES
    pos = AXES @ pos
    if np.linalg.norm(a.rotation @ pos + a.translation - b.translation) > (
        1.6 if loop else 0.25
    ):
        return
    if rotation_angle((a.rotation @ rot).T @ b.rotation) > (32 if loop else 9):
        return
    if loop and (
        np.linalg.norm(a.translation + a.rotation @ pos - pos_guess(a, guess)) > 0.09
        or rotation_angle(rot.T @ AXES @ guess[0].T @ AXES) > 3
    ):
        return
    return Edge(i, j, rot, pos, min(2.0, min(count, n) / 90), loop)


def pos_guess(a, guess):
    r, t = guess
    return a.translation - a.rotation @ AXES @ r.T @ t


def skew(p):
    x, y, z = p
    return np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])


def optimize(views, edges):
    """Robust SE(3) graph. World-space increments with the first camera fixed."""
    rot = np.array([v.rotation for v in views], float)
    pos = np.array([v.translation for v in views], float)
    n = len(views)
    if n < 2 or not edges:
        return views
    factors = list(edges)
    for i in range(n - 1):
        factors.append(
            Edge(
                i, i + 1, rot[i].T @ rot[i + 1], rot[i].T @ (pos[i + 1] - pos[i]), 0.38
            )
        )
    identity = np.eye(6)
    for iteration in range(9):
        H = np.zeros((6 * n, 6 * n))
        g = np.zeros(6 * n)
        for e in factors:
            i, j = e.i, e.j
            shift = rot[i] @ e.displacement
            residual = np.concatenate(
                (
                    pos[j] - pos[i] - shift,
                    cv2.Rodrigues(rot[j] @ (rot[i] @ e.rotation).T)[0].ravel(),
                )
            )
            # Rotations in radians carry the projected lever arm at 2 metres.
            magnitude = np.linalg.norm(residual * [1, 1, 1, 2, 2, 2])
            width = (0.45 if iteration < 3 else 0.10) if e.loop else 0.045
            w = e.weight * min(1, width / max(magnitude, 1e-7))
            W = np.diag([w, w, w, 4 * w, 4 * w, 4 * w])
            J = -identity.copy()
            J[:3, 3:] = skew(shift)
            u, v = slice(i * 6, i * 6 + 6), slice(j * 6, j * 6 + 6)
            A = J.T @ W
            H[u, u] += A @ J
            H[u, v] += A
            H[v, u] += A.T
            H[v, v] += W
            g[u] += A @ residual
            g[v] += W @ residual
        H.flat[:: 6 * n + 1] += 1e-6
        ok, step = cv2.solve(H[6:, 6:], -g[6:], flags=cv2.DECOMP_CHOLESKY)
        if not ok or not np.isfinite(step).all():
            return views
        delta = step.reshape(-1, 6)
        pos[1:] += delta[:, :3]
        for j, d in enumerate(delta, 1):
            rot[j] = cv2.Rodrigues(d[3:])[0] @ rot[j]
        if np.max(np.abs(delta)) < 1e-5:
            break
    if max(np.linalg.norm(pos[i] - v.translation) for i, v in enumerate(views)) > 2.0:
        return views
    return [
        replace(v, rotation=r.astype("f"), translation=p.astype("f"))
        for v, r, p in zip(views, rot, pos)
    ]


def adjust(views):
    # Optimize rear keyframes only. The companion receives the exact same
    # world correction, so an independent optimizer cannot split the rig.
    if any(v.paired for v in views):
        indices = [i for i, v in enumerate(views) if not v.paired]
        primary, edges = adjust([views[i] for i in indices])
        out = list(views)
        for i, updated in zip(indices, primary):
            out[i] = updated
            if i + 1 < len(views) and views[i + 1].paired:
                v = views[i + 1]
                r = updated.rotation @ views[i].rotation.T
                out[i + 1] = replace(
                    v,
                    rotation=r @ v.rotation,
                    translation=updated.translation
                    + r @ (v.translation - views[i].translation),
                )
        return out, [replace(e, i=indices[e.i], j=indices[e.j]) for e in edges]
    # The detail pass runs on its own worker thread (OpenCV uses thread-local RNG).
    cv2.setRNGSeed(42)
    for v in views:
        v.prepare()
    edges = []
    for i in range(len(views)):
        for j in range(i + 1, min(len(views), i + 4)):
            edge = measure(views, i, j)
            if edge is not None:
                edges.append(edge)
    distant = []
    for i, j in retrieve(views):
        edge = measure(views, i, j, True)
        if edge is not None:
            edges.append(edge)
        elif j - i >= 8:
            a, b = views[i], views[j]
            guess = loop_guess(a, b)
            if guess is None:
                continue
            r, t = guess
            R = a.rotation @ AXES @ r.T @ AXES
            p = pos_guess(a, guess)
            turn = R @ b.rotation.T
            if np.linalg.norm(p - b.translation) < 1.6 and rotation_angle(turn) < 60:
                distant.append(
                    (
                        Edge(
                            i,
                            j,
                            a.rotation.T @ R,
                            a.rotation.T @ (p - a.translation),
                            1,
                            True,
                        ),
                        turn,
                        p - turn @ b.translation,
                    )
                )
    # Large rotations defeat patch tracking. Require temporal agreement
    # between separate bidirectionally verified view pairs in this case.
    for e, r, t in distant:
        point = views[e.j].translation
        if any(
            0 < abs(e.j - f.j) <= 12
            and e.i != f.i
            and abs(e.i - f.i) <= 12
            and rotation_angle(s.T @ r) < 11
            and np.linalg.norm((r - s) @ point + t - u) < 0.24
            for f, s, u in distant
        ):
            edges.append(e)
    return optimize(views, edges), edges
