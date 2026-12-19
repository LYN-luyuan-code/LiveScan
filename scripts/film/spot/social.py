"""Social title frames for the spot, using the very same camera and scan as the wide cover."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from base import ROOT, WORK
from compose import LZ, MINT, WHITE, Edit, composite, field, move_resize
from cover import replay
from edit import mask
from PIL import Image

COPY = ("复刻特斯拉车机的", "世界模型", "普通显卡也能跑")
STYLE = ((790, -0.019, WHITE), (862, -0.010, MINT), (733, -0.014, WHITE))


@dataclass(frozen=True)
class Frame:
    size: tuple
    courtyard: tuple
    type_rows: tuple
    fade: tuple = ()


def title(frame, index, x, y, size, center=False):
    weight, spacing, color = STYLE[index]
    ink, _, _ = mask(COPY[index], size, weight, size * spacing)
    left, top, right, bottom = ink.point(lambda v: 255 if v >= 64 else 0).getbbox()
    if center:
        x -= round((right - left) / 2)
    box = (x, y, x + right - left, y + bottom - top)
    assert min(x, y, frame.width - box[2], frame.height - box[3]) >= 40, box
    frame.paste(
        color, (x - left, y - top, x - left + ink.width, y - top + ink.height), ink
    )
    return box


def render(model, layout):
    bg = field(*layout.size, "paper").copy()
    # Measurements are relative to the projected courtyard in the shared 1920x1080 camera.
    x, y, width = layout.courtyard
    scale = width / 998
    assert x > 0 and y > 0 and x + width < bg.width and y + 860 * scale < bg.height
    layer = move_resize(model, (round(1920 * scale), round(1080 * scale)))
    layer = layer.point(
        [min(255, round((i / 255) ** 0.9 * 264)) for i in range(256)] * 3
        + list(range(256))
    )
    composite(bg, layer, (round(x - 475 * scale), round(y - 141 * scale)))
    if layout.fade:
        # Let the approach to the courtyard come back into view under the last line.
        width_fade, *stops = layout.fade
        yy, xx = np.ogrid[: bg.height, : bg.width]
        edge = np.interp(yy, *zip(*stops))
        u = np.clip((xx - edge) / width_fade, 0.0, 1.0)
        opacity = np.uint8(249 * (1 - u * u * (3 - 2 * u)))
        bg.paste((6, 11, 18), (0, 0, *bg.size), Image.fromarray(opacity))
    boxes = [title(bg, i, *row) for i, row in enumerate(layout.type_rows)]
    assert all(a[3] < b[1] for a, b in pairwise(boxes))
    return bg, boxes


def art():
    edit = Edit(1920)
    assert edit.data[-1]["points"] == 335566
    return replay(edit, 800, 164, 3.05)


PORTRAIT = Frame(
    (1080, 1440),
    (92, 626, 896),
    ((540, 84, 116, True), (540, 227, 234, True), (540, 503, 90, True)),
)
LANDSCAPE = Frame(
    (1440, 1080),
    (551, 160, 839),
    ((75, 313, 80), (75, 425, 161), (75, 645, 81)),
    (184, (150, 620), (309, 704), (587, 705), (730, 649), (890, 561)),
)
WIDE = Frame(
    (1920, 1080),
    (873, 136, 990),
    ((107, 288, 99), (107, 432, 197), (109, 707, 83)),
    (258, (0, 864), (1080, 864)),
)


def export():
    camera = art()
    outputs = (
        ("抖音封面-竖版-3x4.jpg", PORTRAIT),
        ("抖音封面-横版-4x3.jpg", LANDSCAPE),
        ("横屏封面-精简版-16x9.jpg", WIDE),
    )
    proofs = Image.new("RGB", (630, 416), (35, 38, 40))
    for name, layout in outputs:
        frame, boxes = render(camera, layout)
        path = ROOT / name
        tmp = WORK / ("pending-" + name)
        frame.save(tmp, quality=97, subsampling=0, optimize=True)
        with Image.open(tmp) as check:
            check.load()
            assert (
                check.format == "JPEG"
                and check.mode == "RGB"
                and check.size == layout.size
            )
            assert not check.getexif()
            for box in boxes:
                values = np.asarray(check.crop(box).convert("L"))
                assert np.percentile(values, 90) - np.percentile(values, 10) > 130
            small = check.resize((312, round(312 * frame.height / frame.width)), LZ)
            if layout is PORTRAIT:
                proofs.paste(small, (0, 0))
            elif layout is LANDSCAPE:
                proofs.paste(small, (318, 0))
            else:
                proofs.paste(small, (318, 240))
        tmp.replace(path)
        print(name, frame.size, boxes, path.stat().st_size)
    proofs.save(WORK / "social-final.png")


if __name__ == "__main__":
    export()
