#version 430
// Associate an incoming estimated surface with stable, front-facing surfels.
// Only incoming positions are changed. Existing geometry is read-only.
layout(local_size_x=256) in;
layout(std430, binding=9) buffer MapRows { float mapRows[]; };
layout(std430, binding=10) buffer Incoming { float samples[]; };
layout(std430, binding=11) buffer Raster { uint raster[]; };
layout(std430, binding=12) buffer Counter { uint matched, rejected; };
layout(std430, binding=13) readonly buffer Updates { uint updates[]; };
uniform ivec2 dims;
uniform vec4 kd, region;
uniform vec3 eye;
uniform mat3 rotation;
uniform float voxel, liveRadius;
uniform int guardOverlap, passKind, mapCount, sampleCount, updateCount;
const uint NONE = 0xffffffffu;
const uint ROW_MASK = 0x3fffffu;

vec3 positionAt(int i) { return vec3(mapRows[i],mapRows[i+1],mapRows[i+2]); }
vec3 normalAt(int i) { return vec3(mapRows[i+8],mapRows[i+9],mapRows[i+10]); }
bool projectPoint(vec3 p,out ivec2 uv,out float z) {
    vec3 q=transpose(rotation)*(p-eye);
    z=-q.z;
    if(z<.2 || z>8.)return false;
    uv=ivec2(roundEven(q.xy*vec2(1.,-1.)/z*kd.xy+kd.zw));
    return all(greaterThanEqual(uv,ivec2(0))) && all(lessThan(uv,dims));
}
bool allowed(vec3 p) {
    return (region.w<=0. || distance(p,region.xyz)<=region.w) &&
           (liveRadius<=0. || distance(p,eye)<=liveRadius);
}
void main() {
    uint id=gl_GlobalInvocationID.x;
    if(passKind==2){
        if(id>=uint(updateCount))return;
        int i=int(id)*12,j=int(updates[i])*11;
        for(int k=0;k<11;k++)mapRows[j+k]=uintBitsToFloat(updates[i+k+1]);
        return;
    }
    if(passKind==0){
        if(id>=uint(mapCount))return;
        int i=int(id)*11;
        vec3 p=positionAt(i), normal=normalAt(i);
        ivec2 uv; float z;
        if(mapRows[i+7]<1.5 || length(normal)<.7 ||
           dot(normal,normalize(eye-p))<.2 || !projectPoint(p,uv,z))return;
        uint encoded=(uint(z*125.)<<22)|id;
        atomicMin(raster[uv.x+uv.y*dims.x],encoded);
        return;
    }
    if(id>=uint(sampleCount))return;
    int i=int(id)*11;
    vec3 p=vec3(samples[i],samples[i+1],samples[i+2]);
    vec3 normal=vec3(samples[i+8],samples[i+9],samples[i+10]);
    vec3 color=vec3(samples[i+3],samples[i+4],samples[i+5]);
    ivec2 uv; float z;
    if(length(normal)<.7 || !projectPoint(p,uv,z))return;
    float tangentLimit=min(.035,max(1.25*voxel,1.0*z/min(kd.x,kd.y)));
    float depthLimit=min(.055,.012+.014*z);
    float best=100., nearest=100.; vec3 target=p; int votes=0, overlap=0;
    for(int dy=-1;dy<=1;dy++)for(int dx=-1;dx<=1;dx++){
        ivec2 xy=uv+ivec2(dx,dy);
        if(any(lessThan(xy,ivec2(0))) || any(greaterThanEqual(xy,dims)))continue;
        uint encoded=raster[xy.x+xy.y*dims.x];
        if(encoded==NONE)continue;
        int j=int(encoded&ROW_MASK)*11;
        vec3 old=positionAt(j), n=normalAt(j);
        vec3 diff=p-old;
        float plane=dot(diff,n), lateral=length(diff-n*plane), distance3=length(diff);
        float appearance=length(color-vec3(mapRows[j+3],mapRows[j+4],mapRows[j+5]));
        if(dot(normal,n)<.90 || !allowed(old))continue;
        if(guardOverlap!=0 && plane<.18)overlap+=(dx==0 && dy==0)?2:1;
        if(abs(plane)>depthLimit || lateral>tangentLimit || distance3>depthLimit ||
           appearance>.20)continue;
        votes++;
        float score=lateral+.55*abs(plane)+appearance*.016;
        if(score<best){best=score; nearest=distance3; target=old;}
    }
    if(votes>=2 || (votes==1 && nearest<=voxel*.65)){
        samples[i]=target.x; samples[i+1]=target.y; samples[i+2]=target.z;
        atomicAdd(matched,1u);
    }else if(overlap>=2){
        samples[i+7]=0.;
        atomicAdd(rejected,1u);
    }
}
