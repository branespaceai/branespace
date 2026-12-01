"""Read the selected normal desktop's public health and active pairing state."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import ProxyHandler,build_opener
from branespace.app.runtime.desktop.application import running_origin
from branespace.app.runtime.desktop.selection import paths_for
from branespace.app.runtime.storage.selection import BUNDLED_SQLITE_PROVIDER,select_core_storage
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

def main():
    home=Path.home()/".branespace";out={"live":False,"paired":False,"sqlite":False}
    if not (home/"config").is_dir():return out
    meta=load_installed_runtime_metadata(home)
    if not meta:return out
    out["installation"]=hashlib.sha256(meta.installation_id.encode()).hexdigest()
    origin=running_origin(paths_for(home))
    if not origin:return out
    if origin!=meta.shell_origin or urlsplit(origin).hostname!="127.0.0.1":raise ValueError("Unexpected installed Shell origin")
    read=build_opener(ProxyHandler({}))
    with read.open(origin+"/api/v1/status",timeout=3) as r:
        if r.status!=200:return out
        report=json.loads(r.read(2048*1024))
        if report.get("healthy") is not True:return out
    with read.open(origin+"/",timeout=3) as r:
        if r.status!=200 or b"branespace.ai" not in r.read(1<<20):return out
    with select_core_storage(home) as storage:
        obs=storage.browser_binding_storage().list_for_installation(meta.installation_id)
        out["sqlite"]=storage.binding.provider_id==BUNDLED_SQLITE_PROVIDER
        out["paired"]=any(b.installation_id==meta.installation_id and b.shell_origin==origin and b.lifecycle_state=="active" for b in obs)
    out["live"]=True
    out["checks"]=len(report.get("checks",[]))
    out["origin"]=hashlib.sha256(origin.encode()).hexdigest()
    return out
if __name__=="__main__":
    try:print(json.dumps(main(),separators=(",",":")))
    except Exception as ex:
        print(json.dumps({"phase":"unavailable","category":type(ex).__name__}))
