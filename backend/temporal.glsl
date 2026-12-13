#version 430
// Reproject spatially filtered observations, never the output of this pass.
// Each thread writes one pixel in a slot disjoint from all read slots.
layout(local_size_x=256) in;
layout(std430, binding=0) buffer Ring { uint history[]; };
layout(std430, binding=1) buffer Measurements { uint depth[]; };
uniform ivec2 dims;
uniform int dst, count, required, slots[8];
uniform mat4 prior[8];

void main(){
    int i=int(gl_GlobalInvocationID.x), n=dims.x*dims.y;
    if(i>=n)return;
    uint center=depth[i], c=center>>16;
    // Confidence 96 is reserved here for optional AI hole filling.
    history[dst*n+i]=c>96u?center:0u;
    if(c<=96u || count==0)return;
    float z=float(center&65535u)*.001;
    vec3 ray=vec3(i%dims.x,i/dims.x,1.);
    float sum=0., total=1.;
    int behind=0;
    float gate=min(.045,.012+.014*z);
    for(int j=0;j<count;j++){
        vec3 r=mat3(prior[j])*ray;
        vec3 q=r*z+prior[j][3].xyz;
        if(q.z<.2 || r.z<.65)continue;
        ivec2 xy=ivec2(roundEven(q.xy/q.z));
        if(any(lessThan(xy,ivec2(0)))||any(greaterThanEqual(xy,dims)))continue;
        uint prev=history[slots[j]*n+xy.y*dims.x+xy.x];
        if(prev==0u)continue;
        float dz=(float(prev&65535u)*.001-q.z)/r.z;
        if(dz>.09)behind++;
        if(abs(dz)>gate)continue;
        sum+=dz;
        total+=1.;
    }
    int needed=c>=160u ? required/2 : required;
    depth[i]=behind<2 && total>float(needed) ? ((c<<16) | uint(roundEven(1000.*(z+sum/total)))) : 0u;
}
