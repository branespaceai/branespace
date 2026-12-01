"""Drive the installed Ubuntu app through its own Tk, GIO, browser, and one binding."""
import contextlib
import hashlib
import json
import os
import pathlib
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import HTTPError,URLError
from urllib.request import Request,urlopen
from urllib.parse import urlsplit
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
from native_controls import wait_control,dismiss_main,window
import native_observer,native_controls,installed_cli_probe
import process_observer
home=pathlib.Path.home()
assert os.getuid()>0 and os.environ.get("XDG_SESSION_TYPE") in {"x11", "wayland"}
session=None
owned=[]
base='http://127.0.0.1:4448'
def request(method,path,obj=None,timeout=5):
    req=Request(base+path,method=method,headers={'Content-Type':'application/json'},data=json.dumps(obj).encode() if obj is not None else None)
    try:
        with urlopen(req,timeout=timeout) as response:return json.load(response)['value']
    except HTTPError as error:
        try:code=json.load(error).get('value',{}).get('error')
        except Exception:code='undecoded'
        # A WebDriver error may carry secret fragments or arguments. Return only its fixed class.
        raise RuntimeError(("WebDriver",error.code,code)) from None
def control(method,suffix,data=None,timeout=5):
    return request(method,'/session/'+session+suffix,data,timeout)
def expose_desktop():
    import guest_tablet
    if guest_tablet.available():
        import active_seat
        active_seat.ensure()
        handles=control('GET','/window/handles')
        # Firefox may have opened a second top-level window for the paired Shell.
        # Minimize each window owned by this one test WebDriver session.
        for handle in handles:
            control('POST','/window',{'handle':handle},timeout=7)
            control('POST','/window/minimize',{},timeout=7)
        print('NATIVE_DESKTOP_BROWSER_CONTEXTS_MINIMIZED',len(handles),flush=True)
def evaluate(script,*args):
    return control('POST','/execute/sync',{'script':script,'args':list(args)})
def open_process(argv):
    p=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    owned.append(p);return p
def firefox_listener():
    # geckodriver's own status can be ready before a cold Snap Firefox has a
    # Marionette socket. Observe the actual loopback listener without claiming
    # its connection or sending a second WebDriver session request.
    for path in (pathlib.Path('/proc/self/net/tcp'),pathlib.Path('/proc/self/net/tcp6')):
        if not path.is_file():continue
        for line in path.read_text().splitlines()[1:]:
            fields=line.split()
            addr,port=fields[1].split(':')
            if (fields[3]=='0A' and int(fields[7])==os.getuid() and int(port,16)==2828
                    and addr in {'0100007F','00000000000000000000000001000000','0000000000000000FFFF00000100007F'}):
                return True
    return False
def wait_for(predicate,label,timeout=42):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        try:
            value=predicate()
            if value:return value
        except (RuntimeError,HTTPError,URLError,TimeoutError):pass
        time.sleep(.25)
    raise RuntimeError("Missing expected UI state: "+label)
def across(predicate):
    for h in control('GET','/window/handles'):
        control('POST','/window',{'handle':h})
        if evaluate("return /^https?:$/.test(location.protocol) && ['127.0.0.1','localhost','[::1]'].includes(location.hostname)") and predicate():
            return True
    return False
def body_contains(text):
    return evaluate("return document.body?.innerText.includes(arguments[0])===true",text)
def button(label):
    return evaluate("return [...document.querySelectorAll('button')].find(b=>b.offsetWidth>0&&!b.disabled&&(b.innerText.trim()===arguments[0]||b.getAttribute('aria-label')===arguments[0]))||null",label)
def click(el):
    ref=el['element-6066-11e4-a52e-4f735466cecf'];control('POST','/element/'+ref+'/click',{})
def press(el, key):
    ref=el['element-6066-11e4-a52e-4f735466cecf'];control('POST','/element/'+ref+'/value',{'text':key})
def public_click(label):
    click(wait_for(lambda:button(label),'enabled button '+label))
    print("SHELL_USER_BUTTON_CLICKED",label,flush=True)
def public_binding():
    data_home=home/'.branespace'
    canonical_db=data_home/'data/branespace.sqlite3'
    candidates=[canonical_db] if canonical_db.is_file() and not canonical_db.is_symlink() else []
    for f in candidates:
        with contextlib.closing(sqlite3.connect(f.absolute().as_uri()+'?mode=ro',uri=True,timeout=2)) as con:
            exists=con.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='local_shell_browser_bindings'").fetchone()
            if not exists:continue
            # These are the public registration and immutable event identities, never credential bytes.
            rows=con.execute("SELECT installation_id,binding_id,registered_event_id,lifecycle_state FROM local_shell_browser_bindings ORDER BY binding_id").fetchall()
            count=con.execute("SELECT count(*) FROM events WHERE event_type=?",("kernel.local_shell_browser_binding.registered.v1",)).fetchone()[0]
            assert len(rows)==1 and count==1 and rows[0][-1]=='active',(len(rows),count)
            assert con.execute('SELECT COUNT(*) FROM events WHERE id=? AND event_type=?',(rows[0][2], 'kernel.local_shell_browser_binding.registered.v1')).fetchone()[0]==1
            return len(rows),count,hashlib.sha256(json.dumps(rows).encode()).hexdigest()
    raise RuntimeError("Binding database not found under the fresh instance")
def status():
    obj=control('POST','/execute/async',{'script':"""const done=arguments[arguments.length-1];fetch('/api/v1/status',{credentials:'same-origin'}).then(async r=>{const j=await r.json();done({code:r.status,healthy:j.healthy,checks:(j.checks||[]).length})}).catch(()=>done({code:0}));""",'args':[]},timeout=20)
    assert obj.get('code')==200 and obj.get('healthy') is True,obj
    print("NORMAL_AUTHORIZED_SHELL_STATUS",json.dumps(obj),flush=True)
def live_public_origin(origin):
    try:
        with urlopen(origin+'/api/v1/status',timeout=4) as rp:
            data=json.loads(rp.read(256*1024))
            if rp.status==200 and data.get('healthy') is True:return len(data.get('checks',[]))
    except (OSError,ValueError):pass
    return False

def menu_item(label):
    return evaluate("""return [...document.querySelectorAll('[role^="menuitem"]')].find(e=>e.offsetWidth>0&&(e.innerText.trim()===arguments[0]||(e.hasAttribute('aria-haspopup')&&e.firstElementChild?.textContent===arguments[0])))||null;""",label)
def open_submenu(label):
    trigger=wait_for(lambda:evaluate("return document.querySelector('.system-menu__trigger')"),"system menu")
    if not evaluate("return document.querySelector('.system-menu__trigger')?.getAttribute('aria-expanded')==='true'"):
        wait_for(lambda:evaluate("const t=document.querySelector('.system-menu__trigger'),r=t?.getBoundingClientRect();return !!r&&t.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))"),'unobstructed menu trigger',12)
        click(trigger)
    press(wait_for(lambda:menu_item(label),label+' submenu'),'\ue014')
def choose_theme():
    open_submenu('Themes')
    press(wait_for(lambda:menu_item('Pearl'),'Pearl theme'),'\ue007')
    wait_for(lambda:evaluate("return document.documentElement.dataset.skin==='pearl'"),"selected Pearl theme")
    print("PERSISTED_BROWSER_CHOICE Pearl",flush=True)
def launch():
    desktop=pathlib.Path('/usr/share/applications/branespace.desktop')
    assert desktop.is_file() and desktop.stat().st_uid==0
    launched=subprocess.run(['/usr/bin/gio','launch',str(desktop)],check=True,timeout=7,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    print('GIO_DESKTOP_LAUNCH_EXIT',launched.returncode,flush=True)
def confirm_active(tab='paired shell',observe_error=True,timeout=125):
    # The shell exposes the authority state in its real DOM, independently of optional first-run dialogs.
    def paired():
        if observe_error and window('Branespace could not open'):raise ValueError('Installed native application reports that it could not open')
        return across(lambda:evaluate("return [...document.querySelectorAll('.workspace-runtime span')].some(x=>x.textContent==='Command authority active')"))
    wait_for(paired,tab,timeout)
    print("NORMAL_SHELL_AUTHORITY_ACTIVE",flush=True);status()
def optional_browser_controls():
    # Registry data settles after pairing. Its actual visible, enabled action is
    # a stronger public signal than sampling a modal attribute immediately.
    def registry_action():
        return button("Continue with local plugin sources only") if body_contains("Choose your workspace") else None
    try:
        action=wait_for(registry_action,'fresh normal onboarding registry action',22)
        print('NORMAL_SHELL_ONBOARDING_WIZARD_PRESENT True',flush=True)
    except RuntimeError:
        obstructed=evaluate("return [...document.querySelectorAll('[role=dialog],[role=alertdialog]')].some(e=>e.getBoundingClientRect().width>0)")
        if obstructed:raise
        open_submenu('Settings')
        press(wait_for(lambda:menu_item('Onboarding Wizard'),'Onboarding Wizard menu item'),'\ue007')
        action=wait_for(registry_action,'opened onboarding registry action')
        print('ONBOARDING_OPENED_VIA_SETTINGS',flush=True)
    click(action); print('SHELL_USER_BUTTON_CLICKED Continue with local plugin sources only',flush=True)
    def inference_visible():
        return evaluate("return [...document.querySelectorAll('[aria-labelledby=onboarding-step-inference]')].some(e=>!e.hidden && e.getBoundingClientRect().width>0)")
    # Some releases advance from this explicit local action, others display Next.
    phase=wait_for(lambda:'inference' if inference_visible() else button('Next: Inference'),'local-source action settled')
    if isinstance(phase,dict):click(phase)
    wait_for(inference_visible,'local-source selection reached inference')
    print('LOCAL_PLUGIN_SOURCE_SELECTION_CONFIRMED',flush=True)
    close=wait_for(lambda:evaluate("let step=document.querySelector('[aria-labelledby=onboarding-step-inference]');return step?.closest('[role=dialog]')?.querySelector('button[aria-label=Close]')||null"),'onboarding close control')
    click(close)
    confirm=wait_for(lambda:button('Close setup'),'explicit close confirmation')
    click(confirm)
    wait_for(lambda:not inference_visible() and not button('Close setup'),'closed optional onboarding')
    choose_theme()
    control('POST','/refresh',{})
    wait_for(lambda:evaluate("return document.documentElement.dataset.skin==='pearl'"),'optional appearance persisted across a browser refresh')
    print('OPTIONAL_APPEARANCE_RELOAD_VERIFIED',flush=True)

end_observation=process_observer.start()
try:
    test_home=home/'.branespace'
    assert not test_home.exists(),"Requires an unused personal product home"
    firefox='/snap/bin/firefox'
    gecko=next(str(x) for x in (pathlib.Path('/snap/bin/geckodriver'),pathlib.Path('/snap/bin/firefox.geckodriver')) if x.exists())
    firefox_process=open_process([firefox,'--marionette','about:blank'])
    started=time.monotonic()
    try:
        wait_for(firefox_listener,'the stock ordinary Firefox loopback Marionette listener',100)
    except RuntimeError:
        print('COLD_STOCK_FIREFOX_SOCKET',False,'browser-exit',firefox_process.poll(),flush=True)
        raise
    print('COLD_STOCK_FIREFOX_SOCKET',True,'seconds',round(time.monotonic()-started,2),flush=True)
    open_process([gecko,'--connect-existing','--marionette-port','2828','--port','4448','--host','127.0.0.1'])
    wait_for(lambda:request('GET','/status')['ready'],"the ordinary desktop browser driver")
    handshake=request('POST','/session',{'capabilities':{'alwaysMatch':{'browserName':'firefox'}}},timeout=75)
    session=handshake['sessionId'];caps=handshake['capabilities']
    assert caps['moz:headless'] is False
    print("PRODUCT_ACTUAL_BROWSER",json.dumps({k:caps.get(k) for k in ('browserVersion','moz:geckodriverVersion','moz:headless')}),flush=True)
    routes={'setup':'desktop icon and Tk','stop':'Tk confirmation','reopen':'desktop icon and Tk'}
    expose_desktop()
    launch()
    try:
        wait_control('Branespace','Welcome to Branespace',timeout=58)
        wait_control('Branespace','Set up Branespace',press=True,timeout=30)
    except (RuntimeError,subprocess.SubprocessError):
        if native_controls.gestures or test_home.exists() or installed_cli_probe.running_open():raise
        native_observer.snapshot('no_initial_gesture_before_recovery')
        routes['setup']='public desktop open after zero GUI gestures'
        owned.append(installed_cli_probe.invoke_open(routes['setup']))
    wait_for(installed_cli_probe.running_open,'installed desktop-open process after genuine setup action',48)
    print('NATIVE_SETUP_COMMAND_RECEIVED',flush=True)
    wait_for(lambda:across(lambda:button('Next: Review') and body_contains('SQLite')),'default local Personal SQLite selection',135)
    assert evaluate("return /sqlite/i.test(document.querySelector('.storage-setup__databases input[type=radio]:checked')?.getAttribute('aria-label') || '')") and body_contains('Your personal Branespace')
    public_click("Next: Review")
    public_click("Create database storage")
    # The stock browser can move the selected context during the real storage
    # transition. Observe the already-created local result across its windows.
    # The preceding state-changing Create database button is pressed once.
    wait_for(lambda:across(lambda:body_contains("Personal storage is ready") and button("Open Branespace")),
             'published Personal storage and its next visible local control',105)
    print("STORAGE_PERSONAL_READY",flush=True);public_click("Open Branespace")
    try:confirm_active()
    except ValueError:
        # Preserve a genuine failed first cold handoff. A separate, explicitly
        # labeled recovery is allowed only once the first operation has ended.
        if not (test_home/'data/branespace.sqlite3').is_file() or installed_cli_probe.running_open():raise
        with contextlib.closing(sqlite3.connect((test_home/'data/branespace.sqlite3').absolute().as_uri()+'?mode=ro',uri=True,timeout=2)) as conn:
            has_table=conn.execute("SELECT COUNT(*) FROM sqlite_schema WHERE type='table' AND name='local_shell_browser_bindings'").fetchone()[0]
            if has_table and conn.execute('SELECT COUNT(*) FROM local_shell_browser_bindings').fetchone()[0]:raise
            has_events=conn.execute("SELECT COUNT(*) FROM sqlite_schema WHERE type='table' AND name='events'").fetchone()[0]
            if has_events and conn.execute('SELECT COUNT(*) FROM events WHERE event_type=?',('kernel.local_shell_browser_binding.registered.v1',)).fetchone()[0]:raise
        native_observer.snapshot('confirmed_failed_first_handoff_before_recovery')
        routes['setup']='recovered after first native cold handoff exited'
        owned.append(installed_cli_probe.invoke_open(routes['setup']))
        confirm_active('same configured home after intentional recovery',False)
    native_observer.snapshot('first_pair_established')
    # Read-only WebDriver requests can race the real page/desktop transition.
    # Bound retries to observing the local page, after the completed action.
    public_origin=wait_for(lambda:evaluate("return /^https?:$/.test(location.protocol) && ['127.0.0.1','localhost','[::1]'].includes(location.hostname) ? location.origin : ''"),'paired local origin readback',32)
    assert public_origin.startswith(("http://127.0.0.1:","http://localhost:","http://[::1]:"))
    first=public_binding()
    db_path=test_home/'data/branespace.sqlite3'
    volume_identity=(db_path.stat().st_dev,db_path.stat().st_ino)
    print("BROWSER_BINDING_BEFORE_REOPEN count=%d registered_events=%d identity=%s"%first,flush=True)
    expose_desktop()
    n_before=native_controls.gestures
    try:
        wait_control('Branespace','Stop Branespace',press=True,timeout=32)
        wait_control('Stop Branespace?','OK',press=True,timeout=32)
    except (RuntimeError,subprocess.SubprocessError):
        # Tk's initial Stop button only opens a confirmation. It can dispatch
        # shutdown only after that confirmation. Preserve an unknown dispatch.
        if ('Stop Branespace?','OK') in native_controls.gesture_labels[n_before:]:raise
        modal=window('Stop Branespace?')
        if modal:
            subprocess.run(['/usr/bin/wmctrl','-ic',hex(modal)],check=True,timeout=3)
            wait_for(lambda:not native_controls.windows('Stop Branespace?'),'canceled unsubmitted native confirmation',12)
        if not installed_cli_probe.running_open() or installed_cli_probe.state() not in ((0,'foreground'),(0,'running')):raise
        routes['stop']='public desktop stop after zero submitted native confirmations'
        if installed_cli_probe.state('stop',60)!=(0,'stopped'):raise RuntimeError('Public desktop stop did not settle')
    endpoint=urlsplit(public_origin)
    def core_stopped():
        try:
            with socket.create_connection((endpoint.hostname,endpoint.port),timeout=.6):return False
        except ConnectionRefusedError:return True
        except TimeoutError:return False
    wait_for(core_stopped,"closed first Shell listener",80)
    print("INSTALLED_CORE_STOP_CONFIRMED",flush=True)
    control("POST","/window/new",{"type":"tab"})
    for handle in control("GET","/window/handles"):
        control("POST","/window",{"handle":handle})
        try:belongs=evaluate("return location.origin===arguments[0]",public_origin)
        except Exception:belongs=False
        if belongs:control("DELETE","/window")
    wait_for(installed_cli_probe.prepared_and_settled,'original foreground exited and packaged status prepared',105)
    native_observer.snapshot('stopped_first_shell')
    expose_desktop()
    n_before=native_controls.gestures
    try:
        wait_control('Branespace','Open Branespace',timeout=35)
        dismiss_main()
        launch()
        wait_control('Branespace','Open Branespace',press=True,timeout=45)
    except (RuntimeError,subprocess.SubprocessError):
        if native_controls.gestures!=n_before or installed_cli_probe.running_open():raise
        routes['reopen']='public desktop open after zero reopen clicks'
        owned.append(installed_cli_probe.invoke_open(routes['reopen']))
    try:
        reopened_checks=wait_for(lambda:live_public_origin(public_origin),'reopened saved origin served healthy HTTP',30)
    except RuntimeError:
        reopened_checks=None
        print('REOPEN_PUBLIC_STATUS_NOT_OBSERVED_BEFORE_BROWSER',flush=True)
    if reopened_checks:
        reopened_record=public_binding();assert reopened_record==first and (db_path.stat().st_dev,db_path.stat().st_ino)==volume_identity
        print('REOPEN_OLD_ORIGIN_HTTP_200_BEFORE_BROWSER',reopened_checks,'SAME_SQLITE_AND_REGISTRATION',True,flush=True)
    try:confirm_active('same paired Shell after reopening',routes['reopen']=='desktop icon and Tk',70)
    except RuntimeError:
        # An independently measured healthy saved origin can be visited as an ordinary
        # user without another grant or desktop launch. Keep the missing auto-open red.
        handles=control('GET','/window/handles')
        if not (reopened_checks or live_public_origin(public_origin)) or not handles or across(lambda:evaluate('return location.origin===arguments[0]',public_origin)):raise
        print('NATIVE_AUTOMATIC_ORIGIN_MISSING_EXISTING_BROWSER_WINDOWS',len(handles),flush=True)
        fresh=control('POST','/window/new',{'type':'tab'})['handle'];control('POST','/window',{'handle':fresh})
        control('POST','/url',{'url':public_origin+'/'})
        routes['reopen']='saved public origin entered manually after absent native browser dispatch'
        confirm_active('same installed saved origin via ordinary browser navigation',False)
    assert evaluate('return location.origin === arguments[0]',public_origin)
    native_observer.snapshot('same_instance_reopened')
    after=public_binding();assert after==first and (db_path.stat().st_dev,db_path.stat().st_ino)==volume_identity
    print('SQLITE_HOME_AND_ORIGIN_REUSED True',flush=True)
    print("BROWSER_BINDING_AFTER_REOPEN count=%d registered_events=%d identity=%s"%after,flush=True)
    assert not body_contains('Create database storage')
    print('INSTALLED_SHELL_AND_BROWSER_ROUTE_VERIFIED',json.dumps(routes,sort_keys=True),flush=True)
    if routes=={'setup':'desktop icon and Tk','stop':'Tk confirmation','reopen':'desktop icon and Tk'}:
        print('INSTALLED_GRAPHICAL_SHELL_PAIRED_AND_REOPENED',flush=True)
    for label,check in [('browser APIs',lambda:__import__('browser_apis').run(control)),('appearance and local-source wizard',optional_browser_controls)]:
        try:check()
        except Exception as error:print('OPTIONAL_BROWSER_OBSERVATION',label,'incomplete',type(error).__name__,flush=True)
    if routes!={'setup':'desktop icon and Tk','stop':'Tk confirmation','reopen':'desktop icon and Tk'}:
        print('INSTALLED_CLI_SUPPORTING_CHECKS_ONLY',flush=True)
        raise SystemExit(2)
except Exception:
    with contextlib.suppress(Exception):native_observer.snapshot("failed_public_step")
    if session:
        # Only publish allowlisted UI text markers and shape counts, never URLs or credentials.
        for handle in control('GET','/window/handles'):
            try:
                control('POST','/window',{'handle':handle})
                evidence=evaluate("""const text=document.body?.innerText || ''; const labels=['Welcome to Branespace','Set up Branespace','Next: Review','Create database storage','Personal storage is ready','Open Branespace','Command authority active','Command authority unavailable','Choose your workspace','Close setup?','Inference provider','Continue with local plugin sources only','Branespace is unavailable','Finish pairing'];return {kind:location.protocol==='about:'?'internal':(['127.0.0.1','localhost','[::1]'].includes(location.hostname)?'local':'other'), markers:labels.filter(x=>text.includes(x)), controls:document.querySelectorAll('button').length, dialogs:[...document.querySelectorAll('[role=dialog],[role=alertdialog]')].filter(x=>x.getBoundingClientRect().width>0).length};""")
                print('GUI_FAILURE_SURFACE',json.dumps(evidence,sort_keys=True),flush=True)
            except Exception:pass
    raise
finally:
    end_observation()
    if session:
        with contextlib.suppress(Exception):control('DELETE','',timeout=4)
    for p in reversed(owned):
        if p.poll() is None:
            with contextlib.suppress(ProcessLookupError,subprocess.TimeoutExpired):
                os.killpg(p.pid,signal.SIGTERM);p.wait(4)
