"""All geometry in metres. Horizontal sensor 36 mm. Camera faces +Y from azimuth zero."""
from math import cos, sin, radians, pi
def clamp(t):return max(0.,min(1.,t))
def smooth(t):
    t=clamp(t);return t*t*(3.-2.*t)
def ease(t):
    t=clamp(t);return t*t*t*(10+t*(-15+6*t))
def out(t):return 1-(1-clamp(t))**4
def mix(a,b,t):return a+t*(b-a)
def vlerp(a,b,t):return tuple(mix(x,y,t) for x,y in zip(a,b))
def orbit(az,el,d,aim=(0,0,.47),lens=49,shift=0,fstop=0,roll=0):
    a=radians(az);p=radians(el)
    eye=(aim[0]+d*sin(a)*cos(p),aim[1]-d*cos(a)*cos(p),aim[2]+d*sin(p))
    return eye,aim,lens,shift,fstop,roll
def mode(f):
    if f<75 or f>=840:return 'dark'
    if f<180:return 'light'
    return 'room'
def frame_camera(f):
    if f<45:
        t=f/45;u=.25*t+.49*out(t)+.26*t**6
        return orbit(48-29*u,18+19*u,.52+.14*u,(.335-.123*u,.224-.168*u,.47-.045*u),69,0,4.5,-29+14*u)
    if f<75:
        t=(f-45)/30;u=.66*out(t)+.34*t
        return orbit(-79+60*u,11-9*u,.74+.23*u,(0,0,.163),62,0,4,9-11*u)
    if f<90:
        t=(f-75)/15
        # Arrive at the full-chair camera with continuous magnification and heading.
        u=t*t*(2.25-1.25*t)
        return orbit(5+29*u,77-44*t*t*(2.71-1.71*t),.89+1.33*t**3*(3.21-2.21*t),
                     (0,.016-.004*u,.45+.02*u),51-2*u,0,8+1.5*u,23*(1-smooth(t)))
    if f<180:
        t=(f-90)/90;u=.74*out(t*1.7)+.26*t
        v=ease((f-154)/26)
        return orbit(mix(34+11*u,35,v),mix(33-17*u,10,v),mix(2.22+1.20*u,3.03,v),(0,.012+.048*v,.47+.028*v),49-5*v,-.182*(1-v)*out(t*4),9.5)
    if f<360:
        t=clamp((f-180)/91)
        a=35-54*(.68*t+.32*smooth(t))
        z=10+7*t;d=3.03-.25*sin(t*pi);aim=(0,.06,.498);shift=0
        # Same optical axis through the change from RGB to the reconstructed surface.
        t=clamp((f-245)/115)
        a+=-22*ease(t*1.44)+12*t**3
        z+=12*smooth(t*1.42)+5*t
        d+=10.25*(.85*ease(t*1.45)+.15*t)
        aim=vlerp(aim,(0,.19,.593),smooth(t*1.48))
        shift=.170*smooth(t*1.55)
        return orbit(a,z,d,aim,44,shift)
    if f<480:return split_camera(f,1)
    if f<600:
        q=clamp((f-480)/120)
        u=ease((f-507)/44)
        return orbit(-29+9*q+54*smooth((f-492)/117),26-14*u+3*q,14.9-11.71*u-.18*q,(0,.09,.273+.197*u),45,-.12+.09*u,0,0)
    if f<840:
        u=clamp((f-600)/90)
        q=clamp((f-690)/150)
        az=33+32*u+18*smooth(u)+249*ease(q*1.32)+57*q
        v=ease((f-810)/30)
        return orbit(az,15+12*smooth(u)-13*smooth(q*2.3)-v,3.01+2.06*smooth(u)-.86*smooth(q*1.5)-1.05*v,(0,.072-.012*v,.47-.268*smooth(u*1.6)+.071*smooth(q*1.6)+.19*v),45+2*smooth(u)+2*v,-.03*(1-smooth(u))-.195*smooth((f-685)/42)+.005*v)
    t=(f-840)/120
    return orbit(29+14*out(t),13-5*t,3.16+.20*out(t*1.4)+.09*t,(0,.06,.463),49,-.19,7)
def split_camera(f,side):
    t=clamp((f-360)/120)
    if not side:return orbit(-25+58*smooth(.86*t+.09),16+3*sin(pi*t),3.32+.21*sin(pi*t),(0,.09,.439),37)
    k=ease((f-360)/30)
    return orbit(-29-21*sin(t*pi),34-8*t,12.73+3.29*k-1.12*t,(0,.19-.10*k,.593-.32*k),44+k,.170*(1-k)-.12*ease((f-450)/30))
def views():
    cams=[]
    for a in range(-72,73,18):
        cams.append(orbit(a,19,3.15,(0,.21,.72),24))
    for a in range(-60,61,30):cams.append(orbit(a,43,4,(0,.15,.72),23))
    for a in range(-180,180,20):cams.append(orbit(a,12,1.94,(0,.028,.49),34))
    for a in range(-180,180,40):cams.append(orbit(a,44,2.07,(0,.05,.44),30))
    for a in range(-180,180,60):cams.append(orbit(a,-6,1.56,(0,.03,.444),27))
    return cams









