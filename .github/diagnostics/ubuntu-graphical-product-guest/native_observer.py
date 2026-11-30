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
        q=json.loads(s);facts['desktop_status_exit']=rc;facts['desktop_status']={k:v for k,v in q.items() if k in ('state','reason') and isinstance(v,str) and re.fullmatch('[a-z_]*',v)}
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
    # The untouched graphical launch already supplied its result. For a failed
    # post-create handoff observe only a fresh opening of the created instance.
    # Never repeat a database create and never attach to a surviving open child.
    import tempfile
    home=HOME_DIR/'.branespace'
    if not (home/'data/branespace.sqlite3').is_file():return
    for p in pathlib.Path('/proc').glob('[0-9]*'):
        try:
            if p.stat().st_uid==os.getuid() and pathlib.Path(os.readlink(p/'exe'))==PYTHON:
                args=(p/'cmdline').read_bytes().split(b'\0')
                if any(args[i:i+3]==[b'shell',b'desktop',b'open'] for i in range(len(args)-2)):
                    print('CONFIGURED_HOME_TRACE_SKIPPED active_native_open',flush=True);return
        except OSError:pass
    with tempfile.TemporaryDirectory(prefix='.brane-qa-trace-',dir=HOME_DIR) as root:
        log=pathlib.Path(root)/'frames';conf=native_env()
        # The previous bug has a bounded vendor registry. Reuse only measured,
        # immutable, root-owned registry roots from the genuine corrected app.
        conf['XDG_DATA_DIRS']='/usr/local/share:/usr/share:/var/lib/snapd/desktop'
        cmd=[str(PYTHON),'-I','-B','/mnt/braneq/native_observer.py','trace',str(log),str(home)]
        proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=conf,start_new_session=True)
        try:proc.wait(115)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid,signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):proc.wait(8)
        info={}
        if proc.poll() is not None:
            try:
                reply=json.loads(proc.stdout.read(4096));info={k:v for k,v in reply.items() if k in ('state','reason') and isinstance(v,str) and re.fullmatch('[a-z_]*',v)}
            except (ValueError,OSError):pass
        print('CONFIGURED_HOME_OBSERVER_RESULT',proc.poll(),info,flush=True)
        if log.is_file():
            for line in log.read_text().splitlines()[-90:]:print('CONFIGURED_HOME_SOURCE_FACT',line,flush=True)

def traced_main():
    import runpy
    result=pathlib.Path(sys.argv[2]);home=sys.argv[3];seen=set();started=time.monotonic()
    def record(item):
        if item in seen or len(seen)>=160:return
        seen.add(item)
        with result.open('a') as f:f.write(json.dumps([round(time.monotonic()-started,2),*item])+'\n')
    actions={'start_web_shell','launch_web_shell','_spawn_core','_spawn_shell','_start_shell_proxy','_probe_shell','_open_browser_url','receive_core_ready_v2_frame','_receive_frame_and_close','_shutdown_children','_open_trusted_launch','_core_child_main','open_running','run_storage_setup_server'}
    def trace(frame,event,arg):
        name=frame.f_globals.get('__name__','');fn=frame.f_code.co_name
        allowed=(name.startswith(('branespace.app.runtime.web_shell','branespace.app.runtime.desktop.application','branespace.app.cli.commands.desktop.application','branespace.bootstrap.home','branespace.app.runtime.storage_setup','branespace.app.server.application.storage_setup')) or name=='webbrowser')
        if not allowed:return None
        frame.f_trace_lines=False
        desc='.'.join(name.split('.')[-4:]); item=None
        if event=='exception':
            kind,exc,_=arg; typ=kind.__name__
            if typ not in {'StopIteration','GeneratorExit','FileNotFoundError','BlockingIOError','KeyError','AttributeError','ImportError'}:
                text=exc.args[0] if exc.args and type(exc.args[0]) is str else ''
                # Only literal repository text from the exact throwing code is eligible.
                stable=text if text in frame.f_code.co_consts and re.fullmatch('[A-Za-z][A-Za-z0-9 ._/-]{0,120}',text) else ''
                item=(desc,fn,frame.f_lineno,typ,stable,getattr(exc,'errno',None))
        elif event in ('call','return') and (fn in actions or (name=='webbrowser' and fn in ('get','open'))):item=(desc,fn,event)
        if item is not None:record(item)
        if event=='call' and fn=='_shutdown_children':
            for child in frame.f_locals.get('children',[]):
                if child.role not in ('Core','Shell'):continue
                for stream in ('output','errors'):
                    blob=getattr(child,stream).private_tail()
                    # Extract only source filenames/line numbers/function names and
                    # exception *classes*. Never externalize child stream bytes.
                    sql=[]
                    for f,line,func in re.findall(rb'/branespace/([A-Za-z0-9_/]+\.py)\", line (\d+), in ([a-zA-Z_][a-zA-Z0-9_]+)',blob):sql.append((f.decode(),int(line),func.decode()))
                    classes=tuple(sorted({v.decode() for v in re.findall(rb'(?m)^(?:[a-zA-Z0-9_.]+\.)?([A-Z][A-Za-z0-9]*(?:Error|Exception)):',blob)}))
                    record(('child',child.role,stream,'exit',child.process.poll(),'bytes',len(blob),'frames',tuple(sql[-8:]),'classes',classes))
        return trace
    sys.argv=['branespace','shell','desktop','open','--resources',str(RESOURCES),'--home',home]
    sys.settrace(trace);runpy.run_module('branespace',run_name='__main__')
if __name__=='__main__' and len(sys.argv)==4 and sys.argv[1]=='trace':traced_main()
