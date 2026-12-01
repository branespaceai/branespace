"""Send four named test gestures to this disposable machine's virtual USB tablet."""
import json
import os
from pathlib import Path
import select
import subprocess
import time

PORT = Path("/dev/virtio-ports/org.branespace.rd.tablet")
LABELS = {("Branespace","Set up Branespace"), ("Branespace","Stop Branespace"),
          ("Stop Branespace?","OK"), ("Branespace","Open Branespace")}
port = None
def available():
    return os.environ.get("XDG_SESSION_TYPE") == "wayland" and PORT.exists()

def send(title, label, action, point):
    global port
    if not available() or (title,label) not in LABELS or action not in {"move","down","up","cancel","tab","activate","nextwindow"}:
        raise ValueError("Unselected native desktop control")
    if port is None:
        port = open(PORT, "r+b", buffering=0)
    width,height=map(int,subprocess.check_output(["/usr/bin/xdotool","getdisplaygeometry"],timeout=2).split())
    x,y=point
    if not(0<=x<width and 0<=y<height and 320<=width<=8192 and 240<=height<=8192):
        raise ValueError("Native application geometry is outside this guest display")
    msg = json.dumps([title,label,action,x,y,width,height],separators=(",",":")).encode()+b"\n"
    port.write(msg)
    if not select.select([port],[],[],3)[0] or port.readline(32)!=b"ok\n":
        raise RuntimeError("The fixed private guest tablet did not acknowledge the control")
    if action=="move":
        time.sleep(.10)
