"""One continuous 20 s walking path. Positions are in metres, Z-up."""
import math
from math import sin,cos,radians,pi
from pathlib import Path
import numpy as np

ROOT=Path('builds/film/garden').resolve()
WORK=ROOT/'work'
FPS=24
N=20*FPS
LENS=22.5
# t, east, north, eye height, heading (right positive), tilt down
via=np.array([
  (0,-.42,-5.32,1.49,  6,28),
  (1.6,-.36,-4.18,1.50, -8,20),
  (3.2,-.22,-2.99,1.46,-18,13),
  (4.7,.07,-1.85,1.43,  4,15),
  (6,.55,-.89,1.41,-15,22),
  (7.4,1.38,-.13,1.45, 15,19),
  (8.9,2.22,.74,1.48, 59,11),
  (10.1,2.62,1.62,1.47,63,19),
  (11.6,2.79,2.84,1.45,17,23),
  (13.1,2.76,3.91,1.52,-14, 9),
  (14.3,2.33,4.67,1.51,-55, 6),
  (16,1.12,5.01,1.48,-81,14),
  (17.6,-.1,5.05,1.49,-105,21),
  (18.9,-1.10,4.83,1.47,-143,16),
  (20,-1.78,4.58,1.48,-168,12)
],float)
def path(t):
    i=max(0,min(len(via)-2,np.searchsorted(via[:,0],t)-1))
    a,b=via[i],via[i+1];p=via[max(0,i-1)];q=via[min(len(via)-1,i+2)]
    u=(t-a[0])/(b[0]-a[0]); v=1-u
    return a*v*v*(1+2*u)+b*u*u*(3-2*u)+(b[0]-a[0])*u*v*(v*(b-p)/(b[0]-p[0])-u*(q-a)/(q[0]-a[0]))
def pose(frame):
    t=frame/FPS
    _,x,y,z,az,tilt=path(t)
    w=t*2*pi*.85+.18*sin(t*2.2)
    a=radians(az+.49*sin(w)+.15*sin(2.81*w))
    d=radians(tilt+.56*cos(w*2)+.35*sin(w+.9))
    r=radians(.65*sin(w+.3)+.29*cos(t*2.25)+.12*cos(3*w))
    pos=np.array([x+.023*cos(a)*sin(w),y-.023*sin(a)*sin(w),z+.018*sin(2*w+.2)+.006*cos(w)])
    right=np.array([cos(a),-sin(a),0])
    fwd=np.array([sin(a)*cos(d),cos(a)*cos(d),-sin(d)])
    up=np.cross(right,fwd)
    basis=np.column_stack([right*cos(r)+up*sin(r),up*cos(r)-right*sin(r),-fwd])
    return pos,basis
def motion(frame):
    pos,R=pose(frame)
    swap=np.array([[1,0,0],[0,0,1],[0,-1,0]],dtype='f')
    return (swap@pos).astype('f'), (swap@R).astype('f')


