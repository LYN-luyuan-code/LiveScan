"""LiveScan. Offline synthetic set. Blender 4.5 / Cycles, run via render.py."""
import bpy as b, math, os, sys, time
from mathutils import Vector, Matrix
from math import sin, cos, pi, radians, sqrt
from pathlib import Path

root=Path.cwd()
work=root/'builds/film/work'
sys.path.insert(0,str(root/'scripts/film'))
from shots import frame_camera
b.ops.wm.read_factory_settings(use_empty=True)
scene=b.context.scene
scene.render.engine='CYCLES'
scene.cycles.device='CPU'
gpu=os.getenv('FILM_DEVICE','CPU')
if gpu in ('OPTIX','CUDA'):
    prefs=b.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type=gpu
    prefs.refresh_devices()
    for dev in prefs.devices:
        dev.use=dev.type==gpu
    assert any(dev.use for dev in prefs.devices),'Accelerator unavailable'
    scene.cycles.device='GPU'
scene.render.threads_mode='FIXED'
scene.render.threads=int(os.getenv('FILM_THREADS','3'))
scene.render.use_persistent_data=True
scene.cycles.max_bounces=4
scene.cycles.diffuse_bounces=2
scene.cycles.glossy_bounces=3
scene.cycles.caustics_reflective=False
scene.cycles.caustics_refractive=False
scene.cycles.sample_clamp_indirect=4
scene.cycles.use_denoising=True
scene.cycles.denoiser='OPTIX' if gpu=='OPTIX' else 'OPENIMAGEDENOISE'
scene.cycles.use_adaptive_sampling=True
scene.cycles.adaptive_threshold=.1
scene.render.image_settings.file_format='PNG'
scene.render.image_settings.color_mode='RGB'
scene.render.image_settings.compression=20
scene.view_settings.view_transform='AgX'
scene.view_settings.look='AgX - Medium High Contrast'
scene.view_settings.exposure=0
scene.render.resolution_percentage=100
scene.render.fps=30
world=b.data.worlds.new('daylight')
scene.world=world
world.use_nodes=True
world.node_tree.nodes.get('Background').inputs[0].default_value=(.65,.75,.90,1)
world.node_tree.nodes.get('Background').inputs[1].default_value=.52
def mat(name,c,metal=0,rough=.5,noise=None,sheen=0):
    m=b.data.materials.new(name)
    m.use_nodes=True
    tree=m.node_tree
    n=tree.nodes
    con=tree.links.new
    bs=n.get('Principled BSDF')
    bs.inputs['Base Color'].default_value=(*c,1)
    bs.inputs['Metallic'].default_value=metal
    bs.inputs['Roughness'].default_value=rough
    if sheen:
        bs.inputs['Sheen Weight'].default_value=sheen
        bs.inputs['Sheen Roughness'].default_value=.48
        bs.inputs['Sheen Tint'].default_value=(1,.56,.33,1)
    if noise:
        freq,amp,dep,scale=noise
        coord=n.new('ShaderNodeTexCoord')
        v=n.new('ShaderNodeVectorMath');v.operation='MULTIPLY'
        v.inputs[1].default_value=scale
        con(coord.outputs['Object'],v.inputs[0])
        tex=n.new('ShaderNodeTexNoise')
        tex.inputs['Scale'].default_value=freq
        tex.inputs['Detail'].default_value=3.7
        tex.inputs['Roughness'].default_value=.63
        con(v.outputs[0],tex.inputs[0])
        ramp=n.new('ShaderNodeValToRGB')
        r=ramp.color_ramp.elements
        r[0].position=.31;r[1].position=.69
        r[0].color=(*(i*(1-amp) for i in c),1)
        r[1].color=(*(i*(1+amp) for i in c),1)
        con(tex.outputs[0],ramp.inputs[0])
        con(ramp.outputs[0],bs.inputs['Base Color'])
        bump=n.new('ShaderNodeBump')
        bump.inputs['Strength'].default_value=.52
        bump.inputs['Distance'].default_value=dep
        con(tex.outputs[0],bump.inputs['Height'])
        con(bump.outputs[0],bs.inputs['Normal'])
    return m
scarlet=mat('Cinnabar / woven wool',(.59,.032,.0045),0,.71,(590,.58,.00145,(1,1,1)),.23)
leather=mat('Piping',(.35,.012,.003),0,.55,(420,.33,.0008,(1,1,1)),.14)
oxide=mat('Underlay',(.20,.013,.004),0,.58,(145,.3,.001,(1,1,1)))
chrome=mat('Nickel',(.67,.62,.57),.96,.185)
walnut=mat('Oiled walnut',(.107,.039,.017),.05,.32,(8,.70,.001,(1,26,5)))
sole=mat('Foot',(.011,.009,.008),.1,.46)
stone=mat('Sandstone',(.61,.546,.456),0,.65,(3,.11,.006,(1,1,4)))
floor=mat('Limestone',(.43,.38,.31),.04,.38,(12,.14,.0015,(1,3,1)))
gesso=mat('Chalk',(.77,.736,.67),0,.45,(56,.045,.0006,(1,1,1)))
black=mat('Ink',(.016,.014,.012),.14,.34)
wood=mat('Smoked ash',(.128,.064,.035),.02,.41,(5,.64,.0005,(19,8,.64)))
brass=mat('Bronze',(.46,.268,.116),.84,.31)
paper=mat('Ivory',(.81,.75,.59))
def finish(o,m,smooth=True,bevel=0):
    o.data.materials.append(m)
    if smooth:
        for f in o.data.polygons:f.use_smooth=True
    if bevel:
        mod=o.modifiers.new('rolled edge','BEVEL')
        mod.width=bevel;mod.segments=4;mod.harden_normals=True
        o.modifiers.new('polish','WEIGHTED_NORMAL')
    return o
def mesh(name,vs,fs,m,bevel=0):
    d=b.data.meshes.new(name);d.from_pydata(vs,[],fs);d.update()
    o=b.data.objects.new(name,d);scene.collection.objects.link(o)
    return finish(o,m,True,bevel)
def cube(loc,size,m,bevel=0,ang=0):
    b.ops.mesh.primitive_cube_add(size=1,location=loc)
    o=b.context.object
    o.data.transform(Matrix.Diagonal((*size,1)))
    o.rotation_euler.z=ang
    return finish(o,m,False,bevel)
def rod(a,z,r,m,bevel=.001,r2=None):
    a,z=Vector(a),Vector(z)
    b.ops.mesh.primitive_cone_add(vertices=64,radius1=r,radius2=r if r2 is None else r2,depth=(a-z).length,location=(a+z)*.5)
    o=b.context.object
    o.rotation_euler=(z-a).to_track_quat('Z','Y').to_euler()
    return finish(o,m,True,bevel)
def cyl(x,y,z0,z1,r,m,bevel=.001,r2=None):
    return rod((x,y,z0),(x,y,z1),r,m,bevel,r2)
def tube(points,r,m):
    c=b.data.curves.new('welting','CURVE');c.dimensions='3D'
    c.bevel_depth=r;c.bevel_resolution=3
    sp=c.splines.new('POLY');sp.points.add(len(points)-1)
    for a,p in zip(sp.points,points):a.co=(*p,1)
    o=b.data.objects.new('welt',c);scene.collection.objects.link(o);c.materials.append(m)
    return o
def at(s):
    # Side profile: a gentle dip, one bend, then a reclined back.
    if s<.477:return (-.34+s*.986,-.17*s+.4,-.17)
    y,z=.130322,.31891
    if s<.477+.17*1.43:
        a=-.17+(s-.477)/.17
        return (y+.17*(sin(a)-sin(-.17)),z+.17*(cos(-.17)-cos(a)),a)
    d=s-.477-.17*1.43
    return (y+.17*(sin(1.26)-sin(-.17))+d*cos(1.26),z+.17*(cos(-.17)-cos(1.26))+d*sin(1.26),1.26)
def along(s,x,h):
    y,z,a=at(s)
    h+=.054*(x/.425)**2
    return (x,y-h*sin(a),z+h*cos(a))
def spow(v,g):return math.copysign(abs(v)**g,v)
def cushion(i):
    s=i*.113
    ww=.423-.040*(s/1.221)**2+.004*sin(i*.74)
    vs=[];fs=[]
    nu,nv=100,72
    for j in range(nu+1):
        t=pi*(j/nu-.5)
        x=ww*spow(sin(t),.45)
        taper=spow(cos(t),.39)
        for k in range(nv):
            a=k*pi*2/nv
            ds=.059*spow(cos(a),.76)*taper
            h=.027+(.080+.003*cos(7*t))*spow(sin(a),.81)*taper
            h+=.0012*cos(25*t+.8*k/nv)*sin(11*t+i)*taper
            vs.append(along(s+ds,x,h))
    for j in range(nu):
        for k in range(nv):
            a=j*nv+k;d=j*nv+(k+1)%nv
            fs.append((a,d,d+nv,a+nv))
    mesh('hand upholstered fold',vs,fs,scarlet)
    for side in (-1,1):
        tube([vs[(nu-13 if side==1 else 13)*nv+(k%nv)] for k in range(nv+1)],.00125,leather)
for i in range(11):cushion(i)
def shell(w,h,thick,start,end,m):
    vs=[];fs=[]
    n=144;cols=32
    for i in range(n+1):
        s=start+(end-start)*i/n
        width=w-.037*(s/1.22)**2
        for z,d in [(h,1),(h-thick,-1)]:
            for j in range(cols+1):
                x=width*(2*j/cols-1)*d
                vs.append(along(s,x,z))
    row=(cols+1)*2
    for i in range(n):
        for j in range(row):
            a=i*row+j;f=i*row+(j+1)%row
            fs.append((a,f,f+row,a+row))
    fs.extend([tuple(reversed(range(row))),tuple(range(n*row,(n+1)*row))])
    mesh('continuous shell',vs,fs,m,.005)
shell(.374,-.009,.035,-.025,1.152,oxide)
shell(.386,-.043,.023,-.036,1.163,walnut)
# a chrome four-spoke swivel base with tapered cast arms
cyl(0,0,.083,.277,.036,chrome,.004)
cyl(0,0,.235,.28,.087,sole,.006)
cyl(0,0,.107,.119,.042,black,.003)
for i in range(4):
    a=pi/4+i*pi/2
    def foot(x,y,z):return (x*cos(a)-y*sin(a),x*sin(a)+y*cos(a),z)
    profile=[(.005,.129),(.09,.112),(.335,.042),(.365,.022),(.365,.012),(.319,.015),(.064,.073),(.005,.078)]
    vs=[foot(x,sign*(.032-.041*x),z) for sign in (-1,1) for x,z in profile]
    fs=[(i,(i+1)%8,(i+1)%8+8,i+8) for i in range(8)]+[tuple(reversed(range(8))),tuple(range(8,16))]
    mesh('spoke',vs,fs,chrome,.006)
    x,y,_=foot(.343,0,0)
    cyl(x,y,.001,.015,.020,sole,.002)
    rod(foot(.035,0,.254),foot(.269,0,.292-.17*.269*sin(a)),.022,black,.002,.014)
chair=list(scene.objects)


def area(name,loc,target,power,color,size,height):
    d=b.data.lights.new(name,'AREA');d.energy=power;d.shape='RECTANGLE';d.size=size;d.size_y=height;d.color=color
    o=b.data.objects.new(name,d);scene.collection.objects.link(o);o.location=loc
    o.rotation_euler=(Vector(target)-Vector(loc)).to_track_quat('-Z','Y').to_euler()
    return o
def sun():
    d=b.data.lights.new('Winter sun','SUN');d.energy=7;d.angle=.064;d.color=(1,.80,.61)
    o=b.data.objects.new('Window',d);scene.collection.objects.link(o)
    o.rotation_euler=Vector((1.0,.66,-.73)).to_track_quat('-Z','Y').to_euler()
    return o
def room():
    # Architect's model. Open at the front and above.
    cube((0,.22,-.045),(4.38,3.38,.084),floor,.006)
    cube((0,1.94,1.16),(4.38,.102,2.32),stone,.006)
    cube((2.13,.22,1.16),(.12,3.38,2.32),wood,.004)
    for i in range(51):
        cube((2.065,-1.43+.066*i,1.16),(.052,.043,2.32),wood,.004)
    # shallow returns and strip of shadow at the skirting
    cube((.0,1.883,.017),(4.23,.018,.041),black)
    for i in range(14):
        cube((1.14+.066*i,1.832,1.16),(.045,.112,2.32),wood,.004)
    cube((-.948,1.822,1.17),(2.247,.129,2.32),stone,.005)
    cube((.64,1.82,1.17),(.918,.13,2.32),stone,.005)
    # stone plinth and two monographs
    x,y=1.354,.087
    cyl(x,y,0,.37,.224,stone,.006,.187)
    cyl(x,y,.366,.393,.318,walnut,.006)
    cyl(x,y,.392,.402,.32,walnut,.003)
    for j in range(2):
        w,h,z,a,m=[(.335,.236,.406,-.34,black),(.265,.19,.448,-.08,paper)][j]
        cube((x,y,z+.017),(w-.005,h-.006,.032),gesso,.001,a)
        for off in [0,.034]:cube((x,y,z+off),(w,h,.004),m,.0008,a)
        cube((x+sin(a)*(h/2-.001),y-cos(a)*(h/2-.001),z+.017),(w,.004,.035),m,.001,a)
    # low hand-thrown bronze bowl
    def lathe(x,y,points,m):
        vs=[];fs=[]
        for r,z in points:
            for i in range(128):
                a=i*pi/64;vs.append((x+cos(a)*r,y+sin(a)*r,z))
        for j in range(len(points)-1):
            for i in range(128):
                p=j*128+i;q=j*128+(i+1)%128
                fs.append((p,q,q+128,p+128))
        mesh('turned',vs,fs,m)
    lathe(x+.035,y,[(0,.485),(.053,.485),(.053,.491),(.079,.502),(.105,.529),(.109,.541),(.106,.542),(.101,.532),(.077,.508),(.049,.496),(0,.496)],brass)
    # floor lamp, spun metal with cream inner diffuser
    x,y=-1.275,.60
    cyl(x,y,0,.042,.194,black,.007)
    cyl(x,y,.04,.053,.136,brass,.002)
    cyl(x,y,.051,1.303,.012,black)
    cyl(x,y,1.13,1.286,.023,brass,.002)
    lathe(x,y,[(.322,1.219),(.321,1.241),(.314,1.265),(.298,1.297),(.275,1.328),(.246,1.356),(.203,1.38),(.159,1.397),(.103,1.408),(.048,1.414),(0,1.415)],black)
    cyl(x,y,1.218,1.224,.316,paper,.002)
    cyl(x,y,1.213,1.221,.322,brass,.001)
    # Back corner bench
    cube((1.01,1.375,.198),(1.73,.483,.088),wood,.007)
    for x in (.305,1.715):cube((x,1.375,.081),(.114,.422,.162),wood,.006)
    for j in range(3):
        cube((1.46,1.30,.268+j*.051),(.405,.261,.05),[gesso,black,stone][j],.002,.15-j*.11)
    lathe(.684,1.4,[(0,.242),(.078,.242),(.111,.27),(.137,.333),(.142,.386),(.131,.44),(.111,.483),(.077,.509),(.047,.519),(.046,.59),(.036,.59),(.036,.51),(0,.46)],gesso)
    # shadows from off-set window reveal
    for i in [-1.25,-.136,.96,2.07]:
        o=cube((-2.85,i,1.78),(.12,.131,4.2),black)
        o.visible_camera=False
    for z,h in [(1.21,.07),(3.23,.12),(4.54,1.9)]:
        o=cube((-2.85,0,z),(.1,9,h),black);o.visible_camera=False
    if not folder.startswith('rgbd'):
        # Linen voile outside the open edge of the model.
        gauze=mat('Linen',(.76,.72,.65),0,.75)
        bs=gauze.node_tree.nodes.get('Principled BSDF')
        bs.inputs['Emission Color'].default_value=(1,.90,.76,1)
        bs.inputs['Emission Strength'].default_value=.56
        vs=[];faces=[]
        for i in range(481):
            y=-2+.01*i
            x=-2.19+.039*sin(y*37)+.019*cos(y*57)+.008*sin(71*y)
            vs.extend(((x,y,-.09),(x+.02,y,3.6)))
            j=2*i
            if i>0:faces.append((j-2,j,j+1,j-1))
        curtain=mesh('voile',vs,faces,gauze)
        curtain.visible_shadow=False;curtain.visible_diffuse=False
    area('Sky',(-3,-.65,3.6),(0,0,0),215,(.74,.83,1),4,3.2)
    sun()
    area('Key',(-1.2,-2.66,2.66),(0,0,.6),70,(1,.89,.81),1.3,2.6)
def studio(dark):
    if dark:
        world.node_tree.nodes.get('Background').inputs[1].default_value=.002
        floorMat=mat('Basalt',(.008,.008,.008),.07,.48,(8,.05,.0005,(1,1,1)))
    else:
        world.node_tree.nodes.get('Background').inputs[1].default_value=.44
        floorMat=mat('Plaster',(.78,.74,.71),0,.77)
        floorBS=floorMat.node_tree.nodes.get('Principled BSDF')
        floorBS.inputs['Emission Color'].default_value=(1,.946,.88,1)
        floorBS.inputs['Emission Strength'].default_value=.48
    cube((0,0,-.046),(200,200,.09),floorMat)
    area('Silk',(-1,-.9,2.2),(0,0,.55),61 if dark else 69,(1,.884,.75),1.55,.56)
    area('Strip',(1.2,1.49,1.7),(0,0,.58),166 if dark else 88,(1,.88,.67),.34,2.33)
    area('Edge',(-1.3,1.15,.88),(0,0,.52),48,(1,.80,.68),.21,1.57)
    area('Fill',(2.12,-1.15,1.56),(0,0,.64),11 if dark else 20,(.72,.83,1),1.63,1.43)
def setup(kind):
    if kind=='room':room()
    else:studio(kind=='dark')
    camdata=b.data.cameras.new('Prime')
    cam=b.data.objects.new('Dolly',camdata)
    scene.collection.objects.link(cam)
    scene.camera=cam
    camdata.clip_start=.005;camdata.clip_end=250
    return cam
def draw(cam,camset,output,width,spp):
    pos,aim,lens,shift,fstop,roll=camset
    cam.location=pos
    q=(Vector(aim)-Vector(pos)).to_track_quat('-Z','Y')
    cam.rotation_euler=(q.to_matrix()@Matrix.Rotation(radians(roll),3,'Z')).to_euler()
    cam.data.lens=lens;cam.data.shift_x=shift
    cam.data.dof.use_dof=fstop>0
    cam.data.dof.aperture_fstop=max(fstop,.2)
    cam.data.dof.aperture_blades=8
    cam.data.dof.focus_distance=(Vector(aim)-Vector(pos)).length
    scene.render.resolution_x=width;scene.render.resolution_y=round(width*9/16)
    scene.cycles.samples=spp
    scene.cycles.seed=17
    scene.render.filepath=str(output)+'.part.png'
    b.ops.render.render(write_still=True)
    os.replace(scene.render.filepath,output)
    print('OUTPUT',output,time.ctime(),flush=True)

def collect_surfaces():
    from mathutils.bvhtree import BVHTree
    b.context.view_layer.update()
    dg=b.context.evaluated_depsgraph_get()
    points=[];faces=[];flags=[]
    for obj in scene.objects:
        if obj.type not in ('MESH','CURVE') or not obj.visible_camera:continue
        o=obj.evaluated_get(dg)
        me=o.to_mesh()
        k=len(points);mat=o.matrix_world
        points.extend(mat@v.co for v in me.vertices)
        faces.extend(tuple(k+i for i in poly.vertices) for poly in me.polygons)
        flags.extend([obj in chair]*len(me.polygons))
        o.to_mesh_clear()
    return BVHTree.FromPolygons(points,faces),flags
def surface_pass(cam,camset,npy,width,bvh):
    import numpy as np
    pos,aim,lens,_,_,_=camset
    height=round(width*9/16)
    scale=36/(lens*width)
    tree,flags=bvh
    a=Vector(pos);d=(Vector(aim)-a).normalized()
    x=d.cross(Vector((0,0,1))).normalized()*scale
    y=d.cross(x)
    row=d-(width/2-.5)*x-(height/2-.5)*y
    depth=np.zeros((height,width,7),np.float32)
    for j in range(height):
        top=row+j*y
        for i in range(width):
            ray=top+i*x
            hit,n,face,_=tree.ray_cast(a,ray,15.)
            if hit is None:continue
            if ray.dot(n)>0:n.negate()
            depth[j,i]=(*hit,*n,float(flags[face]))
    np.save(npy,depth)
if __name__=='__main__':
    kind,folder,width,spp,frames=sys.argv[sys.argv.index('--')+1:]
    output=work/folder;output.mkdir(exist_ok=True)
    cam=setup(kind)
    scan=folder.startswith('rgbd')
    if scan:
        from shots import views
        bvh=collect_surfaces()
    for f in map(int,frames.split(',')):
        dest=output/f'{f:04d}.png'
        if dest.exists():continue
        if gpu!='CPU':
            # Leave the accelerator free when the game comes back to the foreground.
            import subprocess,ctypes
            pid=ctypes.c_uint32()
            ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(),ctypes.byref(pid))
            g=subprocess.run(['tasklist.exe','/FI','IMAGENAME eq cs2.exe','/FO','CSV','/NH'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
            if g.returncode or ('"cs2.exe","%d"'%pid.value).encode() in g.stdout.lower():
                print('GPU batch suspended',flush=True)
                break
        camset=views()[f] if scan else frame_camera(f)
        if scan:surface_pass(cam,camset,dest.with_suffix('.npy'),int(width),bvh)
        if not scan:
            # Sample the real dolly path for a physical 150 degree shutter.
            scene.render.use_motion_blur=True
            scene.render.motion_blur_shutter=.4167
            cuts=(0,45,75,90,180,252,840,960)
            lo=max(k for k in cuts if k<=f);hi=min(k for k in cuts if k>f)
            for tick in (-1,0,1):
                pos,aim,lens,shift,_,roll=frame_camera(max(lo,min(hi-.001,f+tick)))
                cam.location=pos
                q=(Vector(aim)-Vector(pos)).to_track_quat('-Z','Y')
                cam.rotation_euler=(q.to_matrix()@Matrix.Rotation(radians(roll),3,'Z')).to_euler()
                cam.data.shift_x=shift
                cam.data.lens=lens
                cam.keyframe_insert(data_path='location',frame=2+tick)
                cam.keyframe_insert(data_path='rotation_euler',frame=2+tick)
                cam.data.keyframe_insert(data_path='shift_x',frame=2+tick)
                cam.data.keyframe_insert(data_path='lens',frame=2+tick)
            scene.frame_set(2)
        draw(cam,camset,dest,int(width),int(spp))





