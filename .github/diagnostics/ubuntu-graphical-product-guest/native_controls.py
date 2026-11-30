"""Drive literal visible Tk controls on the ordinary user's real X11 desktop."""
import csv, io, os, pathlib, re, subprocess, tempfile, time
import gi
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11

def run(*argv, timeout=7):
    return subprocess.run(argv, check=True, text=True, capture_output=True, timeout=timeout).stdout

def window(title):
    try:
        ids = run("/usr/bin/xdotool", "search", "--onlyvisible", "--name", "^" + re.escape(title) + "$").split()
    except subprocess.CalledProcessError:
        return None
    if not ids:
        return None
    if len(ids) != 1:
        raise RuntimeError("More than one visible package window matched " + title)
    return int(ids[0])

def words(wid):
    run("/usr/bin/xdotool","windowactivate","--sync",str(wid))
    display=Gdk.Display.get_default()
    win=GdkX11.X11Window.foreign_new_for_display(display,wid)
    width,height=win.get_width(),win.get_height()
    if width<40 or height<35:return []
    pic=Gdk.pixbuf_get_from_window(win,0,0,width,height)
    if pic is None:return []
    with tempfile.TemporaryDirectory(prefix="brane-native-pixels-") as tmp:
        path=pathlib.Path(tmp)/"window.png"
        pic.savev(str(path),"png",[],[])
        output=run("/usr/bin/tesseract",str(path),"stdout","-l","eng","--psm","11","tsv",timeout=9)
    out=[]
    for row in csv.DictReader(io.StringIO(output),delimiter="\t"):
        normalized="".join(c.lower() for c in row["text"] if c.isalnum())
        if normalized and row["level"]=="5":
            out.append((normalized,*(int(row[k]) for k in ("left","top","width","height"))))
    return out

def target(tokens,label):
    desired=[re.sub(r"[^a-z0-9]","",t.casefold()) for t in label.split()]
    for i in range(len(tokens)-len(desired)+1):
        selected=tokens[i:i+len(desired)]
        if [t[0] for t in selected]!=desired:continue
        top=max(t[2] for t in selected);bottom=min(t[2]+t[4] for t in selected)
        if top>=bottom:continue
        return ((selected[0][1] + selected[-1][1]+selected[-1][3])//2,(top+bottom)//2)
    return None

def wait_control(title,label,*,press=False,timeout=45):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        wid=window(title)
        if wid:
            pos=target(words(wid),label)
            if pos:
                if press:
                    run("/usr/bin/xdotool","mousemove","--window",str(wid),str(pos[0]),str(pos[1]),"click","1")
                print("NATIVE_VISIBLE_CONTROL",repr(title),repr(label),"clicked" if press else "observed",flush=True)
                return
        time.sleep(.3)
    raise RuntimeError("Missing visible native control " + repr(label) + " in " + repr(title))

def dismiss_main():
    wid=window("Branespace")
    if not wid:raise RuntimeError("Active native owner window missing")
    run("/usr/bin/xdotool","windowactivate","--sync",str(wid))
    run("/usr/bin/xdotool","key","alt+F4")
    deadline=time.monotonic()+8
    while time.monotonic()<deadline:
        if not window("Branespace"):return
        time.sleep(.15)
    raise RuntimeError("The settled package window did not close")
