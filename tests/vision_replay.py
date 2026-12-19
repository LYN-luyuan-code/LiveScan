"""Offline TUM RGB-only replay. No reference poses/depth enter the server."""

import argparse
import asyncio
import io
import tarfile
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from backend.indoor import Indoor
from backend.protocol import RGB_HEADER
from backend.server import Studio
from tests.dense import FOLLOW, ORBIT, verify


def frames(path, limit, dim, truth, *, depth_truth=None, landscape=False):
    pngs = {}
    try:
        with tarfile.open(path, mode="r|*") as stream:
            for f in stream:
                if f.name.endswith("/groundtruth.txt") and f.size < 8_000_000:
                    truth.append(np.loadtxt(io.BytesIO(stream.extractfile(f).read())))
                if "/rgb/" in f.name and f.name.endswith(".png") and f.size < 2000000:
                    pngs[float(Path(f.name).stem)] = stream.extractfile(f).read()
                if (
                    depth_truth is not None
                    and "/depth/" in f.name
                    and f.name.endswith(".png")
                    and f.size < 1500000
                ):
                    depth_truth[float(Path(f.name).stem)] = stream.extractfile(f).read()
    except (EOFError, tarfile.ReadError):
        print("Interrupted archive, using complete RGB images only")
    times = sorted(pngs)
    # Use the longest segment with no gaps greater than 0.25 seconds.
    ids = max(
        np.split(np.arange(len(times)), np.flatnonzero(np.diff(times) > 0.25) + 1),
        key=len,
    )
    assert len(ids) >= 8, len(ids)
    for i, idx in enumerate(ids[:limit]):
        ts = times[idx]
        bgr = cv2.imdecode(np.frombuffer(pngs[ts], np.uint8), cv2.IMREAD_COLOR)
        assert bgr.shape[:2] == (480, 640)
        # Apply the same rotation to pixels and calibrated image coordinates.
        img = bgr if landscape else cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
        k = (
            (517.3, 516.5, 318.6, 255.3)
            if landscape
            else (516.5, 517.3, 479 - 255.3, 318.6)
        )
        if dim:
            img = img // 5
        jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 83])[1].tobytes()
        yield (
            RGB_HEADER.pack(
                b"RGS3",
                i,
                round(ts * 1e9),
                img.shape[1],
                img.shape[0],
                *k,
                len(jpg),
            )
            + jpg
        )


def score_depth(frame, stamp, reference, times, landscape):
    # Offline only. Reference samples never enter Studio, the tracker or GPU.
    t = stamp * 1e-9
    index = np.argmin(np.abs(times - t))
    if abs(times[index] - t) > 0.03:
        return None
    truth = cv2.imdecode(
        np.frombuffer(reference[times[index]], np.uint8), cv2.IMREAD_UNCHANGED
    )
    if not landscape:
        truth = cv2.rotate(truth, cv2.ROTATE_90_CLOCKWISE)
    truth = (
        cv2.resize(
            truth, frame.depth.shape[::-1], interpolation=cv2.INTER_NEAREST_EXACT
        )
        / 5000.0
    )
    depth = frame.depth * 0.001
    good = (truth >= 0.3) & (truth < 5)
    compared = good & (depth > 0)
    if compared.sum() < 200:
        return None
    error = np.abs(depth[compared] - truth[compared])
    return (
        np.median(error),
        np.mean(error / truth[compared]),
        compared.sum() / good.sum(),
    )


def score_views(original, adjusted, truth):
    t = np.array([v.stamp * 1e-9 for v in original])
    match = np.abs(t[:, None] - truth[:, 0]).argmin(1)
    good = np.abs(truth[match, 0] - t) < 0.03
    if good.sum() < 3:
        return {}
    y = truth[match[good], 1:4]
    y = y - y.mean(0)
    i, j = np.nonzero(
        (np.linalg.norm(y[:, None] - y, axis=2) < 0.22)
        & (t[good][:, None] - t[good] > 5)
    )

    def score(views):
        x = np.array([v.translation for v in views], float)[good]
        x -= x.mean(0)
        u, _, v = np.linalg.svd(x.T @ y)
        residual = x @ u @ np.diag([1, 1, np.sign(np.linalg.det(u @ v))]) @ v - y
        return {
            "ate_m": round(float(np.sqrt(np.mean(np.sum(residual**2, axis=1)))), 4),
            "revisit_m": round(
                float(
                    np.sqrt(np.mean(np.sum((residual[i] - residual[j]) ** 2, axis=1)))
                ),
                4,
            )
            if len(i)
            else None,
            "endpoint_m": round(float(np.linalg.norm(residual[-1] - residual[0])), 4),
        }

    return {
        "scored_views": int(good.sum()),
        "pairs": len(i),
        "before": score(original),
        "after": score(adjusted),
    }


async def run(args):
    truth = []
    depth_truth = {} if args.depth_score else None
    packets = list(
        frames(
            args.path,
            args.frames,
            args.dim,
            truth,
            depth_truth=depth_truth,
            landscape=args.landscape,
        )
    )[:: args.stride]
    depth_times = np.array(sorted(depth_truth)) if depth_truth else None
    engine = Indoor(not args.cpu)
    s = Studio("testing123", vision=engine)
    try:
        s.source = "phone"
        await s.set_quality({"type": "quality", "preset": args.preset})
        if args.live:
            await s.set_live({"type": "live", "enabled": True})
        stamps = []
        timings = []
        processing = []
        holds = Counter()
        positions = []
        accepted = []
        coview_frames = 0
        revisit_frames = 0
        loop_frames = 0
        loop_moved = loop_merged = 0
        partial_frames = 0
        depth_scores = []
        map_matches = 0
        ai_frames = 0
        last = 0
        images = []
        for i, data in enumerate(packets):
            start = time.perf_counter()
            last, ack = await s.accept(data, last)
            if i % args.render_every == 0 or i == len(packets) - 1:
                images = await asyncio.gather(s.render(FOLLOW), s.render(ORBIT))
            timings.append(1000 * (time.perf_counter() - start))
            processing.append(ack["process_ms"])
            coview_frames += bool(ack.get("coview_matches"))
            revisit_frames += bool(ack.get("revisit_matches"))
            loop_frames += bool(ack.get("loop_moved"))
            loop_moved += ack.get("loop_moved", 0)
            loop_merged += ack.get("loop_merged", 0)
            partial_frames += bool(ack.get("depth_partial"))
            map_matches += ack.get("map_matches", 0)
            ai_frames += bool(ack.get("ai_matches"))
            stamps.append(last)
            if ack["reason"]:
                holds[ack["reason"]] += 1
            else:
                positions.append(s.tracker.previous.translation)
                accepted.append(last * 1e-9)
                if depth_times is not None and i % 4 == 0:
                    score = score_depth(
                        s.tracker.previous,
                        last,
                        depth_truth,
                        depth_times,
                        args.landscape,
                    )
                    if score is not None:
                        depth_scores.append(score)
            if s.points and len(stamps) == len(packets):
                for image in images:
                    verify(image)
        if args.surface:
            if args.live:
                raise ValueError("Use normal accumulation for the surface replay")
            from backend.detail import preview
            from backend.glb import to_glb
            from backend.surface import reconstruct

            archive = s.archive.snapshot()
            start = time.perf_counter()
            mesh, adjusted = await asyncio.get_running_loop().run_in_executor(
                s.detail_pool, reconstruct, archive, args.preset
            )
            s.detail = preview(mesh, adjusted, s.rig)
            s.changed()
            result = {
                "surface_seconds": round(time.perf_counter() - start, 2),
                "views": len(archive),
                "textured": mesh.views,
                "triangles": len(mesh.faces),
                "step_mm": round(mesh.spacing * 1000, 2),
                "cross_links": mesh.loops,
            }
            if truth:
                result.update(score_views(archive, adjusted, truth[0]))
            print(result, flush=True)
            for view in (FOLLOW, ORBIT):
                verify(await s.render(view))
            if args.output:
                args.output.with_suffix(".jpg").write_bytes(
                    await s.render((0, 0, 1.65, "orbit"))
                )
                args.output.with_suffix(".glb").write_bytes(
                    await asyncio.to_thread(to_glb, mesh)
                )
        # Reference trajectory is used only for offline scoring after reconstruction.
        # Fit a rigid frame change, no scale correction, excluding held frames.
        metrics = {}
        if truth and len(positions) >= 8:
            gt = truth[0]
            indices = np.argmin(np.abs(gt[:, 0, None] - accepted), axis=0)
            keep = np.abs(gt[indices, 0] - accepted) < 0.03
            if keep.sum() >= 8:
                X = np.array(positions)[keep].astype(float)
                Y = gt[indices[keep], 1:4]
                X -= X.mean(axis=0)
                Y -= Y.mean(axis=0)
                U, _, V = np.linalg.svd(X.T @ Y)
                rot = U @ np.diag([1.0, 1.0, np.sign(np.linalg.det(U @ V))]) @ V
                errors = np.linalg.norm(X @ rot - Y, axis=1)
                metrics = {
                    "scored": len(errors),
                    "ate_rmse_m": round(float(np.sqrt(np.mean(errors**2))), 4),
                }
                # Relative position error across revisits separated by enough
                # time to accumulate drift. World alignment is rigid only.
                t = np.asarray(accepted)[keep]
                past, now = np.nonzero(
                    np.triu(np.linalg.norm(Y[:, None] - Y, axis=2) < 0.22, 1)
                )
                distant = t[now] - t[past] > 5.0
                prior, later = past[distant], now[distant]
                if len(prior):
                    residual = (X[later] - X[prior]) @ rot - (Y[later] - Y[prior])
                    metrics.update(
                        revisit_pairs=len(prior),
                        revisit_rmse_m=round(
                            float(np.sqrt(np.mean(np.sum(residual**2, axis=1)))), 4
                        ),
                    )
        if depth_scores:
            absolute, relative, coverage = np.median(depth_scores, axis=0)
            metrics.update(
                depth_scored_frames=len(depth_scores),
                depth_median_abs_m=round(float(absolute), 4),
                depth_frame_absrel=round(float(relative), 4),
                depth_coverage=round(float(coverage), 4),
            )
        print(
            {
                **metrics,
                "rgb_only": True,
                "dim": args.dim,
                "landscape": args.landscape,
                "provider": engine.provider,
                "model": getattr(engine, "model_name", "depth-anything-v2"),
                "precision": engine.precision,
                "learned_provider": engine.features.provider
                if engine.features
                else None,
                "coview_frames": coview_frames,
                "ai_frames": ai_frames,
                "revisit_frames": revisit_frames,
                "loop_frames": loop_frames,
                "loop_moved": loop_moved,
                "loop_merged": loop_merged,
                "partial_frames": partial_frames,
                "map_matches": map_matches,
                "frames": len(stamps),
                "seconds": round((stamps[-1] - stamps[0]) / 1e9, 2),
                "merged": s.tracker.integrated,
                "hold": dict(holds),
                "points": s.stored,
                "motion_span_m": np.round(np.ptp(positions, axis=0), 3).tolist()
                if positions
                else [],
                "processing_ms": np.round(
                    np.percentile(processing, [50, 95]), 1
                ).tolist(),
                "p50_p95_ms": np.round(np.percentile(timings, [50, 95]), 1).tolist(),
            }
        )
        assert s.stored > 1000 and not s.removed
    finally:
        await s.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--frames", type=int, default=90)
    parser.add_argument("--stride", type=int, default=1)
    parser.add_argument("--dim", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--cpu", action="store_true")
    parser.add_argument("--preset", default="balanced")
    parser.add_argument("--render-every", type=int, default=1)
    parser.add_argument("--landscape", action="store_true")
    parser.add_argument("--depth-score", action="store_true")
    parser.add_argument("--surface", action="store_true")
    parser.add_argument("--output", type=Path)
    asyncio.run(run(parser.parse_args()))
