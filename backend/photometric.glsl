#version 430
// Calibrated plane sweep around the metric prior. The source raster is immutable.
layout(local_size_x=8,local_size_y=8) in;
layout(std430,binding=1) readonly buffer Cameras { mat4 matrix[]; };
layout(std430,binding=2) readonly buffer Neighbors { ivec4 other[]; };
layout(std430,binding=3) readonly buffer Rays { mat4 unproject[]; };
layout(r32f,binding=0) writeonly uniform image2DArray refined;
uniform sampler2DArray measurements;
uniform sampler2DArray rgb;
uniform int layer;
uniform int steps;
const vec2 offsets[5]=vec2[](vec2(0.),vec2(2.,0.),vec2(-2.,0.),vec2(0.,2.),vec2(0.,-2.));
void main(){
    ivec2 pixel=ivec2(gl_GlobalInvocationID.xy);
    vec2 size=vec2(textureSize(measurements,0).xy);
    if(any(greaterThanEqual(vec2(pixel),size)))return;
    vec2 uv=(vec2(pixel)+.5)/size;
    float prior=texelFetch(measurements,ivec3(pixel,layer),0).r;
    float best=1e6,initial=1e6,depth=prior;
    vec3 ref[5];
    float contrast=0.;
    for(int k=0;k<5;k++){
        ref[k]=textureLod(rgb,vec3(uv+offsets[k]/size,layer),0.).rgb;
        contrast+=length(ref[k]-ref[0]);
    }
    if(prior>.2 && contrast>.11 && all(lessThan(abs(uv-.5),vec2(.488)))){
        for(int s=-steps;s<=steps;s++){
            float delta=float(s)*.12/float(steps);
            float z=prior*(1.+delta);
            vec4 world=unproject[layer]*vec4(uv*z,z,1.);
            float first=1.,second=1.;
            for(int m=0;m<4;m++){
                int j=other[layer][m];
                if(j<0)continue;
                vec3 q=(matrix[j]*world).xyz;
                if(q.z<.2)continue;
                vec2 xy=q.xy/q.z;
                if(any(greaterThan(abs(xy-.5),vec2(.483))))continue;
                float observed=textureLod(measurements,vec3(xy,j),0.).r;
                float disagreement=abs(observed-q.z)/q.z;
                if(disagreement>.105)continue;
                mat4 warp=matrix[j]*unproject[layer];
                vec3 bias=textureLod(rgb,vec3(xy,j),0.).rgb-ref[0];
                float value=.16*min(length(bias),.45)+.38*disagreement;
                for(int k=1;k<5;k++){
                    vec3 t=q+(warp*vec4(offsets[k]*z/size,0.,0.)).xyz;
                    vec3 error=textureLod(rgb,vec3(t.xy/t.z,j),0.).rgb-ref[k]-.55*bias;
                    value+=.21*min(length(error),.35);
                }
                second=min(second,max(value,first));
                first=min(first,value);
            }
            if(second>.145)continue;
            float cost=.5*(first+second)+.022*pow(abs(delta)/.12,2.);
            if(s==0)initial=cost;
            if(cost<best){best=cost;depth=z;}
        }
    }
    if(best>.115 || best+.009>=initial)depth=prior;
    imageStore(refined,ivec3(pixel,layer),vec4(mix(prior,depth,.66),0.,0.,0.));
}
