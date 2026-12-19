"""Local-only process control for the WPF application. No HTTP admin endpoint."""

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
PORT = 8765
PYTHON = re.compile(r"pythonw?(?:\d+(?:\.\d+)?)?(?:\.exe)?", re.IGNORECASE)
MODULES = ("backend.server", "backend.launch")


def token(process):
    return f"{process.pid}-{round(process.create_time() * 1e6)}"


def result(kind, message, process=None, ai=False):
    return {
        "kind": kind,
        "message": message,
        "pid": process.pid if process else 0,
        "identity": token(process) if process else "",
        "ai": ai,
    }


def service(process, port):
    # A Windows venv can delegate to its base interpreter. Check the module
    # argument, checkout and requested port, not a substring or just the PID.
    if not PYTHON.fullmatch(process.name()) or Path(process.cwd()).resolve() != ROOT:
        return None
    args = process.cmdline()
    if len(args) < 3 or args[1] != "-m" or args[2] not in MODULES:
        return None
    requested = PORT
    for i, arg in enumerate(args):
        if arg == "--port":
            if i + 1 >= len(args):
                return None
            requested = args[i + 1]
        elif arg.startswith("--port="):
            requested = arg[7:]
    if str(port) != str(requested):
        return None
    return "--ai" in args


def probe(port):
    listeners = [
        c
        for c in psutil.net_connections(kind="tcp4")
        if c.status == psutil.CONN_LISTEN and c.laddr.port == port
    ]
    if listeners:
        if (
            len(listeners) == 1
            and listeners[0].pid
            and listeners[0].laddr.ip in ("0.0.0.0", "127.0.0.1")
        ):
            try:
                process = psutil.Process(listeners[0].pid)
                ai = service(process, port)
                if ai is not None:
                    return result("owned", "本项目服务正在运行", process, ai)
            except (psutil.Error, OSError):
                pass
        return result("foreign", f"端口 {port} 已占用，无法确认是本项目服务")
    # Loading CUDA and creating the GL context both precede socket.bind().
    # This also recognises a launch from Start.cmd during that interval.
    for process in psutil.process_iter(["name"]):
        if not PYTHON.fullmatch(process.info["name"] or ""):
            continue
        try:
            ai = service(process, port)
            if ai is not None:
                return result("starting", "服务正在初始化", process, ai)
        except (psutil.Error, OSError):
            continue
    return result("offline", "服务未启动")


def start(port, ai):
    # Serialise the check + spawn across separate desktop windows. Closing
    # the handle releases this advisory lock, including after a helper crash.
    folder = ROOT / "builds"
    folder.mkdir(exist_ok=True)
    with (folder / "desktop-service.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return result("starting", "另一个窗口正在启动服务")
        current = probe(port)
        if current["kind"] != "offline":
            return current
        exe = ROOT / ".venv" / "Scripts" / "python.exe"
        if not exe.is_file() or not (ROOT / "backend" / "server.py").is_file():
            return result("error", "请先在项目目录运行 Start.cmd 初始化服务环境")
        host = "0.0.0.0" if port in (PORT, 8766) else "127.0.0.1"
        args = [str(exe), "-m", "backend.server", "--host", host, "--port", str(port)]
        if ai:
            args.append("--ai")
        options = (
            {
                "creationflags": subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP
            }
            if os.name == "nt"
            else {"start_new_session": True}
        )
        child = subprocess.Popen(
            args,
            cwd=ROOT,
            env={**os.environ, "RGSCAN_DESKTOP_EVENTS": str(port)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **options,
        )
        return result("starting", "正在启动服务", psutil.Process(child.pid), ai)


def status(process, port, stop_input=False):
    # Verify the accepted connection before sending a key. Pin both requests
    # to that one socket, without proxies, redirects or automatic reconnects.
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        client.request("GET", "/health")
        response = client.getresponse()
        health = json.loads(response.read(1024))
        if (
            response.status != 200
            or not isinstance(health, dict)
            or health.get("ok") is not True
            or health.get("version") != 1
        ):
            raise ValueError
        client.auto_open = False
        if (
            not client.sock
            or not any(
                c.status == psutil.CONN_ESTABLISHED
                and c.laddr == client.sock.getpeername()
                and c.raddr == client.sock.getsockname()
                for c in process.net_connections(kind="tcp4")
            )
            or not process.is_running()
        ):
            raise ValueError
        key = (ROOT / ".scan-key").read_text(encoding="ascii").strip()
        if len(key) < 8 or not key.isalnum():
            raise ValueError
        client.request("GET", "/api/status", headers={"X-Scan-Key": key})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError
        info = json.loads(response.read(65536))
        if (
            not isinstance(info, dict)
            or info.get("type") != "status"
            or info.get("version") != 1
            or type(info.get("scanner")) is not bool
            or type(info.get("map_points")) is not int
            or info["map_points"] < 0
            or info.get("state") not in ("idle", "stopped", "paused", "scanning")
        ):
            raise ValueError
        if stop_input and info.get("source") in ("usb", "rtmp"):
            capture = info.get("pc_input", {})
            if not isinstance(capture, dict):
                raise ValueError
            if capture.get("phase") in ("waiting", "running", "paused", "stopping"):
                # A hard stop of the Windows host would otherwise orphan an
                # FFmpeg process that is still blocked waiting for a publisher.
                client.request(
                    "POST",
                    "/api/pc-input",
                    body=json.dumps({"action": "stop", "id": capture.get("id")}),
                    headers={
                        "X-Scan-Key": key,
                        "X-Workbench": "local",
                        "Content-Type": "application/json",
                        "Origin": f"http://127.0.0.1:{port}",
                    },
                )
                response = client.getresponse()
                response.read(4096)
                if response.status != 200:
                    raise ValueError
        return info
    finally:
        client.close()


def stop(port, identity, confirmed):
    current = probe(port)
    if current["kind"] != "owned" or not identity or current["identity"] != identity:
        return result("error", "服务实例已改变，请刷新后重新确认")
    process = psutil.Process(current["pid"])
    if token(process) != identity:
        return result("error", "服务实例已改变，请刷新后重新确认")
    try:
        info = status(process, port, confirmed)
    except (ValueError, OSError, psutil.Error, http.client.HTTPException):
        return result("error", "无法核实服务身份或地图状态，已取消停止")
    if not confirmed and (
        info["scanner"]
        or info["map_points"]
        or info["state"] == "scanning"
        or info.get("source") in ("loading", "usb", "rtmp")
    ):
        return result("error", "有设备连接或地图数据，请刷新并确认停止影响")
    if probe(port) != current:
        return result("error", "服务实例已改变，请刷新后重新确认")
    process.terminate()
    process.wait(timeout=6)
    return result("stopped", "服务已停止")


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def main():
    parser = Arguments(add_help=False, allow_abbrev=False)
    parser.add_argument("action", choices=("probe", "start", "stop"))
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--ai", action="store_true")
    parser.add_argument("--identity")
    parser.add_argument("--confirm-impact", action="store_true")
    try:
        args = parser.parse_args()
        if not 1 <= args.port <= 65535:
            raise ValueError
    except ValueError:
        return result("error", "服务管理参数无效")
    try:
        if args.action == "probe":
            return probe(args.port)
        if args.action == "start":
            return start(args.port, args.ai)
        return stop(args.port, args.identity, args.confirm_impact)
    except (psutil.Error, OSError, ValueError, subprocess.SubprocessError):
        return result("error", "服务操作未完成，请检查运行环境并刷新状态")


if __name__ == "__main__":
    answer = main()
    sys.stdout.buffer.write(
        (json.dumps(answer, ensure_ascii=False) + "\n").encode("utf-8")
    )
    sys.exit(1 if answer["kind"] == "error" else 0)
