"""The film's landscape title frame, projected from its reconstruction and camera path."""

import argparse
import json
import math

import numpy as np
from base import RATE, ROOT, SCAN, WORK
from compose import LZ, MINT, STEEL, WHITE, Edit, composite, field, move_resize
from model import Pass, final_orbit
from PIL import Image
from scan import directory
from scipy.ndimage import gaussian_filter1d

from backend.overlay import POINTER, SCREEN, unit_basis
from backend.visibility import with_observations


class Trail:
    """Widen the projected route on the cover, leaving the saved rig untouched."""

    def __init__(self, original):
        self.original = original

    def write(self, strip):
        axis = strip[:, :, :3].mean(axis=1, keepdims=True)
        strip[:, :, :3] = axis + 3.0 * (strip[:, :, :3] - axis)
        strip[:, :, 3:6] = (0.01, 0.74, 0.66)
        strip[:, :, 6] = np.clip(strip[:, :, 6] * 1.55, 0, 1)
        self.original.write(strip)


def replay(edit, at, step, scale):
    """A wide hero shot of the completed scan, with the recorded heading on the same camera."""
    src = directory(edit.draft)
    with np.load(src / f"{SCAN - 2:04}.npz") as f:
        data = with_observations(f["values"], f["observed"])
    with np.load(src / f"rig{step:04}.npz") as f:
        rig = {k: f[k] for k in f.files}
    view = final_orbit(at / RATE)
    center = np.asarray(view[4][:3], "f")
    dist = view[4][3]
    right, up, back = unit_basis(*np.radians(view[:2]))
    heading = math.atan2(-rig["forward"][0], -rig["forward"][2])
    marker = rig["position"] - np.array([0, 0.64, 0], "f")
    engine = Pass(edit.wh, edit.draft)
    try:
        r = engine.render
        guide = r.overlay
        # Size the existing navigation glyph for a reduced mobile thumbnail.
        frag = POINTER.replace(
            "gl_FragCoord.xy-center;", f"(gl_FragCoord.xy-center)/{scale * edit.s:.5f};"
        )
        # Keep anti-aliasing at pixel scale as the glyph grows.
        frag = frag.replace(".30*halo+.53*ring", ".24*halo+.41*ring")
        frag = frag.replace("(-.65,.65,edge)", "(-.20,.20,edge)")
        frag = frag.replace("(1.,3.,edge)", "(1.54,2.12,edge)")
        frag = frag.replace("(.1,1.3,abs", "(.20,.71,abs")
        guide.pointer = r.ctx.program(vertex_shader=SCREEN, fragment_shader=frag)
        guide.indicator = r.ctx.vertex_array(guide.pointer, [])
        r.fb.use()
        guide.floor(
            rig,
            center + back * dist,
            right,
            up,
            back,
            1.05 * edit.height,
            edit.wh,
            marker,
            heading,
        )
        r._render(data, view, rig)
        guide.path = Trail(guide.path)
        # Remove small step-to-step shake only from the enlarged visual trail.
        path = gaussian_filter1d(rig["trail"], 2.25, axis=0, mode="nearest")
        guide.draw({**rig, "trail": path})
        return Image.frombytes("RGBA", edit.wh, r.fb.fb.read(components=4, alignment=1))
    finally:
        engine.close()


def render(edit, at=800, step=164, scale=3.05):
    im = field(*edit.wh, "paper").copy()
    model = move_resize(replay(edit, at, step, scale), (edit.px(1904), edit.px(1071)))
    model = model.point(
        [min(255, round((i / 255) ** 0.90 * 264)) for i in range(256)] * 3
        + list(range(256))
    )
    composite(im, model, (edit.px(402), edit.px(-4)))
    x = np.linspace(0, 1, edit.width)
    opacity = np.clip((0.585 - x) / 0.135, 0, 1)
    opacity = opacity**2 * (3 - 2 * opacity) * 0.97
    matte = Image.fromarray(np.uint8(255 * opacity)[None, :]).resize(edit.wh)
    im.paste((6, 11, 18), (0, 0, *im.size), matte)
    edit.logo(im, 110, 146, 1.35)
    edit.txt(im, "复刻特斯拉车机的", 105, 374, 100, 775, -3.15, WHITE)
    edit.txt(im, "世界模型", 99, 603, 201, 841, -6.0, MINT)
    edit.txt(im, "3D 实时渲染，普通显卡也能跑", 111, 758, 60, 667, -2.0, WHITE)
    if edit.draft:
        edit.txt(im, "手机采集   电脑重建", 111, 950, 42, 580, 0, STEEL)
    else:
        test = json.loads((WORK / "preview-speed.json").read_text(encoding="utf-8"))
        assert test["points"] == edit.data[-1]["points"] and test["size"] == list(
            edit.wh
        )
        assert "RTX 2080" in test["renderer"]
        edit.txt(im, "RTX 2080 实测", 111, 950, 40, 610, 0, STEEL)
        edit.txt(im, "1080p 跟随预览", 425, 950, 40, 545, 0, STEEL)
        edit.txt(im, f"{test['follow']['fps']:.1f} FPS", 723, 950, 40, 670, 0, MINT)
    edit.txt(im, "模拟演示", 1804, 143, 35, 590, 1.1, (0, 0, 0), 0.92, "r", 4.0)
    edit.txt(im, "模拟演示", 1804, 141, 35, 550, 1.1, WHITE, 1.0, "r")
    return im


def export(draft=False):
    edit = Edit(1280, True, "draft2") if draft else Edit(1920)
    poster = render(edit)
    if draft:
        poster.save(WORK / "cover-proof.jpg", quality=95, subsampling=0)
    else:
        poster.save(WORK / "cover.png")
        poster.resize((1920, 1080), LZ).save(
            ROOT / "横屏封面.jpg", quality=96, subsampling=0
        )


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--draft", action="store_true")
    export(arg.parse_args().draft)
