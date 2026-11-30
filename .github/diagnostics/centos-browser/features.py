"""Check four browser features across two native launches on loopback."""

import json
import os
import secrets
import signal
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


PAGE = b"""<!doctype html><meta charset="utf-8"><title>Local browser compatibility check</title>
<script type="module">
const phase = new URLSearchParams(location.search).get("run");
const facts = {request:phase, userAgent:navigator.userAgent};
function asPromise(request) {
  return new Promise((resolve,reject) => {
    request.onerror=() => reject(new Error("indexedDB"));
    request.onsuccess=() => resolve(request.result);
  });
}
try {
  const challenge = await (await fetch("/challenge", {mode:"same-origin",cache:"no-store"})).text();
  const event = await new Promise((resolve,reject) => {
    const source = new EventSource("/events");
    source.onmessage=e => { source.close(); resolve(e.data); };
    source.onerror=() => { source.close(); reject(new Error("eventsource")); };
  });
  if (event !== challenge) throw new Error("local challenge");
  facts["same-origin-fetch"]=true;
  facts.eventsource=true;
  const open=indexedDB.open("branespace-private-compatibility",1);
  open.onupgradeneeded=() => open.result.createObjectStore("keys");
  const db=await asPromise(open);
  let pair;
  if (phase==="first") {
    pair=await crypto.subtle.generateKey({name:"ECDSA",namedCurve:"P-256"},false,["sign","verify"]);
    const transaction=db.transaction("keys","readwrite");
    transaction.objectStore("keys").put(pair,"local-only");
    await new Promise((resolve,reject)=>{transaction.oncomplete=resolve; transaction.onerror=reject;});
  } else {
    pair=await asPromise(db.transaction("keys","readonly").objectStore("keys").get("local-only"));
  }
  facts.indexeddb=Boolean(pair?.privateKey && !pair.privateKey.extractable);
  const bytes=new TextEncoder().encode(challenge);
  const algorithm={name:"ECDSA",hash:"SHA-256"};
  const signature=await crypto.subtle.sign(algorithm,pair.privateKey,bytes);
  facts["webcrypto-ecdsa-p256"]=await crypto.subtle.verify(algorithm,pair.publicKey,signature,bytes);
  db.close();
} catch (error) {
  facts.error=String(error?.name || "failure");
}
await fetch("/result",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(facts)});
</script>"""


def require(value, message):
    if not value:
        raise RuntimeError(message)


def open_browser(binary, profile, port, phase, complete):
    with tempfile.TemporaryFile() as logs:
        proc = subprocess.Popen(
            [
                str(binary),
                "--headless",
                "--no-remote",
                "--profile",
                str(profile),
                f"http://127.0.0.1:{port}/?run={phase}",
            ],
            stdout=logs,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={**os.environ, "HOME": str(profile.parent), "LC_ALL": "C", "MOZ_HEADLESS": "1"},
        )
        try:
            if not complete.wait(65):
                raise RuntimeError(f"Firefox did not return results ({phase}, exit={proc.poll()})")
            return True
        finally:
            if proc.poll() is None:
                # Settle only this instance and its fresh, dedicated process group.
                proc.terminate()
                try:
                    proc.wait(12)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(10)


def check_features(binary, user_directory, version):
    profile = user_directory / "profile"
    profile.mkdir(mode=0o700)
    challenge = secrets.token_hex(16).encode()
    observed = []
    complete = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def body(self, kind, value, status=200):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(value)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(value)

        def do_GET(self):
            if self.path in ("/?run=first", "/?run=second"):
                self.body("text/html; charset=utf-8", PAGE)
            elif self.path == "/challenge":
                self.body("text/plain", challenge)
            elif self.path == "/events":
                self.body("text/event-stream", b"data: " + challenge + b"\n\n")
            else:
                self.body("text/plain", b"", 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            if self.path != "/result" or not 1 <= length <= 2048:
                self.body("text/plain", b"", 400)
                return
            facts = json.loads(self.rfile.read(length))
            observed.append(facts)
            self.body("text/plain", b"recorded")
            complete.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for phase in ("first", "second"):
            complete.clear()
            open_browser(binary, profile, server.server_address[1], phase, complete)
            require(
                observed[-1].get("request") == phase
                and ("Firefox/" + version.split(".")[0] + ".") in observed[-1]["userAgent"]
                and all(
                    observed[-1].get(k) is True
                    for k in (
                        "same-origin-fetch",
                        "eventsource",
                        "indexeddb",
                        "webcrypto-ecdsa-p256",
                    )
                ),
                "A signed-profile browser operation failed",
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
    return observed
