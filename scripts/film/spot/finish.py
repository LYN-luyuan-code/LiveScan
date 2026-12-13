"""Offline 16:9 master plus a small private edit proof. No playback or network calls."""

import argparse
import os
import subprocess as sp
import time
import wave
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import imageio_ffmpeg
from base import DELIVERY, DEST, FILM, RATE, SCAN, TITLE, WORK
from closing import wordmark
from compose import Edit
from framing import aperture, plate
from model import needs
from PIL import Image
from render import flags
from scan import rgbpath


def target(draft=False):
    return WORK / "preview.mp4" if draft else DEST


def encoder_flags():
    opts = flags()
    if os.name == "nt":
        opts["creationflags"] = sp.CREATE_NO_WINDOW | sp.NORMAL_PRIORITY_CLASS
    return opts


def ready(ed, part):
    # No missing shot, subsampled proxy or leftover from another format in the master.
    w, h = ed.wh
    assert (w, h) == ((1280, 720) if ed.draft else DELIVERY)
    assert len(ed.data) == SCAN
    assert len([p for p in ed.data if p["accepted"]]) == SCAN // 2
    folder = WORK / ("lens" if ed.draft else "beauty")
    lenses = range(98, 144) if part == "body" else range(823, 904)
    for k in lenses:
        with Image.open(folder / f"{k:04}.png") as f:
            assert f.size == (w, h) and f.mode == "RGB", (f.filename, f.size, f.mode)
    for k in range(FILM):
        if not needs(k):
            continue
        with Image.open(ed.folder / f"{k:04}.png") as f:
            assert f.size == ((int(1.42 * w) if k < 98 else w), h), (f.filename, f.size)
    for i in range(SCAN):
        with Image.open(rgbpath(i, ed.draft)) as f:
            allowed = {(1080, 810)} if ed.draft else {(2880, 2160), (768, 576), (384, 288)}
            assert f.size in allowed and f.mode == "RGB", (f.filename, f.size)
        if not ed.draft and aperture(i):
            with Image.open(plate(i)) as visible:
                assert (
                    visible.size in {(2880, 2160), (1920, 1440), (1440, 1080)} and visible.mode == "RGB"
                )
    with wave.open(str(WORK / "stone-and-sea.wav"), "rb") as a:
        assert (a.getnchannels(), a.getframerate(), a.getnframes()) == (2, 48000, FILM * 48000 // RATE)
    print(
        "Preflight OK",
        w,
        h,
        "lens",
        len(lenses),
        "scan",
        SCAN,
        "model",
        sum(map(needs, range(FILM))),
        flush=True,
    )


def picture_stream(ed, frames, workers):
    # Keep at most a few pictures in RAM and write them strictly in order.
    if frames.stop == FILM:
        wordmark(ed)
    queue = deque()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i in frames:
            queue.append((i, pool.submit(ed.frame, i)))
            if len(queue) > workers:
                n, v = queue.popleft()
                yield n, v.result()
        while queue:
            n, v = queue.popleft()
            yield n, v.result()


def chunk(draft, part):
    return WORK / (("preview" if draft else "master") + "-" + part + ".mp4")


def render_part(draft, part, workers):
    frames = range(27 * RATE) if part == "body" else range(27 * RATE, FILM)
    out = chunk(draft, part)
    name = out.stem
    temp = WORK / f"{name}.pending.mp4"
    ed = Edit(1280 if draft else DELIVERY[0], draft, "draft2" if draft else "passes")
    ready(ed, part)
    w, h = ed.wh
    exe = imageio_ffmpeg.get_ffmpeg_exe()
    video = [
        "-filter_threads",
        "3",
        "-vf",
        "scale=in_range=full:out_range=tv:out_color_matrix=bt709:flags=accurate_rnd+full_chroma_int,format=yuv420p,setsar=1,setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
        "-color_range",
        "tv",
        "-color_primaries",
        "bt709",
        "-colorspace",
        "bt709",
        "-color_trc",
        "bt709",
        "-c:v",
        "libx264",
        "-threads",
        "3" if draft else "9",
        "-preset",
        "veryfast" if draft else "medium",
        "-crf",
        "17" if draft else "15",
        "-maxrate",
        "20M" if draft else "32M",
        "-bufsize",
        "40M" if draft else "64M",
        "-profile:v",
        "high",
        "-level:v",
        "4.1",
        "-pix_fmt",
        "yuv420p",
        "-g",
        "60",
        "-keyint_min",
        "15",
        "-force_key_frames",
        "3.2,6,10,13.5,15,17,20,22.9,24" if part == "body" else "1,3.3",
        "-x264-params",
        "aq-mode=3:aq-strength=0.9:ref=4:deblock=-1,-1",
        "-video_track_timescale",
        "30000",
        "-bsf:v",
        "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0",
    ]
    cmd = [
        exe,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-xerror",
        "-y",
        "-f",
        "rawvideo",
        "-pixel_format",
        "rgb24",
        "-video_size",
        f"{w}x{h}",
        "-framerate",
        str(RATE),
        "-i",
        "pipe:0",
        "-map",
        "0:v:0",
        "-an",
        "-map_metadata",
        "-1",
        *video,
        str(temp),
    ]
    log = WORK / f"{name}.encode.log"
    start = time.monotonic()
    with (
        log.open("wb") as stream,
        sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=stream, **encoder_flags()) as proc,
    ):
        try:
            for i, pic in picture_stream(ed, frames, workers):
                assert pic.mode == "RGB" and pic.size == (w, h), (i, pic.size, pic.mode)
                proc.stdin.write(pic.tobytes())
                if i % 60 == 59 or i == frames.stop - 1:
                    print(
                        name,
                        i + 1,
                        "through",
                        frames.stop,
                        round(time.monotonic() - start, 1),
                        "s",
                        flush=True,
                    )
            proc.stdin.close()
            code = proc.wait()
        except BaseException:
            if proc.poll() is None:
                proc.terminate()
            proc.wait()
            if log.stat().st_size:
                print(log.read_text(errors="replace")[-1800:])
            raise
    if code or not temp.stat().st_size:
        raise RuntimeError(log.read_text(errors="replace")[-1800:])
    os.replace(temp, out)
    print(
        out.name, out.stat().st_size, "bytes", round(time.monotonic() - start, 2), "seconds", flush=True
    )


def join(draft):
    name = "preview" if draft else "master"
    manifest = WORK / (name + ".ffconcat")
    first = chunk(draft, "body")
    last = chunk(draft, "tail")
    assert first.is_file() and last.is_file()
    manifest.write_text(
        f"ffconcat version 1.0\nfile {first.name}\nduration 27\nfile {last.name}\nduration 5\n",
        encoding="ascii",
    )
    out = target(draft)
    tmp = WORK / (name + ".pending.mp4")
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-xerror",
        "-y",
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        str(manifest),
        "-i",
        str(WORK / "stone-and-sea.wav"),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-map_metadata",
        "-1",
        "-c:v",
        "copy",
        "-video_track_timescale",
        "30000",
        "-c:a",
        "aac",
        "-b:a",
        "256k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-af",
        "volume=-3.1dB",
        "-metadata",
        f"title={TITLE}",
        "-movflags",
        "+faststart",
        str(tmp),
    ]
    sp.run(cmd, check=True, **encoder_flags())
    os.replace(tmp, out)
    print(out.name, out.stat().st_size, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--draft", action="store_true")
    parser.add_argument("--part", choices=["body", "tail", "join", "all"], default="all")
    parser.add_argument("--workers", type=int, choices=range(1, 6), default=3)
    args = parser.parse_args()
    for part in ("body", "tail"):
        if args.part in (part, "all"):
            render_part(args.draft, part, args.workers)
    if args.part in ("all", "join"):
        join(args.draft)
