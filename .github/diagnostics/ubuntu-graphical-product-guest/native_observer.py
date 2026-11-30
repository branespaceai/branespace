"""Scoped diagnostics for the real, installed desktop. Never print a product URL."""
import contextlib, http.server, json, os, pathlib, re, shutil, signal, subprocess, sys, threading, time
HOME_DIR=pathlib.Path.home()
RESOURCES=pathlib.Path('/opt/branespace')
PYTHON=RESOURCES/'runtime/bin/python3.14'
SESSION_KEYS='DISPLAY WAYLAND_DISPLAY XAUTHORITY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS XDG_CURRENT_DESKTOP XDG_SESSION_TYPE DESKTOP_SESSION XDG_CONFIG_HOME XDG_DATA_HOME LANG LANGUAGE LC_ALL LC_CTYPE'.split()

def native_env():
    result={k:os.environ[k] for k in SESSION_KEYS if k in os.environ}
    result.update(HOME=str(HOME_DIR),PATH='/usr/bin:/bin:/usr/sbin:/sbin');return result

def output(cmd,env,timeout=8):
    try:
        p=subprocess.run(cmd,capture_output=True,env=env,timeout=timeout,text=True);return p.returncode,p.stdout
    except (OSError,subprocess.TimeoutExpired) as exc:return -1,type(exc).__name__

def browser_routes():
    seen={}
    class Mark(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            if self.path in ('/login','/native','/data-dirs'):seen[self.path]=True
            body=b'<title>Ubuntu route probe</title>Ubuntu route probe';self.send_response(200);self.send_header('Content-Type','text/html');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    env=native_env();dirs=os.environ.get('XDG_DATA_DIRS','');full=dict(os.environ)
    with http.server.ThreadingHTTPServer(('127.0.0.1',0),Mark) as srv:
        thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
        for name,trial in [('login',full),('native',env),('data-dirs',{**env,'XDG_DATA_DIRS':dirs})]:
            state={'snap_desktop_dir_listed':'/var/lib/snapd/desktop' in trial.get('XDG_DATA_DIRS','').split(':')}
            for label,cmd in [('default',['/usr/bin/xdg-settings','get','default-web-browser']),('xdg-http',['/usr/bin/xdg-mime','query','default','x-scheme-handler/http']),('gio-http',['/usr/bin/gio','mime','x-scheme-handler/http'])]:
                rc,s=output(cmd,trial);state[label]=[rc,sorted(set(re.findall(r'[A-Za-z0-9_.-]+\.desktop',s)))[:8]]
            rc,s=output(['/usr/bin/python3','-I','-B','-c',"from gi.repository import Gio; item=Gio.AppInfo.get_default_for_uri_scheme('http');print(item.get_id() if item else 'none')"],trial);state['gio-selected']=[rc,s.strip() if re.fullmatch(r'[a-zA-Z0-9_.-]+',s.strip()) else 'unreported']
            url='http://127.0.0.1:'+str(srv.server_port)+'/'+name
            rc,s=output([str(PYTHON),'-I','-B','-c',"import json,sys,webbrowser; b=webbrowser.get();print(json.dumps([type(b).__name__,b.name,b.open(sys.argv[1],new=2,autoraise=True)]))",url],trial)
            try:
                typename,app,accepted=json.loads(s);state['python']=[rc,typename,pathlib.Path(app).name,accepted]
            except Exception:state['python']=[rc,'unreported']
            end=time.monotonic()+7
            while '/'+name not in seen and time.monotonic()<end:time.sleep(.1)
            state['local_request_seen']=bool(seen.get('/'+name));print('DEFAULT_BROWSER_ROUTE',name,json.dumps(state,sort_keys=True),flush=True)
        srv.shutdown()

def snapshot(stage):
    from native_controls import window,words,target
    facts={}
    try:
        wid=window('Branespace'); facts['managed_tk']=bool(wid)
        if wid:
            captures=words(wid)
            package_text=json.loads((RESOURCES/'desktop/desktop_text.json').read_text())
            states=[(k,v[0]) for k,v in package_text['states'].items()]+[('needs_attention','Branespace needs attention')]
            facts['visible_states']=[key for key,label in states if target(captures,label)]
        facts['could_not_open']=bool(window('Branespace could not open'))
    except Exception as exc:facts['x_probe']=type(exc).__name__
    native=RESOURCES/'bin/branespace'
    rc,s=output([str(native),'shell','desktop','status','--resources',str(RESOURCES),'--home',str(HOME_DIR/'.branespace')],native_env(),12)
    try:
        q=json.loads(s);facts['desktop_status']={k:v for k,v in q.items() if k in ('state','reason') and isinstance(v,str) and re.fullmatch('[a-z_]*',v)}
    except ValueError:facts['desktop_status']={'code':rc}
    facts['home_exists']=(HOME_DIR/'.branespace').is_dir();facts['database_exists']=(HOME_DIR/'.branespace/data/branespace.sqlite3').is_file()
    signals=[]
    for path in pathlib.Path('/proc').glob('[0-9]*'):
        try:
            if path.stat().st_uid!=os.getuid() or pathlib.Path(os.readlink(path/'exe'))!=PYTHON:continue
            args=(path/'cmdline').read_bytes().split(b'\0')
            if b'desktop' in args:
                i=args.index(b'desktop');kind=args[i+1].decode();signals.append(kind if kind in ('open','status','verify','stop','pair','storage-review') else 'other')
            elif str(RESOURCES/'desktop/desktop_ui.py').encode() in args:signals.append('native-ui')
            else:signals.append('other-runtime')
        except (OSError,IndexError,UnicodeError):continue
    facts['installed_process_types']=sorted(signals);print('NATIVE_FIRST_RUN_FACTS',stage,json.dumps(facts,sort_keys=True),flush=True)

def trace_disposable_open():
    # A separate new instance for a code-path diagnosis, never used to mark the real GUI passing.
    import tempfile
    with tempfile.TemporaryDirectory(prefix='.brane-qa-trace-',dir=HOME_DIR) as root:
        log=pathlib.Path(root)/'frames';fresh=pathlib.Path(root)/'instance'
        conf=native_env(); cmd=[str(PYTHON),'-I','-B','/mnt/braneq/native_observer.py','trace',str(log),str(fresh)]
        p=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=conf,start_new_session=True)
        try:p.wait(24)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):p.wait(4)
        print('INDEPENDENT_OPEN_SOURCE_FACTS',p.poll(),log.read_text().splitlines()[-30:] if log.is_file() else [],flush=True)

def traced_main():
    import runpy
    result=pathlib.Path(sys.argv[2]);home=sys.argv[3];seen=set()
    def trace(frame,event,arg):
        name=frame.f_globals.get('__name__','');filename=frame.f_code.co_filename
        if not (name.startswith('branespace.app.runtime.') or name.startswith('branespace.app.cli.commands.') or name in ('webbrowser','__main__')):return None
        record=None
        if event=='exception':
            typ,typeval,_=arg
            if typ.__name__ in {'DesktopServiceError','WebShellLaunchError','WebShellReleaseVerificationError','ReleaseValidationError','StorageSetupError','OSError','PermissionError','TimeoutError','WebShellRuntimeAlreadyActiveError','RuntimeError'}:
                record=('.'.join(name.split('.')[-4:]),frame.f_code.co_name,frame.f_lineno,typ.__name__,getattr(typeval,'errno',None))
        elif event=='call' and frame.f_code.co_name in {'_open_browser_url','start_web_shell','launch_web_shell','_open_trusted_launch','open_running','_launch_storage_setup','get','open'}:
            record=('.'.join(name.split('.')[-4:]),frame.f_code.co_name,'call')
        if record is not None and record not in seen and len(seen)<120:
            seen.add(record)
            with result.open('a') as f:f.write(json.dumps(record)+'\n')
        return trace
    sys.argv=['branespace','shell','desktop','open','--resources',str(RESOURCES),'--home',home];sys.settrace(trace);runpy.run_module('branespace',run_name='__main__')
if __name__=='__main__' and len(sys.argv)==4 and sys.argv[1]=='trace':traced_main()
