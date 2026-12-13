// Windows x64 acceleration of fusion.project and tracking.Tracker.stabilize.
// All array lengths are checked before dispatch. Storage belongs to NumPy.
#include <stdint.h>
#include <stdlib.h>
#include <math.h>
#define API __declspec(dllexport)
// Return indices only. The outside of a temporary region stays in the map.
API int region_indices(const float *p, int n, const float *sphere, int32_t *out) {
    int count=0;
    for(int i=0;i<n;i++,p+=11){
        const float x=p[0]-sphere[0],y=p[1]-sphere[1],z=p[2]-sphere[2];
        if(x*x+y*y+z*z<=sphere[3]*sphere[3]) out[count++]=i;
    }
    return count;
}
static inline int usable(const uint16_t *d, const uint8_t *c, int i) {
    return d[i]>=200 && d[i]<=8000 && (!c || c[i]>=96);
}
static inline float bounded(float x, float a, float b) {
    return x < a ? a : (x>b ? b:x);
}
static inline float dot3(const float *m,float x,float y,float z) {
    return m[0]*x+m[1]*y+m[2]*z;
}

API int project_rgbd(const uint16_t *depth,const uint8_t *quality,const uint8_t *color,
                     int w,int h,int cw,int ch, const float *params,
                     int limit,double offset,float *out) {
    const float *kd=params,*kr=params+4,*r=params+8,*t=params+17;
    const int n=w*h;
    int valid=0;
    if(n>limit) {
        for(int i=0; i<n; ++i) valid+=usable(depth,quality,i);
    }
    const double stride=valid>limit ? (double)valid/limit : 1.0;
    const float size=sqrtf((float)stride);
    const float focal=kd[0]<kd[1]?kd[0]:kd[1];
    int sample=0,seen=0,kept=0;
    int next=(int)(offset*stride);
    for(int i=0;i<n && kept<limit;i++) {
        if(!usable(depth,quality,i)) continue;
        if(stride>1.) {
            if(seen++!=next) continue;
            next=(int)((++sample+offset)*stride);
        }
        const int u=i%w, v=i/w;
        float x=(u-kd[2])/kd[0], y=(v-kd[3])/kd[1];
        float a=nearbyintf(x*kr[0]+kr[2]), b=nearbyintf(y*kr[1]+kr[3]);
        if(!(a>=0 && a<cw && b>=0 && b<ch)) continue;
        const uint8_t *pixel=color+3*((int)b*cw+(int)a);
        float *p=out+11*kept++;
        float z=depth[i]*.001f;
        float nx=0,ny=0,nz=0;
        if(u>0 && u+1<w && v>0 && v+1<h && usable(depth,quality,i-1)
            && usable(depth,quality,i+1) && usable(depth,quality,i-w) && usable(depth,quality,i+w)){
            int d=depth[i],l=depth[i-1],rh=depth[i+1],top=depth[i-w],bottom=depth[i+w];
            float cutoff=.04f*d+12.f;
            if(abs(l-d)<cutoff && abs(rh-d)<cutoff && abs(top-d)<cutoff && abs(bottom-d)<cutoff) {
                nx=(rh-l)*.0005f*kd[0];
                ny=(top-bottom)*.0005f*kd[1];
                nz=z+x*nx-y*ny;
                float inv=1.f/sqrtf(nx*nx+ny*ny+nz*nz);
                nx*=inv;ny*=inv;nz*=inv;
            }
        }
        for(int k=0;k<3;k++){
            p[k]=dot3(r+k*3,x*z,-y*z,-z)+t[k];
            p[k+3]=pixel[k]/255.f;
            p[k+8]=dot3(r+k*3,nx,ny,nz);
        }
        p[6]=bounded(.72f*z*size/focal,.004f,.045f);
        p[7]=quality?quality[i]/255.f:1.f;
    }
    return kept;
}

API int constrain_depth(float *points,int count,const uint16_t *d,const uint8_t *quality,
                        int w,int h,const float *params) {
    const float *k=params,*r=params+4,*t=params+13,*eye=params+16;
    const float dz=-(eye[0]-t[0])*r[6]-(eye[1]-t[1])*r[7]-(eye[2]-t[2])*r[8];
    int kept=0;
    for(int i=0;i<count;i++){
        float *p=points+11*i;
        float x=p[0]-t[0],y=p[1]-t[1],z=p[2]-t[2];
        float distance=-dot3(r+6,x,y,z);
        if(distance>.2f){
            float u=nearbyintf(dot3(r,x,y,z)*k[0]/distance+k[2]);
            float v=nearbyintf(-dot3(r+3,x,y,z)*k[1]/distance+k[3]);
            if(u>=0 && u<w && v>=0 && v<h) {
                int idx=(int)v*w+(int)u;
                if(d[idx]>=200 && d[idx]<=8000 && (!quality || quality[idx]>=100)){
                    float prior=d[idx]*.001f;
                    float err=prior-distance;
                    float tolerance=.011f+.013f*prior;
                    if(fabsf(err)<tolerance){
                        float gain=p[7]>=.63f?.32f:.68f;
                        float scale=err*gain/(distance-dz>.1f?distance-dz:.1f);
                        for(int k=0;k<3;k++) p[k]+=(p[k]-eye[k])*scale;
                    } else if(fabsf(err)<3*tolerance && p[7]<.63f) continue;
                }
            }
        }
        if(kept!=i) for(int j=0;j<11;j++)points[11*kept+j]=p[j];
        kept++;
    }
    return kept;
}
