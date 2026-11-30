"""Labeled recovery through the installed public commands, restricted to this synthetic login."""
import json,os,pathlib,subprocess
import process_observer

home=pathlib.Path.home()/'.branespace'

def argv(action):
    assert os.geteuid()!=0 and pathlib.Path.home().name=='braneqa'
    return ['/usr/bin/branespace','shell','desktop',action,'--resources','/opt/branespace','--home',str(home)]

def running_open():
    for entry in pathlib.Path('/proc').glob('[0-9]*'):
        try:
            if entry.stat().st_uid==os.getuid() and pathlib.Path(os.readlink(entry/'exe'))==process_observer.INSTALLED and process_observer.role((entry/'cmdline').read_bytes().split(b'\0'))=='desktop-open':return True
        except OSError:continue
    return False

def state(action='status',timeout=25):
    proc=subprocess.run(argv(action),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=timeout)
    try:
        obj=json.loads(proc.stdout);state=obj.get('state','')
        if state not in ('foreground','running','prepared','stopped','setup_required','needs_attention'):state='unclassified'
    except (TypeError,ValueError):state='unreported'
    print('PUBLIC_DESKTOP_CLI',action,'exit',proc.returncode,'state',state,flush=True)
    return proc.returncode,state

def invoke_open(reason):
    if running_open():raise RuntimeError('A packaged open process already exists')
    proc=subprocess.Popen(argv('open'),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    print('PUBLIC_INSTALLED_OPEN_USED',reason,flush=True);return proc

def prepared_and_settled():
    if running_open():return False
    try:return state()==(0,'prepared')
    except subprocess.TimeoutExpired:return False
