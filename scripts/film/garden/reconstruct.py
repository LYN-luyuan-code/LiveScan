"""Synthetic outdoor sequence for the existing renderer. No sockets, services or user maps."""
from concurrent.futures import ThreadPoolExecutor
import argparse, json, os, time, math
from pathlib import Path
import numpy as np
from PIL import Image
from pathcam import FPS, N, LENS, WORK, ROOT, motion
from backend.export import to_ply
from backend.tracking import Tracker
from backend.protocol import Frame
from backend.clean import SurfaceFilter
from backend.fusion import Map
from backend.render import Renderer
from backend.overlay import follow_camera
from backend.precision import PROFILES

PROFILE=PROFILES['fast']
FAR=5.
def intrinsics(w,h):
    return np.array([w*LENS/36,w*LENS/36,(w-1)*.5,(h-1)*.5],'f')

def sensor(i, raw):
    # Reproducible uncertainty and small holes, applied to the raw optical image only.
    rng=np.random.default_rng(12600+i)
    h,w=raw.shape
    def field(x,y):
        a=rng.standard_normal((y,x),dtype=np.float32)
        return np.asarray(Image.fromarray(a).resize((w,h), Image.Resampling.BILINEAR))
    mm=raw.astype(np.float32)
    error=(2.2+.00094*mm+.00000048*mm*mm)*(field(35,28)+.39*field(w,h))
    drop=(raw==0)|(field(37,28)>1.78-.00015*mm)|(rng.random(raw.shape)<.018)
    return np.where(drop,0,np.maximum(0,3*np.rint((mm+error)/3))).astype('<u2')

def ease(a,b,t):
    q=min(1.,max(0.,(t-a)/(b-a)))
    return q*q*(3-2*q)
def follow(t):
    q=ease(1.1,4.85,t)
    p=ease(9.8,13.6,t)
    u=ease(13.6,15.94,t)
    return (-4+24*q-34*p+23*u, 24-11*q+5*p-4*u, .84+.13*q-.28*p+.07*u,'follow')
def free(t):
    if t<12:
        s=ease(5.6,10.3,t)
        return 36-69*s,36+15*s,1.,'orbit',(.17,.91,.68,9.36+2.16*s)
    q=ease(15.4,20.1,t)
    return 67-87*q,35+13*q,1.,'orbit',(.35,.70,-1.35,14.18+.98*q)
def mode(i):
    return 'follow' if i<6*FPS or 10*FPS<=i<16*FPS else 'orbit'
def view_for(i,rig,size):
    # Move the camera through world space. The map itself never cross-fades.
    t=i/FPS
    if mode(i)=='follow':return follow(t)
    orbit=free(t)
    u=ease(6,6.85,t)*(1-ease(9.26,10,t)) if t<12 else ease(16.,17.18,t)
    if u==1:return orbit
    center,d,_,_,back,focal,_,_=follow_camera(rig,follow(t),size)
    yaw=math.degrees(math.atan2(back[0],back[2]))
    pitch=math.degrees(math.asin(back[1]))
    yaw+=u*((orbit[0]-yaw+180.)%360.-180.)
    p=(1-u)*center+u*np.array(orbit[4][:3])
    distance=math.exp((1-u)*math.log(d*1.05*size[1]/focal)+u*math.log(orbit[4][3]))
    return yaw,pitch+(orbit[1]-pitch)*u,1.,'orbit',(*p,distance)

class Fusion:
    def __init__(self):
        self.surface=SurfaceFilter()
        self.cloud=Map(voxel=PROFILE.voxel,capacity=PROFILE.capacity,gpu_clean=self.surface.ctx)
        self.cloud.prepare()
        self.tracker=Tracker()
        self.depths=np.load(WORK/'depth.npy',mmap_mode='r')
        self.preview=None
        print('Filter GPU',bool(self.surface.ctx),'Native',bool(self.cloud._kernels),'GPU rescan',bool(self.cloud.gpu_clean),flush=True)
    def advance(self,i):
        image=WORK/'camera'/f'{i:04}.png'
        with Image.open(image) as rgb:
            im=np.array(rgb.convert('RGB'))
        h,w=im.shape[:2]
        ts=1_000_000_000+round(1e9*i/FPS)
        d=sensor(i,self.depths[i]) if not i%2 else None
        intr=intrinsics(self.depths.shape[2],self.depths.shape[1])
        raw=Frame(ts,im,d,None,intrinsics(w,h),intr,*motion(i),'depth' if d is not None else 'rgb',
                  anchor_id=1,depth_time=ts if d is not None else 0,rgb_time=ts)
        frame=self.tracker.align(raw)
        if frame is None:raise RuntimeError(self.tracker.status)
        seen=0
        if d is not None:
            ticket=self.cloud.queue_reconcile(frame,None,FAR)
            clean,samples,stats=self.surface.apply(frame,far=FAR,spacing=self.cloud.voxel,profile=PROFILE)
            self.cloud.reconcile(frame,None,FAR,ticket=ticket)
            if len(samples):
                self.cloud.integrate(samples,eye=clean.translation)
                self.tracker.integrated+=1
            self.preview=self.cloud.preview()
            self.preview.flags.writeable=False
            seen=len(samples)
        else:
            self.cloud.break_streak()
        assert getattr(self.preview,'observed',None) is not None
        record=dict(frame=i,mode=mode(i),points=len(self.cloud.data),visible_budget=len(self.preview),
                    accepted=seen,voxel_mm=round(self.cloud.voxel*1000,2))
        return self.preview,self.tracker.rig,record
    def close(self):
        self.cloud.close()
        self.surface.close()
    def export(self):
        blob=to_ply(self.cloud.data)
        name=ROOT/'庭院扫描 - 模拟高斯模型.ply'
        tmp=WORK/'garden.part.ply'
        tmp.write_bytes(blob)
        os.replace(tmp,name)
        print('PLY',len(self.cloud.data),name.stat().st_size,flush=True)

def paint(engine,data,view,rig):
    # Same shaders and sorting as Renderer.draw(), captured just before mobile JPEG encoding.
    engine._render(data,view,rig)
    pixels=engine.fb.read(components=3,alignment=1)
    return Image.frombytes('RGB',engine.size,pixels)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--end',type=int,default=N)
    ap.add_argument('--only',type=int,nargs='*')
    ap.add_argument('--folder',default='map')
    ap.add_argument('--width',type=int,default=1080)
    ap.add_argument('--both',action='store_true')
    ap.add_argument('--wait',action='store_true')
    ap.add_argument('--export',action='store_true')
    ap.add_argument('--free-only',action='store_true')
    ap.add_argument('--hero',action='store_true')
    args=ap.parse_args()
    dest=WORK/args.folder
    dest.mkdir(parents=True,exist_ok=True)
    if args.both:(dest/'other').mkdir(exist_ok=True)
    engine=Renderer(args.width,args.width*2//3)
    print(engine.name,'GPU ordering',engine.gpu_order,flush=True)
    start=time.monotonic()
    metrics=[]
    with ThreadPoolExecutor(1) as worker:
        sim=worker.submit(Fusion).result()
        try:
            for i in range(args.end):
                if args.wait:
                    deadline=time.monotonic()+125.
                    while not (WORK/'camera'/f'{i:04}.png').is_file():
                        if time.monotonic()>deadline:raise TimeoutError(i)
                        time.sleep(.4)
                data,rig,meta=worker.submit(sim.advance,i).result()
                metrics.append(meta)
                if (args.only is None or i in args.only) and (not args.free_only or mode(i)=='orbit'):
                    pic=paint(engine,data,view_for(i,rig,engine.size),rig)
                    pic.save(dest/f'{i:04}.png',compress_level=1)
                    if args.both:
                        alt=(free if mode(i)=='follow' else follow)(i/FPS)
                        paint(engine,data,alt,rig).save(dest/'other'/f'{i:04}.png',compress_level=1)
                if not i%48 or i==args.end-1:
                    print(i,meta['points'],meta['visible_budget'],meta['accepted'],round(time.monotonic()-start,1),flush=True)
                    (dest/'timing.json').write_text(json.dumps(metrics),encoding='utf-8')
            print('Integrated',sim.tracker.integrated,'Rejected',sim.tracker.rejected,flush=True)
            if args.export:
                assert args.end==N and sim.tracker.integrated==N//2 and not sim.tracker.rejected
                worker.submit(sim.export).result()
        finally:
            worker.submit(sim.close).result()
            engine.ctx.release()
    if args.hero:
        assert args.end==N
        hi=Renderer(2700,1800)
        try:
            poses=[(27,36,14.7),(-23,40,14.5),(11,38,14.3),(39,40,15),(-36,35,14.8),(0,54,16.0)]
            for j,(az,tilt,d) in enumerate(poses):
                view=(az,tilt,1.,'orbit',(.43,.74,-1.38,d))
                paint(hi,data,view,rig).save(WORK/f'hero{j}.png',compress_level=3)
        finally:
            hi.ctx.release()
if __name__=='__main__':main()
