"""Synthetic camera, pose graph and GPU surface checks."""

import asyncio
import json
import struct

import cv2
import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from backend.pose_graph import Edge, View, optimize
from backend.server import create_app
from backend.surface import extract
from tests.test_vision import Plane, rgb_packet, texture


def test_long_loop_anchors_first_and_moves_middle():
    r = np.eye(3, dtype="f")
    zero = np.zeros(3, "f")
    views = [
        View(None, None, None, r, np.array([i * 0.01, 0, 0], "f"), None, 5, i)
        for i in range(40)
    ]
    fixed = optimize(views, [Edge(0, 39, r, zero, 1, True)])
    np.testing.assert_equal(fixed[0].translation, zero)
    assert np.linalg.norm(fixed[-1].translation) < 0.01
    assert np.linalg.norm(fixed[15].translation) < 0.02
    assert views[-1].translation[0] > 0.38


def test_unknown_region_has_no_cap():
    z, _y, _x = np.indices((13, 20, 20), dtype="f")
    sdf = z - 4.6
    sdf[:, :, 10:] = 100
    xyz, tri = extract(sdf, np.zeros(3, "f"), 0.01)
    assert xyz[:, 0].max() < 0.1
    np.testing.assert_allclose(xyz[:, 2], 0.046, atol=1e-6)
    a, b, c = xyz[tri].transpose(1, 0, 2)
    assert np.all(np.cross(b - a, c - a)[:, 2] > 0)


def test_stop_and_texture_download():
    async def run():
        async with TestClient(
            TestServer(create_app("testing123", vision=Plane()))
        ) as c:
            path = "/api/model.glb?key=testing123"
            assert (await c.get("/api/model.glb")).status == 401
            assert (await c.get(path)).status == 409
            ws = await c.ws_connect("/ws/scan?key=testing123")
            await ws.receive_json()

            async def command(name):
                await ws.send_json({"type": name})
                return await ws.receive_json()

            await command("start")
            im = texture()
            for i in range(21):
                await ws.send_bytes(rgb_packet(i, np.roll(im, -4 * i, axis=1)))
                ack = await ws.receive_json()
                assert ack["type"] == "ack"
            info = await command("stop")
            assert info["surface_views"] >= 3
            for _ in range(220):
                if info["surface_state"] != "refining":
                    break
                await asyncio.sleep(0.1)
                info = await (await c.get("/api/status?key=testing123")).json()
            assert info["surface_state"] == "ready", info
            assert info["surface_triangles"] > 1000
            resp = await c.get(path)
            assert resp.status == 200
            data = await resp.read()
            magic, version, size, n, tag = struct.unpack_from("<4sIII4s", data)
            assert (magic, version, size, tag) == (b"glTF", 2, len(data), b"JSON")
            root = json.loads(data[20 : 20 + n])
            assert root["accessors"][2]["count"] == info["surface_triangles"] * 3
            binary = data[28 + n :]
            assert len(binary) == root["buffers"][0]["byteLength"]
            img = root["bufferViews"][3]
            assert (
                cv2.imdecode(np.frombuffer(binary[img["byteOffset"] :], "u1"), 1).std()
                > 10
            )
            assert (await command("start"))["surface_state"] == "collecting"
            assert (await c.get(path)).status == 409
            await command("stop")
            await command("reset")
            await asyncio.sleep(0.3)
            assert (await c.get(path)).status == 409
            await ws.close()

    asyncio.run(run())


def test_selection_masks_current_and_previous_regions():
    from backend.surface import limit_depth

    z = np.ones((60, 80), "f")
    view = View(
        z,
        np.array([60, 60, 40, 30], "f"),
        z,
        np.eye(3, dtype="f"),
        np.zeros(3, "f"),
        None,
        5,
        1,
    )
    cut = limit_depth(view, (0, 0, -1, 0.25))
    assert cut[30, 40] == 1 and cut[0, 0] == 0 and z[0, 0] == 1
    view.mask = cut > 0
    wider = limit_depth(view, (0, 0, -1, 0.5))
    np.testing.assert_array_equal(wider, cut)


def test_textured_pick_matches_front_and_back():
    from backend.detail import preview
    from backend.mesh_view import pick
    from backend.render import Renderer
    from backend.surface import Mesh

    verts = np.array([[-1, -1, -2, 0, 0], [1, -1, -2, 1, 0], [0, 1, -2, 0.5, 1]], "f")
    mesh = Mesh(
        verts, np.array([[0, 1, 2]], "u4"), np.full((4, 4, 3), 215, "u1"), 0.008, 3
    )
    eye = np.zeros(3, "f")
    forward = np.array([0, 0, -1], "f")
    np.testing.assert_allclose(pick(mesh, eye, forward, 0.045), [0, 0, -2])
    assert pick(mesh, eye + forward * 4, -forward, 0.045) is None
    view = View(None, None, None, np.eye(3, dtype="f"), eye, None, 5, 0)
    data, _ = preview(mesh, [view], {})
    renderer = Renderer()

    def center(yaw):
        jpg = renderer.draw(data, (yaw, 0.0, 1.0, "orbit", (0.0, 0.0, -2.0, 2.0)))
        return cv2.imdecode(np.frombuffer(jpg, "u1"), 1)[320, 480].mean()

    assert center(0) > 170 and center(180) < 30


def test_rig_graph_keeps_extrinsics_and_follows_rear():
    from dataclasses import replace
    from types import SimpleNamespace

    from backend.detail import preview
    from backend.pose_graph import adjust
    from backend.protocol import decode
    from backend.vision import VisionTracker

    image = texture()
    views = []
    tracker = VisionTracker(Plane())
    baseline = np.array([0.03, 0.002, 0.01], "f")
    relative = np.diag(np.array([-1, 1, -1], "f"))
    for i in range(6):
        frame = tracker.align(decode(rgb_packet(i, np.roll(image, -i * 3, axis=1)))[1])
        rear = View(
            tracker.recent.gray,
            frame.kr,
            frame.depth * 0.001,
            frame.rotation,
            frame.translation + np.array([0.01 * i, 0, 0], "f"),
            frame.rgb,
            5,
            i,
        )
        views.extend(
            [
                rear,
                replace(
                    rear,
                    paired=True,
                    translation=rear.translation + rear.rotation @ baseline,
                    rotation=rear.rotation @ relative,
                ),
            ]
        )
    fixed, _ = adjust(views)
    for rear, front in zip(fixed[::2], fixed[1::2]):
        np.testing.assert_allclose(
            rear.rotation.T @ (front.translation - rear.translation),
            baseline,
            atol=1e-5,
        )
        np.testing.assert_allclose(
            rear.rotation.T @ front.rotation, relative, atol=1e-5
        )
    mesh = SimpleNamespace(vertices=np.zeros((12, 3), "f"))
    _, rig = preview(mesh, fixed, {})
    np.testing.assert_array_equal(rig["position"], fixed[-2].translation)
    assert len(rig["trail"]) == 6
