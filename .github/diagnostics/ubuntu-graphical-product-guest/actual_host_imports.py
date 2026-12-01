"""Time the two entry shapes in separate genuine guest processes, after the GUI result is settled."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import sys
import time

assert os.geteuid()==pwd.getpwnam("braneqa").pw_uid!=0
assert Path(sys.executable).resolve()==Path("/opt/branespace/runtime/bin/python3.14")
assert "Ubuntu 26.04" in Path("/cdrom/.disk/info").read_text()
assert sys.flags.isolated and sys.flags.dont_write_bytecode and sys.version_info[:3]==(3,14,8)
assert sys.argv[1:] in (["supervisor"],["core_child"])
with Path("/opt/branespace/release/core.whl").open("rb") as f:
    assert hashlib.file_digest(f,"sha256").hexdigest()=="edbc193486c292caf191f73b182b2b19d5f548bfa1690145d543eb54032bd7de"
samples=[]
for module in ("branespace.app.runtime.web_shell."+sys.argv[1],"branespace.app.server.application.main","branespace.surfaces.http.application.asgi"):
    before=time.monotonic();cpu=time.process_time()
    __import__(module)
    samples.append({"name":module,"elapsed":round(time.monotonic()-before,3),"cpu":round(time.process_time()-cpu,3),"modules":len(sys.modules)})
print("UBUNTU_NATIVE_ENTRY_COMPARISON",json.dumps({"entry":sys.argv[1],"afterGui":True,"freshProcess":True,"stages":samples},sort_keys=True),flush=True)
