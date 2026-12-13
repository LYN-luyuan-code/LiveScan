"""Synthetic range-camera fusion for the film. Independent, offline. No LAN or exported user models."""
import os, sys, time, math
from pathlib import Path
import numpy as np
from PIL import Image
from numba import njit
from shots import *
work=Path('builds/film/work')
def accumulate(p,passes):
    # Reduce several million observations to surface patches on a regular grid.
    a=np.concatenate(passes)
    if not len(a):return a
    chair=a[:,6]>.5
    size=np.where(chair,np.float32(.0038),np.float32(.009))
    grid=np.floor(a[:,:3]/size[:,None]).astype('int64')+4096
    ids=(grid[:,0]<<28)+(grid[:,1]<<14)+grid[:,2]+(chair.astype('int64')<<44)
    del grid,size,chair
    order=np.argsort(ids,kind='stable');ids=ids[order]
    first=np.r_[0,np.flatnonzero(np.diff(ids))+1]
    z=a[order];del ids,a,order
    z[:,:10]*=z[:,10,None]
    z=np.add.reduceat(z,first,axis=0)
    z[:,:10]/=z[:,10,None]
    if p:
        z[:,3:6]/=np.maximum(1.e-5,np.linalg.norm(z[:,3:6],axis=1))[:,None]
        z[:,10]=np.where(z[:,6]>.5,.0038,.009)
    return z
def fuse(folder):
    tmp=[];sub=[]
    for f,cam in enumerate(views()):
        name=work/folder/f'{f:04}.png'
        a=np.load(name.with_suffix('.npy')).reshape(-1,7)
        rgb=np.asarray(Image.open(name).convert('RGB')).reshape(-1,3)
        eye=np.array(cam[0],np.float32)
        m=(a[:,2]>=-.004)&(a[:,0]<2.1)&(a[:,1]<1.89)&(a[:,2]<2.3)
        if f>=14:m&=(a[:,6]>.5)|((a[:,2]<.01)&(np.linalg.norm(a[:,:2],axis=1)<1.1))
        if eye[0]>2.:m&=a[:,0]<1.92
        m&=(a[:,3]**2+a[:,4]**2+a[:,5]**2>.9)
        a=a[m];rgb=rgb[m]
        v=eye-a[:,:3];r=np.linalg.norm(v,axis=1)
        ang=(v*a[:,3:6]).sum(axis=1)/r
        w=np.maximum(ang,.03)**1.6/(.1+r*r)
        samp=np.column_stack((a,rgb,w)).astype('f')
        tmp.append(samp[ang>.075])
        if len(tmp)>=2 or f==len(views())-1:
            sub.append(accumulate(False,tmp));tmp=[]
            if len(sub)==4:sub=[accumulate(False,sub)]
            print(f,'batch',len(sub[-1]),flush=True)
    pts=accumulate(True,sub)
    rng=np.random.default_rng(32)
    pts=pts[rng.permutation(len(pts))]
    print('points',len(pts),'chair',int(sum(pts[:,6]>.5)),flush=True)
    np.save(work/'surface.npy',pts)
    return pts
@njit(cache=True)
def raster(points,eye,m,w,h,foc,sx,sy,radius,scan,split,aa):
    # Gaussian footprint, anisotropic with respect to the local tangent plane.
    depth=np.full((h,w),1000,np.float32)
    buf=np.zeros((h,w,4),np.float32)
    for k in range(len(points)):
        v=points[k]
        px=v[0];py=v[1];pz=v[2]
        x=px-eye[0];y=py-eye[1];z=pz-eye[2]
        d=m[2,0]*x+m[2,1]*y+m[2,2]*z
        if d<=.08:continue
        if px< -2.059 or py>1.834 or pz>1.71:continue
        if px*px+(py-.05)**2+(pz-.474)**2>radius*radius:continue
        if v[6]<.5 and ((px>2 and eye[0]>1.99) or (py>1.71 and eye[1]>1.78)):continue
        fac=foc/d
        u=(m[0,0]*x+m[0,1]*y+m[0,2]*z)*fac+sx
        b=(m[1,0]*x+m[1,1]*y+m[1,2]*z)*fac+sy
        if u< -12 or u>w+12 or b< -12 or b>h+12:continue
        nx=v[3];ny=v[4];nz=v[5]
        view=-(nx*x+ny*y+nz*z)/d
        if view<-.035:continue
        # Tangent axes of projected ellipse. Minimum footprint keeps subpixels stable.
        ax=m[0,0]*nx+m[0,1]*ny+m[0,2]*nz
        ay=m[1,0]*nx+m[1,1]*ny+m[1,2]*nz
        grid=v[10]
        scale=grid*fac
        rad=min(18.,math.sqrt((1.62*scale)**2+1.41*aa**2))
        invsq=1/(rad*rad)
        eccentricity=min(8.,(1-max(.0,min(view,1.))**2)/(.11+view*view+1.1/(scale*scale)))
        A=(1+eccentricity*ax*ax)*invsq
        B=2*eccentricity*ax*ay*invsq
        C=(1+eccentricity*ay*ay)*invsq
        shade=.96+.04*min(1.,max(0.,view))
        alpha=min(1.,max(.18,view*6))
        rr=v[7]*shade;gg=v[8]*shade;bb=v[9]*shade
        if scan>-1:
            # Leading edge in the RGB-to-geometry reveal: brief untextured plaster.
            pos=scan-(u/w-.13*(b/h-.5)+.06*pz+.033*py)
            if pos<-.22:continue
            if pos<.285:
                t=max(0.,pos/.285);t=t*t*(3-2*t)
                val=(.64+.26*nz-.17*nx-.1*ny)*215.
                rr=rr*t+(1-t)*val;gg=gg*t+(1-t)*val;bb=bb*t+(1-t)*val
        tolerance=grid*1.62
        for j in range(max(0,math.ceil(b-rad)),min(h,int(b+rad)+1)):
            cy=j-b
            for i in range(max(0,math.ceil(u-rad)),min(w,int(u+rad)+1)):
                if depth[j,i]<d-tolerance:continue
                cx=i-u
                offset=A*cx*cx+B*cx*cy+C*cy*cy
                if offset>=1:continue
                f=(1-offset);f=f*f*f*alpha
                if f<.002:continue
                if depth[j,i]>d+tolerance:
                    buf[j,i,0]=rr*f;buf[j,i,1]=gg*f;buf[j,i,2]=bb*f;buf[j,i,3]=f
                else:
                    buf[j,i,0]+=rr*f;buf[j,i,1]+=gg*f;buf[j,i,2]+=bb*f;buf[j,i,3]+=f
                if d<depth[j,i]:depth[j,i]=d
    result=np.empty((h,w,4),np.uint8)
    for j in range(h):
        for i in range(w):
            a=buf[j,i,3]
            inv=1/max(.0001,a)
            result[j,i,0]=min(255,max(0,1.075*(buf[j,i,0]*inv-113)+117))
            result[j,i,1]=min(255,max(0,1.083*(buf[j,i,1]*inv-113)+117))
            result[j,i,2]=min(255,max(0,1.09*(buf[j,i,2]*inv-113)+118))
            result[j,i,3]=min(255,round(255*a/.024))
    # Subpixel cracks in a surface should not expose the background.
    for j in range(1,h-1):
        for i in range(1,w-1):
            if result[j,i,3]<245 and buf[j,i,3]>.0001:
                count=0
                for jy in range(j-1,j+2):
                    for ix in range(i-1,i+2):
                        if buf[jy,ix,3]>.024:count+=1
                if count>=5:result[j,i,3]=255
    return result
def draw(points,camera,w,h,radius=20,scan=-2,cut=0):
    eye,aim,lens,shift,_,roll=camera
    eye=np.array(eye);z=np.array(aim)-eye;z/=np.linalg.norm(z)
    x=np.cross(z,[0,0,1]);x/=np.linalg.norm(x)
    y=np.cross(z,x)
    m=np.stack([x,y,z])
    c=raster(points,eye,m,w,h,w*lens/36,w*(.5-shift)-.5,h*.5-.5,radius,scan,cut,1.)
    return Image.fromarray(c)
def sample(f,pts,w):
    h=round(w*9/16)
    if 360<=f<480:
        a=draw(pts,split_camera(f,0),w,h)
        b=draw(pts,split_camera(f,1),w,h)
        mid=round(w*.5*ease((f-360)/30)*(1-ease((f-449)/31)))
        out=Image.new('RGBA',(w,h))
        out.paste(a.crop(((w-mid)//2,0,(w+mid)//2,h)))
        out.paste(b.crop((mid//2,0,w-(mid-mid//2),h)),(mid,0))
        return out
    scan=-2
    if f<=255:scan=mix(-.18,1.35,smooth((f-215)/40))
    rad=20 if f<600 else 1+3.3*(1-smooth((f-600)/57))**2
    return draw(pts,frame_camera(f),w,h,rad,scan)
def render(f,pts,w):
    # Integrate subframe views during fast changes of camera, angle and radius.
    motion=any(a<=f<b for a,b in [(251,324),(363,391),(450,479),(512,548),(605,650),(705,791),(815,839)])
    if w<1600 or not motion:return sample(f,pts,w)
    a=sample(f-.15,pts,w).convert('RGBa')
    b=sample(f+.15,pts,w).convert('RGBa')
    c=sample(f,pts,w).convert('RGBa')
    return Image.blend(Image.blend(a,b,.5),c,1/3).convert('RGBA')
if __name__=='__main__':
    if sys.argv[1]=='fuse':fuse(sys.argv[2]);sys.exit()
    pts=np.load(work/'surface.npy')
    out=work/sys.argv[1];out.mkdir(exist_ok=True)
    frames=[]
    for a in sys.argv[3:]:
        if ':' in a:frames+=list(range(*map(int,a.split(':'))))
        else:frames.append(int(a))
    for f in frames:
        if (out/f'{f:04}.png').exists():continue
        t=time.perf_counter()
        img=render(f,pts,int(sys.argv[2]));img.save(out/f'{f:04}.tmp.png',compress_level=1)
        os.replace(out/f'{f:04}.tmp.png',out/f'{f:04}.png')
        if f%10==0 or len(frames)<32:print(f,round(time.perf_counter()-t,2),flush=True)







