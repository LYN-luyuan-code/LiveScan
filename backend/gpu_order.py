"""Stable back-to-front indices for Gaussian alpha blending, entirely on GL 4.3.

One 256-thread workgroup per 256 points. Radix sort the same millimetre
keys as the CPU in two passes, least significant byte first. For each pass
the destination is the sum of a bin offset, a block offset within the bin
and a rank within the block. Atomics only build histograms and bit masks,
so GPU scheduling cannot reorder equal depths. No CPU readback of counts.
"""

import moderngl as gl

from .visibility import GLSL

_COMMON = """
#version 430
layout(local_size_x=256) in;
layout(std430,binding=0) readonly buffer Points { float xyzrgb[]; };
layout(std430,binding=1) buffer Pairs { uvec2 pairs[]; };
layout(std430,binding=2) buffer Temp { uvec2 tmp[]; };
layout(std430,binding=3) buffer Histogram { uint offsets[]; };
layout(std430,binding=4) buffer Totals { uint bins[256]; };
layout(std430,binding=5) buffer Indices { uint order[]; };
layout(std430,binding=6) buffer Draw { uint command[5]; };
#define lane gl_LocalInvocationIndex
#define block gl_WorkGroupID.x
#define idx gl_GlobalInvocationID.x
"""

_HISTOGRAM = (
    _COMMON
    + GLSL
    + """
layout(std430,binding=7) readonly buffer Observations { uint observation[]; };
uniform vec3 center, rightAxis, upAxis, backAxis;
uniform float distanceToCenter, focal, cut;
uniform vec2 size;
uniform uint count;
uniform bool high;
shared uint hist[256];
void main() {
    hist[lane]=0u;
    barrier();
    if (high) {
        if (idx<command[0]) atomicAdd(hist[tmp[idx].x>>8],1u);
    } else if (idx<count) {
        uint key=0xffffffffu;
        uint p=11u*idx;
        vec3 xyz=vec3(xyzrgb[p],xyzrgb[p+1],xyzrgb[p+2]);
        vec3 normal=vec3(xyzrgb[p+8],xyzrgb[p+9],xyzrgb[p+10]);
        vec3 v=xyz-center;
        float z=distanceToCenter-dot(v,backAxis);
        // Same conservative culling as the vertex shader, including coverage
        // around the viewport and the follower's larger near clip distance.
        if (z>cut && abs(dot(v,rightAxis)*focal)<=(size.x*.5+64.)*z &&
                     abs(dot(v,upAxis)*focal)<=(size.y*.5+64.)*z &&
                     facing(normal,backAxis*distanceToCenter-v,observation[idx])>0.) {
            precise float d=dot(xyz,backAxis)-dot(center,backAxis);
            precise float millimetres=d*1000.+32768.;
            key=uint(clamp(millimetres,0.,65535.));
            atomicAdd(hist[key&255u],1u);
        }
        pairs[idx]=uvec2(key,idx);
    }
    barrier();
    offsets[lane*gl_NumWorkGroups.x+block]=hist[lane];
}
"""
)

_SCAN = (
    _COMMON
    + """
shared uint prefix[256];
// Inclusive scan of each workgroup. Its last lane carries the total.
uint scan(uint value) {
    prefix[lane]=value;
    barrier();
    for (uint step=1u;step<256u;step*=2u) {
        if (lane>=step) value+=prefix[lane-step];
        barrier();
        prefix[lane]=value;
        barrier();
    }
    return value;
}
"""
)

# Each bin receives up to 1563 block counts for a 400k preview. Scan
# consecutive 256-element tiles, carrying totals into the next tile.
_BLOCKS = (
    _SCAN
    + """
uniform uint groups;
void main() {
    uint base=0u;
    for (uint start=0u;start<groups;start+=256u) {
        uint i=start+lane;
        uint pos=block*groups+i;
        uint n=i<groups ? offsets[pos] : 0u;
        uint sum=scan(n);
        if (i<groups) offsets[pos]=base+sum-n;
        base+=prefix[255];
        barrier();
    }
    if (lane==0u) bins[block]=base;
}
"""
)

_BINS = (
    _SCAN
    + """
void main() {
    uint n=bins[lane];
    uint sum=scan(n);
    bins[lane]=sum-n;
    if (lane==255u) {
        // DrawElementsIndirectCommand for one indexed POINTS draw.
        command[0]=sum;
        command[1]=1u;
        command[2]=0u;
        command[3]=0u;
        command[4]=0u;
    }
}
"""
)

_SCATTER = (
    _COMMON
    + """
uniform uint count;
uniform bool high;
shared uint mask[8][256];
void main() {
    for (uint i=0u;i<8u;++i) mask[i][lane]=0u;
    barrier();
    bool valid=idx<(high ? command[0] : count);
    uvec2 pair=uvec2(0xffffffffu);
    if (valid) pair=high ? tmp[idx] : pairs[idx];
    valid=pair.x!=0xffffffffu;
    uint bin=high ? pair.x>>8 : pair.x&255u;
    uint word=lane>>5, bit=1u<<(lane&31u);
    if (valid) atomicOr(mask[word][bin],bit);
    barrier();
    if (!valid) return;
    // One bit per input lane. Count only preceding lanes in the same bin.
    uint rank=uint(bitCount(mask[word][bin]&(bit-1u)));
    for (uint i=0u;i<word;++i) rank+=uint(bitCount(mask[i][bin]));
    uint dst=bins[bin]+offsets[bin*gl_NumWorkGroups.x+block]+rank;
    if (high) order[dst]=pair.y;
    else tmp[dst]=pair;
}
"""
)


class GpuOrder:
    def __init__(self, ctx, points, order, observed, capacity):
        self.ctx = ctx
        self.histogram = ctx.compute_shader(_HISTOGRAM)
        self.blocks = ctx.compute_shader(_BLOCKS)
        self.bins = ctx.compute_shader(_BINS)
        self.scatter = ctx.compute_shader(_SCATTER)
        self.command = ctx.buffer(reserve=20)
        self.buffers = (
            points,
            ctx.buffer(reserve=capacity * 8),
            ctx.buffer(reserve=capacity * 8),
            ctx.buffer(reserve=((capacity + 255) // 256) * 256 * 4),
            ctx.buffer(reserve=256 * 4),
            order,
            self.command,
            observed,
        )

    def draw(self, vao, count, camera):
        groups = (count + 255) // 256
        for binding, buf in enumerate(self.buffers):
            buf.bind_to_storage_buffer(binding)
        for key, value in camera.items():
            self.histogram[key].value = value
        self.histogram["count"].value = count
        self.scatter["count"].value = count
        self.blocks["groups"].value = groups
        for high in (False, True):
            self.histogram["high"].value = high
            self.scatter["high"].value = high
            self.histogram.run(groups)
            self.ctx.memory_barrier(gl.SHADER_STORAGE_BARRIER_BIT)
            self.blocks.run(256)
            self.ctx.memory_barrier(gl.SHADER_STORAGE_BARRIER_BIT)
            self.bins.run()
            self.ctx.memory_barrier(gl.SHADER_STORAGE_BARRIER_BIT)
            self.scatter.run(groups)
            self.ctx.memory_barrier(gl.SHADER_STORAGE_BARRIER_BIT)
        self.ctx.memory_barrier(gl.ELEMENT_ARRAY_BARRIER_BIT | gl.COMMAND_BARRIER_BIT)
        vao.render_indirect(self.command, mode=gl.POINTS, count=1)
