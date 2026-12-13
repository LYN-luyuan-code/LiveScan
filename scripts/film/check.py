"""Read the delivered file back from disk. No GUI, local camera or audio device."""
from pathlib import Path
import sys,subprocess as sp,re
import numpy as np
from PIL import Image
import imageio_ffmpeg
from render import flags,work
def check(name):
    ff=imageio_ffmpeg.get_ffmpeg_exe()
    g=sp.run([ff,'-hide_banner','-nostdin','-xerror','-i',name,'-filter_threads','2','-threads','2',
              '-vf','scale=320:180:flags=area','-an','-pix_fmt','rgb24','-f','rawvideo','pipe:1'],
              capture_output=True,check=True,**flags())
    info=g.stderr.decode(errors='replace')
    print('\n'.join(s for s in info.splitlines() if 'Stream #' in s or 'Duration:' in s))
    video=np.frombuffer(g.stdout,dtype=np.uint8).reshape(-1,180,320,3)
    assert len(video)==960 and '1920x1080' in info and '30 fps' in info
    # Keep peak memory low while inspecting every decoded frame.
    y=video.mean(axis=3,dtype=np.float32)
    dif=np.array([np.abs(b-a).mean() for a,b in zip(y,y[1:])])
    lum=y.mean((1,2));std=np.array([a.std() for a in y])
    peaks=np.argsort(dif)[::-1][:15]
    print('Frames',len(video),'dark frames',np.flatnonzero(lum<3))
    print('Largest cuts',[(int(i)+1,round(float(dif[i]),2)) for i in peaks])
    print('Duplicate pairs',np.flatnonzero(dif<.01))
    assert std[8:946].min()>5 and not np.any(dif[8:946]<.002)
    sheet=Image.new('RGB',(320*4,180*8))
    for i in range(32):
        j=i*30+16
        sheet.paste(Image.fromarray(video[j]),(i%4*320,i//4*180))
    sheet.save(work/'review.jpg',quality=95)
    p=sp.run([ff,'-v','info','-hide_banner','-nostdin','-xerror','-i',name,'-vn','-af','ebur128=peak=true','-f','null','-'],
              capture_output=True,check=True,**flags())
    audio=p.stderr.decode(errors='replace')
    print(audio.split('Summary:')[-1].strip())
    assert '48000 Hz, stereo' in info
    assert 'Duration: 00:00:32.00' in info
    t=sp.run([ff,'-hide_banner','-nostdin','-xerror','-i',name,'-map','0:v',
              '-c','copy','-f','framecrc','-'],capture_output=True,check=True,**flags())
    lines=t.stdout.decode().splitlines()
    tb=next(l.split()[-1] for l in lines if l.startswith('#tb 0:'))
    scale=int(tb.split('/')[1])/int(tb.split('/')[0])
    presentation=sorted(int(l.split(',')[2]) for l in lines if l.startswith('0,'))
    assert len(presentation)==960 and max(abs(i/30-pts/scale) for i,pts in enumerate(presentation))<.001
    print('Video timestamp order and frame count verified')
    buf=Path(name).read_bytes()
    assert buf.index(b'moov')<buf.index(b'mdat')
    print('Fast start verified',len(buf),'bytes')
if __name__=='__main__':check(sys.argv[1])

