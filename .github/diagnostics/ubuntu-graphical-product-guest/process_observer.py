"""Ordinary-user, read-only lifecycle facts for processes belonging to this disposable package."""
import os
import pathlib
import threading
import time

PROC=pathlib.Path('/proc')
INSTALLED=pathlib.Path('/opt/branespace/runtime/bin/python3.14')

def role(args):
    if b'--core-child' in args and b'branespace.app.runtime.web_shell.supervisor' in args:return 'core'
    if b'--artifact-root' in args and b'--ready-fd' in args and b'--core-origin' in args:return 'shell'
    for i in range(len(args)-2):
        if args[i:i+2]==[b'shell',b'desktop'] and args[i+2] in (b'open',b'stop'):
            return 'desktop-'+args[i+2].decode()
    return None

def stat_fields(path):
    # /proc/[pid]/stat fields 3, 22, 52. The executable name may contain spaces.
    fields=(path/'stat').read_bytes().rsplit(b') ',1)[1].split()
    return fields[0],int(fields[19]),int(fields[49])

def start():
    stop=threading.Event(); t=threading.Thread(target=_observe,args=(stop,),daemon=True);t.start()
    def close():stop.set();t.join(2)
    return close

def _observe(stop):
    seen={};owned={};started=time.monotonic();last_search=-1
    def report(event,kind,rc=None):
        print('NORMAL_NATIVE_PROCESS',event,kind,'elapsed_seconds',round(time.monotonic()-started,2),'exit_code',rc,flush=True)
    while not stop.is_set():
        now=time.monotonic()
        if now-last_search>=.32:
            last_search=now
            for path in PROC.glob('[0-9]*'):
                try:
                    if path in owned or path.stat().st_uid!=os.getuid() or pathlib.Path(os.readlink(path/'exe'))!=INSTALLED:continue
                    kind=role((path/'cmdline').read_bytes().split(b'\0'))
                    if kind:
                        _state,when,_exit=stat_fields(path)
                        if seen.get(path)!=when:
                            seen[path]=when;owned[path]=(kind,when);report('started',kind)
                except (OSError,IndexError,ValueError):continue
        for path,(kind,when) in tuple(owned.items()):
            try:state,actual,rc=stat_fields(path)
            except (OSError,IndexError,ValueError):state,actual,rc=b'',None,None
            if actual!=when or state==b'Z':
                try:code=os.waitstatus_to_exitcode(rc) if actual==when and rc is not None else None
                except ValueError:code=None
                report('exited',kind,code);del owned[path]
        stop.wait(.025)
    for kind,when in owned.values():report('still-running',kind)
