"""Drive literal visible Tk controls on the ordinary user's real X11 desktop."""
import csv, io, os, pathlib, re, subprocess, tempfile, time
import pointer_target
import guest_tablet
# Tk uses X11, including through the real GNOME Wayland session's XWayland
# server. Select that display only for this process's inspection of Tk windows.
_old_backend = os.environ.get("GDK_BACKEND")
os.environ["GDK_BACKEND"] = "x11"
import gi
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11
_display = Gdk.Display.get_default()
if _old_backend is None:
    os.environ.pop("GDK_BACKEND")
else:
    os.environ["GDK_BACKEND"] = _old_backend
from tk_geometry import InstalledGeometry
_geometry=InstalledGeometry()
gestures=0
gesture_labels=[]
_tablet_observed=set()
_focus_attempts={}
_physical_states=set()
_unreached=set()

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
    if not isinstance(_display, GdkX11.X11Display):
        raise RuntimeError("The X11 display carrying the installed Tk window is unavailable")
    win=GdkX11.X11Window.foreign_new_for_display(_display,wid)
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

def submit_normal_control(wid,title,label,point):
    if guest_tablet.available():
        if submit_tablet_control(wid,title,label,point):return True
        # The guest releases or cancels an unarmed physical press before this
        # point. The normal XWayland path independently requires the named,
        # mapped and enabled Tk widget to receive a real focused key/press.
        if (title,label) in gesture_labels:return False
        import active_seat
        active_seat.ensure()
    # The window manager and Tk must agree on the real user's focused control
    # before any activating key is sent. Tab only moves the visible focus.
    if try_focus(wid):
        for _ in range(20):
            state=_geometry.button_state(title,label,point)
            if not state or not state[0] or not try_focus(wid):break
            if state[1]:
                again=_geometry.button_state(title,label,point)
                if not again or not (again[0] and again[1]):break
                mark_gesture(title,label)
                run('/usr/bin/xdotool','key','space',timeout=2)
                print('PHYSICAL_XTEST_TK_FOCUSED_SPACE',repr(label),flush=True)
                return True
            run('/usr/bin/xdotool','key','Tab',timeout=2)
            time.sleep(.10)
    # If keyboard focus was unattainable, no activation has been sent. A
    # physical release is submitted only after the actual ttk button reports
    # its real pressed state. Move off-control before releasing an unarmed press.
    if not pointer_reaches(wid,point):return False
    state=_geometry.button_state(title,label,point)
    if not state or not state[0] or not state[2] or state[3] is None:return False
    run('/usr/bin/xdotool','mousedown','1',timeout=2)
    armed=False
    try:
        until=time.monotonic()+1.8
        while time.monotonic()<until:
            state=_geometry.button_state(title,label,point)
            if state and state[0] and state[2] and state[3] and wid in pointer_target.current():
                armed=True;mark_gesture(title,label);break
            time.sleep(.04)
    finally:
        if not armed:
            run('/usr/bin/xdotool','mousemove','0','0',timeout=2)
        run('/usr/bin/xdotool','mouseup','1',timeout=2)
    if not armed:return False
    print('PHYSICAL_XTEST_TK_PRESSED_RELEASE',repr(label),flush=True)
    return True

def submit_tablet_control(wid,title,label,point):
    if not guest_tablet.available() or (title,label) not in guest_tablet.LABELS:return False
    state=_geometry.button_state(title,label,point)
    if not state or not state[0]:return False
    if (title,label)!=('Branespace','Set up Branespace') and submit_focused_key(wid,title,label,point):return True
    physical=_geometry.pointer_state(title,label,point)
    if label not in _unreached:
        print('NATIVE_SEAT_POINTER',repr(label),'button',state,'target',point,'physical',physical,
              'in-client-chain',wid in pointer_target.current(),flush=True)
        _unreached.add(label)
    if state[3] is None:return False
    requested=point
    observation=None
    for _ in range(3):
        guest_tablet.send(title,label,"move",requested)
        observation=_geometry.pointer_state(title,label,point)
        if not observation:return False
        x,y,under,focused=observation
        if under and wid in pointer_target.current():break
        if abs(x-point[0])+abs(y-point[1])>250 or (x,y)==point:
            if (label,'offset') not in _unreached:
                _unreached.add((label,'offset'))
                print('NATIVE_INPUT_POINTER_OFFSET',repr(label),'requested',requested,'observed',observation,
                      'in-client-chain',wid in pointer_target.current(),flush=True)
            return False
        requested=(requested[0]+point[0]-x,requested[1]+point[1]-y)
    else:return False
    if label not in _tablet_observed:
        _tablet_observed.add(label)
        print('NATIVE_HID_TARGET',repr(label),'tk-target',point,'physical',observation[:2],
              'object-under-pointer',observation[2],'window-focused',observation[3],flush=True)
    state=_geometry.button_state(title,label,point)
    if not state or not state[0] or not state[2]:return False
    guest_tablet.send(title,label,"down",requested)
    armed=False
    try:
        until=time.monotonic()+1.5
        while time.monotonic()<until:
            state=_geometry.button_state(title,label,point)
            if state and state[0] and state[2] and state[3] and wid in pointer_target.current():
                armed=True;mark_gesture(title,label);break
            time.sleep(.04)
    finally:
        guest_tablet.send(title,label,"up" if armed else "cancel",requested)
    if armed:print('VIRTUAL_USB_TK_PRESSED_RELEASE',repr(label),flush=True)
    return armed

def submit_focused_key(wid,title,label,point):
    pair=(title,label)
    def foreground():
        physical=_geometry.pointer_state(title,label,point)
        try:active=int(run('/usr/bin/xdotool','getactivewindow',timeout=.8).strip())==wid
        except (ValueError,subprocess.CalledProcessError,subprocess.TimeoutExpired):active=False
        observed=(label,bool(physical),bool(physical and physical[3]),active)
        if observed not in _physical_states:
            _physical_states.add(observed)
            print('NATIVE_VERIFIED_WINDOW',repr(label),'geometry',observed[1],'tk-focus',observed[2],'wm-focus',active,flush=True)
        return bool(physical and physical[3] and active)
    guest_tablet.send(title,label,'move',point)
    if not foreground():
        try_focus(wid)
    if not foreground() and _focus_attempts.get(pair,0)<5:
        _focus_attempts[pair]=_focus_attempts.get(pair,0)+1
        guest_tablet.send(title,label,'nextwindow',point)
        time.sleep(.25)
    if not foreground():return False
    for _ in range(14):
        state=_geometry.button_state(title,label,point)
        if not state or not state[0] or not foreground():return False
        if state[1]:
            final=_geometry.button_state(title,label,point)
            if not final or not final[0] or not final[1] or not foreground():return False
            mark_gesture(title,label)
            guest_tablet.send(title,label,'activate',point)
            print('VIRTUAL_USB_TK_FOCUSED_SPACE',repr(label),flush=True)
            return True
        guest_tablet.send(title,label,'tab',point)
        time.sleep(.10)
    return False

def mark_gesture(title,label):
    global gestures
    gestures+=1;gesture_labels.append((title,label))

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
                    if method!='Tk geometry' or point is None or not submit_normal_control(wid,title,label,point):
                        time.sleep(.15);continue
                print('NATIVE_VISIBLE_CONTROL',repr(title),repr(label),'activated' if press else 'observed',method,flush=True)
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
