import argparse
import asyncio
import hmac
import io
import ipaddress
import json
import logging
import secrets
import socket
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import psutil
import qrcode
from aiohttp import WSMsgType, web
from PIL import Image

from . import desktop_events
from .camera import Camera
from .clean import SurfaceFilter, selected
from .demo import packet
from .detail import Archive, preview
from .dual import DualCamera
from .export import to_ply
from .fusion import Map
from .glb import to_glb
from .live import DEFAULT_RADIUS, RADII, LiveMap
from .pc_input import LocalInput
from .precision import PROFILES
from .protocol import MAX_PACKET, capture_reference, decode, gravity_reference
from .render import Renderer
from .surface import reconstruct
from .tracking import Tracker

ROOT = Path(__file__).resolve().parents[1]


class Pairing:
    """Keep just the latest LAN reachability and app connection outcome, in RAM."""

    def __init__(self):
        self.probe = self.attempt = None
        self.event = "none"

    def observe(self, request, event):
        peer = request.remote
        sock = request.transport
        local = sock.get_extra_info("sockname") if sock else None
        if (
            not peer
            or ipaddress.ip_address(peer).is_loopback
            or (local and peer == local[0])
        ):
            return
        if event == "health":
            self.probe = time.monotonic()
        elif request.path == "/ws/scan" or (
            request.path == "/ws/view"
            and "X-Scan-Key" in request.headers
            and event not in ("online", "closed")
        ):
            self.event = event
            self.attempt = time.monotonic()

    def status(self):
        now = time.monotonic()

        def age(when):
            return int(now - when) if when is not None and now - when < 120 else None

        elapsed = age(self.attempt)
        return {
            "probe_s": age(self.probe),
            "app_s": elapsed,
            "event": self.event if elapsed is not None else "none",
        }


class Studio:
    def __init__(self, key, depth=None, vision=None):
        self.key = key
        self.pairing = Pairing()
        self.depth = depth
        self.vision = vision
        self.inference = ThreadPoolExecutor(1) if vision is not None else None
        self.gpu = ThreadPoolExecutor(1)
        self.renderer = self.gpu.submit(Renderer).result()
        # GL contexts are thread-affine. Depth processing must not compete
        # with JPEG encoding in the renderer's work queue.
        self.worker = ThreadPoolExecutor(1)
        self.filter = self.worker.submit(SurfaceFilter).result()
        self.far = 5.0
        self.scanner = None
        self.pc = LocalInput(self)
        self.viewers = 0
        self.listeners = set()
        self.render_cache = {}
        self.revision = 0
        self.map_lock = asyncio.Lock()
        self.live_mode = False
        self.live_radius = DEFAULT_RADIUS
        self.next_quality = "balanced"
        self.detail_pool = ThreadPoolExecutor(1)
        self.detail_job = None
        self.reset()

    def new_cloud(self, live):
        profile = PROFILES[self.next_quality]
        if live:
            return LiveMap(
                capacity=profile.live_capacity,
                voxel=profile.voxel,
                gpu_clean=self.filter.ctx,
                radius=self.live_radius,
            )
        return Map(
            voxel=profile.voxel, capacity=profile.capacity, gpu_clean=self.filter.ctx
        )

    async def set_quality(self, cmd):
        preset = cmd.get("preset")
        if (
            set(cmd) != {"type", "preset"}
            or cmd["type"] != "quality"
            or not isinstance(preset, str)
            or preset not in PROFILES
        ):
            raise ValueError("重建精度档位无效")
        async with self.map_lock:
            if self.source == "loading":
                raise ValueError("模拟图生成中，请稍后重试")
            self.next_quality = preset
            # A hidden region is still part of this map. Never reinterpret
            # an existing voxel table with a different spatial scale.
            if self.stored or len(self.cloud.data) or self.quality == preset:
                return
            cloud = self.new_cloud(self.live_mode)
            self.worker.submit(self.cloud.close)
            self.worker.submit(self.filter.reset)
            self.worker.submit(cloud.prepare)
            self.cloud = cloud
            self.invalidate_detail(clear=True)
            self.quality = preset
            if self.input_version == 3:
                self.dual = DualCamera()
                self.tracker.new_geometry(preset)
                self.metrics = self.tracker.metrics()
            self.data = cloud.data
            self.live_reach = None
            self.changed()

    def invalidate_detail(self, clear=False):
        if self.detail_job is not None:
            self.detail_job.cancel()
            self.detail_job = None
        if clear:
            self.archive = Archive()
        self.detail = None
        self.detail_seconds = 0
        self.detail_state = "collecting"

    @property
    def detail_enabled(self):
        return (
            self.input_version == 3
            and not self.live_mode
            and self.quality != "fast"
            and self.renderer.ctx.version_code >= 430
        )

    def display(self):
        return self.detail if self.detail else (self.data, self.rig)

    def finish_scan(self):
        if not self.detail_enabled or self.detail_job is not None or self.detail:
            return
        if len(self.archive.views) < 3:
            self.detail_state = "insufficient"
            return
        self.detail_state = "refining"
        self.detail_job = asyncio.create_task(
            self.refine(self.archive.snapshot(), self.quality, self.region)
        )

    async def refine(self, views, quality, region):
        start = time.perf_counter()
        try:
            mesh, adjusted = await asyncio.get_running_loop().run_in_executor(
                self.detail_pool, reconstruct, views, quality, region
            )
            if self.detail_job is not asyncio.current_task() or self.state != "stopped":
                return
            self.detail = preview(mesh, adjusted, self.rig)
            self.detail_state = "ready"
            self.epoch = self.revision + 1
        except Exception as exc:  # noqa: BLE001 - isolate optional OpenGL/CV providers
            # The original Gaussian capture remains available after any failure.
            logging.getLogger(__name__).warning(
                "Surface refinement failed (%s)", type(exc).__name__
            )
            self.detail_state = "failed"
        finally:
            if self.detail_job is asyncio.current_task():
                self.detail_seconds = round(time.perf_counter() - start, 2)
                self.detail_job = None
                self.changed()

    def reset(self):
        self.invalidate_detail(clear=True)
        initial = not hasattr(self, "cloud")
        if not initial:
            self.worker.submit(self.cloud.close)
        self.worker.submit(self.filter.reset)
        self.region = None
        self.stored = 0
        self.removed = 0
        self.expired = 0
        self.live_reach = None
        self.depth_stamp = 0
        self.epoch = self.revision + 1
        self.cloud = self.new_cloud(self.live_mode)
        self.quality = self.next_quality
        ready = self.worker.submit(self.cloud.prepare)
        if initial:
            ready.result()
        self.dual = DualCamera()
        self.tracker = Tracker()
        self.input_version = None
        self.metrics = self.tracker.metrics()
        self.rig = None
        self.points = 0
        self.samples = 0
        self.data = self.cloud.data
        self.changed()
        self.frames = 0
        self.times = deque(maxlen=60)
        self.processing = 0.0
        self.filled = 0
        self.mode = "none"
        self.state = "idle"
        self.source = "none"

    async def close(self):
        await self.pc.close()
        self.invalidate_detail(clear=True)
        await asyncio.to_thread(self.detail_pool.shutdown, cancel_futures=True)
        await asyncio.wrap_future(self.worker.submit(self.cloud.close))
        await asyncio.wrap_future(self.worker.submit(self.filter.close))
        self.worker.shutdown()
        if self.inference:
            self.inference.shutdown()
        self.gpu.shutdown()

    def snapshot(self, region):
        if region is None:
            return len(self.cloud.data), self.cloud.preview()
        return selected(
            self.cloud.data, region, self.cloud.PREVIEW_LIMIT, self.cloud.observed
        )

    async def set_live_radius(self, cmd):
        value = cmd.get("radius_m")
        if (
            set(cmd) != {"type", "radius_m"}
            or type(value) not in (int, float)
            or value not in RADII
        ):
            raise ValueError("实时半径参数无效")
        async with self.map_lock:
            if self.source == "loading":
                raise ValueError("模拟图生成中，请稍后重试")
            self.live_radius = float(value)
            if self.live_mode:
                self.cloud.live_radius = self.live_radius

    async def set_live(self, cmd):
        if set(cmd) != {"type", "enabled"} or type(cmd["enabled"]) is not bool:
            raise ValueError("实时模式参数无效")
        enabled = cmd["enabled"]
        async with self.map_lock:
            if self.source == "loading":
                raise ValueError("模拟图生成中，请稍后重试")
            if self.live_mode == enabled:
                return
            old = self.cloud
            if enabled:
                cloud = self.new_cloud(True)
                self.quality = self.next_quality
                if self.input_version == 3:
                    self.dual = DualCamera()
                    self.tracker.new_geometry(self.quality)
                    self.metrics = self.tracker.metrics()
                self.worker.submit(self.filter.reset)
                self.region = None
                self.epoch = self.revision + 1
                self.points = self.stored = self.samples = self.filled = 0
                self.data = cloud.preview()
                self.data.flags.writeable = False
                # Discard old geometry and trail, but keep the AR coordinate
                # system, last depth timestamp, pose and capture state intact.
                self.tracker.trail.clear()
                if self.rig is not None:
                    self.rig = self.tracker.rig = {
                        **self.rig,
                        "trail": self.rig["trail"][:0],
                    }
            else:
                cloud = await asyncio.to_thread(
                    old.accumulated,
                    gpu_clean=self.filter.ctx,
                    capacity=PROFILES[self.quality].capacity,
                )
            self.worker.submit(old.close)
            self.cloud = cloud
            self.invalidate_detail(clear=True)
            self.live_mode = enabled
            self.live_reach = None
            self.tracker.recovery = None
            self.removed = self.expired = 0
            self.worker.submit(cloud.prepare)
            self.changed()

    async def configure(self, cmd, camera):
        if set(cmd) not in ({"type", "far_m"}, {"type", "radius_m"}):
            raise ValueError("请每次只设置一项范围")
        key = "far_m" if "far_m" in cmd else "radius_m"
        value = cmd[key]
        choices = (1.5, 3, 5, 8) if key == "far_m" else (0, 0.25, 0.5, 1, 2)
        if type(value) not in (int, float) or value not in choices:
            raise ValueError("范围参数无效")
        async with self.map_lock:
            if self.source == "loading":
                raise ValueError("模拟图生成中，请稍后重试")
            if key == "far_m":
                self.far = float(value)
                self.cloud.break_streak()
                return
            region = None
            if value:
                view = camera.view(self.epoch, self.display()[0])
                if not self.points or view[3] != "orbit" or view[4] is None:
                    raise ValueError("请先在自由视角双击模型选中心")
                region = (*view[4][:3], float(value))
            points, data = await asyncio.to_thread(self.snapshot, region)
            if region and not points:
                raise ValueError("选区内无点，请双击表面重新选中心")
            self.invalidate_detail()
            self.region = region
            self.cloud.break_streak()
            self.points = points
            self.data = data
            self.data.flags.writeable = False
            self.changed()

    def changed(self, *, reuse_image=False):
        self.revision += 1
        if not reuse_image:
            self.render_cache.clear()
        for wake in self.listeners:
            wake.set()

    async def render(self, view):
        # Share the same GPU job if both clients request the same orbit.
        if view not in self.render_cache:
            if len(self.render_cache) >= 6:
                self.render_cache.pop(next(iter(self.render_cache)))
            self.render_cache[view] = asyncio.create_task(
                self.renderer.draw_async(
                    self.gpu, self.display()[0], view, self.display()[1]
                )
            )
        return await asyncio.shield(self.render_cache[view])

    def info(self):
        now = time.perf_counter()
        fps = (
            (len(self.times) - 1) / (now - self.times[0])
            if self.times and now - self.times[-1] < 2
            else 0
        )
        return {
            "type": "status",
            "version": 1,
            "frame_versions": [1, 2, 3] if self.vision is not None else [1, 2],
            "pc_controls": 1,
            "pc_input": self.pc.info(),
            "gravity_controls": int(self.vision is not None),
            "imu_controls": int(self.vision is not None),
            "rig_controls": int(self.vision is not None),
            "front_state": "off",
            "front_samples": 0,
            "front_frames": 0,
            "front_skew_ms": None,
            "imu_state": "off",
            "imu_correction_deg": 0.0,
            "view_controls": 2,
            "filter_controls": 1,
            "live_controls": 1,
            "live_radius_controls": 1,
            "live_radius_options_m": list(RADII),
            "live_reach_m": self.live_reach,
            "live_radius_m": self.live_radius,
            "live_mode": self.live_mode,
            "expired": self.expired,
            "far_m": self.far,
            "radius_m": self.region[3] if self.region else 0,
            "map_points": self.stored,
            "removed": self.removed,
            "gpu_filter": self.filter.ctx is not None,
            "gpu_clean": self.cloud.gpu_clean and self.input_version != 3,
            "gpu_order": self.renderer.gpu_order,
            "surface_state": self.detail_state if self.detail_enabled else "off",
            "surface_seconds": self.detail_seconds,
            "surface_views": len(self.archive.views),
            "surface_triangles": len(self.detail[0].mesh.faces) if self.detail else 0,
            "surface_mm": round(self.detail[0].mesh.spacing * 1000, 2)
            if self.detail
            else 0,
            "surface_loops": self.detail[0].mesh.loops if self.detail else 0,
            "observed_sides": True,
            "merged": 0,
            "pending": 0,
            "filtered": 0,
            "map_matches": 0,
            "ai_matches": 0,
            "coview_matches": 0,
            "revisit_matches": 0,
            "loop_moved": 0,
            "loop_merged": 0,
            "loop_events": 0,
            "loop_merged_total": 0,
            "depth_model": getattr(self.vision, "model_name", ""),
            "feature_engine": "xfeat"
            if getattr(self.vision, "features", None)
            else "orb",
            "state": self.state,
            "source": self.source,
            "mode": self.mode,
            "scanner": self.scanner is not None,
            "viewers": self.viewers,
            "frames": self.frames,
            "points": self.points,
            "capacity": self.cloud.capacity,
            "native_fusion": self.cloud._kernels is not None,
            "preview_points": len(self.data),
            "samples": self.samples,
            **self.metrics,
            "fps": round(fps, 1),
            "process_ms": self.processing,
            "rss_mb": round(psutil.Process().memory_info().rss / 1048576, 1),
            "gpu": self.renderer.name,
            "revision": self.revision,
            "ai": self.depth is not None
            or getattr(self.vision, "provider", None) == "CUDAExecutionProvider",
            "filled": self.filled,
            "quality_controls": 1,
            "quality": self.quality,
            "next_quality": self.next_quality,
            "voxel_mm": round(1000 * self.cloud.voxel, 1),
        }

    def fuse_front(self, front, rear, far):
        dual = self.dual
        try:
            verified = dual.measure(self.tracker, front)
        except (cv2.error, np.linalg.LinAlgError, ValueError):
            return 0
        if verified is None:
            return 0
        clean, samples, _ = dual.filter.apply(
            verified, far, self.region, self.cloud.voxel, profile=PROFILES[self.quality]
        )
        if self.live_mode:
            samples = samples[
                np.linalg.norm(samples[:, :3] - rear.translation, axis=1)
                <= self.cloud.live_radius
            ]
        if not len(samples):
            return 0
        samples, matched = self.filter.associate_map(
            self.cloud, samples, clean, self.region, guard=True
        )
        if not len(samples):
            return 0
        self.cloud.integrate(samples, eye=clean.translation, group=self.tracker.group)
        dual.frames += 1
        status = self.tracker.status
        status.update(
            front_state="fused",
            front_frames=dual.frames,
            front_samples=len(samples),
            map_matches=status.get("map_matches", 0) + matched,
        )
        if self.detail_enabled:
            self.archive.record_front(dual.key, verified, rear.time, far, self.region)
        return len(samples)

    async def accept(self, data, last, gravity=None, *, capture=None):
        start = time.perf_counter()
        seq, frame = await asyncio.to_thread(decode, data)
        if (
            gravity is not None
            and frame.mode == "vision"
            and (seq, frame.time) == gravity[:2]
        ):
            frame = replace(frame, gravity_up=gravity[2])
        pair, auxiliary = (
            await asyncio.to_thread(capture_reference, capture, seq, frame)
            if capture is not None
            else (None, None)
        )
        if frame.time <= last:
            raise ValueError("stale pose")

        def process():
            nonlocal reach
            vision = frame.mode == "vision"
            version = 3 if vision else (2 if frame.anchor_id else 1)
            if self.input_version not in (None, version):
                raise ValueError("different capture format: reset required")
            if vision and self.input_version is None:
                if self.vision is None:
                    raise ValueError("RGS3 unavailable: run Start.cmd")
                from .vision import VisionTracker

                self.tracker = VisionTracker(self.vision, self.inference, self.quality)
            self.input_version = version
            measured = (
                self.tracker.align(frame, live=self.live_mode, dual=True)
                if vision and pair is not None
                else self.tracker.align(frame, live=self.live_mode)
            )
            self.tracker.status.update(merged=0, pending=0, filtered=0)
            front = self.dual.begin(self.tracker, pair, auxiliary) if vision else None
            if measured is None or measured.depth is None:
                self.cloud.break_streak()
                return self.points, self.data, 0, 0, 0
            if measured.depth_time <= self.depth_stamp:
                return self.points, self.data, 0, 0, 0
            if self.live_mode and not measured.depth.any():
                self.cloud.break_streak()
                return self.points, self.data, 0, 0, 0
            if self.tracker.reacquired:
                self.filter.reset()
            evidence = measured
            far = 5.0 if self.source == "loading" else self.far
            ticket = (
                None
                if vision
                else self.cloud.queue_reconcile(evidence, self.region, far)
            )
            filled = 0
            if (
                self.depth is not None
                and frame.mode in ("raw", "hybrid")
                and self.source == "phone"
            ):
                try:
                    measured, filled = self.depth.fill(measured)
                except Exception as exc:  # noqa: BLE001 - isolate optional inference failures
                    # A new sensor aspect ratio may trigger different CUDA kernels.
                    # Keep the original measurement and finish the pending GL work.
                    logging.getLogger(__name__).warning(
                        "Depth assistance failed (%s), continuing with sensor depth",
                        type(exc).__name__,
                    )
                    self.depth = None
            clean, samples, stats = self.filter.apply(
                measured,
                far,
                self.region,
                self.cloud.voxel,
                live_radius=self.cloud.live_radius,
                profile=PROFILES[self.quality],
            )
            self.depth_stamp = measured.depth_time
            self.tracker.status.update(stats)
            if self.filter.ctx is None and self.cloud.gpu_clean:
                self.cloud.close()
            if vision:
                # Monocular estimates must never clear real or estimated
                # surfaces by ray carving. Only the user-selected live radius applies.
                removed = 0
                # Use the current full map, after any permitted live-radius
                # eviction, to merge new observations into established surfels.
                if len(samples):
                    if self.tracker.pending_loop is not None and self.region is None:
                        _, correction = self.tracker.pending_loop
                        moved, merged = self.cloud.realign(correction)
                        self.tracker.pending_loop = None
                        if moved:
                            self.tracker.corrected(correction, moved, merged)
                            self.archive.correct(correction)
                            self.dual.reset(pair)
                            front = None
                    if self.live_mode:
                        self.cloud.prune(measured.translation)
                    samples, matched = self.filter.associate_map(
                        self.cloud,
                        samples,
                        clean,
                        self.region,
                        guard=self.dual.frames > 0,
                    )
                    self.tracker.status["map_matches"] = matched
            else:
                removed = self.cloud.reconcile(
                    evidence, self.region, far, ticket=ticket
                )
            expired = self.live_mode and self.expired != self.cloud.expired
            secondary = 0
            if len(samples):
                self.cloud.integrate(
                    samples,
                    eye=clean.translation,
                    group=self.tracker.group if vision else 0,
                )
                self.tracker.integrated += 1
                if vision and self.detail_enabled:
                    self.archive.record(self.tracker, measured, far, self.region)
                if front is not None:
                    secondary = self.fuse_front(front, measured, far)
            if self.live_mode:
                reach = self.cloud.reach(evidence.translation)
            if not len(samples) and not removed and not expired:
                return self.points, self.data, filled, 0, 0
            return (
                *self.snapshot(self.region),
                filled,
                len(samples) + secondary,
                removed,
            )

        async with self.map_lock:
            reach = self.live_reach
            last_image, last_rig = self.data, self.rig
            (
                self.points,
                self.data,
                self.filled,
                self.samples,
                removed,
            ) = await asyncio.get_running_loop().run_in_executor(self.worker, process)
            self.data.flags.writeable = False
            self.stored = len(self.cloud.data)
            self.removed += removed
            if self.live_mode:
                self.expired = self.cloud.expired
                self.live_reach = reach
            self.metrics = self.tracker.metrics()
            self.rig = self.tracker.rig
        self.frames += 1
        self.times.append(time.perf_counter())
        self.mode = frame.mode
        self.processing = round((time.perf_counter() - start) * 1000, 2)
        # Held poses still get an ACK and a viewer frame. The exact same map
        # and rig need no GPU sort or JPEG encode for an unchanged view.
        self.changed(reuse_image=last_image is self.data and last_rig is self.rig)
        return frame.time, {
            "type": "ack",
            "seq": seq,
            "points": self.points,
            **self.metrics,
            "process_ms": self.processing,
            "mode": self.mode,
        }

    def end_capture(self):
        self.dual.reset()
        for target in (self.tracker.status, self.metrics):
            target.update(
                front_state="off",
                front_samples=0,
                front_skew_ms=None,
                imu_state="off",
                imu_correction_deg=0.0,
            )

    async def scan(self, request):
        if self.scanner is not None or self.source in ("loading", "usb", "rtmp"):
            raise web.HTTPConflict(text="scanner busy")
        ws = web.WebSocketResponse(
            max_msg_size=MAX_PACKET + 1, heartbeat=15, compress=False
        )
        self.scanner = ws
        try:
            await ws.prepare(request)
            self.pairing.observe(request, "online")
            last = 0
            pending_gravity = pending_capture = None
            self.dual.reset()
            await ws.send_json(self.info())
            async for msg in ws:
                try:
                    if msg.type == WSMsgType.TEXT:
                        pending_gravity = pending_capture = None
                        cmd = json.loads(msg.data)
                        if isinstance(cmd, dict) and cmd.get("type") == "capture":
                            if self.vision is not None and self.state == "scanning":
                                pending_capture = cmd
                            continue
                        if isinstance(cmd, dict) and cmd.get("type") == "gravity":
                            if self.vision is not None and self.state == "scanning":
                                pending_gravity = gravity_reference(cmd)
                            continue
                        if not isinstance(cmd, dict) or cmd.get("type") not in (
                            "start",
                            "pause",
                            "stop",
                            "reset",
                        ):
                            raise ValueError("command")
                        c = cmd["type"]
                        if c in ("pause", "stop"):
                            self.end_capture()
                        if c == "reset" or (c == "start" and self.source == "demo"):
                            async with self.map_lock:
                                self.reset()
                            last = 0
                        if c in ("start", "pause"):
                            had_detail = self.detail is not None
                            self.invalidate_detail()
                            if had_detail:
                                self.epoch = self.revision + 1
                                self.changed()
                        if c == "start":
                            self.source = "phone"
                        self.state = {
                            "start": "scanning",
                            "pause": "paused",
                            "stop": "stopped",
                            "reset": "idle",
                        }[c]
                        if c == "stop":
                            self.finish_scan()
                        await ws.send_json(self.info())
                    elif msg.type == WSMsgType.BINARY:
                        gravity, pending_gravity = pending_gravity, None
                        capture, pending_capture = pending_capture, None
                        if self.state != "scanning":
                            raise ValueError("start required")
                        last, ack = await self.accept(
                            msg.data, last, gravity, capture=capture
                        )
                        await ws.send_json(ack)
                    else:
                        pending_gravity = pending_capture = None
                except (
                    ValueError,
                    OSError,
                    OverflowError,
                    Image.DecompressionBombError,
                ) as e:
                    pending_gravity = pending_capture = None
                    await ws.send_json({"type": "error", "message": str(e)[:120]})
        finally:
            self.pairing.observe(request, "closed" if ws.prepared else "failed")
            self.scanner = None
            self.end_capture()
            if self.state == "scanning":
                self.state = "paused"
        return ws

    async def view(self, request):
        if self.viewers >= 6:
            raise web.HTTPServiceUnavailable()
        ws = web.WebSocketResponse(max_msg_size=1024, heartbeat=15, compress=False)
        await ws.prepare(request)
        self.viewers += 1
        wake = asyncio.Event()
        self.listeners.add(wake)
        camera = Camera()

        async def send():
            last = None
            tick = 0
            next_frame = 0
            while not ws.closed:
                now = time.perf_counter()
                if now >= tick:
                    await ws.send_json(self.info())
                    tick = now + 0.5
                wake.clear()
                view = camera.view(self.epoch, self.display()[0])
                current = (self.revision, view)
                if last != current:
                    if now < next_frame:
                        await asyncio.sleep(next_frame - now)
                        continue
                    # An exact 30 Hz gate regularly misses the next phone
                    # frame due to timer jitter. Keep one latest revision,
                    # with headroom for gestures and bursty camera arrivals.
                    next_frame = now + 1 / (60 if self.renderer.gpu_order else 30)
                    epoch, data = self.epoch, self.display()[0]
                    jpeg = await self.render(view)
                    if epoch != self.epoch:
                        continue
                    await asyncio.wait_for(ws.send_bytes(jpeg), 3)
                    camera.presented(epoch, data, view)
                    del data
                    last = current
                try:
                    await asyncio.wait_for(
                        wake.wait(), max(0.001, tick - time.perf_counter())
                    )
                except TimeoutError:
                    pass

        async def reader():
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        obj = json.loads(msg.data)
                        if isinstance(obj, dict) and obj.get("type") in (
                            "filter",
                            "live",
                            "live_radius",
                            "quality",
                        ):
                            try:
                                if obj["type"] == "quality":
                                    await self.set_quality(obj)
                                elif obj["type"] == "live":
                                    await self.set_live(obj)
                                elif obj["type"] == "live_radius":
                                    await self.set_live_radius(obj)
                                else:
                                    await self.configure(obj, camera)
                                await ws.send_json(self.info())
                            except ValueError as exc:
                                await ws.send_json(
                                    {"type": "error", "message": str(exc)}
                                )
                            continue
                        await camera.change(obj, self.epoch, self.display()[0])
                        wake.set()
                    except (ValueError, KeyError, TypeError, OverflowError):
                        await ws.send_json({"type": "error", "message": "bad view"})

        jobs = [asyncio.create_task(fn()) for fn in (send, reader)]
        try:
            await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.listeners.discard(wake)
            for job in jobs:
                job.cancel()
            results = await asyncio.gather(*jobs, return_exceptions=True)
            self.viewers -= 1
            await ws.close()
            for result in results:
                if isinstance(result, Exception) and not isinstance(
                    result, (ConnectionError, TimeoutError)
                ):
                    raise result
        return ws

    async def demo(self, request):
        if self.scanner is not None or self.source not in ("none", "demo"):
            raise web.HTTPConflict(
                text="Disconnect scanner and clear the current scan first"
            )
        async with self.map_lock:
            if self.scanner is not None or self.source not in ("none", "demo"):
                raise web.HTTPConflict()
            self.reset()
            self.pc.serial += 1
            self.source = "loading"
        try:
            # A small synthetic lateral sweep demonstrates the moving camera
            # independently of the static world. Never mix it with phone data.
            for i in range(9):
                await self.accept(
                    await asyncio.to_thread(
                        packet, i, i % 2 == 0, shift=(i - 5) * 0.065
                    ),
                    0,
                )
            self.state = "stopped"
        finally:
            self.source = "demo"
        return web.json_response(self.info())


def local_ip():
    addresses = [
        addr.address
        for group in psutil.net_if_addrs().values()
        for addr in group
        if addr.family == socket.AF_INET
        and ipaddress.ip_address(addr.address).is_private
        and not ipaddress.ip_address(addr.address).is_loopback
        and not ipaddress.ip_address(addr.address).is_link_local
    ]
    return next(
        (ip for ip in addresses if ip.startswith("192.168.")),
        addresses[0] if addresses else "127.0.0.1",
    )


def create_app(key, depth=None, lan=None, *, vision=None):
    studio = Studio(key, depth, vision)
    token = secrets.token_urlsafe(18)
    apk = desktop_events.installer(ROOT)

    async def model(request):
        async with studio.map_lock:
            if not studio.points:
                raise web.HTTPNotFound(text="Empty scan")
            if studio.region:
                _, full = await asyncio.to_thread(
                    selected, studio.cloud.data, studio.region
                )
            else:
                full = await asyncio.to_thread(studio.cloud.data.copy)
        return web.Response(
            body=await asyncio.to_thread(to_ply, full),
            headers={"Content-Disposition": 'attachment; filename="scan.ply"'},
        )

    async def surface(request):
        if not studio.detail:
            raise web.HTTPConflict(text="Textured surface unavailable")
        mesh = studio.detail[0].mesh
        return web.Response(
            body=await asyncio.to_thread(to_glb, mesh),
            content_type="model/gltf-binary",
            headers={
                "Content-Disposition": 'attachment; filename="scan.glb"',
                "Cache-Control": "no-store",
            },
        )

    async def desktop(request):
        return web.json_response(
            {"address": lan, "apk": apk.is_file(), "link": studio.pairing.status()},
            headers={"Cache-Control": "no-store"},
        )

    def require_local(request):
        port = request.transport.get_extra_info("sockname")[1]
        if (
            request.remote not in ("127.0.0.1", "::1")
            or request.host not in (f"127.0.0.1:{port}", f"localhost:{port}")
            or request.headers.get("Origin") != f"http://{request.host}"
            or request.headers.get("X-Workbench") != "local"
        ):
            raise web.HTTPForbidden()

    async def local_pairing(request):
        require_local(request)
        return web.json_response({"key": key}, headers={"Cache-Control": "no-store"})

    async def pc_input(request):
        require_local(request)
        return await studio.pc.control(request)

    async def install(request):
        health_check = request.query.get("mode") == "health"
        if not lan or (not health_check and not apk.is_file()):
            raise web.HTTPNotFound()
        buf = io.BytesIO()
        path = "/health" if health_check else f"/api/apk?token={token}"
        qrcode.make(f"http://{lan}{path}").save(buf, format="PNG")
        return web.Response(
            body=buf.getvalue(),
            content_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    async def download(request):
        if not apk.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(
            apk,
            headers={
                "Content-Disposition": 'attachment; filename="LiveScan.apk"',
                "Content-Type": "application/vnd.android.package-archive",
                "Cache-Control": "no-store",
            },
        )

    @web.middleware
    async def auth(request, handler):
        if request.remote and not ipaddress.ip_address(request.remote).is_private:
            studio.pairing.observe(request, "forbidden")
            raise web.HTTPForbidden()
        if request.path == "/api/apk" and hmac.compare_digest(
            request.query.get("token", "").encode(), token.encode()
        ):
            return await handler(request)
        if request.path not in (
            "/",
            "/health",
            "/app.js",
            "/style.css",
            "/api/local-pairing",
        ):
            supplied = request.headers.get("X-Scan-Key", request.query.get("key", ""))
            if not hmac.compare_digest(supplied.encode(), key.encode()):
                studio.pairing.observe(request, "unauthorized")
                raise web.HTTPUnauthorized()
        try:
            return await handler(request)
        except web.HTTPException as exc:
            studio.pairing.observe(
                request, {409: "busy", 503: "full"}.get(exc.status, "failed")
            )
            raise

    app = web.Application(middlewares=[auth])

    async def static(request):
        return web.FileResponse(
            ROOT / "frontend" / (request.path.strip("/") or "index.html"),
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": "frame-ancestors 'none'",
            },
        )

    async def health(request):
        studio.pairing.observe(request, "health")
        return web.json_response(
            {"ok": True, "version": 1}, headers={"Cache-Control": "no-store"}
        )

    async def status(request):
        return web.json_response(studio.info())

    for path in ("/", "/app.js", "/style.css"):
        app.router.add_get(path, static)
    app.add_routes(
        [
            web.get("/health", health),
            web.get("/api/status", status),
            web.get("/api/model.ply", model),
            web.get("/api/model.glb", surface),
            web.get("/api/desktop", desktop),
            web.post("/api/local-pairing", local_pairing),
            web.post("/api/pc-input", pc_input),
            web.get("/api/apk", download),
            web.get("/api/install-qr", install),
            web.post("/api/demo", studio.demo),
            web.get("/ws/scan", studio.scan),
            web.get("/ws/view", studio.view),
        ]
    )

    async def cleanup(app):
        await studio.close()

    app.on_cleanup.append(cleanup)
    return app


def main():
    desktop_events.enable()
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--ai", action="store_true", help="Accelerate RGB depth estimation with CUDA"
    )
    args = parser.parse_args()
    path = ROOT / ".scan-key"
    if not path.exists():
        path.write_text(secrets.token_hex(5))
    key = path.read_text().strip()
    if len(key) < 8 or not key.isalnum() or not key.isascii():
        raise ValueError("Invalid .scan-key")
    print(f"PC http://127.0.0.1:{args.port}/", flush=True)
    lan = None
    if args.host == "0.0.0.0":
        lan = f"{local_ip()}:{args.port}"
        print(f"LAN {lan}   Open the PC workbench to pair.", flush=True)
    from .indoor import FULL, HALF, Indoor

    vision = None
    if FULL.is_file() or HALF.is_file():
        vision = Indoor(args.ai)
        print(
            "Vision:", vision.model_name, vision.provider, vision.precision, flush=True
        )
    elif args.ai:
        raise RuntimeError("Install indoor depth weights with Start-AI.cmd")
    else:
        print(
            "No indoor weights. Demo only. Run Start.cmd to enable Camera2.", flush=True
        )
    app = create_app(key, lan=lan, vision=vision)
    desktop_events.event(
        "demo_only"
        if vision is None
        else "cuda"
        if vision.provider == "CUDAExecutionProvider"
        else "cpu"
    )
    web.run_app(
        app,
        host=args.host,
        port=args.port,
        access_log=None,
    )


if __name__ == "__main__":
    main()
