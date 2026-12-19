"""Isolated synthetic two-camera observations. No phone or depth ground truth required."""

import asyncio
import base64
import struct
from dataclasses import replace

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from backend.protocol import capture_reference, decode
from backend.server import Studio, create_app
from backend.surfel_match import SurfelMatcher
from backend.vision import AXES, VisionTracker
from tests.test_vision import Plane, rgb_packet, texture


def extras(i, image=None, **kw):
    stamp = 1_000_000_000 + 50_000_000 * i
    msg = {
        "type": "capture",
        "seq": i,
        "time_ns": stamp,
        "pair": 7,
        "accel": [0, -9.81, 0],
        "imu_time_ns": stamp,
    }
    if image is not None:
        msg["front"] = base64.b64encode(rgb_packet(i, image)).decode()
    return dict(msg, **kw)


def test_capture_is_adjacent_optional_and_isolated():
    async def run():
        async with TestClient(
            TestServer(create_app("testing123", vision=Plane()))
        ) as c:
            ws = await c.ws_connect("/ws/scan?key=testing123")
            status = await ws.receive_json()
            assert status["imu_controls"] == status["rig_controls"] == 1

            async def command(kind):
                await ws.send_json({"type": kind})
                await ws.receive_json()

            await command("start")

            async def send(i, *messages):
                for msg in messages:
                    await ws.send_json(msg)
                await ws.send_bytes(rgb_packet(i))
                return await ws.receive_json()

            ack = await send(1, extras(1, texture()))
            assert ack["imu_state"] == "active" and ack["level_source"] == "accel"
            assert ack["front_skew_ms"] == 0 and ack["front_frames"] == 0
            ack = await send(2, extras(1, texture()))
            assert ack["front_state"] == "off" and ack["imu_state"] == "off"
            ack = await send(3, extras(3, front="!", imu_time_ns=1))
            assert ack["alignment"] == "vision" and ack["imu_state"] == "off"
            assert ack["front_skew_ms"] is None
            ack = await send(
                4, extras(4, accel=[0, -19, 0], front=extras(3, texture())["front"])
            )
            assert ack["imu_state"] == "off" and ack["front_skew_ms"] is None
            await ws.send_json(extras(5, texture()))
            await command("pause")
            await command("start")
            ack = await send(5)
            assert ack["front_state"] == "off" and ack["imu_state"] == "off"
            await ws.close()

    asyncio.run(run())


def test_tilt_is_bounded_and_cannot_supply_missing_visual_pose():
    tracker = VisionTracker(Plane())

    def frame(i, accel, image=None):
        return replace(
            decode(rgb_packet(i, image))[1], acceleration=np.array(accel, "f")
        )

    first = tracker.align(frame(1, [0, -9.81, 0]))
    tilted = tracker.align(frame(2, [0.5, -9.79, 0]))
    assert 0 < tracker.status["imu_correction_deg"] <= 0.25
    assert np.linalg.norm(tilted.rotation @ AXES @ [0.5, -9.79, 0] - [0, 9.81, 0]) < 0.5
    np.testing.assert_array_equal(first.rotation, np.eye(3))
    tracker.align(frame(3, [9.81, 0, 0]))
    assert tracker.status["imu_state"] == "hold"
    assert tracker.align(frame(4, [0, -9.81, 0], texture() * 0)) is None
    assert tracker.status["alignment"] == "hold"


def test_front_rigid_registration_and_rejection():
    async def run():
        studio = Studio("testing123", vision=Plane())
        try:
            # Inject a historical opposite-facing rear key, then simulate
            # synchronized horizontal translations in opposite pixel directions.
            front, rear = texture(), np.flipud(texture()).copy()
            history = VisionTracker(Plane())
            history.align(decode(rgb_packet(1, front))[1])
            old = history.recent
            old.rotation = np.diag(np.array([-1, 1, -1], "f"))
            await studio.accept(rgb_packet(1, rear), 0)
            studio.tracker.keys.appendleft(old)

            async def step(i, shift, right=0, image=rear, pair=7):
                return (
                    await studio.accept(
                        rgb_packet(i, np.roll(image, -shift, axis=1)),
                        0,
                        capture=extras(
                            i, np.roll(front, 4 + shift + right, axis=1), pair=pair
                        ),
                    )
                )[1]

            assert (await step(2, 0))["front_frames"] == 0
            assert (await step(3, 2))["front_frames"] == 0
            for i in range(4, 8):
                ack = await step(i, 2 * (i - 2))
            assert ack["front_state"] == "fused" and ack["front_samples"] > 0, ack
            assert np.count_nonzero(studio.cloud.data[:, 2] > 1.95) > 2000
            assert studio.tracker.previous.rotation[2, 2] > 0.95
            count = ack["front_frames"]
            assert (await step(8, 12, 35))["front_frames"] == count
            before = studio.cloud.data.copy()
            ack = await step(9, 14, image=rear * 0)
            assert ack["alignment"] == "hold" and ack["front_samples"] == 0
            np.testing.assert_array_equal(studio.cloud.data, before)
            assert (await step(10, 14, pair=12))["front_frames"] == count
        finally:
            await studio.close()

    asyncio.run(run())


def test_dual_no_second_layer():
    frame = VisionTracker(Plane()).align(decode(rgb_packet(1))[1])
    rows = np.zeros((9, 11), "f")
    rows[:, :2] = np.mgrid[-1:2, -1:2].reshape(2, 9).T * 2 / 215
    rows[:, 2] = -2
    rows[:, 7], rows[:, 10] = 2, 1
    samples = rows[[4, 4, 4]].copy()
    samples[0, 2] = -2.006
    samples[1, 2] = -2.12
    samples[2, 0] = 0.7
    kept, matched = SurfelMatcher(None).apply(rows, samples, frame, 0.008, guard=True)
    assert matched == 1 and len(kept) == 2
    np.testing.assert_allclose(kept[:, :3], [[0, 0, -2], [0.7, 0, -2]], atol=1e-6)


def test_capture_auxiliary_bounds_and_skew():
    for skew in (-20_000_001, -20_000_000, 0, 20_000_000, 20_000_001):
        packet = bytearray(rgb_packet(2))
        _, rear = decode(packet)
        struct.pack_into("<Q", packet, 8, rear.time + skew)
        side = extras(2, front=base64.b64encode(packet).decode())
        pair, image = capture_reference(side, 2, rear)
        assert pair == 7 and (image is not None) == (abs(skew) <= 20_000_000)
    _, rear = decode(rgb_packet(2))
    for invalid in (True, 0, 2**63, [], None):
        pair, image = capture_reference(extras(2, texture(), pair=invalid), 2, rear)
        assert pair is None and image is None
    for invalid in (float("nan"), float("inf"), True, {}, -9999, 2**256):
        rear.acceleration = None
        capture_reference(extras(2, accel=[0, invalid, 0]), 2, rear)
        assert rear.acceleration is None
    for bad in (
        "AA==",
        "!" * 100,
        "A" * 1_400_000,
        base64.b64encode(rgb_packet(3)).decode(),
    ):
        assert capture_reference(extras(2, front=bad), 2, rear) == (7, None)


def test_camera_pause_does_not_trim_live_geometry():
    async def run():
        studio = Studio("testing123", vision=Plane())
        try:
            await studio.set_live({"type": "live", "enabled": True})
            for n in range(1, 5):
                await studio.accept(rgb_packet(n), 0, capture=extras(n, texture()))
            rows = studio.cloud.data.copy()
            assert len(rows) > 0
            expiry = studio.cloud.expired
            _, ack = await studio.accept(
                rgb_packet(5, texture() * 0), 0, capture=extras(5, texture())
            )
            assert ack["alignment"] == "hold" and ack["front_frames"] == 0
            assert studio.cloud.expired == expiry
            np.testing.assert_array_equal(studio.cloud.data, rows)
        finally:
            await studio.close()

    asyncio.run(run())
