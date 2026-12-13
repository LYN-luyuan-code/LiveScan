"""Offline depth-camera simulation. Only the portion in the physical camera frustum is sampled."""
import numpy as np,moderngl as gl
from pathlib import Path
from pathcam import *
from PIL import Image
VERT="""#version 330
uniform mat3 cam;
uniform vec3 eye;
uniform float xscale;
in vec3 pos;
out float depth_m;
void main(){
    vec3 p=cam*(pos-eye);
    float z=-p.z;
    gl_Position=vec4(xscale*p.x,-xscale*4./3.*p.y,1.002*z-.12,z);
    depth_m=z;
}"""
FRAG="""#version 330
in float depth_m;
out float distance;
void main(){distance=depth_m;}"""
def build(w=192):
    ctx=gl.create_standalone_context(require=330)
    prog=ctx.program(vertex_shader=VERT,fragment_shader=FRAG)
    h=w*3//4
    vbo=ctx.buffer(np.load(WORK/'triangles.npy'))
    vao=ctx.vertex_array(prog,[(vbo,'3f','pos')])
    fb=ctx.framebuffer([ctx.texture((w,h),1,dtype='f4')],ctx.depth_renderbuffer((w,h)))
    ctx.enable(gl.DEPTH_TEST)
    prog['xscale'].value=2*LENS/36
    fb.use()
    depths=np.zeros((N,h,w),np.uint16)
    for i in range(N):
        eye,R=pose(i)
        prog['cam'].write(np.ascontiguousarray(R,dtype='f'))
        prog['eye'].value=tuple(eye)
        fb.clear()
        vao.render(gl.TRIANGLES)
        z=np.frombuffer(fb.read(components=1,dtype='f4'),dtype='f').reshape(h,w)
        depths[i]=np.where((z>=.19)&(z<=8.0),np.round(1000*z),0).astype(np.uint16)
        if i in (0,135,219,355):Image.fromarray((np.clip(z,0,8)*31).astype('uint8')).resize((640,480)).save(WORK/f'optical{i}.png')
    print(ctx.info['GL_RENDERER'], depths.shape, np.count_nonzero(depths),flush=True)
    np.save(WORK/'depth.npy',depths)
    ctx.release()
if __name__=='__main__':build()

