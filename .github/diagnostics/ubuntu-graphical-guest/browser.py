"""Check the real default desktop browser and observe its live controls through WebDriver."""
import hashlib, http.server, json, os, pathlib, signal, subprocess, time, threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
home=pathlib.Path.home()
class Page(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        body=b'<!doctype html><title>Branespace native display preflight</title><main><h1>Ubuntu Desktop browser check</h1><button id="verify" onclick="this.textContent=\'Clicked in Firefox\'">Verify display</button></main>'
        self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body)
web=http.server.ThreadingHTTPServer(('127.0.0.1',0),Page)
threading.Thread(target=web.serve_forever,daemon=True).start()
url='http://127.0.0.1:'+str(web.server_port)+'/probe'
control='http://127.0.0.1:4448'
def api(method,path,data=None,timeout=3):
    req=Request(control+path,method=method,headers={'Content-Type':'application/json'},data=json.dumps(data).encode() if data is not None else None)
    try:
        with urlopen(req,timeout=timeout) as response:return json.load(response)['value']
    except HTTPError as e:raise RuntimeError(e.read(2000).decode()) from None
driver=None; browser=None; sid=None
try:
    firefox=pathlib.Path('/snap/bin/firefox')
    gecko=next(q for q in (pathlib.Path('/snap/bin/geckodriver'),pathlib.Path('/snap/bin/firefox.geckodriver')) if q.exists())
    browser=subprocess.Popen([str(firefox),'--marionette','about:blank'],stdout=(home/'brane-firefox-log').open('w'),stderr=subprocess.STDOUT,start_new_session=True)
    driver=subprocess.Popen([str(gecko),'--connect-existing','--marionette-port','2828','--host','127.0.0.1','--port','4448'],stdout=(home/'brane-gecko-log').open('w'),stderr=subprocess.STDOUT,start_new_session=True)
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        if driver.poll() is not None:raise RuntimeError('The stock GeckoDriver exited')
        try:
            if api('GET','/status',timeout=1)['ready']:break
        except (OSError,URLError):pass
        time.sleep(.25)
    else:raise TimeoutError('The stock Firefox driver did not open')
    response=api('POST','/session',{'capabilities':{'alwaysMatch':{'browserName':'firefox'}}},timeout=55)
    sid=response['sessionId'];caps=response['capabilities']
    assert caps['moz:headless'] is False,(caps.get('browserName'),caps.get('moz:headless'))
    print('STOCK_FIREFOX_WINDOW',json.dumps({key:caps.get(key) for key in ('browserName','browserVersion','platformName','moz:headless','moz:geckodriverVersion')}),flush=True)
    subprocess.run(['/usr/bin/gio','open',url],check=True,timeout=12)
    base='/session/'+sid
    until=time.monotonic()+22
    while time.monotonic()<until:
        matched=False
        for handle in api('GET',base+'/window/handles'):
            api('POST',base+'/window',{'handle':handle})
            title=api('GET',base+'/title')
            if title=='Branespace native display preflight':matched=True;break
        if matched:break
        time.sleep(.3)
    else:raise RuntimeError('The desktop default handler did not open the live Firefox window')
    element=api('POST',base+'/element',{'using':'css selector','value':'main > button'})
    ref=next(iter(element.values()))
    assert api('GET',base+'/element/'+ref+'/text')=='Verify display'
    api('POST',base+'/element/'+ref+'/click',{})
    assert api('GET',base+'/element/'+ref+'/text')=='Clicked in Firefox'
    encoded=api('GET',base+'/screenshot',timeout=9)
    import base64
    pixels=base64.b64decode(encoded,validate=True)
    assert pixels.startswith(b'\x89PNG\r\n\x1a\n') and len(pixels)>1024
    print('GIO_OPENED_STOCK_FIREFOX clicked=true png_bytes='+str(len(pixels))+' png_sha256='+hashlib.sha256(pixels).hexdigest(),flush=True)
finally:
    if sid:
        try:api('DELETE','/session/'+sid,timeout=4)
        except Exception:pass
    for proc in (driver,browser):
        if proc and proc.poll() is None:
            try:os.killpg(proc.pid,signal.SIGTERM);proc.wait(4)
            except (ProcessLookupError,subprocess.TimeoutExpired):pass
    for name in ['brane-firefox-log','brane-gecko-log']:
        p=home/name
        if p.exists():
            safe=[line for line in p.read_text(errors='replace').splitlines()[-7:] if 'token=' not in line and '#' not in line]
            print(name,safe,flush=True)
    web.shutdown()
