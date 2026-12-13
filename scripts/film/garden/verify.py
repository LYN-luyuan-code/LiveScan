"""Read finished outputs back from disk, including their audio and video time bases."""
from pathlib import Path
from cut import *
import re
def run(*args):
    return sp.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-nostdin','-xerror',*map(str,args)],
                  capture_output=True,check=True,**flags())
def validate(wide):
    file=ROOT/((WIDE if wide else PHONE)+'.mp4')
    w,h=(320,180) if wide else (180,320)
    dims='1920x1080' if wide else '1080x1920'
    clip=run('-threads',3,'-i',file,'-filter_threads',2,'-vf',f'scale={w}:{h}:flags=area',
             '-an','-pix_fmt','rgb24','-f','rawvideo','pipe:1')
    video=np.frombuffer(clip.stdout,np.uint8).reshape(-1,h,w,3)
    log=clip.stderr.decode(errors='replace')
    assert dims in log and f'{FPS} fps' in log and '48000 Hz, stereo' in log and 'Duration: 00:00:20.00' in log
    assert len(video)==N
    print(file.name, *[line.strip() for line in log.splitlines() if 'Stream #' in line][:2])
    light=video.mean(3,dtype=np.float32)
    changes=np.array([np.abs(a-b).mean() for a,b in zip(light,light[1:])])
    contrast=[x.std() for x in light]
    print('frames',len(video),'change min/max',float(changes.min()),float(changes.max()),'min contrast',float(min(contrast)))
    assert min(contrast)>8 and not np.any(changes<.004)
    if not wide:
        a,b=light[:,26:157],light[:,179:296]
        for key,area in [('phone',a),('map',b)]:
            dif=np.array([np.abs(x-y).mean() for x,y in zip(area,area[1:])])
            print(key,'max change',float(dif.max()),'location',int(dif.argmax()+1),'minimum',float(dif.min()))
            assert min(x.std() for x in area)>5
    stamps=run('-i',file,'-map','0:v','-c','copy','-f','framecrc','-').stdout.decode().splitlines()
    tb=next(line.split()[-1] for line in stamps if line.startswith('#tb 0:'))
    num,den=map(int,tb.split('/'))
    ts=sorted(int(line.split(',')[2])*num/den for line in stamps if line.startswith('0,'))
    assert len(ts)==N and max(abs(i/FPS-t) for i,t in enumerate(ts))<.0001
    audio=run('-i',file,'-vn','-af','ebur128=peak=true','-f','null','-').stderr.decode(errors='replace')
    summary=audio.split('Summary:')[-1]
    rms=float(re.search(r'I:\s*([-.\d]+) LUFS',summary)[1])
    peak=float(re.search(r'Peak:\s*([-.\d]+) dBFS',summary)[1])
    buf=file.read_bytes()
    assert -19<rms<-10 and peak<-.8
    assert buf.index(b'moov')<buf.index(b'mdat')
    print('Audio LUFS',rms,'True peak',peak,'Verified PTS and fast start',len(buf),'bytes')
    sheet=Image.new('RGB',(5*w,4*h))
    for j in range(20):
        idx=min(479,j*24+12)
        sheet.paste(Image.fromarray(video[idx]),(j%5*w,j//5*h))
    sheet.save(WORK/('review-wide.png' if wide else 'review-phone.png'))
def stats(src='map'):
    data=metadata(src)
    assert len(data)==N
    assert data==metadata('wide')
    assert [r['frame'] for r in data]==list(range(N))
    assert [r['mode'] for r in data]==['follow' if i<144 or 240<=i<384 else 'orbit' for i in range(N)]
    for i,r in enumerate(data):
        assert r['accepted']>0 if not i%2 else r['accepted']==0 and data[i-1]['points']==r['points']
        assert r['visible_budget']==min(r['points'],400000) and r['voxel_mm']==12.
    print('Input',len(data),'integrations',sum(bool(r['accepted']) for r in data),
          'first/checkpoints/last',[(i,data[i]['points']) for i in (0,143,239,383,479)])
    print('Distance travelled',end=' ')
    from pathcam import pose
    p=np.stack([pose(i)[0] for i in range(N)])
    print(np.linalg.norm(np.diff(p,axis=0),axis=1).sum())
    header,payload=(ROOT/'庭院扫描 - 模拟高斯模型.ply').read_bytes().split(b'end_header\n',1)
    assert header.count(b'property float ')==17 and b'binary_little_endian 1.0' in header
    n=int(re.search(rb'element vertex (\d+)',header)[1])
    assert n==data[-1]['points'] and len(payload)==68*n
    values=np.frombuffer(payload,dtype='<f4').reshape(n,17)
    assert np.isfinite(values).all() and np.allclose(np.linalg.norm(values[:,13:],axis=1),1,atol=1e-5)
    print('PLY',n,'Gaussian rows',np.ptp(values[:,:3],axis=0))
    for idx,name in [(135,'跟随视角'),(479,'自由视角'),(None,'模型全景')]:
        with Image.open(ROOT/f'庭院扫描 - {name}.png') as im:
            im.load()
            assert im.size==((2700,1800) if idx is None else (1080,1920))
            if idx is not None:
                cam,cloud=footage(idx,src)
                assert cam.tobytes()==im.crop((0,144,1080,954)).tobytes()
                assert cloud.tobytes()==im.crop((0,1062,1080,1782)).tobytes()
            print(name,im.size)
if __name__=='__main__':
    stats()
    for arg in sys.argv[1:] or ['phone','wide']:
        validate(arg=='wide')

