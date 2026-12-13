"""Start a background Cycles job. Optional CPU worker with separate scratch files."""

import argparse
import os
import subprocess as sp
import time

from base import SCAN, WORK
from framing import aperture, plate_size
from PIL import Image
from render import flags, work


def has_frame(file, size):
    if not file.is_file():
        return False
    try:
        with Image.open(file) as img:
            if img.size != size or img.mode != "RGB":
                raise ValueError(f"Expected RGB {size}, found {img.mode} {img.size} in {file.name}")
            img.verify()
    except (OSError, SyntaxError) as exc:
        raise RuntimeError(
            f"Interrupted PNG found. Set this frame aside before resuming: {file.name}"
        ) from exc
    return True


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument("folder")
    arg.add_argument("width", type=int)
    arg.add_argument("samples", type=int)
    arg.add_argument("frames", nargs="*")
    arg.add_argument("--cinema", action="store_true")
    arg.add_argument("--cpu", action="store_true")
    arg.add_argument("--threads", type=int)
    arg.add_argument("--blur", type=float, default=0.40)
    args = arg.parse_args()
    frames = []
    for r in args.frames:
        frames.extend(range(*map(int, r.split(":"))) if ":" in r else [int(r)])
    if not frames:
        frames = list(range(SCAN))
    if args.folder in ("panels", "sensor", "panels_hd", "sensor_hd"):
        frames = [i for i in frames if not (WORK / "camera" / f"{i:04}.png").is_file()]
    if args.folder in ("panels_hd", "sensor_hd"):
        existing = WORK / args.folder.split("_")[0]
        frames = [i for i in frames if not (existing / f"{i:04}.png").is_file()]
    if args.folder.startswith("panels"):
        frames = [i for i in frames if aperture(i)]
    dest = WORK / args.folder
    dest.mkdir(exist_ok=True, parents=True)
    size = (args.width, args.width * (9 if args.cinema else 12) // 16)
    frames = [
        i
        for i in dict.fromkeys(frames)
        if not has_frame(dest / f"{i:04}.png", plate_size(i) if args.folder == "panels_hd" else size)
    ]
    if not frames:
        return
    exe = os.environ.get("BLENDER_BIN") or str(next((work / "engine").glob("*/blender.exe")))
    threads = str(args.threads or (10 if args.cpu else 6))
    env = dict(os.environ, OMP_NUM_THREADS=threads, OPENBLAS_NUM_THREADS="1", FILM_THREADS=threads)
    env["SPOT_CPU_PARTS"] = "1" if args.cpu else "0"
    if args.cpu:
        env["FILM_DEVICE"] = "CPU"
    env.pop("PYTHONPATH", None)
    name = WORK / (args.folder + (".cpu" if args.cpu else "") + ".log")
    cmd = [
        exe,
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--offline-mode",
        "-t",
        threads,
        "--python-exit-code",
        "1",
        "-P",
        "scripts/film/spot/set.py",
        "--",
        args.folder,
        str(args.width),
        str(args.samples),
        str(args.blur),
        str(int(args.cinema)),
        ",".join(map(str, frames)),
    ]
    print("Cycles", args.folder, len(frames), "frames", time.ctime(), flush=True)
    hidden = flags()
    if os.name == "nt":
        hidden["creationflags"] = sp.CREATE_NO_WINDOW | sp.NORMAL_PRIORITY_CLASS
    with name.open("ab") as f:
        rc = sp.call(cmd, env=env, stdout=f, stderr=f, **hidden)
    if rc:
        print(name.read_text(errors="replace")[-2200:])
        raise SystemExit(rc)
    print("Rendered", args.folder, len(list(dest.glob("????.png"))), time.ctime(), flush=True)
    missing = [
        i
        for i in frames
        if not has_frame(dest / f"{i:04}.png", plate_size(i) if args.folder == "panels_hd" else size)
    ]
    if missing:
        raise SystemExit("INCOMPLETE " + str(missing[:5]))


if __name__ == "__main__":
    main()
