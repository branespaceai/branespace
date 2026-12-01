"""One stock WebDriver session in this managed ephemeral macOS runner. No product or external traffic."""

import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time


class Route(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path != '/probe':
            self.send_error(404)
            return
        self.server.visits += 1
        body = b'<!doctype html><meta charset=utf-8><title>Private Safari probe</title><p id="status">ready</p>'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Security-Policy', "default-src 'none'")
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()


def output(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=30, text=True).strip()


def main(path):
    facts = {'schema':1, 'sourceCommit':os.environ.get('GITHUB_SHA'), 'imageVersion':os.environ.get('ImageVersion'),
             'w3cSessionsCreated':0,'stockPageVisits':0,'stage':'host'}
    webdriver = server = session = None
    driver_port = None
    started=time.monotonic()
    safe_codes = {'element click intercepted','element not interactable','invalid argument','invalid element state','invalid selector','invalid session id','javascript error','no such alert','no such element','script timeout','session not created','stale element reference','timeout','unexpected alert open','unknown command','unknown error','unsupported operation'}

    def request(method, route, payload=None):
        connection=http.client.HTTPConnection('127.0.0.1',driver_port,timeout=12)
        try:
            content=json.dumps(payload).encode() if payload is not None else None
            connection.request(method,route,body=content,headers={'Content-Type':'application/json'} if content else {})
            response=connection.getresponse();value=json.loads(response.read(96*1024))['value']
            if response.status//100!=2 or isinstance(value,dict) and 'error' in value:
                facts['failedHttpStatus']=response.status
                code=value.get('error') if isinstance(value,dict) else None
                facts['failedW3cCode']=code if code in safe_codes else 'unclassified'
                # Retain categories only. A driver-supplied diagnostic string may contain private content.
                raw=str(value.get('message','')).lower() if isinstance(value,dict) else ''
                facts['knownDriverReason']=[key for key, word in {'remoteAutomation':'remote automation', 'alreadyRunning':'already running', 'anotherSession':'another session', 'permission':'permission', 'authorization':'authoriz'}.items() if word in raw]
                raise RuntimeError('W3C refused')
            return value
        finally:
            connection.close()

    try:
        assert os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')=='branespaceai/branespace'
        assert os.environ.get('RUNNER_OS')=='macOS' and os.geteuid()!=0
        app=Path('/Applications/Safari.app/Contents'); plist=app/'Info.plist'; safari=app/'MacOS/Safari'; driver=Path('/usr/bin/safaridriver')
        data=plistlib.loads(plist.read_bytes())
        facts.update(cpu=platform.machine(),osVersion=output('/usr/bin/sw_vers','-productVersion'),osBuild=output('/usr/bin/sw_vers','-buildVersion'),
                     consoleUidIsProcessUid=Path('/dev/console').stat().st_uid==os.geteuid(),freeBytes=shutil.disk_usage(path.parent).free,
                     safariVersion=data['CFBundleShortVersionString'],safariBuild=data['CFBundleVersion'],safariIdentifier=data['CFBundleIdentifier'],
                     safariSha256=sha(safari),driverSha256=sha(driver),plistSha256=sha(plist),driverVersion=output(str(driver),'--version'))
        facts['stage']='exact host and browser'
        assert (facts['cpu'],facts['osVersion'],facts['osBuild'],facts['safariVersion'],str(facts['safariBuild']),facts['safariIdentifier']) == ('arm64','27.0.1','26A434','27.0.1','22625.1.29.11.28','com.apple.Safari')
        assert '27.0.1' in facts['driverVersion']
        facts['stage']='existing accessibility and display'
        cmd='import ApplicationServices\nprint(AXIsProcessTrusted() ? "yes" : "no", CGDisplayPixelsWide(CGMainDisplayID()), CGDisplayPixelsHigh(CGMainDisplayID()))'
        swift=subprocess.run(['/usr/bin/swift','-e',cmd],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=65,text=True)
        parts=swift.stdout.strip().split();facts['accessibilityProbeAvailable']=swift.returncode==0 and len(parts)==3 and parts[0] in ('yes','no') and all(x.isdigit() for x in parts[1:])
        if facts['accessibilityProbeAvailable']:
            facts.update(existingAppKitPressAccess=parts[0]=='yes',displayWidth=int(parts[1]),displayHeight=int(parts[2]))
        facts['stage']='enable isolated driver'
        enable=subprocess.run(['/usr/bin/sudo','-n',str(driver),'--enable'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
        facts['enableExit']=enable.returncode
        with socket.socket() as available:
            available.bind(('127.0.0.1',0));driver_port=available.getsockname()[1]
        server=ThreadingHTTPServer(('127.0.0.1',0),Route);server.visits=0
        threading.Thread(target=server.serve_forever,daemon=True).start()
        webdriver=subprocess.Popen([str(driver),'-p',str(driver_port)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        deadline=time.monotonic()+15;facts['stage']='driver status'
        while time.monotonic()<deadline:
            if webdriver.poll() is not None: raise RuntimeError('driver exited')
            try: status=request('GET','/status')
            except (ConnectionError,OSError): time.sleep(.2); continue
            if status.get('ready') is True:break
            time.sleep(.2)
        else: raise TimeoutError('driver status')
        facts['stage']='session creation'
        created=request('POST','/session',{'capabilities':{'alwaysMatch':{'browserName':'safari'}}})
        session=created['sessionId'];caps=created['capabilities'];facts['w3cSessionsCreated']=1
        facts['actualCapabilities']={k:caps.get(k) for k in ('browserName','browserVersion','platformName')}
        assert caps.get('browserName') in ('Safari','safari') and caps.get('platformName') in ('macOS','macos','mac') and caps.get('browserVersion')=='27.0.1'
        facts['stage']='one loopback navigation'
        request('POST',f'/session/{session}/url',{'url':f'http://127.0.0.1:{server.server_port}/probe'})
        facts['stage']='original document read'
        result=request('POST',f'/session/{session}/execute/sync',{'script':"return {matched:document.title==='Private Safari probe'&&document.getElementById('status')?.textContent==='ready',width:innerWidth,height:innerHeight};",'args':[]})
        assert result.get('matched') is True and type(result.get('width')) is int and type(result.get('height')) is int
        facts.update(actualDocumentMatched=True,viewportWidth=result['width'],viewportHeight=result['height'])
        facts['stage']='session deletion'
        request('DELETE',f'/session/{session}');session=None;facts['w3cSessionClosed']=True
        facts['stage']='passed'
    except Exception as exc:
        facts['errorClass']=type(exc).__name__
    finally:
        if session is not None:
            try: request('DELETE',f'/session/{session}');facts['w3cSessionClosed']=True
            except Exception: facts['w3cSessionClosed']=False
        if webdriver is not None:
            if webdriver.poll() is None:
                os.killpg(webdriver.pid,signal.SIGTERM)
                try: webdriver.wait(timeout=5)
                except subprocess.TimeoutExpired: os.killpg(webdriver.pid,signal.SIGKILL);webdriver.wait(timeout=3)
            facts['driverExited']=webdriver.poll() is not None
        if server is not None:
            facts['stockPageVisits']=server.visits;server.shutdown();server.server_close()
        facts['seconds']=round(time.monotonic()-started,3)
        path.write_text(json.dumps(facts,sort_keys=True,indent=2)+'\n');print(json.dumps(facts,sort_keys=True))
    return int(facts['stage']!='passed' or facts['stockPageVisits']!=1)


if __name__=='__main__':
    raise SystemExit(main(Path(sys.argv[1])))
