"""Render in an invisible, low-priority worker. Defaults to CPU. Never starts a scan service."""
import sys, subprocess as sp, os, argparse, time
from pathlib import Path
from shots import mode,views
work=Path('builds/film/work')
def flags():
    if os.name!='nt':return {}
    import ctypes
    ctypes.windll.kernel32.SetErrorMode(0x8003)
    si=sp.STARTUPINFO()
    si.dwFlags|=sp.STARTF_USESHOWWINDOW
    si.wShowWindow=sp.SW_HIDE
    return {'startupinfo':si,'creationflags':sp.CREATE_NO_WINDOW|sp.IDLE_PRIORITY_CLASS}
def run(kind,folder,width,samples,fr):
    exe=os.getenv('BLENDER_BIN') or str(next((work/'engine').glob('*/blender.exe')))
    log=work/f'{folder}-{kind}.log'
    env=dict(os.environ,OMP_NUM_THREADS='3',OPENBLAS_NUM_THREADS='1',FILM_THREADS='3')
    env.pop('PYTHONPATH',None)
    todo=[f for f in fr if not (work/folder/f'{f:04}.png').exists()]
    if not todo:return
    cmd=[exe,'--background','--factory-startup','--disable-autoexec','--offline-mode','-t','3','--python-exit-code','1','-P','scripts/film/studio.py','--',kind,folder,str(width),str(samples),','.join(map(str,todo))]
    print('Render',kind,folder,width,samples,len(todo),time.ctime(),flush=True)
    with open(log,'ab') as out:
        code=sp.call(cmd,env=env,stdout=out,stderr=out,**flags())
    if code:
        print(log.read_text(errors='replace')[-1600:])
        raise RuntimeError(code)
def main():
    a=argparse.ArgumentParser()
    a.add_argument('folder');a.add_argument('width',type=int);a.add_argument('spp',type=int)
    a.add_argument('frames',nargs='*')
    args=a.parse_args()
    if args.folder.startswith('rgbd'):
        run('room',args.folder,args.width,args.spp,list(range(len(views()))));return
    frames=[]
    for part in args.frames:
        if ':' in part:frames.extend(range(*map(int,part.split(':'))))
        else:frames.append(int(part))
    for kind in ['room','dark','light']:
        run(kind,args.folder,args.width,args.spp,[f for f in frames if mode(f)==kind])
if __name__=='__main__':main()


