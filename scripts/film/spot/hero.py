"""Calibrated return from the exported model to the original Cycles set."""

import math
from math import cos, radians, sin

import numpy as np
from base import LENS, RATE, ease, interp, lens_pose, step


def orbit(t):
    a = step(19.22, 24.26, t)
    b = step(23.58, 28.9, t)
    c = step(27.5, 33.8, t)
    return (
        63 - 82 * a + 57 * b - 16 * c,
        34 + 11 * a - 15 * b + 7 * c,
        14.65 + 0.75 * a - 1.08 * b + 0.37 * c,
    )


def target(t):
    # Yaw to the east as the lens descends into the archway light.
    yaw, pitch, d = orbit(t)
    u = ease(26.30, 28.66, t)
    drop = ease(26.45, 28.36, t)
    slow = step(27.85, 33.06, t)
    a = ease(26.2, 28.35, t)
    turn = ease(26.84, 28.92, t)
    end = [0.32, 2.78, 0.79]
    az = -77.0 - 17.0 * slow
    el = 4.3 - 5.5 * slow
    r = 3.45 - 0.42 * slow
    return (
        interp(yaw, az, turn),
        interp(pitch, el, drop),
        interp(d, r, u),
        interp(np.array([0.40, 1.38, 0.73]), np.array(end), a),
    )


def pose(i):
    if i < 300:
        # Both ends match the virtual handset in position, rotation and velocity.
        a, b = 98, 144
        blend = ease(a, b, i)
        p, R = lens_pose(102 + (i if i < a else a + 6 * math.tanh((i - a) / 6)))
        q, S = lens_pose((i if i > b else b + 6 * math.tanh((i - b) / 6)) - 120)
        eye = interp(p, q, blend)
        eye[2] += 0.42 * sin(math.pi * blend)
        eye[0] -= 0.4 * sin(math.pi * blend)
        u, _, v = np.linalg.svd(interp(R, S, blend))
        return eye, u @ v
    t = i / RATE
    yaw, pitch, d, center = target(t)
    a, b = radians(yaw), radians(pitch)
    right = np.array([cos(a), sin(a), 0])
    back = np.array([sin(a) * cos(b), -cos(a) * cos(b), sin(b)])
    up = np.cross(back, right)
    return center + back * d, np.column_stack([right, up, back])


def keyframe(g, i):
    if i < 300:
        g.cd.lens = LENS
        g.cd.keyframe_insert("lens", frame=i)
        g.cd.dof.aperture_fstop = 64.0
        g.cd.dof.keyframe_insert("aperture_fstop", frame=i)
        g.cd.dof.focus_distance = 5.0
        g.cd.dof.keyframe_insert("focus_distance", frame=i)
        return
    t = i / RATE
    _, _, d, _ = target(t)
    m = ease(27.67, 29.3, t)
    g.cd.lens = interp(36 * 1.05 * 9 / 16, 37, m)
    g.cd.keyframe_insert("lens", frame=i)
    g.cd.dof.focus_distance = d - 1.38 * m
    g.cd.dof.aperture_fstop = interp(9.0, 1.73, m)
    g.cd.dof.keyframe_insert("focus_distance", frame=i)
    g.cd.dof.keyframe_insert("aperture_fstop", frame=i)


def setup(g):
    g.cd.dof.use_dof = True
    g.cd.dof.aperture_blades = 9
    # Fold leaves intersecting the planter lip back inside the pot in the close-up.
    for name in ("Garden planting", "Flower centres"):
        obj = g.b.data.objects.get(name)
        if not obj:
            continue
        v = np.empty(len(obj.data.vertices) * 3, dtype="f")
        obj.data.vertices.foreach_get("co", v)
        x, y, z = v.reshape(-1, 3).T
        r = np.hypot(x - g.cx, y - g.cy)
        good = (z < 1.18) & (z > 0.35) & (r > 0.87) & (r < 1.36)
        factor = np.minimum(1.0, (0.878 + np.maximum(0.0, z[good] - 0.502) * 0.89) / r[good])
        x[good] = g.cx + (x[good] - g.cx) * factor
        y[good] = g.cy + (y[good] - g.cy) * factor
        obj.data.vertices.foreach_set("co", v)
        obj.data.update()
