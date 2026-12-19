"""Kotlin RGS3 networking and device history with a controlled plane depth fixture."""

import asyncio
import os
import subprocess
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from backend.demo import packet
from backend.protocol import HEADER
from backend.server import create_app
from tests.test_vision import Plane

tool = Path("builds/android/toolchain")
java = next((tool / "jdk").glob("*/bin/java.exe"))
lib = next((tool / "gradle").glob("*/lib"))
src = Path("android/app/src/main/java/lan/rgs")
out = Path("builds/jvm")
out.mkdir(exist_ok=True, parents=True)
cache = tool / "gradle-user/caches/modules-2/files-2.1"
jars = [next(lib.glob("kotlin-stdlib-1.9*.jar"))]
for group, artifact, version in [
    ("com.squareup.okhttp3", "okhttp", "4.12.0"),
    ("com.squareup.okio", "okio-jvm", "3.6.0"),
    ("org.json", "json", "20240303"),
]:
    name = artifact + "-" + version + ".jar"
    jars.append(
        next((cache / group / artifact / version).glob("*/" + name), out / name)
    )
cp = os.pathsep.join(map(str, jars))
binary = out / "loop.jar"
subprocess.run(
    [
        java,
        "-cp",
        str(lib / "*"),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
        "-no-stdlib",
        "-no-reflect",
        "-jvm-target",
        "17",
        "-classpath",
        cp,
        src / "Packet.kt",
        src / "Gravity.kt",
        src / "CameraGeometry.kt",
        src / "Inertial.kt",
        src / "Link.kt",
        src / "ViewMotion.kt",
        src / "DeviceHistory.kt",
        "tests/PhoneLoop.kt",
        "-d",
        binary,
    ],
    check=True,
)
p = packet()
(out / "fixture.jpg").write_bytes(
    p[HEADER.size : HEADER.size + HEADER.unpack_from(p)[-4]]
)


async def run():
    async with (
        TestClient(TestServer(create_app("testing123", vision=Plane()))) as c,
        TestClient(TestServer(create_app("second1234", vision=Plane()))) as second,
    ):
        view = await c.ws_connect("/ws/view?key=testing123")
        proc = await asyncio.create_subprocess_exec(
            java,
            "-cp",
            cp + os.pathsep + str(binary),
            "lan.rgs.PhoneLoopKt",
            str(c.port),
            str(second.port),
        )
        assert await asyncio.wait_for(proc.wait(), timeout=40) == 0
        info = await (await c.get("/api/status?key=testing123")).json()
        print(info)
        assert info["frames"] == 9 and info["state"] == "stopped"
        assert info["mode"] == "vision" and info["points"] > 3000
        assert info["gravity_controls"] == 1 and info["level_source"] == "gravity"
        assert info["imu_controls"] == info["rig_controls"] == 1
        assert info["front_frames"] == 0 and info["front_state"] == "off"
        assert info["far_m"] == 3 and info["radius_m"] == 0
        assert info["live_radius_m"] == 3 and not info["live_mode"]
        assert info["quality"] == "high" and info["next_quality"] == "ultra"
        assert info["voxel_mm"] == 5.0
        assert (
            info["frame_version"] == 3
            and info["matches"] >= 16
            and info["integrated"] >= 1
        )
        # Switching to a remembered device must never start upload or restore
        # another server's scan range, live radius or destructive commands.
        other = await (await second.get("/api/status?key=second1234")).json()
        assert other["frames"] == 0 and other["state"] == "idle"
        assert other["far_m"] == 5 and other["live_radius_m"] == 5
        assert other["quality"] == other["next_quality"] == "balanced"
        assert not other["live_mode"] and other["points"] == 0
        await view.close()


asyncio.run(run())
