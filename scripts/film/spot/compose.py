"""Film finishing with screen-space type, optical match cuts and a tracked two-view layout."""

import argparse
import json
import math
from functools import lru_cache

import numpy as np
from base import LENS, RATE, WORK, ease, format_num, interp, sat, step
from closing import card
from edit import label
from framing import camera_box, layout, plate
from model import follow_mode, plunge, read_camera_roll, source
from PIL import Image, ImageChops, ImageFilter
from scan import directory, rgbpath

BG = (9, 15, 22)
INK = (6, 12, 18)
WHITE = (248, 249, 246)
MINT = (115, 240, 210)
STEEL = (183, 202, 212)
FO = "NotoSansSC-VF.ttf"
NUM = "seguisb.ttf"
LZ = Image.Resampling.LANCZOS
BC = Image.Resampling.BICUBIC


def sqout(t):
    return 1.0 - (1.0 - sat(t)) ** 4


def alpha(t, start, end, d=0.25):
    return step(start, start + d, t) * (1 - step(end - d, end, t))


@lru_cache(maxsize=1)
def grade():
    # Contrast through the middle, a gentle roll-off in pale limestone highlights.
    def color(r, g, b):
        lum = 0.241 * r + 0.699 * g + 0.06 * b
        x = 1 - lum
        rgb = (r + 0.006 * lum - 0.007 * x, g - 0.002 + 0.002 * x, b + 0.013 * x - 0.006 * lum)
        return tuple(
            min(1, max(0, (v - lum) * 1.033 + lum + 0.085 * (v - 0.48) * math.sin(math.pi * v) + 0.004))
            for v in rgb
        )

    return ImageFilter.Color3DLUT.generate(33, color)


@lru_cache(maxsize=14)
def field(w, h, mode):
    if mode == "paper":
        y, x = np.ogrid[0 : 1 : complex(h), 0 : 1 : complex(w)]
        t = 0.66 * np.exp(-((x - 0.66) ** 2 / 0.118 + (y - 0.395) ** 2 / 0.17)) + 0.34 * np.exp(
            -((x - 0.12) ** 2 / 0.35 + (y - 0.0) ** 2 / 0.78)
        )
        return Image.fromarray(np.dstack((6 + 13 * t, 10 + 20 * t, 16 + 26 * t)).astype("uint8"))
    if mode == "low":
        a = np.clip((np.linspace(0, 1, h) - 0.54) / 0.46, 0, 1)
        a = a * a * (3 - 2 * a)
        return Image.fromarray(np.uint8(a * 187)[:, None]).resize((w, h))
    if mode == "high":
        a = np.clip(1 - np.linspace(0, 1, h) / 0.29, 0, 1)
        return Image.fromarray(np.uint8(a**1.4 * 171)[:, None]).resize((w, h))
    if mode == "left":
        a = np.clip((np.linspace(0, 1, w) - 0.275) / 0.367, 0, 1)
        return Image.fromarray(np.uint8((1 - a * a * (3 - 2 * a)) * 252)[None, :]).resize((w, h))
    raise ValueError(mode)


def shading(im, mode, strength=1):
    if strength <= 0.002:
        return
    q = field(*im.size, mode)
    if strength != 1:
        q = q.point(lambda v: round(v * strength))
    im.paste(INK, (0, 0, *im.size), q)


def composite(im, layer, xy):
    # The GPU buffer holds premultiplied RGB. Add it only once.
    if layer.mode == "RGB":
        im.paste(layer, xy)
        return
    w, h = layer.size
    x, y = xy
    bg = im.crop((x, y, x + w, y + h))
    bg.paste((0, 0, 0), (0, 0, w, h), layer.getchannel("A"))
    im.paste(ImageChops.add(bg, layer.convert("RGB")), xy)


def move_resize(im, size, box=None):
    if im.size == size and box is None:
        return im
    if im.mode == "RGBA":
        p = im.convert("RGB").resize(size, LZ, box=box)
        p.putalpha(im.getchannel("A").resize(size, LZ, box=box))
        return p
    return im.resize(size, LZ, box=box)


def model_fade(vh, top, scale, expand):
    # Both camera modes share this falloff. Keep the luminous stone floor
    # away from the two text baselines as the view moves into the split.
    y = np.arange(vh, dtype="f")
    lo = max(110 * scale - top, 0)
    hi = max(192 * scale - top, 0)
    w = max(1, 89 * scale)
    r = np.minimum((y - lo) / w, ((vh - 1 - y) - hi) / w)
    r = np.clip(r, 0.0, 1.0)
    a = r * r * (3.0 - 2.0 * r)
    return Image.fromarray(np.rint((expand + (1 - expand) * a) * 255).astype("u1")[:, None])


class Edit:
    def __init__(self, width=1920, draft=False, folder=None):
        self.width = width
        self.height = width * 9 // 16
        self.wh = (self.width, self.height)
        self.s = width / 1920
        self.folder = WORK / (folder or ("draft2" if draft else "passes"))
        self.draft = draft
        self.data = json.loads((directory(draft) / "metrics.json").read_text(encoding="utf-8"))
        self.depth = np.load(WORK / "depth.npy", mmap_mode="r")

    def px(self, k):
        return round(k * self.s)

    def txt(
        self, im, st, x, y, size, weight=580, track=0, col=WHITE, amt=1.0, anchor="l", blur=0.0, font=FO
    ):
        if amt <= 0.005:
            return
        s = self.s
        label(
            im,
            st,
            s * x,
            s * y,
            max(1, round(s * size)),
            weight,
            track * s,
            col,
            min(1, amt),
            anchor,
            blur * s,
            1,
            font,
        )

    def show(
        self,
        im,
        st,
        t,
        enter,
        leave,
        x,
        y,
        size,
        weight=680,
        track=-1,
        col=WHITE,
        anchor="l",
        d=0.52,
        dx=0,
        dy=48,
        font=FO,
    ):
        j = sqout((t - enter) / d)
        e = sat((t - leave + 0.25) / 0.25) ** 2
        a = step(enter, enter + d * 0.58, t) * (1 - step(leave - 0.26, leave, t))
        self.txt(
            im,
            st,
            x + dx * (1 - j - e),
            y + dy * (1 - j - e),
            size,
            weight,
            track,
            col,
            a,
            anchor,
            (1 - j + e) * 4.4,
            font,
        )

    def camera(self, i, width, tease=False):
        x, y, w, h = camera_box(i, width / self.s, "tease" if tease else "main")
        with Image.open(rgbpath(i, True) if self.draft else plate(i)) as p:
            l, r = p.size
            q = p.resize(
                (width, self.height), LZ, box=(l * x, r * y, min(l, l * (x + w)), min(r, r * (y + h)))
            )
            if not self.draft:
                # A border render outside the displayed aperture must never
                # introduce black columns or rows at a moving seam.
                h2 = self.height
                for strip in [
                    (0, 0, 1, h2),
                    (width - 1, 0, width, h2),
                    (0, 0, width, 1),
                    (0, h2 - 1, width, h2),
                ]:
                    extrema = q.crop(strip).getextrema()
                    assert max(hi for lo, hi in extrema) > 8, (i, strip)
            return q.convert("RGB").filter(grade())

    def cloud(self, k):
        with Image.open(self.folder / f"{k:04}.png") as p:
            p.load()
            return p.copy()

    def logo(self, im, x, y, scale=1, a=1):
        self.txt(im, "实时高斯", x, y, 37 * scale, 755, -0.9 * scale, WHITE, a)
        self.txt(
            im, "2.0", x + 156 * scale, y - 0.4 * scale, 31 * scale, 580, -0.6 * scale, MINT, a, font=NUM
        )

    def disclosure(self, im, t):
        a = 1 - step(23.3, 24.0, t)
        if a <= 0:
            return
        self.txt(im, "模拟演示", 1800, 103, 32, 530, 1.2, (0, 0, 0), 0.86 * a, "r", 3.0)
        self.txt(im, "模拟演示", 1800, 101, 32, 530, 1.2, WHITE, 0.94 * a, "r")

    def project(self, k, model, offset, zoom, roll):
        # Optical calibration of the 16:9 result. Extra horizontal coverage keeps the
        # entire projected scene behind the typography while the virtual lens pans.
        f = model.height / self.height / zoom
        cs = math.cos(roll) * f
        sn = math.sin(roll) * f
        dx = (model.width - cs * self.width - sn * self.height) * 0.5 - offset * cs
        dy = (model.height + sn * self.width - cs * self.height) * 0.5 + offset * sn
        if abs(sn) < 1.0e-7:
            right = min(model.width, dx + cs * self.width)
            bottom = min(model.height, dy + cs * self.height)
            return move_resize(model, self.wh, (max(0, dx), max(0, dy), right, bottom))
        coeffs = (cs, sn, dx, -sn, cs, dy)
        mc = model.convert("RGB").transform(self.wh, Image.Transform.AFFINE, coeffs, BC)
        if model.mode == "RGBA":
            mc.putalpha(model.getchannel("A").transform(self.wh, Image.Transform.AFFINE, coeffs, BC))
        return mc

    def open(self, k):
        t = k / RATE
        i = source(k)
        bg = field(*self.wh, "paper").copy()
        b = ease(59, 84, k)
        if k <= 97:
            model = self.cloud(k)
            offset = self.px(378 * (1 - b))
            if k >= 69:
                roll = read_camera_roll(i) * plunge(k)
                zoom = interp(1.0, 16 / 9 * LENS / 36 / 1.05, plunge(k))
            else:
                zoom = 1 + 0.105263158 * ease(48, 69, k)
                roll = 0
            model = self.project(k, model, offset, zoom, roll)
            composite(bg, model, (0, 0))
            shading(bg, "left", 1.0 - b)
            if 86 <= k <= 97:
                # Recolour the model in order of optical distance to the sensor.
                z = self.depth[i].astype("f") * 0.001
                z[z == 0] = 7.3
                z = z[17:125, :]
                u = step(85, 98, k)
                y, x = np.ogrid[0:1:108j, 0:1:192j]
                phase = 0.48 * np.clip(z / 7.0, 0, 1) + 0.29 * x + 0.19 * (1 - y)
                matt = Image.fromarray(
                    np.uint8(np.clip((1.32 * u - 0.15 - phase) * 3.15 + 0.5, 0, 1) * 255)
                ).resize(self.wh, BC)
                bg = Image.composite(self.camera(i, self.width, True), bg, matt)
        else:
            bg = self.camera(i, self.width, True)
        if t < 2.6:
            self.logo(bg, 110, 99, 1.0, 1 - step(2.0, 2.36, t))
            self.show(bg, "把世界", t, -0.32, 2.33, 108, 482, 146, 770, -4, WHITE, dy=26)
            self.show(bg, "实时记录成", t, -0.21, 2.42, 110, 644, 103, 725, -3, MINT, dy=48, d=0.44)
            self.show(
                bg,
                "3D",
                t,
                -0.226,
                2.45,
                638,
                641,
                120,
                720,
                -5,
                MINT,
                dy=50,
                d=0.41,
                font="arialbd.ttf",
            )
        return bg

    def match_bench(self, k):
        t = k / RATE
        i = source(k)
        if k < 418:
            im = self.camera(i, self.width, True)
        else:
            p = 1.0 - ease(448, 475, k)
            zoom = interp(1.0, 16 / 9 * LENS / 36 / 1.05, p)
            roll = read_camera_roll(i) * p
            if k >= 475:
                zoom = 1 + 0.105263158 * (1 - ease(475, 508, k))
            layer = self.project(k, self.cloud(k), 0, zoom, roll)
            im = field(*self.wh, "paper").copy()
            composite(im, layer, (0, 0))
            if k <= 448:
                rgb = self.camera(i, self.width, True)
                y, x = np.ogrid[0:1:270j, 0:1:480j]
                u = step(418, 448, k)
                q = np.clip((x + 0.11 * (0.5 - y) + 1.17 * u - 1.085) * 29 + 0.5, 0, 1)
                m = Image.fromarray(np.uint8(255 * q * q * (3.0 - 2 * q))).resize(self.wh, BC)
                im = Image.composite(im, rgb, m)
        shading(im, "low", 0.91 * (1 - step(14.92, 15.58, t)))
        shading(im, "high", 0.60 * (1 - step(14.2, 14.6, t)))
        self.show(im, "手机画面", t, 13.44, 14.53, 102, 947, 55, 610, -1, WHITE, dy=35, d=0.32)
        self.show(im, "高斯模型", t, 14.27, 15.49, 1788, 947, 55, 610, -1, WHITE, "r", dy=35, d=0.32)
        return im

    def centre(self, k):
        t = k / RATE
        i = source(k)
        l, r, divide, edge = layout(k, self.s)
        bg = field(*self.wh, "paper").copy()
        if edge > 0:
            p = self.camera(i, edge)
            shading(p, "low", interp(1.06, 0.91, l) if k >= 385 else 1.06)
            shading(p, "high", 0.97 * (1 - l) + (0.60 * l if k >= 385 else 0))
            bg.paste(p)
        if k >= 158 and edge < self.width:
            gap = self.width - edge
            if r > 0 and l == 0:
                vw = gap
                vh = round(interp((1920 - divide) * 2 / 3, 1080, r) * self.s)
            else:
                vw = self.px(1920 - divide)
                vh = round(vw * 2 / 3)
            layer = self.cloud(k)
            m = layer.width
            actual = layer.height * vw / vh
            # Bring the final tracked frame to the free camera's focal length.
            zoom = 0.0
            if 282 <= k < 300:
                zoom = ease(282, 300, k)
            elif 475 <= k < 508:
                zoom = 1 - ease(475, 508, k)
            elif 582 <= k < 600:
                zoom = ease(582, 600, k)
            z = 1 + 0.105263158 * zoom
            crop = (
                max(0, (m - actual / z) / 2),
                layer.height * 0.5 * (1 - 1 / z),
                min(m, (m + actual / z) / 2),
                layer.height * 0.5 * (1 + 1 / z),
            )
            layer = move_resize(layer, (vw, vh), box=crop)
            y = (self.height - vh) // 2
            if r >= 1:
                composite(bg, layer, (edge, y))
            else:
                region = (edge, y, edge + vw, y + vh)
                sheet = bg.crop(region)
                composite(sheet, layer, (0, 0))
                mask = model_fade(vh, y, self.s, r).resize((vw, vh))
                bg.paste(sheet, (edge, y), mask)
        if t < 5.93:
            return bg
        d = edge / self.s
        a = (
            step(5.87, 6.25, t)
            * (1 - step(21.40, 21.92, t))
            * (1 - step(12.49, 12.94, t) + step(16.47, 16.95, t))
        )
        if a > 0:
            self.logo(bg, 94, 101, 1.10, a)
            self.txt(
                bg, "跟随视角" if follow_mode(k) else "自由视角", d + 64, 101, 36, 564, 0.6, MINT, a
            )
            # Tabular digits keep the counter from changing its left margin as it ticks.
            n = format_num(self.data[i]["points"])
            self.txt(bg, n, 1667, 958, 45, 580, 0, WHITE, a, "r", font=NUM)
            self.txt(bg, "高斯点", 1800, 957, 32, 490, 0.45, STEEL, a, "r")
        if l < 0.02:
            self.show(bg, "手机采集", t, 5.93, 9.88, 90, 963, 64, 640, -1.5)
            self.show(bg, "电脑实时建模", t, 6.07, 9.88, d + 62, 963, 64, 640, -1.5)
            self.show(bg, "继续扫描", t, 10.1, 12.80, 90, 953, 62, 650, -1.6)
            self.show(bg, "转动模型", t, 10.24, 12.80, d + 62, 953, 62, 650, -1.6)
            self.show(
                bg, "像不像特斯拉的车机视角？", t, 16.55, 18.93, 90, 953, 59, 636, -1.5, dy=35, d=0.38
            )
            self.show(bg, "转过身", t, 18.98, 21.50, 90, 953, 63, 655, -1.5)
            self.show(bg, "补上另一面", t, 19.22, 21.50, d + 62, 953, 62, 655, -1.5)
        return bg

    def cinema(self, k):
        with Image.open(WORK / ("lens" if self.draft else "beauty") / f"{k:04}.png") as pose:
            if pose.size == self.wh:
                return pose.convert("RGB").filter(grade())
            return pose.resize(self.wh, LZ).convert("RGB").filter(grade())

    def end(self, k):
        t = k / RATE
        phase = ease(23.07, 24.1, t)
        action = ease(26.41, 27.44, t)
        im = field(*self.wh, "paper").copy()
        if k <= 840:
            x = round(self.s * phase * 334 * (1 - action))
            self.show(im, "导出模型", t, 23.5, 26.51, 113, 363, 55, 630, -0.9, WHITE, dy=35)
            self.show(
                im, "PLY", t, 23.67, 26.61, 102, 598, 263, 720, -12, MINT, dy=100, font="arialbd.ttf"
            )
            self.show(
                im,
                format_num(self.data[-1]["points"]) + " 个高斯点",
                t,
                24.11,
                26.49,
                116,
                715,
                42,
                500,
                0.4,
                WHITE,
                dy=42,
            )
            layer = move_resize(self.cloud(k), self.wh)
            composite(im, layer, (x, 0))
        if 823 <= k <= 903:
            photo = self.cinema(k)
            if k <= 840:
                # Aligned model and set. Reveal from the tree to the outer edge of the court.
                y, x = np.ogrid[-0.5:0.5:270j, -0.5:0.5:480j]
                radius = np.sqrt(((x + 0.037) * 1.5) ** 2 + (y - 0.017) ** 2)
                q = np.clip((step(823, 840, k) * 1.32 - 0.195 - radius) * 3.1 + 0.5, 0, 1)
                reveal = Image.fromarray(np.uint8(255 * q * q * (3.0 - 2 * q))).resize(self.wh, BC)
                im = Image.composite(photo, im, reveal)
            else:
                im = photo
            dim = step(834, 850, k)
            if dim:
                im = Image.blend(im, Image.new("RGB", self.wh, INK), 0.38 * dim)
            self.show(im, "把空间带走", t, 27.98, 29.52, 960, 586, 126, 713, -2.8, WHITE, "c", dy=49)
            self.txt(im, "模拟演示", 1800, 101, 32, 530, 1.2, WHITE, alpha(t, 27.69, 29.40), "r")
        if k >= 881:
            im = card(self, field(*self.wh, "paper").copy(), k, im)
        return im

    def frame(self, k):
        t = k / RATE
        if 98 <= k < 144:
            im = self.cinema(k)
            shading(im, "low", interp(0.93, 1.06, step(104, 141, k)))
        elif k < 120:
            im = self.open(k)
            shading(im, "low", step(2.84, 98 / RATE, t) * 0.93)
        elif 406 <= k < 475:
            im = self.match_bench(k)
        # Continue the same orbit once the pane fills the canvas. Begin making
        # room for the PLY text before the twentieth second of the scan ends.
        elif k < 690:
            im = self.centre(k)
        else:
            im = self.end(k)
        self.show(im, "拿起手机，边走边扫。", t, 3.12, 5.57, 98, 923, 96, 702, -2, WHITE, dy=57)
        self.disclosure(im, t)
        return im


def contact(edit, frames, path, w=500, cols=3):
    h = round(w * 9 / 16)
    sheet = Image.new("RGB", (w * cols, h * math.ceil(len(frames) / cols)), (0, 0, 0))
    for j, k in enumerate(frames):
        pic = edit.frame(k)
        small = pic.resize((w, h), LZ)
        sheet.paste(small, ((j % cols) * w, (j // cols) * h))
    sheet.save(WORK / (path + ".jpg"), quality=95, subsampling=0)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("preview")
    ap.add_argument("frames", nargs="+", type=int)
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--draft", action="store_true")
    ap.add_argument("--size", type=int, default=496)
    ap.add_argument("--cols", type=int, default=3)
    ap.add_argument("--folder")
    args = ap.parse_args()
    edit = Edit(args.width, args.draft, args.folder)
    contact(edit, args.frames, args.preview, args.size, args.cols)
