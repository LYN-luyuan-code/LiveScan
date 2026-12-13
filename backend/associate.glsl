#version 430
// Compare each calibrated measurement with recent observations and keyframes.
// World points stay in the anchor frame. Pending observations never enter the map.
layout(local_size_x=256) in;
layout(std430, binding=1) buffer Observations { uint depth[]; };
layout(std430, binding=2) buffer History { vec4 history[]; };
layout(std430, binding=3) writeonly buffer Output { float points[]; };
layout(std430, binding=4) buffer Counters { uint merged; uint pending; };
uniform ivec2 dims;
uniform vec4 kd,kr,region;
uniform mat3 rotation;
uniform vec3 eye;
uniform float liveRadius;
uniform int dst, refCount, slots[5];
uniform mat4 reproj[5];
uniform bool bootstrap, depthOnly, detail;
uniform float spacing;
uniform sampler2D color;
uniform int stridePx, phase;

// Sign records confirmation. Magnitude is the length of a consistent run.
float mm(int i){return float(depth[i]&65535u);}
vec3 normalAt(int i,ivec2 uv,vec2 ray,float z) {
    if(uv.x==0||uv.y==0||uv.x==dims.x-1||uv.y==dims.y-1)return vec3(0.);
    float l=mm(i-1),r=mm(i+1),u=mm(i-dims.x),b=mm(i+dims.x);
    if(max(max(abs(l-z),abs(r-z)),max(abs(u-z),abs(b-z)))>.035*z+12.)return vec3(0.);
    vec2 d=vec2(r-l,u-b)*.5*kd.xy;
    return rotation*normalize(vec3(d,z+ray.x*d.x-ray.y*d.y));
}

void main(){
    int i=int(gl_GlobalInvocationID.x),n=dims.x*dims.y;
    if(i>=n)return;
    int outIndex=i/stridePx;
    // Stagger samples across rows and across time to avoid vertical striping.
    int first=outIndex*stridePx;
    int offset=(phase+first/dims.x)%min(stridePx,n-first);
    bool emitSample=i==first+offset;
    if(emitSample)points[outIndex*11+7]=0.;
    history[dst*n+i]=vec4(0.);
    uint packedDepth=depth[i];
    if(packedDepth==0u)return;
    float zmm=float(packedDepth&65535u),z=zmm*.001;
    ivec2 uv=ivec2(i%dims.x,i/dims.x);
    vec2 ray=(vec2(uv)-kd.zw)/kd.xy;
    ivec2 rgb=ivec2(roundEven(ray*kr.xy+kr.zw));
    if(any(lessThan(rgb,ivec2(0)))||any(greaterThanEqual(rgb,textureSize(color,0))))return;
    vec3 dir=rotation*vec3(ray.x,-ray.y,-1.);
    vec3 world=eye+dir*z;
    if(liveRadius>0. && distance(world,eye)>liveRadius)return;
    if(region.w>0. && distance(world,region.xyz)>region.w)return;
    bool trusted=(packedDepth>>16)>=160u;
    float tolerance=min(.085,.012+.016*z);
    vec4 best=vec4(0.);
    float score=100., bestDelta=0., bestTangent=0.;
    bool confirmed=false, conflict=false, interrupted=false;
    bool doubleLayer=false;
    float runs=0.;
    for(int j=0;j<refCount;j++){
        vec3 q=(reproj[j]*vec4(world,1.)).xyz;
        if(q.z<=.1)continue;
        ivec2 xy=ivec2(roundEven(q.xy/q.z));
        if(any(lessThan(xy,ivec2(0)))||any(greaterThanEqual(xy,dims)))continue;
        vec4 prev=history[slots[j]*n+xy.x+xy.y*dims.x];
        if(prev.w==0. || (j>=2 && prev.w<0.))continue;
        vec3 diff=prev.xyz-world;
        float delta=-dot(diff,rotation[2]);
        float error=abs(delta);
        float lateral=length(diff-dir*(dot(diff,dir)/dot(dir,dir)));
        // A disocclusion/foreground change must persist before becoming geometry.
        if(error>tolerance){
            if(j==0)interrupted=true;
            if(j<2 && prev.w>0.){
                conflict=true;
                if(error<tolerance*2.5)doubleLayer=true;
            }
            continue;
        }
        if(lateral>max(spacing*2.,1.45*z/min(kd.x,kd.y)))continue;
        if(j<2){
            // Bridge one hole but never count alternating depth spikes as
            // a run. A pending occluder may reveal an established surface.
            if(j==1 && (conflict || (interrupted && prev.w<0.)))continue;
            confirmed=confirmed || prev.w>0.;
            runs=max(runs,abs(prev.w));
        }
        // Older viewpoints may stabilize a location, but they cannot
        // independently confirm a point or veto a newly observed surface.
        float rank=lateral+error*.03+(prev.w<0.?.12:0.);
        if(j>=2 && prev.w>0.)rank-=spacing*.35;
        if(rank<score){
            best=prev;
            bestDelta=delta;
            bestTangent=lateral;
            score=rank;
        }
    }
    bool support=best.w>0.;
    // Smooth and AI observations must agree across time. Foreground conflicts
    // require three independent frames, even at high Raw Depth confidence.
    bool accept=confirmed || (conflict ? (runs>=2. && !doubleLayer) :
                     (runs>=1. || (bootstrap && (trusted || depthOnly))));
    if(!accept){
        history[dst*n+i]=vec4(world,-min(3.,runs+1.));
        if(emitSample)atomicAdd(pending,1u);
        return;
    }
    if(detail){
        if(support && bestTangent<=spacing*.7 && abs(bestDelta)<=spacing*.25)world=best.xyz;
        else world+=dir*bestDelta*.15;
    } else if(support){
        // Reuse the canonical position if it still fits the pixel footprint.
        // Otherwise constrain only depth to keep newly uncovered tangential detail.
        if(bestTangent<=max(spacing*.82,.72*z/min(kd.x,kd.y)))world=best.xyz;
        else world+=dir*bestDelta;
    } else if(best.w<0.)world+=dir*bestDelta*.5;
    if(region.w>0. && distance(world,region.xyz)>region.w)return;
    if(liveRadius>0. && distance(world,eye)>liveRadius)return;
    history[dst*n+i]=vec4(world,min(8.,runs+1.));
    if(!emitSample)return;
    if(support)atomicAdd(merged,1u);
    vec3 rgbValue=texelFetch(color,rgb,0).rgb;
    vec3 normal=normalAt(i,uv,ray,zmm);
    int off=outIndex*11;
    for(int k=0;k<3;k++){
        points[off+k]=world[k];
        points[off+3+k]=rgbValue[k];
        points[off+8+k]=normal[k];
    }
    points[off+6]=clamp(.72*z*sqrt(float(stridePx))/min(kd.x,kd.y),detail?min(.004,spacing*.6):.004,.045);
    points[off+7]=float(packedDepth>>16)/255.;
}

