"""Original 16-bar stereo score and foley. No samples. 48 kHz / 120 BPM."""
from pathlib import Path
import numpy as np, wave, math
from scipy.signal import butter, sosfilt, fftconvolve, resample_poly
R=48000; duration=32
rng=np.random.default_rng(220)
tau=2*np.pi
T=lambda d:np.arange(round(R*d))/R
sine=lambda cycles:np.sin(tau*cycles)
hz=lambda note:440*2**((note-69)/12)
mix=np.zeros((duration*R,2))
keys=mix.copy();space=mix.copy();drum=mix.copy();lo=mix.copy()
def filt(a,f,typ='low',order=2):
    return sosfilt(butter(order,f,btype=typ,fs=R,output='sos'),a,axis=0)
def noise(t,l,h):
    a=filt(rng.standard_normal(len(t)),[l,h],'bandpass')
    return a/np.std(a)
def add(buf,t,w,amp,p=0):
    i=round(t*R);k=max(0,-i);i=max(0,i)
    w=w[k:k+max(0,len(buf)-i)]
    if not len(w):return
    if w.ndim==1:w=w[:,None]
    buf[i:i+len(w)]+=amp*w*np.sqrt([1-p,1+p])
def env(t,attack,release):
    return np.minimum(1,t/attack)*np.minimum(1,(t[-1]-t)/release)
def kick(start,g=1):
    t=T(.43)
    phase=49*t+1.62*(1-np.exp(-t*48))+.28*(1-np.exp(-t*420))
    wave0=sine(phase)*np.exp(-t*8.1)
    wave1=.35*noise(t,580,5000)*np.exp(-t*340)
    wave2=np.tanh(2*(wave0+wave1))*.82
    add(drum,start,(wave2+.31*wave0)*env(t,.00034,.09),g*.78)
def snap(start,g,p):
    t=T(.225)
    w=noise(t,970,9800)
    a=0
    for dt,h in [(0,1),(.009,.68),(.014,1),(.022,.52)]:
        a+=np.where(t<dt,0,np.exp(-(t-dt)*81)*h)
    a=.81*a+.5*np.exp(-t*17)
    s=(w*a*.37+.25*sine(311*t+.29*sine(33*t))*np.exp(-t*47))*env(t,.00028,.035)
    add(drum,start,s,.54*g,p)
    add(space,start,s,.24*g,-p)
def hat(start,g,p,d):
    t=T(.29);v=noise(t,6800,17100)
    w=(v+.44*sine(7113*t+.51*sine(1961*t)))*np.exp(-t/d)*env(t,.00031,.08)
    add(drum,start,w,g*.117,p)
def tick(at,f,g,p):
    t=T(.115)
    w=(sine(f*t)*.63+sine(2.76*f*t)*.41+noise(t,1500,5300)*.51)*np.exp(-t*94)*env(t,.0005,.003)
    add(drum,at,w,g*.23,p)
    add(space,at,w,g*.09,p)
def bass(at,n,length,level=1,slide=0):
    t=T(length)
    f=hz(n)
    ph=f*t+.14*(1-np.exp(-t*85))+(hz(n+slide)-f)*.046*(1-np.exp(-t/.046))
    edge=np.exp(-t*12)
    v=sine(ph)+.32*sine(2*ph+.071)+.16*sine(3*ph+.04)+edge*(.21*sine(4*ph)+.18*sine(6*ph))
    w=np.tanh(1.5*v)*(.58+.42*edge)*env(t,.008,min(.094,length*.38))
    add(lo,at,w,level*.5)
def bell(at,n,g=.7,p=.0,decay=.41):
    t=T(2.4);f=hz(n)
    ph=f*t
    b=sine(ph+.125*np.exp(-t*8)*sine(2.001*ph))
    b+=.42*sine(1.0017*ph)+.33*sine(2.002*ph)*np.exp(-t*4)+.23*sine(3.99*ph)*np.exp(-t*11)
    b+=.095*noise(t,2400,9800)*np.exp(-t*135)
    b*=env(t,.0023,.38)*np.exp(-t/decay)
    add(keys,at,b,.192*g,p);add(space,at,b,.094*g,p)
    for d,a in [(.375,.27),(.75,.115),(1.125,.054)]:add(keys,at+d,b,.155*g*a,(-1 if d==.375 else 1)*.59)
def chord(at,notes,length,g):
    t=T(length+.6)
    for i,n in enumerate(notes):
        f=hz(n)
        for side in [-1,1]:
            x=f*t*(1+.003*side)+.028*sine(t*.64+side*.261)+rng.random()
            v=sine(x)+.34*sine(2*x+.17)+.13*sine(3*x)+.12*sine(4*x)+.115*sine(5*x)
            v*=env(t,.157,.78)*(.82+.18*sine(.61*t))*.033*g
            add(keys,at+.014*i,v,1,side*.66)
            add(space,at+.014*i,v,.54,side*.55)
def brush(end,d,g,direction=1):
    t=T(d);u=t/d
    pitch=380+1760*u**4
    rise=(.7*noise(t,250,1480)+u*noise(t,1800,9350)+.4*sine(np.cumsum(pitch)/R))
    rise=rise*u**2.8*env(t,.03,.034)
    pan=np.cos(u*np.pi)*direction*.86
    add(mix,end-d,rise[:,None]*np.sqrt(np.column_stack([1+pan,1-pan])),g*.114)
    t=T(.64)
    tail=(noise(t,250,1490)+.41*noise(t,3811,11240))*np.exp(-t*7.8)*env(t,.012,.1)
    add(mix,end-.035,tail,.083*g,.22*direction)
def thump(at,g):
    t=T(1.6)
    w=(sine(37*t+1.26*(1-np.exp(-t*19)))+.4*noise(t,26,117))*np.exp(-t*3.9)*env(t,.008,.32)
    add(mix,at,w,.45*g)
def shimmer(at,g):
    t=T(2.4)
    for p in [-.77,.77]:
        s=noise(t,4500,14200)*np.exp(-t*3.9)*env(t,.008,.24)
        add(mix,at,s,.071*g,p)
# D minor add9 / Bb maj7 / F6 / Csus. A short three-note motif bridges the cuts.
chords=[[50,57,60,65,76],[46,53,57,62,72],[41,53,57,60,67],[48,55,62,64,67]]
roots=[38,34,29,36]
for i in range(16):
    time=i*2
    idx=[0,1,2,3,0,1,2,3,1,2,0,3,1,3,0,0][i]
    notes=chords[idx];root=roots[idx]
    chord(time,notes,2, .65 if i<2 else 1 if i<14 else .85 if i==14 else .24)
    if i>=14:continue
    if i>0:
        for d,n,length,v in [(0,0,.36,.92),(.375,12,.134,.61),(.75,0,.26,.94),(1.13,7,.138,.57),(1.375,0,.358,.82),(1.752,12,.184,.68)]:
            if (i in (1,2,7,10,13) and d>=1.13) or (i==1 and d<.375):continue
            bass(time+d,root+n,length,v, -7 if d==1.375 else 0)
    if 2<=i<14:
        for d in [0,.5,1.,1.5]:
            if i in [2,5,7,10,13] and d>=1.:continue
            kick(time+d,1 if not d else .83)
            if d in [.5,1.5]:snap(time+d+.007,.82 if d==.5 else .94,.11 if i%2 else -.11)
        for j in range(16):
            if i in [2,7,10,13] and j>=9:break
            if j%4==0:continue
            if i<4 and j%2:continue
            hat(time+j*.125+(.008 if j%2 else 0),(.77 if j%4==2 else rng.uniform(.17,.36)),.41*math.sin(j*1.78),.041 if j%4==2 else .012)
        for d,f,v,p in [(.373,1119,.51,-.4),(1.255,744,.41,.75),(1.876,1119,.42,-.26)]:
            if i%2==1 and d>1.5:continue
            tick(time+d,f,v,p)
    if 3<=i<14:
        for j,m in enumerate([1,2,3,4,2,3,1,2]):
            if j in [0,4] or (i in [7,10,13] and j>=4):continue
            bell(time+j*.25,notes[m],.41 if j%2 else .26,(-1)**m*.44,.133)
for at,n,g in [(0,74,.93),(.375,81,.76),(.75,76,.61),(1.50,69,.98),(2.25,77,.63),(2.625,72,.69),(3,81,1.12),(4.5,79,.54),(5.25,72,.75),(6,76,.77),(7.5,67,.68),(7.75,72,.69),(8,74,.87),(8.375,81,.68),(8.75,76,.74),(9.5,69,.71),(10.25,77,.64),(10.625,72,.72),(11.375,65,.78),(12,81,.82),(13.5,79,.61),(14.25,76,.55),(15.5,72,.62),(15.75,76,.73),(16,77,.91),(16.75,74,.77),(17.125,69,.65),(18.25,72,.67),(18.625,77,.66),(19.5,79,.61),(20,81,.8),(20.375,76,.73),(20.75,74,.85),(21.75,69,.7),(22,72,.87),(23,67,.61),(23.375,74,.53),(24,77,.92),(24.75,74,.64),(25.125,69,.55),(26,67,.74),(26.75,72,.66),(27.125,76,.61),(28,74,1),(28.375,81,.71),(28.75,88,.4),(29.5,74,.72)]:
    bell(at,n,g,.26*math.cos(at*3),.75 if at>=28 or at==3 else .35)
for at,d,v,dr in [(1.5,.36,.89,1),(2.5,.44,.87,-1),(3,.49,.78,1),(6,.63,1.0,1),(8,.85,.85,-1),(9,.35,.61,1),(12,.6,.97,-1),(16,.51,1.05,1),(19.5,.71,.79,-1),(21,.31,.65,1),(23,.66,.81,-1),(24,.38,.73,1),(26,.5,.65,-1),(28,1.13,1.04,1)]:brush(at,d,v,dr)
for at,v in [(0,.92),(1.5,.63),(3,1),(6,.85),(8,.69),(12,.66),(16,.69),(20,.82),(23,.77),(28,1.16)]:
    thump(at,v);shimmer(at,v)
for at,f,g in [(.008,920,.85),(1.507,1244,.89),(2.502,656,.91),(2.76,971,.86),(16.755,1307,1.31),(16.88,1788,1.14),(20.01,845,1.25),(24,853,1.17),(28.754,1864,.84)]:
    tick(at,f,g,.14)
# Short custom stereo impulse, musical pumping, room for the transients.
for i in [0,1]:
    t=T(1.9)
    imp=noise(t,430,7620)*np.exp(-t*3.65)*env(t,.057,.23)
    imp=imp/np.linalg.norm(imp)
    keys[:,i]+=fftconvolve(space[:,i],imp)[:len(keys)]*.83
t=T(duration)
duck=np.where((t>=4)&(t<27),1-.61*np.exp(-(t%.5)*13.6),1)[:,None]
mix+=filt(keys,108,'high')*duck+drum+lo*duck
mix=filt(mix,26,'high')
mix*=np.minimum(1,(duration-t[:,None])/1.02)**1.6
mix=np.tanh(1.21*mix)*.89
print('peak',abs(mix).max(),'rms',np.sqrt((mix**2).mean()))
with wave.open('builds/film/work/score.wav','wb') as f:
    f.setparams((2,2,R,0,'NONE','NONE'))
    f.writeframes((mix*32767).astype('<i2').tobytes())


