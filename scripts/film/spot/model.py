"""Real Gaussian render passes. All camera motion is computed in 3D prior to compositing."""

import argparse
import os
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from math import asin, atan2, degrees, exp, log

import hero
import moderngl as gl
import numpy as np
from base import FILM, RATE, SCAN, WORK, ar_pose, ease, interp, step
from PIL import Image
from reconstruct import follow
from scan import directory

from backend.overlay import POINTER, SCREEN, follow_camera, unit_basis
from backend.render import Renderer
from backend.visibility import with_observations


def source(k):
    return min(SCAN - 1, (k + 102 if k < 120 else k - 120))


def needs(k):
    return k <= 97 or 158 <= k <= 405 or 418 <= k <= 840


def follow_mode(k):
    return k < 69 or 158 <= k < 300 or 475 <= k < 600


def view_at(k, rig, size):
    t = k / RATE
    i = source(k)
    if k < 120 or 418 <= k < 475:
        s = step(-0.6, 2.95, t)
        tracking = (-25 + 33 * s, 18 - 8 * s, 0.48 + 0.41 * s, "follow") if k < 120 else follow(i / RATE)
        if follow_mode(k):
            return tracking
        # Advance the virtual eye along the sight line into the physical handset.
        p = plunge(k) if k < 120 else 1.0 - ease(448, 475, k)
        center, d, _, _, back, _, _, _ = follow_camera(rig, tracking, size)
        yaw = degrees(atan2(back[0], back[2]))
        pitch = degrees(asin(back[1]))
        pos, R = ar_pose(i)
        az = degrees(atan2(R[0, 2], R[2, 2]))
        tilt = degrees(asin(R[1, 2]))
        yaw = interp(yaw, az, p)
        pitch = interp(pitch, tilt, p)
        eye = interp(center + back * d, pos, p)
        back = unit_basis(*np.radians([yaw, pitch]))[2]
        distance = interp(d, 3.0, p)
        return yaw, pitch, 1.0, "orbit", (*(eye - distance * back), distance)
    if k < 600:
        tr = follow(i / RATE)
        if follow_mode(k):
            return tr
        q = step(9.65, 14.33, t)
        target = (34 - 68 * q, 34 + 11 * q, 1.0, "orbit", (0.23, 1.02, 0.54, 9.7 + 2.19 * q))
        a = step(10, 10.94, t) * (1 - step(13.2, 14, t))
    else:
        tr = follow(16)
        target = final_orbit(t)
        a = step(20, 21.1, t)
    if a == 1:
        return target
    center, d, _, _, back, _focal, _, _ = follow_camera(rig, tr, size)
    yaw = degrees(atan2(back[0], back[2]))
    pitch = degrees(asin(back[1]))
    yaw += a * ((target[0] - yaw + 180.0) % 360.0 - 180.0)
    p = interp(center, np.array(target[4][:3]), a)
    # The editor matches the two focal lengths as the old shot ends.
    # Preserve the actual eye position here, including foreground parallax.
    dist = exp(interp(log(d), log(target[4][3]), a))
    return yaw, interp(pitch, target[1], a), 1.0, "orbit", (*p, dist)


def plunge(k):
    return ease(68, 86, k)


def final_orbit(t):
    yaw, pitch, d, (x, y, z) = hero.target(t)
    return yaw, pitch, 1.0, "orbit", (x, z, -y, d)


def read_camera_roll(i):
    _, R = ar_pose(i)
    yaw = atan2(R[0, 2], R[2, 2])
    pitch = asin(R[1, 2])
    r, u, _b = unit_basis(yaw, pitch)
    return atan2(R[:, 0] @ u, R[:, 0] @ r)


class SplitBackground:
    """Hold the orbiting geometry on its own layer for type and lighting."""

    def __init__(self, ctx, size):
        self.fb = ctx.simple_framebuffer(size, components=4)

    def use(self):
        self.fb.use()

    def clear(self, *args):
        self.fb.clear(0, 0, 0, 0)


class Bare:
    """Second exposure of the exact same tracked pose with its aids hidden."""

    def floor(self, *args):
        pass

    def draw(self, *args):
        pass


def guide_amount(k):
    if k < 69:
        return 1.0 - step(60, 69, k)
    if 158 <= k < 300:
        return 1.0 - step(290, 300, k)
    if 475 <= k < 600:
        return step(475, 485, k) * (1.0 - step(590, 600, k))
    return 0.0


def shutter(k, width):
    # Integrate a short physical shutter on the fastest 3D camera moves.
    # The observed points are frozen throughout a single exposure.
    if 70 <= k <= 86 or 301 <= k <= 328 or 449 <= k <= 474 or 601 <= k <= 632:
        return (0.295, 7 if width > 1920 else 3)
    if 87 <= k <= 97 or 419 <= k <= 448:
        return (0.235, 5 if width > 1920 else 3)
    if 808 <= k <= 840:
        return (0.36, 9 if width > 1920 else 5)
    return (0, 1)


class Pass:
    def __init__(self, size, draft):
        self.size = size
        self.src = directory(draft)
        self.previous = -1
        self.render = Renderer(*size)
        self.render.fb = SplitBackground(self.render.ctx, size)
        self.render.ctx.blend_func = (
            gl.SRC_ALPHA,
            gl.ONE_MINUS_SRC_ALPHA,
            gl.ONE,
            gl.ONE_MINUS_SRC_ALPHA,
        )
        # The native indicator uses literal pixels. Compensate for film output DPI.
        dpi = size[1] / 570.0
        frag = POINTER.replace("gl_FragCoord.xy-center;", f"(gl_FragCoord.xy-center)/{dpi:.7f};")
        self.render.overlay.pointer = self.render.ctx.program(vertex_shader=SCREEN, fragment_shader=frag)
        self.render.overlay.indicator = self.render.ctx.vertex_array(self.render.overlay.pointer, [])
        print("Render", size, self.render.name, "GPU sort", self.render.gpu_order, flush=True)

    def frame(self, k):
        i = source(k)
        width, height = self.size
        active = (int(width * 1.42), height) if k < 120 else self.size
        if self.render.size != active:
            self.render.fb.fb.release()
            self.render.fb = SplitBackground(self.render.ctx, active)
            self.render.size = active
        # Prologue: replay the route in the finished scan. The continuous
        # acquisition that follows uses only the geometry seen so far.
        j = SCAN - 2 if k < 120 else i - i % 2
        if j != self.previous:
            with np.load(self.src / f"{j:04}.npz") as frame:
                self.data = with_observations(frame["values"], frame["observed"])
                self.data.flags.writeable = False
            self.previous = j

        def camera(idx):
            with np.load(self.src / f"rig{idx:04}.npz") as rig:
                return {p: rig[p] for p in rig.files}

        def expose(frame, params, mode):
            self.render._render(self.data, view_at(frame, params, active), params)
            return self.render.fb.fb.read(components=len(mode), alignment=1)

        params = camera(i)
        phase = guide_amount(k)
        mode = "RGB" if phase == 1 else "RGBA"
        duration, samples = shutter(k, width)
        if samples > 1:
            shift = i > 0 and i < SCAN - 1
            if shift:
                neighbors = [camera(i - 1), camera(i + 1)]
            acc = np.zeros(active[0] * active[1] * 4, "u2")
            for u in range(samples):
                delta = ((u + 0.5) / samples - 0.5) * duration
                rig = params.copy()
                if shift and delta:
                    for key in ["position", "forward"]:
                        rig[key] = interp(params[key], neighbors[int(delta > 0)][key], abs(delta))
                raw = expose(k + delta, rig, "RGBA")
                acc += np.frombuffer(raw, "u1")
            acc += samples // 2
            acc //= samples
            return Image.frombytes("RGBA", active, acc.astype("u1").tobytes())
        painted = Image.frombytes(mode, active, expose(k, params, mode))
        if follow_mode(k) and phase < 1:
            aids = self.render.overlay
            self.render.overlay = Bare()
            try:
                clean = Image.frombytes(mode, active, expose(k, params, mode))
            finally:
                self.render.overlay = aids
            painted = Image.blend(clean, painted, phase)
        return painted

    def close(self):
        self.render.ctx.release()


def render_all(frames, draft=False, width=1920, folder="passes", redo=False):
    dest = WORK / folder
    dest.mkdir(parents=True, exist_ok=True)
    todo = [
        k for k in dict.fromkeys(frames) if needs(k) and (redo or not (dest / f"{k:04}.png").is_file())
    ]
    if not todo:
        return
    engine = Pass((width, width * 9 // 16), draft)
    start = time.monotonic()

    def save_frame(im, k):
        out = dest / f"{k:04}.png"
        tmp = out.with_suffix(".tmp.png")
        im.save(tmp, compress_level=1)
        os.replace(tmp, out)

    try:
        # Keep the GL context on this thread. Compress separate readbacks in parallel.
        writes = deque()
        with ThreadPoolExecutor(max_workers=3) as pool:
            for n, k in enumerate(todo):
                writes.append(pool.submit(save_frame, engine.frame(k), k))
                if len(writes) > 5:
                    writes.popleft().result()
                if not n % 60 or n == len(todo) - 1:
                    print(k, "took", round(time.monotonic() - start, 1), flush=True)
            while writes:
                writes.popleft().result()
    finally:
        engine.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("width", type=int)
    ap.add_argument("frames", nargs="*")
    ap.add_argument("--draft", action="store_true")
    ap.add_argument("--redo", action="store_true")
    args = ap.parse_args()
    frames = []
    for t in args.frames:
        frames.extend(range(*map(int, t.split(":"))) if ":" in t else [int(t)])
    render_all(frames or list(range(FILM)), args.draft, args.width, args.folder, args.redo)
