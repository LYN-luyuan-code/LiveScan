#version 430
// Millimetre depth in low 16 bits, confidence in bits 16..23.
// A separate pass is required before normals use filtered neighbours.
layout(local_size_x=256) in;
layout(std430, binding=0) readonly buffer Input { uint inputDepth[]; };
layout(std430, binding=1) writeonly buffer Clean { uint clean[]; };
layout(std430, binding=4) buffer Counters { uint merged; uint pending; };
uniform ivec2 dims;
uniform uint farMM;
uniform bool sparse;
void main(){
    int i=int(gl_GlobalInvocationID.x);
    if(i==0){merged=0u;pending=0u;}
    if(i>=dims.x*dims.y) return;
    clean[i]=0u;
    uint value=inputDepth[i], center=value&65535u, confidence=value>>16;
    if(center<200u || center>farMM || confidence<96u) return;
    ivec2 p=ivec2(i%dims.x,i/dims.x);
    float z=float(center);
    float tolerance=10.+.014*z, total=2., sum=2.*z;
    int neighbors=0, jumps=0;
    // Give close, similarly deep pixels the most influence. Never average across a step.
    int radius=sparse?2:1;
    for(int y=-radius;y<=radius;y++)for(int x=-radius;x<=radius;x++){
        ivec2 q=p+ivec2(x,y);
        if((x==0 && y==0) || any(lessThan(q,ivec2(0))) || any(greaterThanEqual(q,dims))) continue;
        uint a=inputDepth[q.x+q.y*dims.x];
        float d=float(a&65535u);
        if(d<200. || d>8000. || (a>>16)<96u)continue;
        float diff=abs(d-z);
        if(diff>2.2*tolerance && abs(x)+abs(y)==1) jumps++;
        if(diff>tolerance)continue;
        neighbors++;
        float weight=(1.-.65*diff/tolerance)/(1.+.45*float(x*x+y*y));
        sum+=weight*d;
        total+=weight;
    }
    bool strong=confidence>=160u;
    if(neighbors<(strong?2:4) || (!strong && jumps>0) || (strong && jumps>1))return;
    clean[i]=uint(round(sum/total)) | (confidence<<16);
}
