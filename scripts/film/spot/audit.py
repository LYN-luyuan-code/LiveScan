"""Read the encoded 16:9 file back. Check all frames, PTS, colour tags, mix and map figures."""

import argparse
import json
import math
import re
import shutil
import subprocess as sp
from fractions import Fraction
from itertools import pairwise

import imageio_ffmpeg
import numpy as np
from base import DELIVERY, FILM, RATE, ROOT, SCAN, TITLE, WORK, ar_pose
from finish import target
from PIL import Image
from render import flags
from scan import directory


def run(args, exe=None):
    cmd = [exe] if exe else [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-xerror"]
    p = sp.run(cmd + list(map(str, args)), capture_output=True, check=False, **flags())
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace")[-1500:])
    return p.stdout, p.stderr.decode(errors="replace")


def metadata(clip, draft):
    exe = shutil.which("ffprobe")
    if exe is None:
        raise RuntimeError("ffprobe must be on PATH")
    raw, _ = run(["-v", "error", "-show_format", "-show_streams", "-print_format", "json", clip], exe)
    obj = json.loads(raw)
    video, audio = obj["streams"]
    w, h = (1280, 720) if draft else DELIVERY
    assert (video["width"], video["height"]) == (w, h)
    assert video["pix_fmt"] == "yuv420p" and video["sample_aspect_ratio"] == "1:1"
    assert video["display_aspect_ratio"] == "16:9" and video["codec_name"] == "h264"
    assert video["profile"] == "High" and video["color_range"] == "tv"
    assert all(video[x] == "bt709" for x in ("color_primaries", "color_transfer", "color_space"))
    assert int(video["nb_frames"]) == FILM and Fraction(video["avg_frame_rate"]) == RATE
    assert Fraction(video["r_frame_rate"]) == RATE
    assert audio["codec_name"] == "aac" and audio["channels"] == 2 and audio["sample_rate"] == "48000"
    for tr in (audio, video):
        assert abs(float(tr["duration"]) - FILM / RATE) < 1 / 48000
        assert abs(float(tr["start_time"])) < 1 / 48000
    assert abs(float(obj["format"]["duration"]) - FILM / RATE) < 1 / 48000
    assert obj["format"]["tags"]["title"] == TITLE
    with clip.open("rb") as f:
        data = f.read(4 * 1024 * 1024)
        assert 0 < data.index(b"moov") < data.index(b"mdat")
    stamps = (
        run(["-v", "error", "-i", clip, "-map", "0:v", "-c", "copy", "-f", "framecrc", "-"])[0]
        .decode()
        .splitlines()
    )
    clock = Fraction(next(line.split()[-1] for line in stamps if line.startswith("#tb 0:")))
    ts = sorted(int(line.split(",")[2]) * clock for line in stamps if line.startswith("0,"))
    assert ts == [Fraction(k, RATE) for k in range(FILM)]
    return {
        "width": w,
        "height": h,
        "fps": RATE,
        "frames": FILM,
        "seconds": FILM / RATE,
        "bytes": clip.stat().st_size,
        "video_kbps": round(int(video["bit_rate"]) / 1000),
        "audio_kbps": round(int(audio["bit_rate"]) / 1000),
        "video": "H.264 High / 4:2:0 / BT.709 / square",
        "audio": "AAC / stereo / 48000",
        "pts_checked": len(ts),
        "fast_start": True,
    }


def sound(clip):
    _, out = run(["-i", clip, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"])
    desc = out.split("Summary:")[-1]
    loud = float(re.search(r"I:\s*([-.\d]+) LUFS", desc)[1])
    peak = float(re.search(r"Peak:\s*([-.\d]+) dBFS", desc)[1])
    assert -15.1 <= loud <= -12.9 and peak < -1, (loud, peak)
    pcm, _ = run(["-v", "error", "-i", clip, "-vn", "-f", "f32le", "pipe:1"])
    music = np.frombuffer(pcm, dtype="<f4").reshape(-1, 2)[: 48000 * FILM // RATE]
    assert len(music) == 48000 * FILM // RATE and np.isfinite(music).all()
    db = 20 * np.log10(np.maximum(np.sqrt(np.mean(music.reshape(-1, 24000, 2) ** 2, axis=1)), 1e-8))
    assert np.min(db[:-1]) > -46
    correlation = float(np.corrcoef(music.T)[0, 1])
    assert 0.05 < correlation < 0.9999
    assert abs(music[-1000:]).max() < 0.02
    return {
        "LUFS": loud,
        "true_peak_dBTP": peak,
        "stereo_corr": round(correlation, 4),
        "min_half_second_RMS_before_fade": round(float(db[:-1].min()), 2),
    }


def review(clip, prefix):
    w, h = 320, 180
    raw, _ = run(
        [
            "-loglevel",
            "error",
            "-threads",
            "3",
            "-i",
            clip,
            "-filter_threads",
            "2",
            "-vf",
            f"scale={w}:{h}:flags=area",
            "-an",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "pipe:1",
        ]
    )
    vid = np.frombuffer(raw, np.uint8).reshape((-1, h, w, 3))
    assert len(vid) == FILM
    for name, ids, n in [
        ("story", list(range(12, FILM, 30)), 4),
        (
            "cuts",
            [
                0,
                61,
                69,
                78,
                86,
                90,
                94,
                98,
                116,
                143,
                162,
                174,
                192,
                244,
                299,
                302,
                315,
                333,
                362,
                389,
                401,
                406,
                418,
                425,
                430,
                436,
                448,
                465,
                474,
                475,
                493,
                512,
                554,
                599,
                601,
                609,
                632,
                659,
                692,
                746,
                799,
                809,
                823,
                830,
                836,
                847,
                878,
                885,
                891,
                895,
                900,
                904,
                909,
                914,
                927,
                959,
            ],
            7,
        ),
    ]:
        sheet = Image.new("RGB", (n * w, math.ceil(len(ids) / n) * h))
        for j, k in enumerate(ids):
            sheet.paste(Image.fromarray(vid[k]), (j % n * w, j // n * h))
        sheet.save(WORK / (prefix + "-" + name + ".jpg"), quality=96, subsampling=0)
    # The end lockup is held deliberately. The moving part cannot contain a blank or a freeze.
    luma = [frame.mean(axis=2, dtype="f") for frame in vid]
    contrast = np.array([a.std() for a in luma])
    drift = np.array([np.abs(b - a).mean() for a, b in pairwise(luma)])
    peak = np.argsort(-drift)[:12]
    seams = {
        str(i): round(float(drift[i - 1]), 2)
        for i in [69, 98, 144, 300, 338, 406, 475, 600, 690, 720, 810, 841]
    }
    stalls = (np.flatnonzero(drift[:907] < 0.002) + 1).tolist()
    report = {
        "frames_decoded": len(vid),
        "min_contrast": round(float(contrast.min()), 2),
        "min_contrast_at": int(contrast.argmin()),
        "motion_peak": [(int(k + 1), round(float(drift[k]), 2)) for k in peak],
        "near_still_before_end_card": stalls,
        "selected_cut_changes": seams,
    }
    print("Image", json.dumps(report), flush=True)
    # Detect an unexpected cut or a missing half of the dual-view layout.
    minimum = 999.0
    for a, b in [(191, 383), (514, 642)]:
        for frame in luma[a:b]:
            for part in [frame[18:150, 7:110], frame[28:145, 160:312]]:
                minimum = min(minimum, float(np.std(part)))
    assert minimum > 5, minimum
    assert min(contrast) > 6, report
    assert not (set(stalls) & {i - 1 for i in stalls}), stalls
    report["dual_view_min_contrast"] = round(minimum, 2)
    return report


def reconstruction(draft):
    data = json.loads((directory(draft) / "metrics.json").read_text(encoding="utf-8"))
    assert len(data) == SCAN
    for i, m in enumerate(data):
        assert m["index"] == i and m["spacing_mm"] == 12 and m["preview"] == m["points"]
        if i % 2 == 0:
            assert m["accepted"] > 0
        else:
            assert m["accepted"] == 0 and m["points"] == data[i - 1]["points"]
    points = np.stack([ar_pose(i)[0] for i in range(SCAN)])
    motion = np.linalg.norm(np.diff(points, axis=0), axis=1)
    info = {
        "source": "synthetic RGB-D",
        "poses": len(data),
        "integrations": sum(m["accepted"] > 0 for m in data),
        "distance_m": round(float(motion.sum()), 3),
        "voxel_mm": 12,
        "points": data[-1]["points"],
        "keyframes": {i: data[i]["points"] for i in [0, 60, 179, 298, 360, 479, 599]},
    }
    if not draft:
        header, body = (WORK / "Courtyard.ply").read_bytes().split(b"end_header\n", 1)
        n = int(re.search(rb"element vertex (\d+)", header)[1])
        assert b"binary_little_endian 1.0" in header and header.count(b"property float ") == 17
        assert n == data[-1]["points"] and len(body) == 68 * n
        values = np.frombuffer(body, "<f4").reshape(n, 17)
        assert np.isfinite(values).all()
        assert np.allclose(np.linalg.norm(values[:, 13:], axis=1), 1, atol=1e-5)
        info["ply_vertices"] = n
        poster = ROOT / "横屏封面.jpg"
        with Image.open(poster) as img:
            img.load()
            assert img.format == "JPEG" and img.mode == "RGB" and img.size == (1920, 1080)
        info["poster_bytes"] = poster.stat().st_size
    return info


def audit(draft):
    clip = target(draft)
    prefix = "preview" if draft else "master"
    sections = {}
    for key, fn, args in [
        ("media", metadata, [clip, draft]),
        ("sound", sound, [clip]),
        ("map", reconstruction, [draft]),
        ("image", review, [clip, prefix]),
    ]:
        sections[key] = fn(*args)
        if key != "image":
            print(key, json.dumps(sections[key]), flush=True)
    (WORK / f"{prefix}-audit.json").write_text(
        json.dumps(sections, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("PASS", clip.name)


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--draft", action="store_true")
    audit(arg.parse_args().draft)
