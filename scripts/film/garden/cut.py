"""Finish the simulation with a phone-sized, full-bleed two-view composition."""
import sys, os, subprocess as sp, math, time, wave, json, argparse
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from edit import label
from render import flags, work
from pathcam import N, FPS, WORK, ROOT
import imageio_ffmpeg

PHONE='实时高斯 2.0 - 庭院扫描模拟'
WIDE='实时高斯 2.0 - 庭院扫描横版'
WHITE=(243,247,250)
MUTED=(158,177,193)
MINT=(96,232,203)
DARK=(10,16,24)
def ease(a,b,t):
    x=min(1,max(0,(t-a)/(b-a)))
    return x*x*(3-2*x)
def color_mix(a,b,q):return tuple(round(i+(j-i)*q) for i,j in zip(a,b))
def footage(i,src):
    with Image.open(WORK/'camera'/f'{i:04}.png') as cam:camera=cam.convert('RGB')
    with Image.open(WORK/src/f'{i:04}.png') as model:cloud=model.convert('RGB')
    assert camera.size==(1080,810) and cloud.size==(1080,720)
    return camera,cloud
def num(im,txt,x,y,size=40,anchor='l',color=WHITE):
    label(im,txt,x,y,size,550,0,color,anchor=anchor,family='seguisb.ttf')
def brand(im,x,y):
    label(im,'实时高斯',x,y,54,720,-1,WHITE)
    num(im,'2.0',x+233,y-1,41,color=MINT)
def phone(i,src,meta):
    camera,cloud=footage(i,src)
    im=Image.new('RGB',(1080,1920),DARK)
    brand(im,48,96)
    label(im,'户外扫描模拟',1032,91,32,475,1,MUTED,anchor='r')
    im.paste(camera,(0,144))
    im.paste(cloud,(0,1062))
    label(im,'模型预览',48,1022,37,590,0,WHITE)
    t=i/FPS
    a=ease(5.9,6.19,t)-ease(9.86,10.14,t)+ease(15.9,16.19,t)
    for x,txt,u in [(846,'跟随',1-a),(993,'自由',a)]:
        label(im,txt,x,1022,35,590,0,color_mix(MUTED,MINT,u),anchor='c')
    x=round(846+147*a)
    ImageDraw.Draw(im).rectangle((x-34,1041,x+34,1044),fill=MINT)
    label(im,'高斯点',48,1863,31,465,1,MUTED)
    num(im,f"{meta['points']:,}",174,1864,40)
    label(im,'扫描时长',868,1863,31,465,1,MUTED,anchor='r')
    num(im,f'00:{(i+1)//FPS:02}',1032,1864,40,'r')
    return im

def mix():
    # Shorten the original score on a musical downbeat. Blend across the pickup.
    with wave.open(str(work/'score.wav'),'rb') as f:
        rate=f.getframerate()
        raw=np.frombuffer(f.readframes(f.getnframes()),dtype='<i2').reshape(-1,2).astype('f')/32768.
    assert len(raw)==32*rate and rate==48000
    right=raw[12*rate:].copy()
    n=12*rate
    right[:n]=raw[:n]
    x0=n-round(rate*.065);x1=n+round(rate*.004)
    a=(1-np.cos(np.linspace(0,np.pi,x1-x0)))[:,None]*.5
    right[x0:x1]=raw[x0:x1]*(1-a)+raw[x0+n:x1+n]*a
    with wave.open(str(WORK/'mix.wav'),'wb') as f:
        f.setparams((2,2,rate,0,'NONE','NONE'))
        f.writeframes((right*32767).astype('<i2').tobytes())

def metadata(src):
    return json.loads((WORK/src/'timing.json').read_text('utf-8'))

def proofs(frames,src,wide=False):
    data=metadata(src)
    for i in frames:
        pic=(horizontal if wide else phone)(i,src,data[i])
        pic.save(WORK/f"{'w' if wide else 'p'}{i}.jpg",quality=97,subsampling=0)

def assemble(src,wide=False):
    info=metadata(src)
    assert len(info)==N
    ff=imageio_ffmpeg.get_ffmpeg_exe()
    title=WIDE if wide else PHONE
    output=ROOT/(title+'.mp4')
    tmp=WORK/(title+'.part.mp4')
    dim='1920x1080' if wide else '1080x1920'
    cmd=[ff,'-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',dim,'-framerate',str(FPS),'-i','-',
        '-i',str(WORK/'mix.wav'),'-map','0:v','-map','1:a','-filter_threads','2',
        '-vf','scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p',
        '-color_primaries','bt709','-colorspace','bt709','-color_trc','bt709',
        '-c:v','libx264','-threads','4','-preset','medium','-crf','15','-g','48',
        '-profile:v','high','-level:v','4.1','-c:a','aac','-b:a','256k','-ar','48000','-af','volume=-2.8dB',
        '-bsf:v','h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0',
        '-movflags','+faststart','-metadata','title='+title,str(tmp)]
    with sp.Popen(cmd,stdin=sp.PIPE,**flags()) as encoder:
        try:
            for i in range(N):
                pic=(horizontal if wide else phone)(i,src,info[i])
                encoder.stdin.write(pic.tobytes())
                if i%96==0:print('Encoding',i,time.ctime(),flush=True)
        finally:encoder.stdin.close()
    if encoder.returncode:raise RuntimeError('Encoding failed')
    os.replace(tmp,output)
    print(output.name,output.stat().st_size,flush=True)

def tag(title):
    """Repair a missing VUI tag on a completed render without re-encoding its pictures."""
    orig=ROOT/(title+'.mp4')
    tmp=WORK/(title+'.tagged.mp4')
    sp.run([imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-loglevel','error','-y','-i',str(orig),
        '-map','0:v:0','-map','0:a:0','-c','copy',
        '-bsf:v','h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0',
        '-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',
        '-movflags','+faststart',str(tmp)],**flags(),check=True)
    os.replace(tmp,orig)


def horizontal(i,src,meta):
    camera,cloud=footage(i,src)
    t=i/FPS
    intro=1-ease(.8,1.58,t)
    full=(ease(6.09,6.94,t)-ease(9.18,9.95,t))+ease(16.08,17.12,t)
    edge=round(822*(1-full)+1098*intro)
    im=Image.new('RGB',(1920,1080),DARK)
    if edge>0:
        k=max(1080/810,edge/1080)
        w,h=edge/k,1080/k
        x=(1080-w)*.5;y=(810-h)*.5
        cam=camera.resize((edge,1080),Image.Resampling.LANCZOS,box=(max(x,0),max(y,0),min(1080,x+w),min(810,y+h)))
        if intro>0:
            mask=Image.linear_gradient('L').resize((1,1080))
            mask=mask.point(lambda v:max(0,(v-137)*1.58*intro)).resize((edge,1080))
            cam.paste((5,8,10),(0,0,edge,1080),mask)
        im.paste(cam)
    if intro>.001:
        label(im,'边走边扫',93,902+30*(1-intro),86,690,-2,WHITE,intro)
        label(im,'庭院扫描模拟',96,981+30*(1-intro),37,515,1,WHITE,intro)
    if edge>=1920:return im
    width=round(1098+522*full)
    height=round(width*2/3)
    x=edge+max(0,round((1920-edge-width)/2));y=round((1080-height)/2)
    detail=WORK/'wide'/f'{i:04}.png'
    if full>0 and detail.is_file():
        with Image.open(detail) as hi:cloud=hi.convert('RGB')
    if cloud.size!=(width,height):
        cloud=cloud.resize((width,height),Image.Resampling.LANCZOS)
    im.paste(cloud,(x,y))
    if .12<full<.99:
        # Keep the caption readable while the viewport expands past the title.
        blend=ease(.12,.5,full)*(1-ease(.78,.99,full))
        fade=Image.linear_gradient('L').resize((1,164)).point(lambda v:round((255-v)*blend*.95))
        fade=fade.resize((1920-edge,164))
        im.paste(DARK,(edge,0,1920,164),fade)
        im.paste(DARK,(edge,916,1920,1080),fade.transpose(Image.Transpose.FLIP_TOP_BOTTOM))
    start=round(edge+60+full*14);end=round(edge+1038+full*808)
    brand(im,start,round(107-6*full))
    label(im,'户外扫描模拟',end,round(101-6*full),32,475,1,MUTED,anchor='r')
    isfree=meta['mode']=='orbit'
    label(im,'自由视角' if isfree else '跟随视角',start,1000,37,565,0,MINT)
    label(im,'高斯点',end,1000,31,470,1,MUTED,anchor='r')
    num(im,f"{meta['points']:,}",end-115,1001,40,'r')
    return im

def stills(src,follow=135,orbit=479):
    info=metadata(src)
    for idx,what in [(follow,'跟随视角'),(orbit,'自由视角')]:
        pic=phone(idx,src,info[idx])
        pic.save(ROOT/f'庭院扫描 - {what}.png')
    (ROOT/'庭院扫描 - 模型全景.png').write_bytes((WORK/'hero0.png').read_bytes())
    strip=Image.new('RGB',(3*396+2*14,704),(229,231,233))
    for j,i in enumerate([follow,252,orbit]):
        strip.paste(phone(i,src,info[i]).resize((396,704),Image.Resampling.LANCZOS),(j*410,0))
    strip.save(ROOT/'庭院扫描 - 过程预览.jpg',quality=96,subsampling=0)
    print('Stills',follow,orbit)
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('action',choices=['phone','wide','mix','stills'])
    ap.add_argument('--src',default='map')
    ap.add_argument('--frames',nargs=2,type=int,default=[135,479])
    opt=ap.parse_args()
    if opt.action=='mix':mix()
    elif opt.action=='stills':stills(opt.src,*opt.frames)
    else:assemble(opt.src,opt.action=='wide')

