from __future__ import annotations

import ipaddress
import json
import secrets
import ssl
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from authlib.oidc.core.util import create_half_hash
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from joserfc import jwt
from joserfc.jwk import ECKey


class ProtocolIssuer:
    """Disposable protocol fault fixture; not evidence of Better Auth behavior."""

    def __init__(self, *, tls: bool = False) -> None:
        self.key = ECKey.generate_key("P-256")
        self.key.ensure_kid()
        self.client_id = "registered-native-client"
        self.resource = "https://managed.example.test/core"
        self.claim_changes: dict = {}
        self.discovery_changes: dict = {}
        self.codes: dict = {}
        self.token_requests = 0
        self.last_id_token = ""
        self.key_failure = False
        self.oversized_token_response = False
        issuer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                parsed = urlsplit(self.path)
                if parsed.path == "/.well-known/openid-configuration":
                    self.send_json(
                        {
                            "issuer": issuer.url,
                            "authorization_endpoint": issuer.url + "/authorize",
                            "token_endpoint": issuer.url + "/token",
                            "jwks_uri": issuer.url + "/jwks",
                            "response_types_supported": ["code"],
                            "code_challenge_methods_supported": ["S256"],
                            "id_token_signing_alg_values_supported": ["ES256"],
                            **issuer.discovery_changes,
                        }
                    )
                elif parsed.path == "/jwks":
                    self.send_json(
                        {"keys": [issuer.key.as_dict(private=False)]},
                        status=503 if issuer.key_failure else 200,
                    )
                elif parsed.path == "/authorize":
                    parameters = {key: values[0] for key, values in parse_qs(parsed.query).items()}
                    code = secrets.token_urlsafe(32)
                    issuer.codes[code] = parameters
                    callback = (
                        parameters["redirect_uri"]
                        + "?"
                        + urlencode(
                            {
                                "code": code,
                                "state": parameters["state"],
                                "iss": issuer.url,
                            }
                        )
                    )
                    self.send_response(302)
                    self.send_header("Location", callback)
                    self.end_headers()
                else:
                    self.send_json({}, status=404)

            def do_POST(self) -> None:
                issuer.token_requests += 1
                parameters = {
                    key: values[0]
                    for key, values in parse_qs(
                        self.rfile.read(int(self.headers["Content-Length"])).decode()
                    ).items()
                }
                pending = issuer.codes.pop(parameters.get("code"), None)
                if (
                    pending is None
                    or create_s256_code_challenge(parameters.get("code_verifier", ""))
                    != pending["code_challenge"]
                    or parameters.get("client_id") != issuer.client_id
                    or parameters.get("redirect_uri") != pending["redirect_uri"]
                ):
                    self.send_json({"error": "invalid_grant"}, status=400)
                    return
                now = int(time.time())
                access = issuer.access_token()
                claims = {
                    "iss": issuer.url,
                    "sub": "case-Sensitive-Subject",
                    "aud": issuer.client_id,
                    "iat": now,
                    "exp": now + 300,
                    "nonce": pending["nonce"],
                    "at_hash": create_half_hash(access, "ES256").decode("ascii"),
                    **issuer.claim_changes,
                }
                issuer.last_id_token = jwt.encode(
                    {"alg": "ES256", "kid": issuer.key.kid, "typ": "JWT"}, claims, issuer.key
                )
                payload = {
                    "access_token": access,
                    "token_type": "Bearer",
                    "expires_in": 300,
                    "id_token": issuer.last_id_token,
                }
                if issuer.oversized_token_response:
                    payload["padding"] = "x" * 262_144
                self.send_json(payload, chunked=issuer.oversized_token_response)

            def send_json(self, data: dict, *, status: int = 200, chunked: bool = False) -> None:
                encoded = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    try:
                        for offset in range(0, len(encoded), 4096):
                            chunk = encoded[offset : offset + 4096]
                            self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                        self.wfile.write(b"0\r\n\r\n")
                    except BrokenPipeError, ConnectionResetError:
                        pass
                    return
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._tls_files = None
        self.ca_file = None
        if tls:
            self._tls_files = tempfile.TemporaryDirectory(prefix="oidc-tls-")
            key = ec.generate_private_key(ec.SECP256R1())
            subject = x509.Name(
                [x509.NameAttribute(NameOID.COMMON_NAME, "OIDC disposable fixture")]
            )
            now = datetime.now(UTC)
            certificate = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(subject)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1))
                .not_valid_after(now + timedelta(hours=1))
                .add_extension(
                    x509.SubjectAlternativeName(
                        [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
                    ),
                    critical=False,
                )
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                .sign(key, hashes.SHA256())
            )
            certificate_path = Path(self._tls_files.name) / "issuer-ca.pem"
            key_path = Path(self._tls_files.name) / "issuer-key.pem"
            certificate_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
            key_path.write_bytes(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
            key_path.chmod(0o600)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate_path, key_path)
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
            self.ca_file = str(certificate_path)
        self.url = f"{'https' if tls else 'http'}://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def callback(self, authorization_url: str) -> str:
        with httpx2.Client(trust_env=False, follow_redirects=False) as client:
            return client.get(authorization_url).headers["Location"]

    def access_token(self, *, changes: dict | None = None, typ: str | None = "at+jwt") -> str:
        now = int(time.time())
        claims = {
            "iss": self.url,
            "sub": "case-Sensitive-Subject",
            "aud": self.resource,
            "iat": now,
            "exp": now + 300,
            "jti": secrets.token_urlsafe(24),
            "client_id": self.client_id,
            "scope": "openid branespace:connect",
            **(changes or {}),
        }
        header = {"alg": "ES256", "kid": self.key.kid}
        if typ is not None:
            header["typ"] = typ
        return jwt.encode(header, claims, self.key)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        if self._tls_files:
            self._tls_files.cleanup()
