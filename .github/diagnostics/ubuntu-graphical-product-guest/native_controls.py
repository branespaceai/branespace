"""Drive literal visible Tk controls on the ordinary user's real X11 desktop."""
import csv, io, os, pathlib, re, subprocess, tempfile, time
import pointer_target
import gi
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11
from tk_geometry import InstalledGeometry
_geometry=InstalledGeometry()
gestures=0
gesture_labels=[]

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

def try_focus(wid):
    try:
        if int(run('/usr/bin/xdotool','getactivewindow').strip())==wid:return True
        run('/usr/bin/xdotool','windowactivate',str(wid),timeout=1)
        until=time.monotonic()+.55
        while time.monotonic()<until:
            if int(run('/usr/bin/xdotool','getactivewindow',timeout=.6).strip())==wid:return True
            time.sleep(.06)
    except (subprocess.CalledProcessError,subprocess.TimeoutExpired,ValueError):pass
    return False

def client_ancestor(xid,clients):
    for _ in range(8):
        if xid in clients:return xid
        try:description=run('/usr/bin/xwininfo','-children','-id',str(xid),timeout=1)
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired):return None
        match=re.search(r'Parent window id:\s*(0x[0-9a-f]+)',description,re.I)
        if not match:return None
        xid=int(match[1],16)
    return None

def controls_for(title,label,press,clients):
    return [(owner,x,y) for xid,x,y in _geometry.controls(title,label,press)
            if (owner:=client_ancestor(xid,clients)) is not None]

def absolute_point(wid,x,y,method):
    if method=='Tk geometry':return x,y
    client=GdkX11.X11Window.foreign_new_for_display(Gdk.Display.get_default(),wid)
    if client is None:return None
    a,b=client.get_origin()[-2:];return a+x,b+y

def pointer_reaches(wid,point):
    run('/usr/bin/xdotool','mousemove',str(point[0]),str(point[1]),timeout=2)
    chain=pointer_target.current()
    if wid in chain:return True
    # The browser is a test-owned window in this brand-new desktop login. If it
    # covers the app, minimize that browser through the normal window manager.
    for xid in chain:
        try:props=run('/usr/bin/xprop','-id',str(xid),'WM_CLASS','_NET_WM_PID',timeout=1)
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired):continue
        classes=[x.casefold() for x in re.findall(r'"([^"\n]+)"',props.splitlines()[0])] if props else []
        pid=re.search(r'_NET_WM_PID\(CARDINAL\) = (\d+)',props)
        if 'firefox' in classes and pid:
            proc=pathlib.Path('/proc')/pid[1]
            try:exe=os.readlink(proc/'exe');owned=proc.stat().st_uid==os.getuid()
            except OSError:continue
            if owned and exe.startswith('/snap/firefox/') and pathlib.Path(exe).name in ('firefox','firefox-bin'):
                run('/usr/bin/xdotool','windowminimize',str(xid),timeout=2);break
    for command in (['/usr/bin/wmctrl','-ia',hex(wid)],['/usr/bin/xdotool','windowraise',str(wid)]):
        try:run(*command,timeout=1.5)
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired):pass
    time.sleep(.15)
    return wid in pointer_target.current()

def wait_control(title,label,*,press=False,timeout=65):
    global gestures
    deadline=time.monotonic()+timeout
    previous=None;wid=None
    while time.monotonic()<deadline:
        clients=windows(title);observed=[]
        # Use the actual native toolkit's read-only control geometry if the
        # ordinary isolated X server admits it. Otherwise read window pixels.
        measured=controls_for(title,label,press,clients)
        for xid,x,y in measured:
            if xid in clients:observed.append((xid,x,y,'Tk geometry'))
        if not observed:
            for candidate in clients:
                try:pos=target(words(candidate),label)
                except (subprocess.CalledProcessError,subprocess.TimeoutExpired,AttributeError):continue
                if pos:observed.append((candidate,*pos,'X11 pixels'))
        if len(observed)==1:
            wid,x,y,method=observed[0]
            if previous==(wid,method) and wid in windows(title):
                if press:
                    point=absolute_point(wid,x,y,method)
                    if point is None or not pointer_reaches(wid,point):time.sleep(.15);continue
                    if method=='Tk geometry':
                        if (wid,x,y) not in controls_for(title,label,True,windows(title)):continue
                    elif target(words(wid),label)!=(x,y):continue
                    if wid not in pointer_target.current():continue
                    gestures+=1;gesture_labels.append((title,label))
                    run('/usr/bin/xdotool','click','1')
                    print('PHYSICAL_XTEST_VERIFIED_INPUT_PATH',repr(label),flush=True)
                print('NATIVE_VISIBLE_CONTROL',repr(title),repr(label),'clicked' if press else 'observed',method,flush=True)
                return
            previous=wid,method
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
    run('/usr/bin/wmctrl','-ic',hex(wid),timeout=3)
    deadline=time.monotonic()+35
    while time.monotonic()<deadline:
        if not windows("Branespace"):return
        time.sleep(.15)
    raise RuntimeError("The settled package window did not close")
