"""Read-only HTTPS mirror of one public, fully signed disposable Registry export."""
import base64
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import json
import os
from pathlib import Path
import ssl
from threading import Thread

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROLES = ("root", "timestamp", "snapshot", "targets")
TUF = "/api/registry/v1/tuf/"
DISCOVERY = "/.well-known/branespace-registry.json"


def sha(data):
    return sha256(data).hexdigest()


def registry_discovery(origin, pins, root):
    signed = json.loads(root)["signed"]
    keyid, = signed["roles"]["root"]["keyids"]
    public = bytes.fromhex(signed["keys"][keyid]["keyval"]["public"])
    return json.dumps({
        "protocol":"ai.branespace.registry", "protocolVersion":"1.0", "id":pins["registryId"],
        "name":"Disposable portable registry", "origin":origin, "apiBaseUrl":origin+"/api/registry/v1",
        "catalogSnapshotUrl":origin+"/api/registry/v1/catalog/snapshot", "publicKeys":[{
            "id":keyid, "algorithm":"ed25519", "status":"active",
            "publicKey":base64.urlsafe_b64encode(public).rstrip(b"=").decode("ascii")}],
        "anonymousAccess":True, "capabilities":["packages","authenticated-packages"],
        "generatedAt":datetime.now(UTC).isoformat().replace("+00:00","Z"),
    }).encode()


def tls_context(state):
    # The ephemeral CA is trusted only inside this diagnostic process.
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    server_key = ec.generate_private_key(ec.SECP256R1())
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Disposable Registry observer CA")])
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    def base(name, public):
        return (x509.CertificateBuilder().subject_name(name).issuer_name(issuer).public_key(public)
                .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=3))
                .not_valid_after(now+timedelta(hours=2))
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False))
    ca = (base(issuer,ca_key.public_key()).add_extension(x509.BasicConstraints(ca=True,path_length=0),True)
          .add_extension(x509.KeyUsage(False,False,False,False,False,True,True,None,None),True)
          .sign(ca_key,hashes.SHA256()))
    cert = (base(subject,server_key.public_key()).add_extension(x509.BasicConstraints(ca=False,path_length=None),True)
            .add_extension(x509.KeyUsage(True,False,False,False,False,False,False,None,None),True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]),False)
            .sign(ca_key,hashes.SHA256()))
    pem = serialization.Encoding.PEM
    trust = state/"tls-ca.pem"
    server = state/"tls-cert.pem"
    key = state/"tls-key.pem"
    trust.write_bytes(ca.public_bytes(pem)); server.write_bytes(cert.public_bytes(pem))
    key.write_bytes(server_key.private_bytes(pem,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(server,key)
    key.unlink()
    empty = state/"empty-ssl"; empty.mkdir()
    os.environ["SSL_CERT_FILE"] = str(trust)
    os.environ["SSL_CERT_DIR"] = str(empty)
    return context


@contextmanager
def mirror(state, z, pins):
    routes = {}
    for role in ROLES:
        blob = z.read("roles/"+role+".json")
        n = json.loads(blob)["signed"]["version"]
        key = "timestamp.json" if role=="timestamp" else f"{n}.{role}.json"
        routes[TUF+"metadata/"+key]=blob
    for ident,row in pins["packages"].items():
        release=z.read("releases/"+ident+".json")
        package=z.read("packages/"+ident+".bspkg")
        d=row["sha256"]
        assert sha(package)==d
        routes[TUF+f"targets/releases/{ident}/{sha(release)}.{row['version']}.json"]=release
        routes[TUF+f"targets/packages/{d}.{d}.bspkg"]=package
    requests=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_GET(self):
            assert self.client_address[0]=="127.0.0.1"
            obj=routes.get(self.path)
            requests.append((self.path,404 if obj is None else 200))
            if obj is None:
                self.send_error(404); return
            self.send_response(200)
            self.send_header("Content-Length",str(len(obj)))
            self.send_header("Content-Type","application/json" if self.path==DISCOVERY else "application/octet-stream")
            self.end_headers()
            self.wfile.write(obj)
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        origin=f"https://127.0.0.1:{server.server_port}"
        server.socket=tls_context(state).wrap_socket(server.socket,server_side=True)
        routes[DISCOVERY]=registry_discovery(origin,pins,z.read("roles/root.json"))
        t=Thread(target=server.serve_forever,daemon=True);t.start()
        try:
            yield origin,requests
        finally:
            server.shutdown(); t.join()
