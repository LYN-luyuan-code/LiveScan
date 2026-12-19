"""Synthetic RGB-only capture. No poses, depth maps or AR services on the wire."""

import asyncio
import struct

import cv2
import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from backend.demo import packet
from backend.protocol import decode
from backend.server import Studio, create_app
from backend.vision import initial_rotation

V3 = struct.Struct("<4sIQII4fI")


def texture():
    rng = np.random.default_rng(17)
    a = rng.integers(0, 256, (192, 256, 3), dtype=np.uint8)
    return cv2.GaussianBlur(a, (3, 3), 0)


def rgb_packet(n, image=None, focal=215):
    if image is None:
        image = texture()
    h, w = image.shape[:2]
    jpg = cv2.imencode(".jpg", image[:, :, ::-1])[1].tobytes()
    return (
        V3.pack(
            b"RGS3",
            n,
            1000000000 + 50000000 * n,
            w,
            h,
            focal,
            focal,
            w / 2,
            h / 2,
            len(jpg),
        )
        + jpg
    )


class Plane:
    provider = "test"

    def infer(self, rgb, *, quality="balanced"):
        return np.full(rgb.shape[:2], 2.0, np.float32)


def test_header():
    seq, f = decode(rgb_packet(8))
    assert seq == 8 and f.mode == "vision" and f.rgb.shape == (192, 256, 3)
    assert f.time == f.rgb_time == 1400000000 and f.depth is None
    x = rgb_packet(1)
    for bad in (
        x[:43],
        x[:-1],
        x + b"a",
        x[:24] + struct.pack("<f", np.nan) + x[28:],
        x[:16] + b"\0" * 4 + x[20:],
    ):
        with pytest.raises(ValueError):
            decode(bad)


def test_walk_and_recover():
    async def run():
        s = Studio("testing123", vision=Plane())
        try:
            assert 3 in s.info()["frame_versions"]
            s.source = "phone"
            image = texture()
            for i in range(7):
                _, ack = await s.accept(
                    rgb_packet(i, np.roll(image, -3 * i, axis=1)), 0
                )
                assert ack["alignment"] == "vision" and ack["mode"] == "vision"
            assert s.points > 5000
            np.testing.assert_allclose(
                s.tracker.previous.translation, [36 / 215, 0, 0], atol=0.018
            )
            old = s.cloud.data.copy()
            for i, img in enumerate([image * 0, image * 0 + 120, np.flipud(image)], 10):
                _, ack = await s.accept(rgb_packet(i, img), 0)
                assert ack["alignment"] == "hold"
                np.testing.assert_array_equal(s.cloud.data, old)
            _, ack = await s.accept(rgb_packet(14, image), 0)
            assert ack["alignment"] == "vision"
            np.testing.assert_allclose(s.tracker.previous.translation, 0, atol=0.015)
            assert s.removed == 0
            with pytest.raises(ValueError):
                await s.accept(packet(), 0)
            s.reset()
            _, ack = await s.accept(rgb_packet(1, image // 5), 0)
            assert ack["alignment"] == "vision"
        finally:
            await s.close()

    asyncio.run(run())


def test_focal_switch_preserves_pose_and_map():
    async def run():
        s = Studio("testing123", vision=Plane())
        try:
            image = texture()
            h, w = image.shape[:2]
            s.source = "phone"
            _, initial = await s.accept(rgb_packet(1, image), 0)
            assert initial["alignment"] == "vision"
            for n, factor in enumerate((1.4, 1.8, 0.8, 1.0), 2):
                zoom = cv2.warpAffine(
                    image,
                    cv2.getRotationMatrix2D((w / 2, h / 2), 0, factor),
                    (w, h),
                    borderMode=cv2.BORDER_REFLECT,
                )
                _, ack = await s.accept(rgb_packet(n, zoom, 215 * factor), 0)
                assert ack["alignment"] == "vision", ack
                np.testing.assert_allclose(
                    s.tracker.previous.translation, 0, atol=0.022
                )
                np.testing.assert_allclose(
                    s.tracker.previous.rotation, np.eye(3), atol=0.02
                )
                assert s.points >= initial["points"] and s.removed == 0
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("up", [[0, -1, 0], [0.3, -0.8, 0.5], [0, 0, 1]])
def test_initial_level(up):
    value = np.array(up, "f")
    value /= np.linalg.norm(value)
    rotation = initial_rotation(value)
    np.testing.assert_allclose(
        rotation @ np.diag([1, -1, -1]) @ value, [0, 1, 0], atol=1e-6
    )
    np.testing.assert_allclose(rotation @ rotation.T, np.eye(3), atol=1e-6)
    assert np.linalg.det(rotation) == pytest.approx(1)


def test_gravity_is_scoped_to_exact_first_valid_frame():
    async def run():
        async with TestClient(
            TestServer(create_app("testing123", vision=Plane()))
        ) as c:
            ws = await c.ws_connect("/ws/scan?key=testing123")
            assert (await ws.receive_json())["gravity_controls"] == 1
            await ws.send_json({"type": "start"})
            await ws.receive_json()

            async def hint(n, stamp=None, up=None):
                await ws.send_json(
                    {
                        "type": "gravity",
                        "seq": n,
                        "time_ns": stamp or 1000000000 + 50000000 * n,
                        "up": up or [0.6, -0.8, 0],
                    }
                )

            async def send(n, im=None):
                await ws.send_bytes(rgb_packet(n, im))
                msg = await ws.receive_json()
                assert msg["type"] == "ack" and msg["seq"] == n
                return msg

            await hint(2)
            assert (await send(1))["level_source"] == "camera"
            await hint(2)
            assert (await send(2))["level_source"] == "camera"
            await ws.send_json({"type": "reset"})
            await ws.receive_json()
            await ws.send_json({"type": "start"})
            await ws.receive_json()
            await hint(3)
            assert (await send(3, texture() * 0))["alignment"] == "hold"
            await hint(4, up=[0, 0, 0])
            assert (await send(4, texture() * 0))["alignment"] == "hold"
            await hint(5)
            assert (await send(5))["level_source"] == "gravity"
            await hint(6, up=[0, -1, 0])
            assert (await send(6))["level_source"] == "gravity"
            await ws.close()

    asyncio.run(run())
