"""Attach a real virtual USB tablet to one named, entirely private test VM."""
import argparse
import json
import os
from pathlib import Path
import socket
import stat
import time

LABELS={("Branespace","Set up Branespace"),("Branespace","Stop Branespace"),
        ("Stop Branespace?","OK"),("Branespace","Open Branespace")}
def connect(path):
    until=time.monotonic()+70
    while time.monotonic()<until:
        try:
            if not stat.S_ISSOCK(path.stat().st_mode) or path.stat().st_uid!=os.getuid():
                raise RuntimeError("Unexpected socket object")
            sock=socket.socket(socket.AF_UNIX)
            sock.settimeout(4)
            sock.connect(str(path))
            return sock
        except (FileNotFoundError,ConnectionRefusedError):time.sleep(.12)
    raise RuntimeError("Private guest tablet did not start")

class Monitor:
    def __init__(self,path):
        self.socket=connect(path);self.file=self.socket.makefile("rb")
        if "QMP" not in json.loads(self.file.readline(65537)):
            raise ValueError("Missing monitor greeting")
        self.request=0
        self.call("qmp_capabilities")
        if self.call("query-name").get("name")!="branespace-ubuntu-gui-disposable":
            raise ValueError("Refusing a different VM monitor")
    def call(self,op,args=None):
        self.request+=1
        data={"execute":op,"id":self.request}
        if args is not None:data["arguments"]=args
        self.socket.sendall((json.dumps(data)+"\n").encode())
        while True:
            raw=self.file.readline(65537)
            if not raw or len(raw)>65536:raise RuntimeError("Closed guest monitor")
            answer=json.loads(raw)
            if "event" in answer:continue
            if answer.get("id")!=self.request or "return" not in answer:
                raise RuntimeError("The private guest monitor refused "+op)
            return answer["return"]
    def move(self,x,y,width,height):
        self.call("input-send-event",{"events":[{"type":"abs","data":{"axis":axis,
                  "value":max(0,min(32767,round(value*32767/(limit-1))))}}
                  for axis,value,limit in (("x",x,width),("y",y,height))]})
    def button(self,down):
        self.call("input-send-event",{"events":[{"type":"btn","data":{"down":down,"button":"left"}}]})
    def key(self,name):
        if name not in {"tab","spc"}:raise ValueError("Unexpected guest keyboard key")
        for down in (True,False):
            self.call("input-send-event",{"events":[{"type":"key","data":{"down":down,"key":{"type":"qcode","data":name}}}]})
            time.sleep(.06)
    def next_window(self):
        # GNOME's normal Alt+Escape shortcut cycles desktop windows directly.
        for name,down in (("alt",True),("esc",True),("esc",False),("alt",False)):
            self.call("input-send-event",{"events":[{"type":"key","data":{"down":down,"key":{"type":"qcode","data":name}}}]})
            time.sleep(.055)

def main(stage):
    if (stage.resolve(strict=True)!=stage or not stage.is_dir() or
        stage.stat().st_uid!=os.getuid() or stage.stat().st_mode&0o077):
        raise ValueError("Require one private owner-controlled guest directory")
    ctl=Monitor(stage/"qmp")
    sock=connect(stage/"tablet");sock.settimeout(900)
    link=sock.makefile("rb")
    selected=held=None
    for _ in range(2500):
        line=link.readline(256)
        if not line:break
        row=json.loads(line)
        if type(row) is not list or len(row)!=7:raise ValueError("Malformed tablet input")
        title,label,action,x,y,width,height=row; key=(title,label)
        if key not in LABELS or action not in {"move","down","up","cancel","tab","activate","nextwindow"} or any(type(v)!=int for v in (x,y,width,height)) or not(320<=width<=8192 and 240<=height<=8192 and 0<=x<width and 0<=y<height):
            raise ValueError("Unreviewed desktop gesture")
        command=(key,x,y,width,height)
        if action=="move" and held is None:
            ctl.move(x,y,width,height);selected=command
        elif action=="down" and selected==command and held is None:
            ctl.button(True);held=command
        elif action=="nextwindow" and selected==command and held is None and key!=("Branespace","Set up Branespace"):
            ctl.next_window()
        elif action in {"tab","activate"} and selected==command and held is None and key!=("Branespace","Set up Branespace"):
            ctl.key("tab" if action=="tab" else "spc")
            if action=="activate":print("GUEST_USB_KEYBOARD confirmed-focused-space",title,label,flush=True)
        elif action in {"up","cancel"} and held==command:
            if action=="cancel":ctl.move(0,0,width,height);time.sleep(.12)
            ctl.button(False);held=selected=None
            print("GUEST_USB_TABLET",action,title,label,flush=True)
        else:raise ValueError("Unexpected tablet gesture order")
        sock.sendall(b"ok\n")
    if held is not None:raise RuntimeError("Guest stopped during a button press")
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("stage",type=Path);main(p.parse_args().stage)
