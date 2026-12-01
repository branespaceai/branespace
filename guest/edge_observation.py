"""Collect the bounded Edge facts used by the Windows R&D package builder on a native client."""
import argparse
from contextlib import ExitStack
import ctypes
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

VERSION = r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){3}"
FEATURES = {"same_origin_fetch", "secure_context", "webcrypto_ecdsa_p256", "indexeddb_write", "eventsource"}


def sha(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def machine(path):
    with path.open("rb") as data:
        if data.read(2) != b"MZ":
            raise ValueError("Missing executable signature")
        data.seek(60)
        offset = struct.unpack("<I", data.read(4))[0]
        if not 64 <= offset <= 65536:
            raise ValueError("Invalid executable header")
        data.seek(offset)
        if data.read(4) != b"PE\0\0":
            raise ValueError("Unknown executable type")
        return struct.unpack("<H", data.read(2))[0]


def verify_microsoft(path):
    if machine(path) != 0x8664:
        raise ValueError("Microsoft image is not native AMD64")
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = r"""$ErrorActionPreference='Stop'
$p=$env:BRANE_EDGE_RND_IMAGE
$s=Get-AuthenticodeSignature -LiteralPath $p
if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch '(?:^|,\s*)O=Microsoft Corporation(?:,|$)'){throw 'Microsoft Authenticode validation failed'}
[Diagnostics.FileVersionInfo]::GetVersionInfo($p).ProductVersion"""
    result = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", script],
                            env={**os.environ, "BRANE_EDGE_RND_IMAGE": str(path)},
                            capture_output=True, check=True, timeout=90)
    return result.stdout.decode("ascii").strip()


def native_client():
    if sys.platform != "win32" or sys.version_info[:3] != (3, 14, 8):
        raise ValueError("The selected native Windows client interpreter is required")
    version = sys.getwindowsversion()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    field = ctypes.c_uint16
    kernel.IsWow64Process2.argtypes = [ctypes.c_void_p, ctypes.POINTER(field), ctypes.POINTER(field)]
    kernel.IsWow64Process2.restype = ctypes.c_int
    process, native = field(), field()
    if not kernel.IsWow64Process2(kernel.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(native)):
        raise ctypes.WinError(ctypes.get_last_error())
    if version.product_type != 1 or version.build < 22000 or process.value or native.value != 0x8664 or ctypes.WinDLL("shell32").IsUserAnAdmin():
        raise ValueError("A native, non-elevated Windows 11 x64 client is required")


def handler(token):
    class Page(BaseHTTPRequestHandler):
        def log_message(self, *unused):
            pass

        def do_GET(self):
            routes = {"/": (b"<!doctype html><title>Local browser check</title>", "text/html"),
                      "/value": (token.encode(), "text/plain"),
                      "/event": (("data: " + token + "\n\n").encode(), "text/event-stream")}
            if self.path not in routes:
                self.send_error(404)
                return
            body, mime = routes[self.path]
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Page


def request(port, method, path, data=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        value = None if data is None else json.dumps(data).encode()
        connection.request(method, path, body=value, headers={"Content-Type": "application/json"})
        result = connection.getresponse()
        body = result.read(131073)
        if result.status != 200 or len(body) > 131072:
            raise RuntimeError("Local WebDriver returned a non-success response")
        return json.loads(body)["value"]
    finally:
        connection.close()


FEATURE_JS = """
const token=arguments[0], done=arguments[arguments.length-1];
(async () => {
 const response=await fetch('/value',{cache:'no-store'});
 const pair=await crypto.subtle.generateKey({name:'ECDSA',namedCurve:'P-256'},false,['sign','verify']);
 const alg={name:'ECDSA',hash:'SHA-256'}, message=new TextEncoder().encode(token);
 const sig=await crypto.subtle.sign(alg,pair.privateKey,message);
 const verified=await crypto.subtle.verify(alg,pair.publicKey,sig,message);
 const event=await new Promise((resolve,reject)=>{
  const es=new EventSource('/event'), timer=setTimeout(()=>{es.close();reject(new Error());},4000);
  es.onmessage=e=>{clearTimeout(timer);es.close();resolve(e.data);};
  es.onerror=()=>{clearTimeout(timer);es.close();reject(new Error());};
 });
 await new Promise((resolve,reject)=>{
  const open=indexedDB.open('brane-rd',1);
  open.onupgradeneeded=()=>open.result.createObjectStore('proof');
  open.onerror=()=>reject(open.error);
  open.onsuccess=()=>{
   const db=open.result, tx=db.transaction('proof','readwrite');
   tx.objectStore('proof').put(token,'key');
   tx.oncomplete=()=>{db.close();resolve();};
   tx.onerror=()=>{db.close();reject(tx.error);};
  };
 });
 return {secure_context:window.isSecureContext===true,same_origin_fetch:response.ok && await response.text()===token,
         webcrypto_ecdsa_p256:verified,indexeddb_write:true,eventsource:event===token};
})().then(done).catch(()=>done(null));
"""
RELOAD_JS = """
const token=arguments[0],done=arguments[arguments.length-1];
const open=indexedDB.open('brane-rd',1);
open.onerror=()=>done(false);
open.onsuccess=()=>{
 const db=open.result;
 try { const get=db.transaction('proof').objectStore('proof').get('key');
 get.onsuccess=()=>{db.close();done(get.result===token);};get.onerror=()=>{db.close();done(false);};
 } catch (_) {db.close();done(false);}
};
"""


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(5)


def collect(edge, driver):
    native_client()
    edge, driver = edge.resolve(strict=True), driver.resolve(strict=True)
    if edge.name.casefold() != "msedge.exe" or driver.name.casefold() != "msedgedriver.exe":
        raise ValueError("Unexpected selected native executable")
    before = [sha(edge), sha(driver)]
    edge_version = verify_microsoft(edge)
    verify_microsoft(driver)
    env = {**os.environ, "MSEDGEDRIVER_TELEMETRY_OPTOUT": "1"}
    version = subprocess.run([str(driver), "--version"], check=True, env=env, timeout=10,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout
    matched = re.fullmatch(rb"Microsoft Edge WebDriver (" + VERSION.encode() + rb")(?: [^\r\n]*)?\r?\n?", version)
    if not re.fullmatch(VERSION, edge_version) or not matched:
        raise ValueError("Windows file/driver version is unrecognized")
    driver_version = matched[1].decode("ascii")
    if driver_version.split(".")[:3] != edge_version.split(".")[:3]:
        raise ValueError("Edge and WebDriver versions differ in first three components")
    token = secrets.token_hex(16)
    with ExitStack() as ctx:
        profile = Path(ctx.enter_context(tempfile.TemporaryDirectory(prefix="branespace-edge-observation-")))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler(token))
        ctx.callback(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        ctx.callback(server.shutdown)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen([str(driver), f"--port={port}", "--allowed-ips=127.0.0.1"],
                                   env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        ctx.callback(stop, process)
        deadline = time.monotonic() + 15
        while True:
            if process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Local WebDriver did not start")
            try:
                if request(port, "GET", "/status").get("ready") is True:
                    break
            except OSError:
                pass
            time.sleep(0.1)
        options = {"binary":str(edge), "args":[f"--user-data-dir={profile}", "--headless=new",
                   "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
                   "--disable-sync", "--disable-component-update",
                   "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost"]}
        session = request(port, "POST", "/session", {"capabilities":{"alwaysMatch":{
            "browserName":"MicrosoftEdge", "ms:edgeOptions":options}}})
        sid = session["sessionId"]
        if not isinstance(sid, str) or not re.fullmatch(r"[a-zA-Z0-9-]{1,128}", sid):
            raise ValueError("Unexpected WebDriver session")
        root = "/session/" + sid
        try:
            if session["capabilities"].get("browserVersion") != edge_version:
                raise ValueError("W3C selected browser version differs")
            origin = f"http://127.0.0.1:{server.server_port}/"
            request(port, "POST", root + "/url", {"url":origin})
            if request(port, "GET", root + "/url") != origin:
                raise ValueError("Browser selected a different origin")
            features = request(port, "POST", root + "/execute/async", {"script":FEATURE_JS, "args":[token]})
            if not isinstance(features, dict) or set(features)!=FEATURES or not all(v is True for v in features.values()):
                raise RuntimeError("One of the Edge feature checks failed")
            request(port, "POST", root + "/refresh", {})
            if request(port, "POST", root + "/execute/async", {"script":RELOAD_JS, "args":[token]}) is not True:
                raise RuntimeError("IndexedDB read after native WebDriver reload failed")
        finally:
            request(port, "DELETE", root)
    if [sha(edge), sha(driver)] != before:
        raise RuntimeError("A selected native executable changed during the probe")
    return {"qualified":False, "passed":True, "identity":{"name":"edge","platform":"win32",
        "version":edge_version,"architecture":"x86_64","edge_binary_sha256":"sha256:"+before[0],
        "msedgedriver_version":driver_version,"msedgedriver_binary_sha256":"sha256:"+before[1],
        "msedgedriver_version_output_sha256":"sha256:"+hashlib.sha256(version).hexdigest()},
        "features":features, "indexeddb_survived_reload":True, "session_closed":True,
        "native_images_unchanged":True, "existing_profile_used":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("edge", "driver", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a fresh private output path")
    row = collect(args.edge, args.driver)
    with args.output.open("x", encoding="utf-8") as dest:
        dest.write(json.dumps(row, indent=2, sort_keys=True)+"\n")
    print("Native Edge observation passed")


if __name__ == "__main__":
    main()
