"""Crop the native Cycles frame only after the 16:9 shot has been laid out."""

from base import RATE, ease, interp, step


def camera_box(i, fullwidth, name="main"):
    # Keep the tree, bench and urn inside the changing aperture.
    keys = [
        (0, 0.49),
        (39, 0.43),
        (78, 0.575),
        (112, 0.64),
        (158, 0.433),
        (191, 0.32),
        (211, 0.40),
        (239, 0.65),
        (270, 0.69),
        (295, 0.58),
        (323, 0.52),
        (348, 0.49),
        (366, 0.465),
        (392, 0.358),
        (416, 0.56),
        (441, 0.499),
        (467, 0.55),
        (499, 0.378),
        (537, 0.40),
        (565, 0.65),
        (600, 0.60),
    ]
    idx = 0
    while idx < len(keys) - 2 and i > keys[idx + 1][0]:
        idx += 1
    a, x = keys[idx]
    b, y = keys[idx + 1]
    u = interp(x, y, step(a, b, i))
    if name == "tease":
        u = 0.5
    w = min(1.0, fullwidth / 1440.0)
    h = min(1.0, 1440.0 / max(1.0, fullwidth))
    top = (1 - h) * 0.50
    return (1 - w) * u, top, w, h


def layout(k, scale):
    t = k / RATE
    l = 1 - ease(5.28, 6.16, t) if k < 300 else ease(385, 406, k) if k <= 406 else 0
    r = ease(21.63, 22.91, t) if k >= 520 else 1 - ease(476, 506, k) if k >= 475 else 0
    turn = ease(9.73, 10.84, t) - ease(13.4, 14.33, t)
    close = ease(15.44, 16.26, t) - ease(18.72, 19.7, t)
    divide = 830 - 116 * turn + 127 * close
    edge = round(interp(divide * (1 - r), 1920, l) * scale)
    return l, r, divide, edge


def aperture(i):
    """Return the exact area of the simulated phone imaged in the finished film."""
    k = i + 120
    if 188 <= i <= 199 or 406 <= k <= 448:
        return camera_box(i, 1920, "tease")
    if 144 <= k <= 405 or 475 <= k < 690:
        edge = layout(k, 1)[-1]
        if edge > 0:
            return camera_box(i, edge)
    return None


def border(i):
    # Support both the depth reveal and the tracking pane with native pixels.
    # Blender counts border y from the bottom, the film editor counts from the top.
    region = aperture(i)
    if region is None:
        return None
    x, y, w, h = region
    if 188 <= i <= 199:
        return (0.0, 0.0, 1.0, 1.0)
    pad = 60
    return (
        max(0.0, x - pad / 2880),
        max(0.0, 1 - y - h - pad / 2160),
        min(1.0, x + w + pad / 2880),
        min(1.0, 1 - y + pad / 2160),
    )


def plate(i):
    from base import WORK

    f = WORK / "camera" / f"{i:04}.png"
    if f.is_file():
        return f
    full = WORK / "panels" / f"{i:04}.png"
    return full if full.is_file() else WORK / "panels_hd" / f"{i:04}.png"


def plate_size(i):
    # The opening of the long, wide bench shot uses the full 1920-pixel sensor width.
    box = aperture(i)
    return (1920, 1440) if box and box[3] < 1 else (1440, 1080)
