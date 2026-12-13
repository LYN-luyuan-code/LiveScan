"""32-second offline edit. Kinetic type, photographic transitions and a stereo AAC mix."""
from pathlib import Path
from functools import lru_cache
import sys,math,os,time,subprocess as sp
import numpy as np
from PIL import Image,ImageFont,ImageDraw,ImageFilter,ImageChops,ImageEnhance
from shots import *
from render import flags,work
import imageio_ffmpeg
W,H=1920,1080
FONTS=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
white=(248,247,244);ink=(27,25,23)
@lru_cache(maxsize=100)
def font(size,weight,family='NotoSansSC-VF.ttf'):
    fo=ImageFont.truetype(str(FONTS/family),size)
    if family.startswith('Noto'):fo.set_variation_by_axes([weight])
    return fo
@lru_cache(maxsize=80)
def mask(text,size,weight,spacing,family='NotoSansSC-VF.ttf'):
    scale=2
    ft=font(size*scale,weight,family)
    x0,y0,x1,y1=ft.getbbox(text,anchor='ls')
    w=round((ft.getlength(text)+spacing*(len(text)-1)*scale)/scale)
    im=Image.new('L',(w*scale+40,y1-y0+40))
    p=ImageDraw.Draw(im)
    x=20
    if spacing:
        for ch in text:
            p.text((round(x),20-y0),ch,font=ft,fill=255,anchor='ls')
            x+=ft.getlength(ch)+spacing*scale
    else:p.text((x,20-y0),text,font=ft,fill=255,anchor='ls')
    return im.resize((im.width//scale,im.height//scale),Image.Resampling.LANCZOS),w,y0/scale
def label(img,text,x,y,size,weight=600,spacing=0,color=white,a=1,anchor='l',blur=0,scale=1,family='NotoSansSC-VF.ttf'):
    if a<=.002:return
    m,w,top=mask(text,size,weight,spacing,family)
    if scale!=1:m=m.resize((max(1,round(m.width*scale)),max(1,round(m.height*scale))),Image.Resampling.BICUBIC)
    if blur>.25:m=m.filter(ImageFilter.GaussianBlur(blur))
    if a<1:m=m.point(lambda v:v*a)
    x-=({'c':.5,'r':1,'l':0}[anchor]*w+10)*scale
    y+=(top-10)*scale
    x=round(x);y=round(y)
    img.paste(color,(x,y,x+m.width,y+m.height),m)
def appear(img,f,text,x,y,size,first,last,weight=640,spacing=0,color=white,anchor='l',drift=47):
    t=out((f-first)/17)
    a=smooth((f-first)/10)*(1-smooth((f-last+9)/9))
    label(img,text,x,y+(1-t)*drift-(1-a)*15*(f>last-9),size,weight,spacing,color,a,anchor,(1-t)*5.4)
@lru_cache(maxsize=3)
def back(style):
    y,x=np.ogrid[0:1:complex(H),0:1:complex(W)]
    if style==0:t=6+25*np.exp(-((x-.48)**2/.21+(y-.5)**2/.34))
    else:t=6+36*np.exp(-((x-.5)**2/.16+(y-.29)**2/.29))
    return Image.fromarray(np.stack([t*.936,t*.976,t*1.045],axis=-1).astype('uint8'))
@lru_cache(maxsize=4)
def shade(side):
    y,x=np.ogrid[0:1:complex(H),0:1:complex(W)]
    if side==0:t=np.clip((y-.61)/.39,0,1)*np.clip((.72-x)/.38,0,1)
    if side==1:t=np.clip((y-.60)/.4,0,1)*np.ones_like(x)
    if side==2:t=np.clip((.5-x)/.45,0,1)*np.ones_like(y)
    return Image.fromarray(np.uint8(t*162))
def grad(img,side,amount=1):
    if amount>0:
        m=shade(side)
        if amount!=1:m=m.point(lambda x:x*amount)
        img.paste((5,5,6),(0,0,W,H),m)
def read(folder,f):
    im=Image.open(work/folder/f'{f:04d}.png')
    im.load()
    if im.size!=(W,H):im=im.resize((W,H),Image.Resampling.LANCZOS)
    return im
def base(f,solid,cloud):
    if f<252 or f>=840:
        im=read(solid,f).convert('RGB')
    if 167<=f<180:
        # Color match the sliver beyond the white studio floor to the seamless paper.
        h=176
        sky=np.array(im.crop((0,0,W,h)))
        neutral=np.rint(193.25+np.arange(h)*.0085).astype(np.uint8)
        sky=np.maximum(sky,neutral[:,None,None])
        im.paste(Image.fromarray(sky))
    if 215<=f<840:
        rgba=read(cloud,f)
        bg=back(int(f>=600)).copy()
        if f>=686:
            a=out((f-692)/41)
            scale=.80+.2*a+.035*(f-686)/154
            br=smooth((f-692)/20)*(1-smooth((f-811)/25))
            label(bg,'PLY',136+486*(1-a),591,304,800,-14,(246,244,240),br,'l',0,scale,'arialbd.ttf')
        if f<252:
            # Keep the photographed set under the moving edge until geometry covers it.
            bg=Image.blend(im,bg,smooth((f-240)/12))
        bg.paste(rgba,(0,0),rgba.getchannel('A'))
        if f<252:
            # A narrow moving matte keeps the shell registered with the source camera.
            t=mix(-.18,1.35,smooth((f-215)/40))
            y,x=np.ogrid[-.5:.5:complex(H),0:1:complex(W)]
            mask0=np.clip((t-x+.13*y-.018)*25+.5,0,1)
            im=Image.composite(bg,im,Image.fromarray(np.uint8(mask0*255)))
        else:im=bg
    return im
def logo(im,f,first,last,dark):
    c=white if dark else ink
    s=out((f-first)/24);a=smooth((f-first)/12)*(1-smooth((f-last+11)/11))
    x=158
    label(im,'实时高斯',x,531+56*(1-s),127,760,-4,c,a,'l',5*(1-s))
    appear(im,f,'2.0',x+518,529,82,first+4,last,720,-2,c)
    if dark:
        appear(im,f,'把空间带走',x+4,633,56,first+10,last,520,4,c)
        appear(im,f,'Android 采集    Windows 重建',x+5,938,33,first+18,last,450,1,(198,193,187))
    else:appear(im,f,'手机扫描，电脑实时建模',x+4,623,43,first+9,last,520,2,c)
def titles(im,f):
    if 90<=f<180:logo(im,f,101,164,False)
    if 180<=f<250:
        t=smooth((f-180)/10)*(1-smooth((f-231)/14))
        grad(im,0,t)
        appear(im,f,'缓慢横移手机',143,947,76,181,245,650,-2)
    if 266<=f<360:
        appear(im,f,'电脑实时重建',1300,546,79,294,357,690,-2)
        appear(im,f,'两端接入同一可信局域网',1304,620,36,301,357,450,1,(210,209,208))
    if 360<=f<480:
        t=smooth((f-372)/14)*(1-smooth((f-436)/16))
        grad(im,1,t*.94)
        appear(im,f,'手机跟随视角',480,971,61,379,453,640,1,white,'c')
        appear(im,f,'电脑自由视角',1440,971,61,383,453,640,1,white,'c')
    if 480<=f<600:
        grad(im,2,smooth((f-511)/18)*1.2*(1-smooth((f-579)/21)))
        appear(im,f,'双击椅面',141,507,69,478,588,650,-2)
        appear(im,f,'绕选定的中心旋转',144,584,39,507,588,460,0,(236,234,231))
    if 600<=f<689:
        grad(im,1,1.18*smooth((f-612)/11)*(1-smooth((f-636)/16)))
        appear(im,f,'锁定 1 米半径',960,997,63,618,688,630,0,white,'c')
    if 689<=f<840:
        appear(im,f,'导出选区内的模型',159,699,51,707,832,540,1)
    if f>=840:
        grad(im,2,.54)
        logo(im,f,841,962,True)
    if 180<=f<840:
        a=smooth((f-184)/12)*(1-smooth((f-823)/13))
        label(im,'三维模拟演示',1830,82,24,430,1,(17,17,17),a*.87,'r',2)
        label(im,'三维模拟演示',1830,80,24,430,1,white,a*.91,'r')
    if f<7 or f>=946:
        v=smooth((f+2)/9)*(1-smooth((f-946)/14))
        im=Image.blend(Image.new('RGB',im.size,(3,3,4)),im,v)
    return im
def frame(f,solid,cloud):
    return titles(base(f,solid,cloud),f)
def contact(frames,solid,cloud,cols=3,w=512):
    h=round(w*9/16)
    sheet=Image.new('RGB',(w*cols,h*math.ceil(len(frames)/cols)))
    for i,f in enumerate(frames):
        im=frame(f,solid,cloud).resize((w,h),Image.Resampling.LANCZOS)
        sheet.paste(im,(i%cols*w,i//cols*h))
    sheet.save(work/'sheet.jpg',quality=94)
def encode(solid,cloud,outfile,lo=0,hi=960):
    ff=imageio_ffmpeg.get_ffmpeg_exe()
    name=Path(outfile)
    tmp=name.with_suffix('.tmp.mp4')
    cmd=[ff,'-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','1920x1080','-framerate','30','-i','-','-i',str(work/'score.wav'),'-map','0:v','-map','1:a','-vf','scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p','-color_primaries','bt709','-colorspace','bt709','-color_trc','bt709','-c:v','libx264','-threads','3','-preset','slow','-crf','15.5','-g','60','-profile:v','high','-level:v','4.1','-c:a','aac','-b:a','256k','-ar','48000','-af','volume=-1.5dB','-movflags','+faststart','-metadata','title=实时高斯 2.0 · 把空间带走',str(tmp)]
    if lo or hi!=960:
        # Encode picture-only reels while other camera passes are rendering.
        cmd=cmd[:cmd.index('-i')+2]+cmd[cmd.index('-vf'):cmd.index('-c:a')]+[str(tmp)]
    p=sp.Popen(cmd,stdin=sp.PIPE,**flags())
    for f in range(lo,hi):
        im=frame(f,solid,cloud)
        if f==143:im.save(name.parent/'实时高斯 2.0 - 封面.jpg',quality=97,subsampling=0)
        p.stdin.write(im.tobytes())
        if f%60==0:print('encoded',f,time.ctime(),flush=True)
    p.stdin.close()
    if p.wait():raise RuntimeError('FFmpeg failed')
    os.replace(tmp,name)
reels=[0,75,105,135,165,180,252,360,480,600,690,840,960]
def reels_ready():
    for lo,hi in zip(reels,reels[1:]):
        out=work/f'reel-{lo}.mp4'
        source=[work/'master'/f'{f:04d}.png' for f in range(lo,hi) if f<252 or f>=840]
        source.extend(work/'recon'/f'{f:04d}.png' for f in range(lo,hi) if 215<=f<840)
        if any(not file.exists() for file in source):continue
        if out.exists() and out.stat().st_mtime>max(file.stat().st_mtime for file in source+[Path(__file__)]):continue
        print('Reel',lo,hi,flush=True)
        encode('master','recon',out,lo,hi)
def assemble(outfile,existing=False):
    if not existing:reels_ready()
    names=[f'reel-{lo}.mp4' for lo in reels[:-1]]
    assert all((work/n).exists() for n in names)
    listing=work/'reels.txt'
    listing.write_text(''.join(f"file '{n}'\n" for n in names),encoding='ascii')
    tmp=work/'picture.tmp.mp4'
    sp.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-nostdin','-y','-f','concat','-safe','1','-i',str(listing),
            '-i',str(work/'score.wav'),'-map','0:v','-map','1:a','-c:v','copy',
            '-bsf:v','h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0',
            '-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',
            '-c:a','aac','-b:a','256k','-ar','48000','-af','volume=-2.8dB','-movflags','+faststart',
            '-metadata','title=实时高斯 2.0 · 把空间带走',str(tmp)],check=True,**flags())
    os.replace(tmp,outfile)
    if not (work/'实时高斯 2.0 - 封面.jpg').exists():
        frame(143,'master','recon').save(work/'实时高斯 2.0 - 封面.jpg',quality=97,subsampling=0)
    os.replace(work/'实时高斯 2.0 - 封面.jpg',Path(outfile).parent/'实时高斯 2.0 - 封面.jpg')
if __name__=='__main__':
    if sys.argv[1]=='reels':reels_ready()
    if sys.argv[1]=='assemble':assemble(sys.argv[2])
    if sys.argv[1]=='remux':assemble(sys.argv[2],existing=True)
    if sys.argv[1]=='sheet':contact(list(map(int,sys.argv[4:])),sys.argv[2],sys.argv[3])
    if sys.argv[1]=='video':encode(sys.argv[2],sys.argv[3],sys.argv[4])




