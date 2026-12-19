#version 430
// Integrate only a narrow band around observed surfaces. No free-space carving.
layout(local_size_x=8,local_size_y=8,local_size_z=2) in;
layout(std430,binding=0) writeonly buffer Volume { float sdf[]; };
layout(std430,binding=1) readonly buffer Cameras { mat4 matrix[]; };
uniform sampler2DArray measurements;
uniform ivec3 extent;
uniform int base;
uniform vec3 origin;
uniform int views;
uniform float spacing;
void main(){
    ivec3 p=ivec3(gl_GlobalInvocationID)+ivec3(0,0,base);
    if(any(greaterThanEqual(p,extent)))return;
    vec4 world=vec4(origin+vec3(p)*spacing,1.);
    float sum=0.,weight=0.;
    int count=0;
    for(int i=0;i<views;++i){
        vec3 q=(matrix[i]*world).xyz;
        if(q.z<.18)continue;
        vec2 uv=q.xy/q.z;
        if(any(lessThan(uv,vec2(.006))) || any(greaterThan(uv,vec2(.994))))continue;
        float z=textureLod(measurements,vec3(uv,i),0.).r;
        float d=z-q.z;
        float band=max(3.*spacing,.055*q.z);
        if(z<.2 || abs(d)>band)continue;
        float w=1./(1.+2.*d*d/(band*band));
        sum+=w*d;
        weight+=w;
        ++count;
    }
    int id=(p.z*extent.y+p.y)*extent.x+p.x;
    sdf[id]=(count>=2 && weight>=1.0)?sum/weight:100.;
}
