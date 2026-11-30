"""Four ADR-126 browser behaviors on an isolated synthetic loopback origin."""
import http.server,json,threading,time
class Lab(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path=='/':payload=b'<!doctype html><title>Ubuntu private browser feature check</title>';m='text/html'
        elif self.path=='/fetch':payload=b'{"local":true}';m='application/json'
        elif self.path=='/events':payload=b'event: ready\ndata: passed\n\n';m='text/event-stream'
        else:self.send_error(404);return
        self.send_response(200);self.send_header('Content-Type',m);self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
def run(control):
    with http.server.ThreadingHTTPServer(('127.0.0.1',0),Lab) as srv:
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        try:
            current=control('GET','/window')
            new=control('POST','/window/new',{'type':'tab'})['handle']
            control('POST','/window',{'handle':new})
            control('POST','/url',{'url':'http://127.0.0.1:'+str(srv.server_port)+'/'})
            script="""const done=arguments[arguments.length-1];
            (async()=>{
              const fetched=await (await fetch('/fetch')).json();
              const event=await new Promise((resolve,reject)=>{const es=new EventSource('/events');es.addEventListener('ready',e=>{es.close();resolve(e.data)});es.onerror=e=>{es.close();reject(Error('eventsource'))}});
              const stored=await new Promise((resolve,reject)=>{const req=indexedDB.open('branespace-api-rehearsal',1);req.onupgradeneeded=()=>req.result.createObjectStore('probe');
                req.onerror=()=>reject(Error('indexeddb'));req.onsuccess=()=>{const db=req.result;const tx=db.transaction('probe','readwrite');tx.objectStore('probe').put('value','k');
                  tx.oncomplete=()=>{const get=db.transaction('probe').objectStore('probe').get('k');get.onsuccess=()=>{db.close();const del=indexedDB.deleteDatabase('branespace-api-rehearsal');del.onsuccess=()=>resolve(get.result)}}}});
              const algo={name:'ECDSA',namedCurve:'P-256'}, sign={name:'ECDSA',hash:'SHA-256'}, bytes=new TextEncoder().encode('synthetic desktop compatibility');
              const pair=await crypto.subtle.generateKey(algo,false,['sign','verify']);
              const sig=await crypto.subtle.sign(sign,pair.privateKey,bytes);const ok=await crypto.subtle.verify(sign,pair.publicKey,sig,bytes);
              done({'same-origin-fetch':fetched.local===true,eventsource:event==='passed',indexeddb:stored==='value','webcrypto-ecdsa-p256':ok===true});})().catch(()=>done({error:'feature failure'}));"""
            observed=control('POST','/execute/async',{'script':script,'args':[]},timeout=12)
            assert observed=={k:True for k in ('same-origin-fetch','eventsource','indexeddb','webcrypto-ecdsa-p256')},observed
            print('SAME_BROWSER_CLOSED_HOST_API_BEHAVIORS',json.dumps(observed,sort_keys=True),flush=True)
            control('DELETE','/window');control('POST','/window',{'handle':current})
        finally:srv.shutdown()
