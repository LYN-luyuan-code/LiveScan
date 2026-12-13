"""Optical-Z rasterization for the new 30 fps walk, using the project's camera conventions."""

import argparse

import moderngl as gl
import numpy as np
from base import LENS, SCAN, WORK, lens_pose
from depth_walk import FRAG, VERT
from PIL import Image


def build(verify=False):
    ctx = gl.create_standalone_context(require=330)
    prog = ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
    w, h = 192, 144
    vbo = ctx.buffer(np.load(WORK / "triangles.npy"))
    vao = ctx.vertex_array(prog, [(vbo, "3f", "pos")])
    fb = ctx.framebuffer([ctx.texture((w, h), 1, dtype="f4")], ctx.depth_renderbuffer((w, h)))
    ctx.enable(gl.DEPTH_TEST)
    prog["xscale"].value = 2 * LENS / 36
    fb.use()
    depths = np.zeros((SCAN, h, w), np.uint16)
    for i in range(SCAN):
        eye, rot = lens_pose(i)
        prog["cam"].write(np.ascontiguousarray(rot, dtype="f"))
        prog["eye"].value = tuple(eye)
        fb.clear()
        vao.render(gl.TRIANGLES)
        z = np.frombuffer(fb.read(components=1, dtype="f4"), dtype="f").reshape(h, w)
        depths[i] = np.where((z >= 0.19) & (z <= 8.0), np.rint(1000 * z), 0).astype(np.uint16)
        if not verify and i in (0, 108, 176, 282, 390, 428, 595):
            Image.fromarray((np.clip(z, 0, 8) * 31).astype("uint8")).resize((480, 360)).save(
                WORK / f"z{i}.png"
            )
    if verify:
        previous = np.load(WORK / "depth.npy", mmap_mode="r")
        assert np.array_equal(previous, depths), "The exported geometry or camera path has changed"
        print("Optical depth matched for every frame.")
    else:
        np.save(WORK / "depth.npy", depths)
    print(ctx.info["GL_RENDERER"], depths.shape, np.count_nonzero(depths))
    ctx.release()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    build(parser.parse_args().verify)
