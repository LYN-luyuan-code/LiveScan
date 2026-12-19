#version 430
layout(local_size_x=128) in;
layout(std430,binding=0) writeonly buffer Owners { int owner[]; };
layout(std430,binding=1) readonly buffer Cameras { mat4 matrix[]; };
layout(std430,binding=2) readonly buffer Centers { vec4 eye[]; };
layout(std430,binding=3) readonly buffer Positions { vec4 points[]; };
layout(std430,binding=4) readonly buffer Faces { uint ids[]; };
uniform int views;
uniform int total;
uniform float spacing;
uniform sampler2DArray measurements;
void main(){
    uint f=gl_GlobalInvocationID.x;
    if(f>=total)return;
    vec3 a=points[ids[3*f]].xyz;
    vec3 b=points[ids[3*f+1]].xyz;
    vec3 c=points[ids[3*f+2]].xyz;
    vec3 point=(a+b+c)/3.;
    vec3 n=normalize(cross(b-a,c-a));
    float best=0.;
    int index=-1;
    for(int i=0;i<views;++i){
        vec3 ray=eye[i].xyz-point;
        float front=dot(n,normalize(ray));
        if(front<.12)continue;
        vec3 q=(matrix[i]*vec4(point,1.)).xyz;
        if(q.z<.18)continue;
        vec2 uv=q.xy/q.z;
        vec2 offset=abs(uv-.5);
        if(max(offset.x,offset.y)>.49)continue;
        float z=textureLod(measurements,vec3(uv,i),0.).r;
        float d=abs(z-q.z)/max(2.5*spacing,.048*q.z);
        if(z<.2 || d>1.)continue;
        float score=front*(1.-dot(offset,offset))*eye[i].w/((1.+.32*d)*q.z);
        if(score>best){best=score;index=i;}
    }
    owner[f]=index;
}
