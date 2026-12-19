"""Local-only DirectShow and RTMP capture for the existing RGB vision pipeline."""

import asyncio
import io
import ipaddress
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import psutil
from aiohttp import web
from PIL import Image

from .desktop_events import event
from .protocol import RGB_HEADER

ROOT = Path(__file__).resolve().parents[1]
SPAWN = (
    {
        "creationflags": subprocess.CREATE_NO_WINDOW
        | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    }
    if os.name == "nt"
    else {}
)
NO_CACHE = {"Cache-Control": "no-store"}
NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
)


def executable():
    local = ROOT / "builds" / "ffmpeg.exe"
    return str(local) if local.is_file() else shutil.which("ffmpeg")


def addresses():
    return ["127.0.0.1"] + sorted(
        {
            a.address
            for group in psutil.net_if_addrs().values()
            for a in group
            if a.family == socket.AF_INET
            and any(ipaddress.ip_address(a.address) in n for n in NETWORKS[:3])
        }
    )


def cameras(output):
    names = re.findall(r'\]\s+"([^"\r\n]+)"\s+\(video\)', output)
    return [(n, names[:i].count(n)) for i, n in enumerate(names)]


def devices():
    program = executable()
    if not program or os.name != "nt":
        return []
    result = subprocess.run(
        [
            program,
            "-nostdin",
            "-hide_banner",
            "-list_devices",
            "true",
            "-f",
            "dshow",
            "-i",
            "dummy",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        check=False,  # dshow listing exits without opening an input
        timeout=6,
        **SPAWN,
    )
    return cameras(result.stderr.decode("utf-8", errors="replace"))


def pull_url(value):
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 1024
        or re.search(r"[\s\x00-\x1f\\]", value)
    ):
        raise ValueError
    url = urlsplit(value)
    if (
        url.scheme != "rtmp"
        or url.username is not None
        or url.password is not None
        or url.fragment
    ):
        raise ValueError
    host = "127.0.0.1" if url.hostname == "localhost" else url.hostname
    if not host or not any(ipaddress.IPv4Address(host) in n for n in NETWORKS):
        raise ValueError
    if not 1 <= (
        url.port if url.port is not None else 1935
    ) <= 65535 or not url.path.strip("/"):
        raise ValueError
    return url._replace(netloc=host + (f":{url.port}" if url.port else "")).geturl()


def command(options, names, hosts):
    program = executable()
    kind = options.get("kind")
    fps = options.get("fps", 10)
    if not program or type(fps) is not int or not 1 <= fps <= 30:
        raise ValueError
    args = [
        program,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-filter_threads",
        "1",
        "-threads",
        "1",
    ]
    if kind == "usb":
        index = options.get("device")
        if type(index) is not int or not 0 <= index < len(names):
            raise ValueError
        name, number = names[index]
        if options.get("deviceName", name) != name:
            raise ValueError
        args += [
            "-f",
            "dshow",
            "-video_device_number",
            str(number),
            "-i",
            "video=" + name,
        ]
    elif kind in ("pull", "listen"):
        args += [
            "-protocol_whitelist",
            "rtmp,tcp",
            "-analyzeduration",
            "300000",
            "-probesize",
            "65536",
            "-f",
            "flv",
        ]
        if kind == "listen":
            host = options.get("host")
            port = options.get("port")
            if host not in hosts or type(port) is not int or not 1024 <= port <= 65535:
                raise ValueError
            args += ["-listen", "1", "-i", f"rtmp://{host}:{port}/live/scan"]
        else:
            args += ["-i", pull_url(options.get("url"))]
    else:
        raise ValueError
    # Keep the input aspect ratio and avoid stretching or upscaling a small camera.
    scale = "scale='min(iw,720)':'min(ih,720)':force_original_aspect_ratio=decrease:force_divisible_by=2"
    return args + [
        "-an",
        "-sn",
        "-dn",
        "-map",
        "0:v:0",
        "-vf",
        f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{1 / fps - 1e-6:.7f})',{scale}",
        "-fps_mode",
        "vfr",
        "-threads",
        "1",
        "-c:v",
        "mjpeg",
        "-q:v",
        "3",
        "-f",
        "image2pipe",
        "-flush_packets",
        "1",
        "pipe:1",
    ]


def packet(jpeg, seq, stamp, fov):
    with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as im:
        w, h = im.size
    if min(w, h) < 64 or max(w, h) > 720:
        raise ValueError
    focal = w / (2 * math.tan(math.radians(fov) * 0.5))
    return (
        RGB_HEADER.pack(
            b"RGS3",
            seq & 0xFFFFFFFF,
            stamp,
            w,
            h,
            focal,
            focal,
            (w - 1) / 2,
            (h - 1) / 2,
            len(jpeg),
        )
        + jpeg
    )


class Video:
    def __init__(self, args):
        self.args = args
        self.process = None

    async def open(self):
        self.process = await asyncio.create_subprocess_exec(
            *self.args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=2**21,
            **SPAWN,
        )
        self.args = None

    async def read(self):
        # FFmpeg encodes baseline MJPEG without copied EXIF thumbnails.
        return await self.process.stdout.readuntil(b"\xff\xd9")

    async def close(self):
        p = self.process
        if p is None:
            return
        if p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
        await p.communicate()


def conflict(message):
    raise web.HTTPConflict(text=message)


class LocalInput:
    def __init__(self, studio):
        self.studio = studio
        self.serial = secrets.randbits(40)
        self.phase = "idle"
        self.kind = ""
        self.size = None
        self.message = ""
        self.dropped = 0
        self.preview = None
        self.names = []
        self.task = None
        self.reader = None
        self.commands = asyncio.Lock()
        self.inference = asyncio.Lock()
        self.wake = asyncio.Event()
        self.pending = None

    def info(self):
        return {
            "id": self.serial,
            "phase": self.phase,
            "kind": self.kind,
            "size": self.size,
            "dropped": self.dropped,
            "message": self.message,
        }

    async def control(self, request):
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest(text="输入参数无效") from None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text="输入参数无效")
        action = data.get("action")
        if action == "devices":
            try:
                self.names = await asyncio.to_thread(devices)
            except (OSError, subprocess.TimeoutExpired):
                self.names = []
            return web.json_response(
                {
                    "ffmpeg": bool(executable()),
                    "devices": [n for n, _ in self.names],
                    "hosts": addresses(),
                },
                headers=NO_CACHE,
            )
        async with self.commands:
            if action == "start":
                await self.start(data)
            else:
                if type(data.get("id")) is not int or data["id"] != self.serial:
                    conflict("输入已变化，请重新打开面板")
                if action == "preview":
                    return web.Response(
                        status=200 if self.preview else 204,
                        body=self.preview,
                        content_type="image/jpeg",
                        headers=NO_CACHE,
                    )
                await self.change(action, data)
            return web.json_response(self.info(), headers=NO_CACHE)

    async def start(self, data):
        s = self.studio
        if (
            self.task
            or s.scanner is not None
            or s.source != "none"
            or s.stored
            or s.frames
        ):
            conflict("请先断开手机或停止当前输入，保存模型并手动清图")
        if s.vision is None:
            conflict("请用 Start.cmd 安装视觉模型，再启动服务")
        if not executable():
            conflict("未检测到 FFmpeg，请安装后重新启动服务")
        fov = data.get("fov", 65)
        try:
            if type(fov) not in (int, float) or not 20 <= fov <= 140:
                raise ValueError
            args = command(data, self.names, addresses())
        except ValueError:
            raise web.HTTPBadRequest(
                text="请检查摄像头、局域网地址、视场角和采集帧率"
            ) from None
        async with s.map_lock:
            if s.scanner is not None or s.source != "none" or s.stored or s.frames:
                conflict("地图或输入已变化，请重新确认")
            self.serial += 1
            self.phase = "waiting"
            self.kind = data["kind"]
            self.size = None
            self.dropped = 0
            self.message = ""
            self.preview = self.pending = None
            self.wake.clear()
            s.source = "usb" if self.kind == "usb" else "rtmp"
            s.state = "scanning"
            s.changed()
            self.task = asyncio.create_task(self.run(Video(args), fov))

    async def change(self, action, data):
        s = self.studio
        if action == "clear":
            sources = ("demo",) if data.get("demo") is True else ("usb", "rtmp")
            if self.task or s.source not in sources or data.get("confirm") is not True:
                conflict("仅能在电脑输入停止并确认后清空地图")
            async with s.map_lock:
                if s.scanner is not None or s.source not in sources:
                    conflict("输入已变化，未清图")
                self.serial += 1
                self.kind = self.message = ""
                self.size = None
                self.dropped = 0
                self.phase = "idle"
                s.reset()
            return
        if not self.task or self.phase == "stopping":
            conflict("没有正在使用的电脑输入")
        if action == "stop":
            await self.close()
        elif action == "pause" and self.phase in ("running", "waiting"):
            self.phase = "paused"
            self.pending = None
            s.state = "paused"
            async with self.inference:
                pass
        elif action == "resume" and self.phase == "paused":
            self.phase = "running" if self.preview else "waiting"
            s.state = "scanning"
        else:
            conflict("当前状态不能执行该操作")
        s.changed(reuse_image=True)

    async def read(self, video):
        while self.phase != "stopping":
            timeout = 120 if self.kind == "listen" and self.preview is None else 15
            jpeg = await asyncio.wait_for(video.read(), timeout)
            stamp = time.monotonic_ns()
            if self.phase == "stopping":
                return
            with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as im:
                size = list(im.size)
            if self.size and self.size != size:
                self.message = "输入分辨率改变，已停止以保护地图"
                return
            self.size = size
            self.preview = jpeg
            if self.phase == "paused":
                continue
            self.phase = "running"
            if self.pending:
                self.dropped += 1
            self.pending = (jpeg, stamp)
            self.wake.set()

    async def run(self, video, fov):
        s = self.studio
        last = seq = 0
        try:
            await video.open()
            if self.phase == "stopping":
                return
            self.reader = asyncio.create_task(self.read(video))
            self.reader.add_done_callback(lambda _: self.wake.set())
            while self.phase != "stopping":
                await self.wake.wait()
                self.wake.clear()
                if self.pending is not None and self.phase == "running":
                    jpeg, stamp = self.pending
                    self.pending = None
                    seq += 1
                    async with self.inference:
                        last, _ = await s.accept(packet(jpeg, seq, stamp, fov), last)
                if self.reader.done() and not self.pending:
                    if not self.reader.cancelled():
                        self.reader.result()
                    break
        except (
            OSError,
            ValueError,
            TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            if self.phase != "stopping":
                self.message = (
                    "视频流已中断，已保留地图"
                    if s.frames
                    else "未收到摄像头画面，请检查隐私权限和设备占用"
                    if self.kind == "usb"
                    else "未收到 RTMP 画面，请检查端口、流地址和推流状态"
                )
        except Exception:  # noqa: BLE001 - never log private capture arguments
            self.message = "采集处理失败，已停止输入"
        finally:
            if self.reader:
                self.reader.cancel()
                await asyncio.gather(self.reader, return_exceptions=True)
                self.reader = None
            try:
                await video.close()
            finally:
                self.preview = self.pending = None
                self.task = None
                self.phase = "error" if self.message else "stopped"
                if self.message:
                    event("input_error")
                if s.frames:
                    s.state = "stopped"
                    s.finish_scan()
                else:
                    s.state = "idle"
                    s.source = "none"
                s.changed()

    async def close(self):
        if self.task:
            self.phase = "stopping"
            self.pending = None
            if self.reader:
                self.reader.cancel()
            self.wake.set()
            await asyncio.shield(self.task)
