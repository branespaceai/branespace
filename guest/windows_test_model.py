"""Expose only an inert synthetic model catalog on the disposable client's loopback address."""
from contextlib import contextmanager
import http.server
import json
import socket
import threading

MODEL="granite3.2:latest"

class Catalog(http.server.BaseHTTPRequestHandler):
    def log_message(self,*_):pass
    def respond(self,obj):
        raw=json.dumps(obj,separators=(",",":")).encode("utf8")
        self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        if self.path=="/api/tags":
            self.respond({"models":[{"name":MODEL,"model":MODEL,"digest":"d"*64}]})
        elif self.path=="/api/version":self.respond({"version":"0.16.1"})
        else:self.send_error(404)
    def do_POST(self):
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 2<=n<=262144:raise ValueError()
            q=json.loads(self.rfile.read(n))
            if not isinstance(q,dict) or q.get("model")!=MODEL:raise ValueError()
            if self.path=="/api/show":
                self.respond({"capabilities":["completion","embedding","tools"],"model_info":{"general.architecture":"granite","granite.embedding_length":768,"granite.context_length":8192}})
            elif self.path=="/api/embed":
                data=q.get("input",[])
                if not isinstance(data,(list,str)):raise ValueError()
                size=1 if isinstance(data,str) else len(data)
                if size>64:raise ValueError()
                self.respond({"model":MODEL,"embeddings":[[1.0]+[0.0]*767 for _ in range(size)]})
            else:self.send_error(404)
        except (TypeError,ValueError):self.send_error(400)

class PrivateListener(http.server.ThreadingHTTPServer):
    allow_reuse_address=False
    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()

@contextmanager
def serving():
    with PrivateListener(("127.0.0.1",11434),Catalog) as listener:
        worker=threading.Thread(target=listener.serve_forever,daemon=True);worker.start()
        try:yield
        finally:listener.shutdown();worker.join()
