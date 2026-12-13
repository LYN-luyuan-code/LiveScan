"""Produce one landscape cover from the actual exported courtyard, with matching type."""

import argparse

import numpy as np
from base import ROOT, WORK
from compose import LZ, MINT, WHITE, Edit, composite, field, move_resize
from PIL import Image


def render(edit):
    im = field(*edit.wh, "paper").copy()
    # The dolly is still holding the entire reconstruction at this angle.
    model = move_resize(edit.cloud(800), (edit.px(1862), edit.px(1048)))
    model = model.point(
        [min(255, round((i / 255) ** 0.91 * 262)) for i in range(256)] * 3 + list(range(256))
    )
    composite(im, model, (edit.px(376), edit.px(15)))
    x = np.linspace(0, 1, edit.width)
    opacity = np.clip((0.68 - x) / 0.45, 0, 1) * 0.963 * 0.68
    matte = Image.fromarray(np.uint8(255 * opacity)[None, :]).resize(edit.wh)
    im.paste((5, 10, 17), (0, 0, *im.size), matte)
    edit.logo(im, 136, 155, 1.45, 1.0)
    edit.txt(im, "把世界", 126, 487, 154, 795, -5.0, WHITE)
    edit.txt(im, "实时记录成", 128, 667, 106, 753, -3.6, MINT)
    edit.txt(im, "3D", 672, 664, 125, 700, -5.0, MINT, font="arialbd.ttf")
    edit.txt(im, "手机采集   电脑重建", 138, 932, 43, 510, 0.6, WHITE)
    edit.txt(im, "模拟演示", 1784, 149, 34, 590, 1.1, (0, 0, 0), 0.85, "r", 4.0)
    edit.txt(im, "模拟演示", 1784, 147, 34, 550, 1.1, WHITE, 1.0, "r")
    return im


def export(draft=False):
    edit = Edit(1280, True, "draft2") if draft else Edit(1920)
    poster = render(edit)
    if draft:
        poster.save(WORK / "cover-proof.jpg", quality=95, subsampling=0)
    else:
        poster.save(WORK / "cover.png")
        poster.resize((1920, 1080), LZ).save(ROOT / "横屏封面.jpg", quality=96, subsampling=0)


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--draft", action="store_true")
    export(arg.parse_args().draft)
