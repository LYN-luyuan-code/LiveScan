"""Standalone Blender garden and synchronized sensor-camera render pass."""
from pathlib import Path
import sys,os,time,random,math
sys.path[:0]=[str(Path.cwd()/'scripts/film'),str(Path.cwd()/'scripts/film/garden')]
from pathcam import *
from studio import b,scene,world,cube,rod,cyl,mesh,mat,Vector,Matrix,black,brass,gesso,wood,stone,walnut,setup,area,chair,gpu
for o in chair:b.data.objects.remove(o,do_unlink=True)
rng=random.Random(87)
rr=rng.uniform
pick=rng.choice
tau=2*pi
scene.render.use_motion_blur=False
scene.cycles.max_bounces=3
scene.cycles.diffuse_bounces=2
scene.cycles.glossy_bounces=2
scene.view_settings.exposure=-.88
scene.cycles.sample_clamp_indirect=3
scene.render.resolution_percentage=100
scene.render.fps=FPS
scene.render.image_settings.file_format='PNG'
scene.render.image_settings.compression=10
scene.render.image_settings.color_mode='RGB'
def rough(name,col,n=7,strength=.2,depth=.002,scale=(1,1,1)):
    return mat(name,col,0,.68,(n,strength,depth,scale))
lime=rough('Lime wash',(.78,.68,.51),6,.12,.002)
cream=rough('Travertine',(.79,.738,.628),11,.15,.0014,(1,1,4))
earth=rough('Clay render',(.57,.216,.093),6,.20,.004)
terr=rough('Terracotta',(.49,.117,.042),10,.27,.0025)
potmat=rough('Sun aged earthenware',(.68,.228,.081),6,.28,.004)
soil=rough('Earth',(.059,.030,.018),22,.64,.017)
timber=rough('Sanded oak',(.35,.143,.048),9,.49,.0009,(18,1,16))
teak=rough('Oiled teak',(.255,.094,.028),5,.42,.0012,(20,1,18))
bark=rough('Olive bark',(.09,.055,.026),6,.8,.018,(3,3,.52))
shutter=rough('Eucalyptus',(.039,.145,.117),7,.23,.001,(5,2,.3))
shade=mat('Recess',(.017,.023,.021),.25,.33)
iron=mat('Cast iron',(.043,.042,.037),.71,.41)
grout=rough('Mortar',(.30,.235,.168),21,.22,.002)
paving=[rough('Pale stone',(.55*v,.492*v,.411*v),4,.22,.006,(1,1.6,2)) for v in [.87,.96,1,1.03,1.12,.92]]
# Soft blue sky and low raking sun.
tree=world.node_tree; bg=tree.nodes.get('Background'); bg.inputs['Strength'].default_value=.75
coord=tree.nodes.new('ShaderNodeTexCoord')
split=tree.nodes.new('ShaderNodeSeparateXYZ')
tree.links.new(coord.outputs['Normal'],split.inputs[0])
absolute=tree.nodes.new('ShaderNodeMath');absolute.operation='ABSOLUTE'
tree.links.new(split.outputs[2],absolute.inputs[0])
ramp=tree.nodes.new('ShaderNodeValToRGB')
ramp.color_ramp.elements[0].color=(1.72,2.17,2.45,1)
ramp.color_ramp.elements[1].position=.5
ramp.color_ramp.elements[1].color=(.14,.55,1.15,1)
tree.links.new(absolute.outputs[0],ramp.inputs[0])
lightpath=tree.nodes.new('ShaderNodeLightPath')
mix=tree.nodes.new('ShaderNodeMixRGB')
mix.inputs[1].default_value=(.67,.819,1.0,1)
tree.links.new(lightpath.outputs['Is Camera Ray'],mix.inputs[0])
tree.links.new(ramp.outputs[0],mix.inputs[2])
tree.links.new(mix.outputs[0],bg.inputs[0])
bg.inputs['Strength'].default_value=1.28
sun=b.data.lights.new('Afternoon','SUN');sun.energy=7.0;sun.angle=.032;sun.color=(1,.827,.63)
so=b.data.objects.new('Sunlight',sun);scene.collection.objects.link(so)
so.rotation_euler=Vector((-.77,.54,-1.04)).to_track_quat('-Z','Y').to_euler()
def box(x,y,z,w,d,h,m,edge=.003):
    return cube((x,y,z+h/2),(w,d,h),m,edge)
def batch(name,vs,faces,mats,ids,smooth=False):
    d=b.data.meshes.new(name);d.from_pydata(vs,[],faces);d.update()
    o=b.data.objects.new(name,d);scene.collection.objects.link(o)
    for m in mats:d.materials.append(m)
    d.polygons.foreach_set('material_index',np.array(ids,'i'))
    if smooth:d.polygons.foreach_set('use_smooth',np.ones(len(ids),'?'))
    return o
def tiles():
    box(0,.5,-.15,13.8,15,.13,grout,0)
    vs=[];fs=[];ids=[]
    for row in range(27):
        x=-6.8-.56*(row%2)
        y=-6.54+row*.55
        while x<6.9:
            w=pick([1.06,1.06,.81,.93]);r=rr(-.0015,.0015)
            idx=rng.randrange(len(paving));k=len(vs)
            for z,margin in [(-.026,.003),(-.005,.003),(r,.008)]:
                for a,c in [(x+margin,y+margin),(x+w-margin,y+margin),(x+w-margin,y+.55-margin),(x+margin,y+.55-margin)]:
                    vs.append((a,c,z))
            for j in range(8):fs.append((k+j,k+(j//4)*4+(j+1)%4,k+(j//4)*4+(j+1)%4+4,k+j+4));ids.append(idx)
            fs.append((k+8,k+9,k+10,k+11));ids.append(idx)
            x+=w
    batch('Paving',vs,fs,paving,ids)
tiles()
def ring(x,y,profile,m):
    vs=[];fs=[];n=72
    for r,z in profile:
        for i in range(n):
            a=i*tau/n;vs.append((x+r*cos(a),y+r*sin(a),z))
    for j in range(len(profile)-1):
        for i in range(n):
            k=j*n+i;l=j*n+(i+1)%n;fs.append((k,l,l+n,k+n))
    return mesh('Wheel thrown',vs,fs,m)
def pot(x,y,z,h):
    profile=[(.25,0),(.27,.05),(.27,.1),(.37,.25),(.424,.51),(.432,.66),(.408,.77),(.33,.88),(.305,.90),(.305,.945),(.34,.95),(.34,1),(.28,1),(.28,.90)]
    ring(x,y,[(r*h,z+a*h) for r,a in profile],pick([terr,potmat]))
    cyl(x,y,z+.9*h,z+.92*h,.285*h,soil)
def arch(x,y):
    # Cut stone arcade, with a second recessed wall and individual timber shutters.
    z=1.98;r=1.23
    vs=[];fs=[]
    for i in range(57):
        a=i*pi/56;xx=x+r*cos(a);zz=z+r*sin(a)
        vs.extend([(xx,y-.18,zz),(xx,y-.18,3.73),(xx,y+.18,3.73),(xx,y+.18,zz)])
        if i:
            k=4*(i-1)
            for j in range(4):fs.append((k+j,k+4+j,k+4+(j+1)%4,k+(j+1)%4))
    o=mesh('Vault',vs,fs,lime,.008)
    for p in o.data.polygons:p.use_smooth=False
    for sign in [-1,1]:
        sx=x+sign*1.385
        box(sx,y,0,.31,.36,3.73,lime,.004)
        box(sx,y,0,.345,.39,.27,cream)
        box(sx,y,1.88,.367,.417,.095,cream)
        box(sx,y,1.962,.41,.46,.046,cream)
    box(x,y,3.66,3.09,.5,.115,cream)
    box(x,y,3.78,3.09,.55,.085,terr)
    box(x,y+1.17,3.51,3.08,2.24,.19,walnut)
    box(x,y+1.19,.005,3.08,2.45,.105,cream,.009)
    for j in range(13):rod((x-1.43+j*.236,y-.305,3.86),(x-1.43+j*.236,y+.37,3.99),.083,terr,.004)
    box(x,y+2.18,.1,1.57,.25,2.58,cream)
    box(x,y+2.05,.105,1.4,.09,2.49,shade)
    for side in [-1,1]:
        mid=x+side*.347
        box(mid,y+1.976,.11,.668,.068,2.41,shutter)
        box(mid,y+1.93,.29,.55,.032,2.08,shade)
        for j in range(24):
            o=box(mid,y+1.91,.28+.087*j,.55,.034,.076,shutter,.001)
            o.rotation_euler.x=.2
        box(mid,y+1.896,1.08,.659,.049,.11,shutter)
        cyl(mid,y+1.84,1.076,1.19,.017,brass)
for x in (-4.62,-1.54,1.54,4.62):arch(x,6.58)
box(0,8.97,0,13,.34,5.84,earth,.014)
box(0,8.86,5.84,13.34,.62,.15,cream,.01)
for x in (-4.62,-1.54,1.54,4.62):
    box(x,8.738,4.05,1.20,.20,1.23,shade)
    box(x,8.525,4,1.45,.52,.09,cream)
    for s in (-1,1):
        box(x+s*.872,8.677,4.05,.51,.15,1.23,shutter)
        box(x+s*.31,8.615,4.05,.027,.054,1.23,wood)
    box(x,8.606,4.77,1.23,.053,.029,wood)
# Slatted timber canopy open to the water
for x in (3.75,5.86):
    for y in (-.55,4.59):
        box(x,y,0,.16,.16,2.66,teak,.007)
        box(x,y,0,.23,.23,.17,iron)
    box(x,2.02,2.65,.176,5.83,.225,teak)
for i in range(21):box(4.82,-.85+i*.286,2.865,3.01,.097,.148,teak)
def bench(x,y,side=1):
    for j in (-.82,.82):
        box(x,y+j,.006,.54,.113,.372,iron)
        box(x,y+j,.215,.571,.117,.145,iron)
        o=box(x+.244*side,y+j,.308,.048,.072,.58,iron);o.rotation_euler.y=side*.18
    for j in range(6):box(x-.23+.09*j,y,.386,.084,2.41,.056,timber,.008)
    for j in range(4):
        o=box(x+(.209+.019*j)*side,y,.492+.101*j,.053,2.41,.093,timber,.008);o.rotation_euler.y=side*.18
bench(4.73,1.92)
bench(-3.79,2.03,-1)
box(6.16,-.25,0,.27,14,.62,lime)
box(6.16,-.25,.62,.36,14,.09,cream,.01)
box(-5.6,.34,0,.27,14,2.51,earth)
box(-5.6,.34,2.51,.4,14,.08,cream)
for y in [-5,-1.45,2.2,5.76]:
    box(-5.39,y,0,.23,.39,2.62,earth)
    box(-5.39,y,2.62,.36,.51,.085,cream)
for x in (-2.38,2.38):
    box(x,-4.06,0,1.24,5.54,.5,lime)
    box(x,-4.06,.5,1.31,5.58,.067,cream)
    box(x,-4.06,.565,1.12,5.31,.022,soil)
for x in [-4.77,5.54]:
    box(x,2,.003,.75,4.28,.39,cream,.012)
    box(x,2,.38,.71,4.21,.033,soil)
cx,cy=-.57,1.74
ring(cx,cy,[(1.05,0),(1.07,.075),(1.07,.39),(1.12,.395),(1.12,.512),(.896,.512),(.896,.39)],cream)
cyl(cx,cy,.38,.413,.908,soil)
# Glimpses of coastline beyond the terrace
water=rough('Sea',(.028,.187,.25),1.3,.22,.035,(.18,1,1))
box(0,0,-6.3,710,710,.1,water,0)
for j in range(3):
    cliff=mat('Headland',(.028,.07,.081))
    bs=cliff.node_tree.nodes.get('Principled BSDF')
    bs.inputs['Emission Color'].default_value=[(1.17,1.63,1.9,1),(.74,1.14,1.51,1),(.31,.615,.78,1)][j]
    bs.inputs['Emission Strength'].default_value=1
    vs=[];fs=[]
    for i in range(951):
        a=i*.005-2.5;r=172-47*j+7*sin(a*9)
        x=r*cos(a);y=r*sin(a)
        z=3.2+6*cos(a*4+1)+3*sin(a*11+j)+1.3*sin(22*a)+.36*sin(65*a)+.28*sin(167*a)+rr(-.10,.10)-j*6.3
        vs.extend([(x,y,-6.8),(x*1.23,y*1.23,z)])
        if i:fs.append((2*i-2,2*i,2*i+1,2*i-1))
    mesh('Hills',vs,fs,cliff)
# Branching and leaf meshes, grouped into a few draw calls.
colors=[(.049,.110,.022),(.078,.184,.036),(.169,.245,.047),(.111,.175,.045),(.26,.317,.096),(.093,.174,.116),(.21,.305,.21),(.046,.102,.061),(.31,.392,.125),(.295,.069,.35),(.56,.19,.50),(.745,.029,.106),(.952,.123,.181),(.99,.51,.084),(.86,.77,.593),(.016,.064,.025)]
leaves=[mat('Petals' if i>=9 else 'Foliage',c,0,.66) for i,c in enumerate(colors)]
lv=[];lf=[];lm=[];bv=[];bf=[];bm=[]
def twig(p,q,r,t):
    p,q=Vector(p),Vector(q);k=len(bv)
    d=(q-p).normalized();x=d.orthogonal().normalized();y=d.cross(x)
    for i in range(8):
        a=tau*i/8;direction=cos(a)*x+sin(a)*y
        bv.extend((tuple(p+r*direction),tuple(q+t*direction)))
        j=k+i*2;l=k+(i+1)%8*2;bf.append((j,l,l+1,j+1));bm.append(0)
def leaf(p,a,h,l,w,bend,c):
    k=len(lv);v=Vector((cos(a),sin(a),0));s=Vector((-sin(a)*w,cos(a)*w,0))
    x=Vector(p);z=Vector((0,0,1))
    m=x+v*l*.47+z*(h*.52+bend)
    lv.extend((tuple(x),tuple(m-s),tuple(x+v*l+z*h),tuple(m+s),tuple(m+.16*w*z)))
    lf.extend(((k,k+1,k+4),(k+1,k+2,k+4),(k+2,k+3,k+4),(k+3,k,k+4)))
    lm.extend([c]*4)
def cluster(x,y,z,r,s,count,palette,length=.125):
    for j in range(count):
        a=rr(0,tau);u=rr(-1,1);d=r*rr(.23,1)**.52*math.sqrt(1-u*u)
        p=(x+d*cos(a),y+d*sin(a),z+s*u)
        l=length*rr(.6,1.32)
        leaf(p,a+rr(-.75,.75),rr(-.61,.8)*l,l,.20*l,.14*l,pick(palette))
def olive(x,y,z,sz=1):
    def branch(p,a,l,r,g):
        target=p+Vector((cos(a)*l,sin(a)*l,l*rr(.36,1.1)))
        m=p.lerp(target,.48)+Vector((rr(-.1,.1)*sz,rr(-.119,.119)*sz,.096*sz))
        twig(p,m,r,r*.76);twig(m,target,r*.76,r*.51)
        if g==0:
            cluster(*target,sz*.39,sz*.20,91,[0,1,2,3,4,5,6],.146*sz)
            return
        for i in (-1,0,1):branch(target,a+i*rr(.54,1.31),l*rr(.48,.71),r*.46,g-1)
    base=Vector((x,y,z));knot=base+Vector((-.10,.08,1.02))*sz
    twig(base,knot,.205*sz,.142*sz)
    twig(knot-Vector((0,0,.11)),knot+Vector((0,0,.22)),.151*sz,.108*sz)
    for j in range(6):
        a=j*tau/6+.16;u=knot+Vector((.27*cos(a),.27*sin(a),rr(.47,.91)))*sz
        twig(knot,u,.112*sz,.091*sz);branch(u,a,rr(.53,.92)*sz,.093*sz,2)
        twig(base+Vector((.37*cos(a),.37*sin(a),-.017))*sz,knot.lerp(base,.65),.048*sz,.13*sz)
def agave(x,y,z,s):
    for j in range(29):
        t=j/29;a=j*2.4;h=(.19+t**1.25*.68)*s*rr(.75,1.23);l=s*(1-t)**.73*rr(.48,.69)
        leaf((x,y,z),a,h,l,s*rr(.036,.077),.143*s,pick([3,5,5,6,7]))
def flowers(x,y,z,s,hot=False):
    for j in range(40):
        a=j*2.39;h=rr(.17,.43)*s;l=rr(.1,.29)*s
        leaf((x,y,z),a,h,l,s*.018,s*.054,pick([1,3,5,4]))
        if j%3==0:
            end=(x+l*cos(a),y+l*sin(a),z+h)
            c=pick([11,12,12,13,14] if hot else [9,10,9,14])
            for i in range(5):leaf(end,i*tau/5,rr(.016,.042)*s,.037*s,.019*s,.008*s,c)
def cypress(x,y,z,h):
    twig((x,y,z),(x,y,z+.85*h),h*.032,h*.008)
    for j in range(25):
        t=j/24
        cluster(x+.046*sin(j),y,z+(.16+.84*t)*h,(1-t**2)**.86*.102*h,.063*h,134,[0,7,15,15],.119)
olive(cx,cy,.392,1.12)
for i in range(24):
    a=i*tau/24;flowers(cx+.66*cos(a),cy+.66*sin(a),.41,rr(.58,.86),i%5==1)
for x in [-2.38,2.38,-4.77,5.54]:
    front=abs(x)<3;y0=-6.49 if front else .03;h=.582 if front else .41
    for j in range(22 if front else 17):
        y=y0+j*.238
        if j%6==0:agave(x,y,h,rr(.67,1.05))
        for side in [-1,1]:
            flowers(x+side*rr(.10,.35),y+rr(-.1,.1),h,rr(.72,1.26),x>0)
for x,y,sz in [(1.65,5.97,.87),(-1.78,5.96,.66),(-2.3,5.87,.39),(4.17,4.49,.82),(3.63,-.58,.75),(-3.71,.12,.89),(-3.1,.07,.54),(-2.79,-.59,.42),(-4.24,4.65,.66),(-2.95,6.04,.83),(5.2,5.46,.98)]:
    pot(x,y,.006,sz);agave(x,y,.903*sz,.94*sz)
for x,y,h in [(-4.9,-.82,3.7),(-4.95,4.52,4.92),(-6,2.2,5.96),(-6.5,3.21,4.81),(5.5,5.85,3.63),(-5.45,-3.03,4.65),(-6,-4.32,5.1)]:
    cypress(x,y,.01,h)
# Bougainvillea winds around two pillars.
for x in (-3.08,3.08):
    for j in range(56):
        u=j/55;y=6.24
        a=x+u*.27*sin(11*u) if j<26 else x+rr(-1.66,1.76)
        h=.34+j*.119 if j<26 else 3.59+rr(-.39,.36)
        cluster(a,y,h,.246,.23,44,[0,1,2,3],.136)
        if j>12:cluster(a,y-.19,h,.175,.18,37,[11,11,12],.10)
for x,y,z in [(-4.27,-.56,0),(-4.45,4.65,0),(4.68,5.4,0)]:
    for j in range(11):flowers(x+rr(-.38,.38),y+rr(-.33,.33),z,rr(.91,1.4),True)
batch('Branches',bv,bf,[bark],bm,True)
batch('Garden planting',lv,lf,leaves,lm)
# Camera and export of evaluated geometry for exact, synchronized optical depths.
cd=b.data.cameras.new('Handheld')
cam=b.data.objects.new('Phone',cd);scene.collection.objects.link(cam);scene.camera=cam
cd.clip_start=.03;cd.clip_end=520;cd.lens=LENS;cd.sensor_width=36
def bake_geometry(destination=WORK):
    b.context.view_layer.update()
    dg=b.context.evaluated_depsgraph_get();blocks=[]
    for obj in scene.objects:
        if obj.type not in ('MESH','CURVE') or not obj.visible_camera:continue
        o=obj.evaluated_get(dg);me=o.to_mesh();me.calc_loop_triangles()
        v=np.empty(len(me.vertices)*3,dtype='f')
        me.vertices.foreach_get('co',v)
        idx=np.empty(len(me.loop_triangles)*3,dtype='i')
        me.loop_triangles.foreach_get('vertices',idx)
        tr=np.array(o.matrix_world,dtype='f')
        blocks.append((v.reshape(-1,3)@tr[:3,:3].T+tr[:3,3])[idx])
        o.to_mesh_clear()
    v=np.concatenate(blocks)
    np.save(destination/'triangles.npy',v)
    print('Evaluated triangles',len(v)//3,flush=True)
if __name__=='__main__':
    folder,w,spp,frames=sys.argv[sys.argv.index('--')+1:]
    dest=WORK/folder;dest.mkdir(parents=True,exist_ok=True)
    bake_geometry()
    scene.render.resolution_x=int(w);scene.render.resolution_y=int(w)*3//4
    scene.cycles.samples=int(spp)
    scene.cycles.seed=41
    for f in map(int,frames.split(',')):
        output=dest/f'{f:04}.png'
        if output.exists():continue
        if gpu!='CPU':
            import ctypes,subprocess
            pid=ctypes.c_uint32()
            ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(),ctypes.byref(pid))
            g=subprocess.run(['tasklist.exe','/FI','IMAGENAME eq cs2.exe','/FO','CSV','/NH'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
            if ('"cs2.exe","%d"'%pid.value).encode() in g.stdout.lower():
                print('GPU released',flush=True);break
        pos,R=pose(f)
        cam.matrix_world=Matrix.Translation(Vector(pos))@Matrix(R).to_4x4()
        scene.render.filepath=str(output)+'.part.png'
        b.ops.render.render(write_still=True)
        os.replace(scene.render.filepath,output)
        print('Garden',f,time.ctime(),flush=True)


