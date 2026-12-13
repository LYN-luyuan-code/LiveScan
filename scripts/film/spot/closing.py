"""Camera-matched resolve and the clean end mark."""

import math

import numpy as np
from base import RATE, step
from PIL import Image


def wordmark(edit):
    if hasattr(edit, "word"):
        return edit.word
    w, _h = edit.wh
    plate = Image.new("RGB", edit.wh, 0)
    edit.txt(plate, "实时高斯", 425, 560, 194, 770, -6.2, (255, 255, 255))
    edit.txt(plate, "2.0", 1219, 557, 163, 590, -4.5, (113, 239, 210), font="seguisb.ttf")
    box = plate.getbbox()
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    offx, offy = w // 2 - cx, edit.px(483) - cy
    m = Image.new("RGB", edit.wh, 0)
    m.paste(plate, (offx, offy))
    a = m.getchannel("G").point(lambda v: min(255, 255 * v / 239))
    # Find a solid patch of the central glyph. The first masked frame must fill the canvas.
    s = edit.s
    x0, y0 = round(785 * s), round(420 * s)
    search = np.asarray(a.crop((x0, y0, round(1135 * s), round(545 * s))))
    y, x = np.ogrid[: search.shape[0], : search.shape[1]]
    distance = (x - search.shape[1] * 0.5) ** 2 + (y - search.shape[0] * 0.5) ** 2
    for r in [round(11 * s), round(9 * s), round(6 * s), 0]:
        integ = np.pad(np.cumsum(np.cumsum((search < 254) * 1, axis=0), axis=1), ((1, 0), (1, 0)))
        n = r * 2 + 1
        valid = (integ[n:, n:] + integ[:-n, :-n] - integ[:-n, n:] - integ[n:, :-n]) == 0
        if valid.any():
            trial = distance[r : r + valid.shape[0], r : r + valid.shape[1]]
            row, col = np.unravel_index(np.argmin(np.where(valid, trial, 1e12)), valid.shape)
            focus = (x0 + r + col + 0.5, y0 + r + row + 0.5)
            break
    edit.word = (m, a, focus)
    return edit.word


def card(edit, bg, k, photo=None):
    t = k / RATE
    plate, shape, origin = wordmark(edit)
    if k >= 909:
        bg.paste(plate, (0, 0), shape)
    else:
        p = 1.0 - min(1.0, max(0.0, (k - 881) / 28))
        shrink = math.exp(-5.40 * p**1.88)
        m = (shrink, 0, origin[0] * (1 - shrink), 0, shrink, origin[1] * (1 - shrink))
        matte = shape.transform(edit.wh, Image.Transform.AFFINE, m, Image.Resampling.BICUBIC)
        colors = plate.transform(edit.wh, Image.Transform.AFFINE, m, Image.Resampling.BICUBIC)
        ink = step(886, 904, k)
        if ink < 1:
            colors = Image.blend(photo, colors, ink)
        bg.paste(colors, (0, 0), matte)
    edit.show(
        bg,
        "Android 手机采集     Windows 电脑重建",
        t,
        30.02,
        33,
        960,
        680,
        43,
        475,
        0.7,
        (201, 215, 224),
        "c",
        dy=31,
    )
    return bg
