#version 430
// The depth filter uses SSBOs 0..4 in the same context. These bindings are private.
layout(local_size_x=256) in;
layout(std430,binding=5) buffer Positions { vec4 samples[]; };
layout(std430,binding=6) buffer Streak { uint votes[]; };
layout(std430,binding=7) buffer InputOutput { uint work[]; };
uniform uint count;
uniform bool patching, classify;
uniform ivec2 dims;
uniform vec4 lens, sphere;
uniform mat3 worldToCamera;
uniform vec3 eye;
uniform float farLimit, liveRadius;
shared uint mask[8], distant[8];

// Same conservative centre + six neighbours rule as the CPU path. Use
// unsigned mm with confidence in bits 16..23, before any AI hole filling.
bool valid(uint sampleBits){
    uint z=sampleBits&65535u;
    return z>=200u && z<=8000u && (sampleBits>>16u)>=110u;
}

uint freeDepth(int i){
    int u=i%dims.x, v=i/dims.x;
    if(u<1 || v<1 || u>=dims.x-1 || v>=dims.y-1 || !valid(work[i]))return 0u;
    uint lo=65535u,hi=0u;
    int hits=0;
    for(int y=-1;y<=1;++y)for(int x=-1;x<=1;++x){
        uint packedDepth=work[i+y*dims.x+x];
        if(valid(packedDepth)){
            uint mm=packedDepth&65535u;
            lo=min(lo,mm);
            hi=max(hi,mm);
            ++hits;
        }
    }
    return (hits>=7 && float(hi-lo)<25.+.03*float(lo)) ? lo : 0u;
}

void main() {
    uint i=gl_GlobalInvocationID.x;
    if(patching){
        if(i>=count)return;
        uint base=i*5u;
        uint row=work[base];
        samples[row]=vec4(uintBitsToFloat(work[base+1u]),uintBitsToFloat(work[base+2u]),
                          uintBitsToFloat(work[base+3u]),uintBitsToFloat(work[base+4u]));
        votes[row]=0u;
        return;
    }
    int pixels=dims.x*dims.y;
    if(classify){
        if(i<uint(pixels))work[pixels+int(i)]=freeDepth(int(i));
        return;
    }
    uint lane=gl_LocalInvocationID.x;
    if(lane<8u){mask[lane]=0u; distant[lane]=0u;}
    barrier();
    if(i<count){
        vec4 point=samples[i];
        vec3 delta=point.xyz-eye;
        vec3 p=worldToCamera*delta;
        float z=-p.z;
        uint next=0u;
        if(liveRadius>0. && dot(delta,delta)>liveRadius*liveRadius){
            atomicOr(distant[lane>>5u],1u<<(lane&31u));
        }else if(z>=.2 && z<=farLimit && (sphere.w<=0. || distance(point.xyz,sphere.xyz)<=sphere.w)){
            vec2 xy=lens.zw+lens.xy*vec2(p.x,-p.y)/z+.5;
            if(all(greaterThanEqual(xy,vec2(1.)))&&all(lessThan(xy,vec2(dims-1)))){
                float nearMM=float(work[pixels+int(xy.y)*dims.x+int(xy.x)]);
                bool clear=nearMM>55.+1025.*z;
                bool close=nearMM>20.+1019.*z;
                if(clear || close){
                    // Consecutive usable observations. Small discrepancies must persist
                    // longer than a foreground that is clearly in empty space.
                    uint old=votes[i];
                    uint anyRun=min(15u,(old&15u)+1u);
                    uint clearRun=clear?min(5u,(old>>4u)+1u):0u;
                    next=(clearRun<<4u)|anyRun;
                    bool stable=point.w>=3.;
                    if(clearRun >= (stable?5u:3u) || anyRun >= (stable?12u:8u))
                        atomicOr(mask[lane>>5u],1u<<(lane&31u));
                }
            }
        }
        votes[i]=next;
    }
    barrier();
    if(lane<8u){
        int outWord=2*pixels+int(gl_WorkGroupID.x*8u+lane);
        work[outWord]=mask[lane];
        if(liveRadius>0.)work[outWord+int(gl_NumWorkGroups.x*8u)]=distant[lane];
    }
}
