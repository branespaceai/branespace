"""One bounded saved-home startup measurement, without starting Shell or disclosing a browser handoff."""
import contextlib
import functools
import importlib.machinery
import json
import os
from pathlib import Path
import pwd
import sys
import time

HOME = Path("/home/braneqa/.branespace")
COPY = Path("/var/tmp/brane-graphical-work/phase-control-home")
SCRIPT = Path("/mnt/braneq/measure_ready.py")
LOG = Path("/home/braneqa/brane-qa-copy-startup.jsonl")
EXE = Path("/opt/branespace/runtime/bin/python3.14")
START = time.monotonic()
CHILD_TAG = "--measured-core"
ALLOWED_IMPORTS = {
    "branespace.app.server.application.main",
    "branespace.app.runtime.web_shell.supervisor",
    "branespace.app.runtime.web_shell.core_child",
    "branespace.app.server.application.lifespan",
    "branespace.surfaces.http.application.asgi",
    "branespace.surfaces.http.application.services",
    "branespace.app.services.extensions.runtime.mounted.mount",
    "branespace.app.runtime.web_shell.protocol",
    "branespace.app.runtime.web_shell.processes",
    "fastapi",
    "pydantic",
    "uvicorn",
}

def note(phase,event,**fields):
    with LOG.open("a",encoding="ascii") as output:
        print(json.dumps({"phase":phase,"event":event,"t":round(time.monotonic()-START,3),
                          "cpu":round(time.process_time(),3),**fields},sort_keys=True),file=output)

def verify_isolation():
    assert sys.platform=="linux" and os.geteuid()==pwd.getpwnam("braneqa").pw_uid!=0
    assert HOME.is_dir() and COPY.is_dir() and HOME.samefile(COPY)
    assert SCRIPT==Path(__file__).resolve() and EXE==Path(sys.executable).resolve()
    assert "Ubuntu 26.04" in Path("/cdrom/.disk/info").read_text()
    assert Path("/proc/1/comm").read_text().strip()=="systemd"
    assert (HOME/"data/branespace.sqlite3").is_file()
    assert "/opt/branespace/runtime" in sys.prefix

@functools.cache
def source_line_probe(func,tag):
    mon=sys.monitoring
    tool=4
    if mon.get_tool(tool) is None:
        mon.use_tool_id(tool,"local signed R&D timing")
        mon.register_callback(tool,mon.events.LINE,on_line)
    assert mon.get_tool(tool)=="local signed R&D timing"
    CODE[func.__code__]=tag
    mon.set_local_events(tool,func.__code__,mon.events.LINE)

CODE={}
LAST={}
def on_line(code,line):
    name=CODE.get(code)
    if name is None:return
    now=time.monotonic()
    cpu=time.process_time()
    previous=LAST.get(name)
    if previous and now-previous[1]>=.12:
        note(name,"line-finished",line=previous[0],seconds=round(now-previous[1],3),
             cpuSeconds=round(cpu-previous[2],3))
    LAST[name]=(line,now,cpu)

class SelectedImports:
    def find_spec(self,fullname,path,target=None):
        if fullname not in ALLOWED_IMPORTS:return None
        spec=importlib.machinery.PathFinder.find_spec(fullname,path,target)
        if spec is None or spec.loader is None:return spec
        real=spec.loader.exec_module
        def measured(module):
            note(fullname,"import-begin")
            try:real(module)
            finally:note(fullname,"import-return")
            if fullname=="branespace.app.server.application.main":
                source_line_probe(module.create_server_app,"compose-server")
            elif fullname=="branespace.surfaces.http.application.asgi":
                source_line_probe(module.create_asgi_app,"mount-http-routes")
            elif fullname=="branespace.app.services.extensions.runtime.mounted.mount":
                source_line_probe(module.load_and_mount_plugin_runtime,"mount-plugin-runtime")
            elif fullname=="branespace.app.server.application.lifespan" and hasattr(module,"AppServerLifespan"):
                source_line_probe(module.AppServerLifespan.start,"lifespan")
        spec.loader.exec_module=measured
        return spec

def child():
    from os import fspath
    expected=[CHILD_TAG,"--home",fspath(HOME)]
    assert sys.argv[1:1+len(expected)]==expected and "--issue-initial-pairing" not in sys.argv
    sys.meta_path.insert(0,SelectedImports())
    # Import the exact entry used by normal clean exec before entering its implementation.
    from branespace.app.runtime.web_shell import supervisor,core_child
    assert Path(supervisor.__file__).resolve().is_relative_to("/opt/branespace/runtime")
    source_line_probe(core_child._run_admitted_core_child,"admitted-core")
    original=core_child._serve_core_child
    def serve(**kwargs):
        publish=kwargs["publish_ready"]
        def ready():
            note("core-child","publishing-stock-ready")
            return publish()
        kwargs["publish_ready"]=ready
        note("core-child","calling-uvicorn")
        return original(**kwargs)
    core_child._serve_core_child=serve
    note("core-child","entry")
    raise SystemExit(core_child._core_child_main(sys.argv[2:]))

class ValidatedBeforeShell(BaseException):
    pass

def parent():
    import runpy
    import sqlite3
    from branespace.app.runtime.web_shell import processes,supervisor
    assert not LOG.exists()
    with contextlib.closing(sqlite3.connect((HOME/"data/branespace.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        bindings=db.execute("SELECT COUNT(*) FROM local_shell_browser_bindings").fetchone()[0]
        registrations=db.execute("SELECT COUNT(*) FROM events WHERE event_type=?",
            ("kernel.local_shell_browser_binding.registered.v1",)).fetchone()[0]
    assert bindings==registrations==1
    original_popen=processes._popen
    original_read=supervisor.receive_core_ready_v2_frame
    original_shutdown=supervisor._shutdown_children
    created=[]
    def spawn(command,*args,**kwargs):
        expected=[sys.executable,"-I","-B","-m","branespace.app.runtime.web_shell.supervisor",
                  "--core-child","--home",str(HOME)]
        assert not created and command[:len(expected)]==expected and "--issue-initial-pairing" not in command
        new=[sys.executable,"-I","-B",str(SCRIPT),CHILD_TAG,*command[6:]]
        child=original_popen(new,*args,**kwargs)
        created.append(child)
        note("owner","started-separate-child")
        return child
    def ready(*args,**kwargs):
        assert len(created)==1 and kwargs.get("timeout_seconds")==60.0
        # This isolated timing control uses the standard parser and unchanged child
        # protocol to measure outstanding genuine startup work if the normal 60 s bound fired.
        began=time.monotonic()
        note("owner","readiness-measurement",normalSeconds=60,measurementSeconds=70)
        result=original_read(*args,**(kwargs|{"timeout_seconds":70.0}))
        assert result.initial_trusted_launch is None
        note("owner","received-stock-frame",waitSeconds=round(time.monotonic()-began,3))
        return result
    def before_shell(*args,**kwargs):
        # The real supervisor has now checked the Core origin against the retained listener.
        # Exit before starting Shell or calling any browser sink.
        note("owner","core-origin-validated-before-shell")
        raise ValidatedBeforeShell()
    def shutdown(children):
        note("owner","cleanup",coreExit=created[0].poll() if created else None)
        return original_shutdown(children)
    processes._popen=spawn
    supervisor.receive_core_ready_v2_frame=ready
    supervisor._start_shell_proxy=before_shell
    supervisor._shutdown_children=shutdown
    with LOG.open("x",encoding="ascii"):pass
    note("owner","separate-check",bindingCount=bindings,registrationCount=registrations)
    sys.argv=["branespace","shell","desktop","open","--resources","/opt/branespace","--home",str(HOME)]
    try:runpy.run_module("branespace",run_name="__main__")
    except ValidatedBeforeShell:note("owner","finished-before-shell")
    except (Exception,SystemExit) as exc:note("owner","finished-without-frame",errorType=type(exc).__name__)

if __name__=="__main__":
    os.umask(0o077)
    verify_isolation()
    if sys.argv[1:2]==[CHILD_TAG]:child()
    else:
        assert len(sys.argv)==1
        parent()
