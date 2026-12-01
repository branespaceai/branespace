"""Sample fixed startup phases of the selected installed Core in this offline test guest."""
from collections import Counter
import json
from functools import cache
import os
from pathlib import Path
import pwd
import re
import sys
import sysconfig
import time

PROC = Path("/proc")
GUEST_HOME = Path("/home/braneqa")
EXE = Path("/opt/branespace/runtime/bin/python3.14")
MODULES = Path(sysconfig.get_path("purelib")) / "branespace"
CORE_COMMAND = [b"-I", b"-B", b"-m", b"branespace.app.runtime.web_shell.supervisor",
                b"--core-child", b"--home", bytes(GUEST_HOME / ".branespace")]
STAGES = {
    "app/runtime/web_shell/core_child.py": {
        "_core_child_main": "child-entry",
        "_run_admitted_core_child": "child-admitted",
        "publish_ready": "publish-ready",
    },
    "app/server/application/main.py": {"<module>": "server-import", "create_server_app": "compose-server"},
    "surfaces/http/application/asgi.py": {"<module>": "http-import", "create_asgi_app": "mount-http"},
    "app/services/extensions/runtime/mounted/mount.py": {"load_and_mount_plugin_runtime": "mount-plugins"},
    "app/server/application/lifespan.py": {"start": "lifespan-start"},
    "app/server/application/web_shell_core_child.py": {"serve_web_shell_core_child": "serve-core"},
    "bootstrap/storage/runtime.py": {"personal_storage_runtime": "storage-admission"},
}
MODULE_NAME = re.compile(r"(?:[a-zA-Z0-9_]+/)*[a-zA-Z0-9_]+\.py\Z")
FIXED_PREFIXES = ("pydantic", "fastapi", "starlette", "uvicorn")

def process(pid, uid):
    """Read only the literal expected GUI child and test account. All IDs are internal."""
    path = PROC / str(pid)
    if path.stat().st_uid != uid or Path(os.readlink(path / "exe")) != EXE:
        return None
    argv = (path / "cmdline").read_bytes().split(b"\0")
    if argv[1:1+len(CORE_COMMAND)] != CORE_COMMAND:
        return None
    fields = (path / "stat").read_bytes().rsplit(b") ", 1)[1].split()
    if fields[0] == b"Z":
        return None
    return (int(fields[19]), int(fields[11])+int(fields[12]), int(fields[9]),
            int(fields[21]), b"--issue-initial-pairing" in argv)

@cache
def signed_source(name):
    path=MODULES/name
    return path.is_file() and path.resolve()==path and path.stat().st_uid==0

def fixed_frames(frames):
    current = None
    markers = []
    top = "stdlib/runtime"
    for frame in frames:
        filename = frame.filename
        if not isinstance(filename,str):
            continue
        if current is None and (name := next((name for name in FIXED_PREFIXES if "/site-packages/"+name+"/" in filename),None)):
            top = name
        path = Path(filename)
        if not path.is_relative_to(MODULES):
            continue
        name = path.relative_to(MODULES).as_posix()
        if not MODULE_NAME.fullmatch(name) or not signed_source(name):
            continue
        # The paths and line numbers exported are from the signed, root-owned package.
        if current is None:
            current=(name, frame.lineno if isinstance(frame.lineno, int) and 0 < frame.lineno < 10000 else 0)
        qual = frame.funcname.rsplit(".",1)[-1] if isinstance(frame.funcname,str) else ""
        stage = STAGES.get(name,{}).get(qual)
        if stage:
            marker=(stage,frame.lineno)
            if marker not in markers:markers.append(marker)
    if any(f.filename=="<frozen importlib._bootstrap>" for f in frames):top+=":import"
    return (current,tuple(markers),top)

def main():
    if (sys.platform!="linux" or os.geteuid()!=0 or Path(sys.executable).resolve()!=EXE
            or MODULES.resolve()!=MODULES or not MODULES.is_relative_to("/opt/branespace/runtime")
            or MODULES.stat().st_uid!=0 or Path("/proc/1/comm").read_text().strip()!="systemd"
            or not Path("/mnt/braneq/selected-feed.json").is_file()
            or "Ubuntu 26.04" not in Path("/cdrom/.disk/info").read_text()
            or len(sys.argv)!=1):
        raise SystemExit("Incorrect disposable guest context")
    uid=pwd.getpwnam("braneqa").pw_uid
    assert 1000 <= uid < 2000 and GUEST_HOME.stat().st_uid==uid
    try:
        from _remote_debugging import RemoteUnwinder
    except ImportError:
        RemoteUnwinder=None
    print("UBUNTU_NATIVE_PHASE_OBSERVER",json.dumps({"phase":"ready","cpythonSampling":RemoteUnwinder is not None},sort_keys=True),flush=True)
    seen={};running={};start=time.monotonic();last_scan=-1
    tick=os.sysconf("SC_CLK_TCK")
    while time.monotonic()-start < 595 and not (GUEST_HOME/"brane-gui-exit").exists():
        now=time.monotonic()
        if now-last_scan>=.6 and len(seen)<4:
            last_scan=now
            for entry in PROC.glob("[0-9]*"):
                pid=int(entry.name)
                try: facts=process(pid,uid)
                except (OSError,ValueError,IndexError):continue
                if facts is None or (pid,facts[0]) in seen:continue
                which=len(seen)+1
                seen[pid,facts[0]]=which
                running[pid]={"id":which,"start":now,"sysStart":facts[0],"last":facts,"end":now,
                    "initialPairing":facts[4],"sampler":None,"phases":[],"leaf":Counter(),"categories":Counter(),
                    "anchors":Counter(),"workers":Counter(),"errors":Counter(),"count":0}
        for pid,row in tuple(running.items()):
            try: facts=process(pid,uid)
            except (OSError,ValueError,IndexError): facts=None
            elapsed=now-row["start"]
            if facts is None or facts[0]!=row["sysStart"] or elapsed>63:
                done(row,tick);del running[pid]; continue
            row["last"]=facts;row["end"]=now
            if row["count"]>=180 or RemoteUnwinder is None:continue
            try:
                if row["sampler"] is None:row["sampler"]=RemoteUnwinder(pid,all_threads=True)
                rows=row["sampler"].get_stack_trace()
                main_frames=next((stack for tid,stack in rows if tid==pid),None)
                if main_frames is None:continue
                current,markers,category=fixed_frames(main_frames)
                row["count"]+=1
                phase=markers[0][0] if markers else "interpreter/imports"
                if not row["phases"] or row["phases"][-1][1]!=phase:
                    row["phases"].append((round(elapsed,2),phase))
                lo=int(elapsed//5)*5
                if current:row["leaf"][lo,current[0],current[1]]+=1
                for p,l in markers:row["anchors"][lo,p,l]+=1
                for tid,frames in rows:
                    if tid==pid:continue
                    worker,_,_=fixed_frames(frames)
                    if worker:row["workers"][lo,worker[0],worker[1]]+=1
                row["categories"][lo,category]+=1
            except (OSError,RuntimeError,ValueError,LookupError,TypeError,AttributeError) as error:
                row["errors"][type(error).__name__]+=1
        time.sleep(.37)
    for row in running.values():done(row,tick)

def done(row,tick):
    buckets=[]
    for lo in range(0,65,5):
        leaf=sorted(((n,p,l) for (sec,p,l),n in row["leaf"].items() if sec==lo),reverse=True)[:3]
        anchors=sorted(((n,p,l) for (sec,p,l),n in row["anchors"].items() if sec==lo),reverse=True)[:4]
        groups=sorted(((n,p) for (sec,p),n in row["categories"].items() if sec==lo),reverse=True)[:3]
        workers=sorted(((n,p,l) for (sec,p,l),n in row["workers"].items() if sec==lo),reverse=True)[:3]
        if leaf or anchors or groups or workers:buckets.append({"from":lo,"leaf":leaf,"anchors":anchors,"groups":groups,"workers":workers})
    print("UBUNTU_NATIVE_CORE_STARTUP",json.dumps({"order":row["id"],"initialPairing":row["initialPairing"],
          "wallObserved":round(row["end"]-row["start"],2),"cpuSeconds":round(row["last"][1]/tick,2),
          "majorFaults":row["last"][2],"rssPages":row["last"][3],"count":row["count"],"sampleErrors":row["errors"],
          "phaseChanges":row["phases"][:45],"fiveSecondSamples":buckets},separators=(",",":"),sort_keys=True),flush=True)

if __name__=="__main__":
    try:main()
    except (Exception,SystemExit) as failure:
        print("UBUNTU_NATIVE_PHASE_OBSERVER",json.dumps({"phase":"unavailable","error":type(failure).__name__},sort_keys=True),flush=True)
