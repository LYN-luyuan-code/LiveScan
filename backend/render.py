import asyncio
import io
import logging

import moderngl as gl
import numpy as np
from PIL import Image

from .gpu_order import GpuOrder
from .mesh_view import MeshView
from .orbit import fit
from .overlay import Overlay, follow_camera, unit_basis
from .visibility import GLSL

MAX_PREVIEW = 400000
logger = logging.getLogger(__name__)

VERT = (
    """
#version 330
"""
    + GLSL
    + """
uniform vec3 center;
uniform vec3 rightAxis;
uniform vec3 upAxis;
uniform vec3 backAxis;
uniform float distanceToCenter;
uniform float focal;
uniform float cut;
uniform vec2 size;
in vec3 xyz;
in vec3 rgb;
in float sigma;
in float weight;
in vec3 normal;
in uint observed;
out vec4 color;
flat out vec3 inverseCov;
void main(){
    vec3 v = xyz - center;
    float z = distanceToCenter - dot(v,backAxis);
    float f = focal;
    float coverage = facing(normal,backAxis*distanceToCenter-v,observed);
    if(z<=cut || coverage<=0. || abs(dot(v,rightAxis)*f)>(size.x*.5+64.)*z ||
                    abs(dot(v,upAxis)*f)>(size.y*.5+64.)*z){
        gl_Position=vec4(0.,0.,2.,1.);
        gl_PointSize=1.;
        return;
    }
    gl_Position = vec4(2.0 * f * vec2(dot(v,rightAxis),-dot(v,upAxis))/size,0.,z);
    // Project the flattened 3D covariance through the perspective Jacobian.
    vec2 slope = vec2(dot(v,rightAxis),dot(v,upAxis))/max(z,.05);
    vec2 n = vec2(dot(normal,rightAxis),dot(normal,upAxis))+slope*dot(normal,backAxis);
    mat2 cov = mat2(1.)+outerProduct(slope,slope)-.91*outerProduct(n,n);
    cov *= pow(sigma*f/max(z,.05),2.);
    cov += mat2(.28);
    float extent = sqrt(max(cov[0][0],cov[1][1]));
    gl_PointSize = clamp(5.4 * extent, 2.5, 96.);
    mat2 inv = inverse(cov)*(gl_PointSize*gl_PointSize);
    inverseCov = vec3(inv[0][0],2.*inv[0][1],inv[1][1]);
    color = vec4(rgb, min(.96,.82+.07*weight)*smoothstep(cut,cut*1.35,z)*coverage);
}
"""
)
FRAG = """
#version 330
in vec4 color;
flat in vec3 inverseCov;
out vec4 outColor;
void main(){
    vec2 d = gl_PointCoord - 0.5;
    float r=dot(inverseCov,vec3(d.x*d.x,d.x*d.y,d.y*d.y));
    if (r>7.29) discard;
    outColor=vec4(color.rgb, color.a*exp(-0.5*r));
}
"""


class Renderer:
    def __init__(self, width=960, height=640, *, gpu_order=True):
        if gpu_order:
            try:
                ctx = gl.create_standalone_context(require=430)
            except Exception:
                # glcontext raises plain Exception on WGL version failure.
                logger.debug("GL 4.3 unavailable, retrying GL 3.3", exc_info=True)
                gpu_order = False
        if not gpu_order:
            ctx = gl.create_standalone_context(require=330)
        self.ctx = ctx
        self.name = ctx.info["GL_RENDERER"]
        self.size = (width, height)
        self.fb = ctx.simple_framebuffer(self.size, components=3)
        # GL reads four-byte pixels directly into Pillow's RGBX layout. The
        # fourth channel is ignored by the JPEG encoder.
        self._pixels = bytearray(width * height * 4)
        self.prog = ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
        self.buf = ctx.buffer(reserve=44 * MAX_PREVIEW, dynamic=True)
        self.observed = ctx.buffer(reserve=4 * MAX_PREVIEW, dynamic=True)
        self.order = ctx.buffer(reserve=4 * MAX_PREVIEW, dynamic=True)
        self.gpu_order = False
        if gpu_order and ctx.version_code >= 430:
            try:
                self.sorter = GpuOrder(
                    ctx, self.buf, self.order, self.observed, MAX_PREVIEW
                )
                self.gpu_order = True
            except gl.Error:
                logger.warning("GPU ordering unavailable, using CPU", exc_info=True)
        self.snapshot = None
        # On the single GL worker two independent transfers can overlap the
        # next view's drawing with the previous view's JPEG encoding. Extra
        # clients and GL 3.3 use the direct path without growing the pool.
        self._free = []
        if self.gpu_order:
            try:
                self._free = [
                    ctx.buffer(reserve=len(self._pixels), dynamic=True)
                    for _ in range(2)
                ]
            except gl.Error:
                logger.warning("Using synchronous readback", exc_info=True)
        self.overlay = Overlay(ctx)
        self.surface = MeshView(ctx)
        self.vao = ctx.vertex_array(
            self.prog,
            [
                (self.buf, "3f 3f f f 3f", "xyz", "rgb", "sigma", "weight", "normal"),
                (self.observed, "1u", "observed"),
            ],
            index_buffer=self.order,
        )
        ctx.enable(gl.BLEND | gl.PROGRAM_POINT_SIZE)
        ctx.blend_func = gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA

    def _render(self, data, view, rig):
        yaw, pitch, zoom = view[:3]
        follow = rig is not None and len(view) > 3 and view[3] == "follow"
        mesh = getattr(data, "mesh", None)
        if mesh is None and self.surface.mesh is not None:
            self.surface.clear()
        observed = getattr(data, "observed", None)
        if len(data) > MAX_PREVIEW:
            stride = (len(data) + MAX_PREVIEW - 1) // MAX_PREVIEW
            data = data[::stride]
            if observed is not None:
                observed = observed[::stride]
        self.fb.use()
        self.fb.clear(0.038, 0.063, 0.096)
        if follow:
            center, distance, right, up, back, focal, marker, heading = follow_camera(
                rig, view, self.size
            )
            self.overlay.floor(
                rig,
                center + back * distance,
                right,
                up,
                back,
                focal,
                self.size,
                marker,
                heading,
            )
        elif len(data):
            a, b = np.radians([yaw, pitch])
            right, up, back = unit_basis(a, b)
            focal = self.size[1] * 1.05
            if len(view) > 4 and view[4] is not None:
                pivot = view[4]
            else:
                pivot = fit(data)
            center = np.asarray(pivot[:3], "f")
            distance = pivot[3] / zoom
        if len(data):
            camera = {
                "center": tuple(center),
                "rightAxis": tuple(right),
                "upAxis": tuple(up),
                "backAxis": tuple(back),
                "distanceToCenter": float(distance),
                "focal": float(focal),
                "cut": float(distance * 0.70) if follow else 0.045,
                "size": self.size,
            }
            if mesh is not None:
                self.surface.draw(mesh, camera)
                if follow:
                    self.overlay.draw(rig)
                return
            for k, v in camera.items():
                self.prog[k].value = v
            # Only the indices depend on the viewing angle. Reuse a read-only
            # snapshot between the mobile and desktop render jobs.
            if data is not self.snapshot:
                self.buf.write(np.ascontiguousarray(data, dtype="f"))
                # The same GL buffer feeds the compute pass and the GL 3.3
                # vertex attribute. Never leak directions into the next map.
                if observed is None:
                    self.observed.clear(size=len(data) * 4)
                else:
                    self.observed.write(np.ascontiguousarray(observed, dtype="u4"))
                self.snapshot = data if not data.flags.writeable else None
            if self.gpu_order:
                self.sorter.draw(self.vao, len(data), camera)
            else:
                depth = np.einsum("ij,j->i", data[:, :3], back)
                # Millimetre sorting via radix sort on bounded keys.
                order = np.argsort(
                    np.clip((depth - back @ center) * 1000 + 32768, 0, 65535).astype(
                        "u2"
                    ),
                    kind="stable",
                )
                self.order.write(order.astype("u4"))
                self.vao.render(gl.POINTS, vertices=len(data))
        else:
            # A cleared map can stay empty indefinitely. Release the previous
            # snapshot so its storage can be reclaimed without another scan.
            self.snapshot = None
        if follow:
            self.overlay.draw(rig)

    def _jpeg(self):
        out = io.BytesIO()
        with Image.frombuffer(
            "RGBX", self.size, self._pixels, "raw", "RGBX", 0, 1
        ) as image:
            image.save(out, "JPEG", quality=84)
        return out.getvalue()

    def draw(self, data, view, rig=None):
        self._render(data, view, rig)
        self.fb.read_into(self._pixels, components=4, alignment=1)
        return self._jpeg()

    def _finish(self, transfer):
        try:
            transfer.read_into(self._pixels)
        finally:
            self._free.append(transfer)
        return self._jpeg()

    def _start(self, worker, data, view, rig):
        if not self._free:
            return self.draw(data, view, rig)
        self._render(data, view, rig)
        transfer = self._free.pop()
        try:
            self.fb.read_into(transfer, components=4, alignment=1)
        except Exception:
            self._free.append(transfer)
            raise
        # Submit on the same thread and never wait here. Views already queued
        # can issue their GPU work before the CPU needs this image.
        try:
            return worker.submit(self._finish, transfer)
        except RuntimeError:
            # Shutdown may have started while the GL draw was in flight. The
            # context is still bound to this worker, so drain it synchronously.
            return self._finish(transfer)

    async def draw_async(self, worker, data, view, rig=None):
        """Use only the single-thread executor that created the GL context."""
        result = await asyncio.get_running_loop().run_in_executor(
            worker, self._start, worker, data, view, rig
        )
        if isinstance(result, bytes):
            return result
        # A disconnected viewer cannot cancel the transfer's buffer return.
        return await asyncio.shield(asyncio.wrap_future(result))
