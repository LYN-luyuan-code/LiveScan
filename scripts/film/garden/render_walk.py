"""Invisible, offline garden rendering."""
from pathlib import Path
import sys,subprocess as sp,os
sys.path.insert(0,str(Path('scripts/film').resolve()))
from render import flags,work
from pathcam import WORK,N
exe=os.getenv('BLENDER_BIN') or str(next((work/'engine').glob('*/blender.exe')))
folder,w,spp=sys.argv[1:4]
frames=[]
for s in sys.argv[4:]:
    frames.extend(range(*map(int,s.split(':'))) if ':' in s else [int(s)])
if not frames:frames=list(range(N))
env=dict(os.environ,OMP_NUM_THREADS='3',OPENBLAS_NUM_THREADS='1',FILM_THREADS='3')
env.pop('PYTHONPATH',None)
WORK.mkdir(exist_ok=True,parents=True)
name=WORK/(folder+'.log')
with name.open('ab') as log:
    rc=sp.call([exe,'--background','--factory-startup','--disable-autoexec','--offline-mode','-t','3','--python-exit-code','1','-P','scripts/film/garden/garden.py','--',folder,w,spp,','.join(map(str,frames))],**flags(),env=env,stdout=log,stderr=log)
if rc:print(name.read_text(errors='replace')[-1600:])
print('Complete frames',len(list((WORK/folder).glob('????.png'))),flush=True)
sys.exit(rc)
