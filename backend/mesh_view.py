"""Textured, front-facing triangle rendering and exact CPU ray picking."""

import moderngl as gl
import numpy as np

VERT = """
#version 330
uniform vec3 center,rightAxis,upAxis,backAxis;
uniform float distanceToCenter,focal,cut;
uniform vec2 size;
in vec3 xyz;
in vec2 uv;
out vec2 tex;
void main(){
    vec3 v=xyz-center;
    float z=distanceToCenter-dot(v,backAxis);
    gl_Position=vec4(2.*focal*vec2(dot(v,rightAxis),-dot(v,upAxis))/size,z-2.*cut,z);
    tex=uv;
}
"""
FRAG = """
#version 330
uniform sampler2D atlas;
in vec2 tex;
out vec4 color;
void main(){
    color=vec4(texture(atlas,tex).rgb,1.);
}
"""


class MeshView:
    def __init__(self, ctx):
        self.ctx = ctx
        self.prog = ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
        self.buffers = []
        self.mesh = None

    def clear(self):
        for resource in self.buffers:
            resource.release()
        self.buffers.clear()
        self.mesh = None

    def draw(self, mesh, camera):
        ctx = self.ctx
        if mesh is not self.mesh:
            self.clear()
            vbo = ctx.buffer(mesh.vertices)
            ibo = ctx.buffer(mesh.faces)
            self.vao = ctx.vertex_array(
                self.prog, [(vbo, "3f 2f", "xyz", "uv")], index_buffer=ibo
            )
            self.texture = ctx.texture(
                mesh.atlas.shape[:2][::-1], 3, mesh.atlas, alignment=1
            )
            self.texture.filter = (gl.LINEAR, gl.LINEAR)
            self.buffers = [self.texture, self.vao, vbo, ibo]
            self.mesh = mesh
        for k, v in camera.items():
            self.prog[k].value = v
        self.texture.use(0)
        # The framebuffer is read top-down into JPEG, so Y is inverted.
        ctx.front_face = "cw"
        ctx.enable(gl.DEPTH_TEST | gl.CULL_FACE)
        try:
            self.vao.render(gl.TRIANGLES)
        finally:
            ctx.disable(gl.DEPTH_TEST | gl.CULL_FACE)
            ctx.front_face = "ccw"


def pick(mesh, eye, ray, near):
    """Intersect only front faces, in bounded blocks, with camera Z as the parameter."""
    best = np.inf
    for start in range(0, len(mesh.faces), 65536):
        a, b, c = mesh.vertices[mesh.faces[start : start + 65536], :3].transpose(
            1, 0, 2
        )
        e, f = b - a, c - a
        h = np.cross(ray, f)
        det = np.einsum("ij,ij->i", e, h)
        s = eye - a
        u = np.einsum("ij,ij->i", s, h)
        q = np.cross(s, e)
        v = q @ ray
        depth = np.einsum("ij,ij->i", f, q)
        valid = (
            (det > 1e-10) & (u >= 0) & (v >= 0) & (u + v <= det) & (depth > near * det)
        )
        if valid.any():
            best = min(best, float(np.min(depth[valid] / det[valid])))
    return eye + ray * best if np.isfinite(best) else None
