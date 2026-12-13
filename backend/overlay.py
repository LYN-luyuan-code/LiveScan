"""View-space aids for the follower. Nothing here enters the reconstruction."""

import math

import moderngl as gl
import numpy as np

SCREEN = """
#version 330
void main(){
    vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
    gl_Position=vec4(p*2.0-1.0,0.,1.);
}
"""
GRID = """
#version 330
uniform vec2 size;
uniform vec3 eye, backAxis, upAxis, rightAxis;
uniform float focal, gridY;

out vec4 result;
float lattice(vec2 pos){
    vec2 fw=max(fwidth(pos),vec2(.001));
    vec2 line=abs(fract(pos-.5)-.5)/fw;
    return (1.-smoothstep(.05,1.05,min(line.x,line.y)))*(1.-smoothstep(.15,.6,max(fw.x,fw.y)));
}
void main(){
    vec2 xy=gl_FragCoord.xy - .5*size;
    vec3 r=rightAxis*xy.x/focal - upAxis*xy.y/focal - backAxis;
    vec2 coord=xy/size;
    float falloff=max(0.,1.-1.3*dot(coord,coord));
    vec3 c=mix(vec3(.025,.045,.074),vec3(.075,.117,.160),falloff);
    float t=(eye.y-gridY)/max(.0001,-r.y);
    vec2 p=eye.xz+t*r.xz;
    float fade=(1.-smoothstep(3.,14.,t))*smoothstep(.0,.08,-r.y)*step(.0,t);
    float lines=.072*lattice(p*2.)+.066*lattice(p*.5);
    c+=vec3(.42,.78,1.)*fade*lines;
    result=vec4(c,1.);
}
"""
POINTER = """
#version 330
uniform vec2 center, forward;
out vec4 result;
void main(){
    vec2 delta=gl_FragCoord.xy-center;
    float r=length(delta);
    if(r>38.) discard;
    vec2 p=vec2(abs(dot(delta,vec2(-forward.y,forward.x))),dot(delta,forward));
    // Screen-space heading caret, with a subtle outline on bright surfaces.
    float edge=max((p.x*2.05+p.y-16.)*.438,(-p.y-.44*p.x-6.)*.916);
    float halo=exp(-.0026*r*r);
    float ring=1.-smoothstep(.1,1.3,abs(r-23.0));
    vec3 glow=vec3(.09,.78,.82);
    vec3 color=mix(glow,vec3(.025,.10,.16),1.-smoothstep(1.,3.,edge));
    color=mix(color,mix(vec3(.25,.91,.78),vec3(.87,1.,.97),smoothstep(-8.,14.,p.y)),
              1.-smoothstep(-.65,.65,edge));
    result=vec4(color,max(1.-smoothstep(1.,3.,edge),.30*halo+.53*ring));
}
"""
MESH_VERT = """
#version 330
uniform vec3 eye, backAxis, upAxis, rightAxis;
uniform float focal;
uniform vec2 size;
in vec3 vertex;
in vec4 rgba;
out vec4 tint;
void main(){
    vec3 d=vertex-eye;
    float z=-dot(d,backAxis);
    tint=rgba;
    gl_Position=vec4(2.*focal*vec2(dot(d,rightAxis),-dot(d,upAxis))/size, z*1.0002-.02, z);
}
"""
MESH_FRAG = """
#version 330
in vec4 tint;
out vec4 result;
void main(){result=tint;}
"""


def unit_basis(angle, elevation):
    s, c = math.sin(angle), math.cos(angle)
    u, v = math.sin(elevation), math.cos(elevation)
    right = np.array([c, 0, -s], "f")
    up = np.array([-s * u, v, -c * u], "f")
    back = np.array([s * v, u, c * v], "f")
    return right, up, back


def follow_camera(rig, view, size):
    """Anchor to the tracked camera, never to moving percentiles of the cloud."""
    position = np.asarray(rig["position"], "f")
    forward = np.asarray(rig["forward"], "f")
    horizontal = math.hypot(forward[0], forward[2])
    heading = math.atan2(-forward[0], -forward[2]) if horizontal > 1e-5 else 0.0
    tilt = math.atan2(forward[1], horizontal)
    angle = heading + math.radians(view[0])
    elevation = np.clip(
        math.radians(16.0 + view[1]) - 0.52 * tilt,
        math.radians(2.0),
        math.radians(80.0),
    )
    right, up, back = unit_basis(angle, elevation)
    marker = position - np.array([0, 0.64, 0], "f")
    focal = size[1] * 0.95
    dist = 2.58 * (1.4 / view[2]) ** 0.5
    center = marker + up * dist * 0.22 * size[1] / focal
    return center, dist, right, up, back, focal, marker, heading


class Overlay:
    def __init__(self, ctx):
        self.grid = ctx.program(vertex_shader=SCREEN, fragment_shader=GRID)
        self.background = ctx.vertex_array(self.grid, [])
        self.mesh = ctx.program(vertex_shader=MESH_VERT, fragment_shader=MESH_FRAG)
        self.pointer = ctx.program(vertex_shader=SCREEN, fragment_shader=POINTER)
        self.indicator = ctx.vertex_array(self.pointer, [])
        self.path = ctx.buffer(reserve=256 * 2 * 7 * 4, dynamic=True)
        self.line = ctx.vertex_array(
            self.mesh, [(self.path, "3f 4f", "vertex", "rgba")]
        )

    def floor(self, rig, eye, right, up, back, focal, size, marker, heading):
        offset = marker - eye
        center = np.asarray(size) * 0.5 + np.array(
            [offset @ right, -offset @ up]
        ) * focal / (-offset @ back)
        direction = -unit_basis(heading, 0)[2]
        self.pointer["center"].value = tuple(center)
        self.pointer["forward"].value = (
            float(direction @ right),
            float(direction[[0, 2]] @ back[[0, 2]] / np.linalg.norm(back[[0, 2]])),
        )
        for program in (self.grid, self.mesh):
            for k, v in {
                "eye": eye,
                "rightAxis": right,
                "upAxis": up,
                "backAxis": back,
                "size": size,
            }.items():
                program[k].value = tuple(v)
            program["focal"].value = focal
        self.grid["gridY"].value = float(rig.get("grid_y", marker[1]))
        self.background.render(gl.TRIANGLES, vertices=3)

    def draw(self, rig):
        pts = np.asarray(rig["trail"], "f")[-255:]
        if len(pts) > 1:
            pts = np.concatenate([pts, np.asarray(rig["position"], "f")[None]])
            pts[:, 1] -= 0.64
            delta = pts[1:] - pts[:-1]
            keep = np.r_[np.linalg.norm(delta[:, [0, 2]], axis=1) > 0.001, True]
            pts = pts[keep]
            if len(pts) > 1:
                n = np.gradient(pts, axis=0)[:, [2, 1, 0]]
                n[:, 1] = 0
                n[:, 2] *= -1
                n /= np.maximum(0.0001, np.linalg.norm(n, axis=1, keepdims=True))
                strip = np.empty((len(pts), 2, 7), "f")
                strip[:, :, 3:6] = (0.15, 0.84, 0.78)
                strip[:, :, 6] = np.linspace(0.06, 0.94, len(pts))[:, None]
                for radius, alpha in ((0.010, 0.82), (0.029, 0.22)):
                    strip[:, 0, :3] = pts - n * radius
                    strip[:, 1, :3] = pts + n * radius
                    strip[:, :, 6] *= alpha
                    self.path.write(strip)
                    self.line.render(gl.TRIANGLE_STRIP, vertices=2 * len(pts))
        self.indicator.render(gl.TRIANGLES, vertices=3)
