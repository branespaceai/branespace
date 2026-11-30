"""Use the app installed by APT from an ordinary Linux Desktop account."""
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen
assert os.getuid()>0
home=Path(tempfile.mkdtemp(prefix="brane-installed-user-"))/"fresh"
cli="/usr/bin/branespace"
def run(label,*args):
    proc=subprocess.run([cli,*args,"--home",str(home)],capture_output=True,text=True,timeout=30)
    picked=[line for line in proc.stdout.splitlines() if line.startswith(("state:","healthy:","default_","restart_","storage_provider:"))]
    print("NATIVE_CLI",label,proc.returncode,picked,proc.stderr.splitlines()[-1:],flush=True)
    if proc.returncode: raise SystemExit("CLI startup step failed: "+label)
    return picked
run("first init","init")
run("doctor","doctor")
initial=run("first setup status","onboarding","status")
for number in range(2):
    server=subprocess.Popen([cli,"serve","--home",str(home),"--host","127.0.0.1","--port","18861"],
                            stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    end=time.monotonic()+25
    try:
        while time.monotonic()<end:
            if server.poll() is not None:raise RuntimeError(server.stderr.read().decode()[-600:])
            try:
                with urlopen("http://127.0.0.1:18861/api/v1/status",timeout=1) as response:
                    data=json.load(response)
                    assert response.status==200 and data["healthy"],data
                    print("NATIVE_HTTP",number+1,response.status,data["healthy"],len(data.get("checks",[])),flush=True)
                    break
            except (URLError,TimeoutError):time.sleep(0.15)
        else:raise RuntimeError("no HTTP status received")
    finally:
        if server.poll() is None:server.send_signal(signal.SIGTERM)
        server.communicate(timeout=10)
    assert server.returncode in (0,-signal.SIGTERM),server.returncode
assert initial==run("setup status after restart","onboarding","status")
print("NATIVE_INSTALLED_FIRST_BOOT_OK",flush=True)
