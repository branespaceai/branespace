"""Drive literal visible Tk controls on the ordinary user's real X11 desktop."""
import csv, io, os, pathlib, re, subprocess, tempfile, time
import gi
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11

def run(*argv, timeout=7):
    return subprocess.run(argv, check=True, text=True, capture_output=True, timeout=timeout).stdout

def windows(title):
    try:
        ids = run("/usr/bin/xdotool", "search", "--onlyvisible", "--name", "^" + re.escape(title) + "$").split()
    except subprocess.CalledProcessError:
        return ()
    # xdotool also reports Tk's X11 child windows. GNOME's EWMH client list
    # contains only actual top-level clients and preserves separate modal windows.
    stack=run("/usr/bin/xprop","-root","_NET_CLIENT_LIST_STACKING")
    clients={int(x,16) for x in re.findall(r"0x[0-9a-fA-F]+",stack)}
    def owner(xid):
        props=run("/usr/bin/xprop","-id",str(xid),"WM_CLASS","WM_TRANSIENT_FOR")
        classes=[x.casefold() for x in re.findall(r'"([^"]+)"',props.splitlines()[0])]
        if "branespace" in classes:return True
        parent=re.search(r"WM_TRANSIENT_FOR[^\n]*?(0x[0-9a-fA-F]+)",props)
        if not parent:return False
        inherited=run("/usr/bin/xprop","-id",parent.group(1),"WM_CLASS")
        return "branespace" in [x.casefold() for x in re.findall(r'"([^"]+)"',inherited)]
    matches=[]
    for xid in sorted({int(w) for w in ids} & clients):
        try:
            if owner(xid):matches.append(xid)
        except (subprocess.CalledProcessError, IndexError):
            # EWMH can still list a client that ceased to exist mid-snapshot.
            continue
    return tuple(matches)

def window(title):
    matches=windows(title)
    return matches[0] if len(matches)==1 else None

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
    expected="".join(desired)
    for i in range(len(tokens)):
        joined=""; top=0; bottom=float("inf")
        for j in range(i,min(len(tokens),i+len(desired)+3)):
            token=tokens[j];joined+=token[0]
            top=max(top,token[2]);bottom=min(bottom,token[2]+token[4])
            if top>=bottom or not expected.startswith(joined):break
            if joined==expected:
                return ((tokens[i][1]+token[1]+token[3])//2,int((top+bottom)//2))
    return None

def wait_control(title,label,*,press=False,timeout=45):
    deadline=time.monotonic()+timeout
    previous=None;wid=None
    while time.monotonic()<deadline:
        observed=[]
        for candidate in windows(title):
            try:pos=target(words(candidate),label)
            except (subprocess.CalledProcessError, AttributeError):continue
            if pos:observed.append((candidate,pos))
        if len(observed)==1:
            wid,pos=observed[0]
            if previous==wid and wid in windows(title):
                if press:
                    run('/usr/bin/xdotool','windowactivate','--sync',str(wid))
                    run('/usr/bin/xdotool','mousemove','--window',str(wid),str(pos[0]),str(pos[1]),'click','1')
                print('NATIVE_VISIBLE_CONTROL',repr(title),repr(label),'clicked' if press else 'observed',flush=True)
                return
            previous=wid
        else:previous=None;wid=None
        time.sleep(.2)
    if wid:
        known=("Welcome to Branespace","Set up Branespace","Open Branespace","Stop Branespace","Choose instance","Check for updates","Branespace is ready","Keep the instance","Repair","storage","installation","OK","Cancel")
        captured=words(wid)
        print("NATIVE_FAILURE_VISIBLE_MARKERS",[item for item in known if target(captured,item)],"word_count",len(captured),flush=True)
    else:
        print("NATIVE_EXPECTED_WINDOW_ABSENT",repr(title),flush=True)
    raise RuntimeError("Missing visible native control " + repr(label) + " in " + repr(title))

def dismiss_main():
    wid=window("Branespace")
    if not wid:raise RuntimeError("Active native owner window missing")
    run("/usr/bin/xdotool","windowactivate","--sync",str(wid))
    run("/usr/bin/xdotool","key","alt+F4")
    deadline=time.monotonic()+35
    while time.monotonic()<deadline:
        if not windows("Branespace"):return
        time.sleep(.15)
    raise RuntimeError("The settled package window did not close")
