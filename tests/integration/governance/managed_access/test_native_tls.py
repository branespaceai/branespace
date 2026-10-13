"""The real ASGI listener supplies TLS provenance; HTTP headers cannot supply it."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from branespace.app.server.application.managed_transport import (
    ManagedTransportUnavailable,
    build_managed_https_server,
)
from branespace.surfaces.http.application.managed import create_managed_asgi_app


class _DeniedEndpoint:
    def profile(self, **_arguments):
        raise AssertionError("Transport rejection must precede endpoint invocation.")


class ManagedNativeTlsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="managed-native-tls-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.certificate, self.key = _certificate(self.directory)
        self.socket = socket.socket()
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(16)
        self.port = self.socket.getsockname()[1]
        self.addCleanup(self.socket.close)
        app = create_managed_asgi_app(
            endpoint=_DeniedEndpoint(), public_origin=f"https://127.0.0.1:{self.port}"
        )
        self.server = build_managed_https_server(
            app=app,
            host="127.0.0.1",
            port=self.port,
            certificate_file=self.certificate,
            private_key_file=self.key,
        )
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self._stop)
        deadline = time.monotonic() + 5
        while not self.server.started and self.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.server.started, "native TLS listener did not start")

    def _stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive(), "native TLS listener did not stop")

    def _client(self, *, trust=True):
        context = ssl.create_default_context(cafile=str(self.certificate) if trust else None)
        client = http.client.HTTPSConnection("127.0.0.1", self.port, context=context, timeout=2)
        self.addCleanup(client.close)
        return client

    def test_verified_tls_and_forged_proxy_headers_cannot_replace_transport(self):
        client = self._client()
        client.request(
            "GET", "/unavailable", headers={"X-Forwarded-Proto": "http", "X-Client-Cert": "fake"}
        )
        response = client.getresponse()
        self.assertEqual(response.status, 404)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertFalse(self.server.config.proxy_headers)
        self.assertFalse(self.server.config.access_log)

        # A plaintext peer cannot claim HTTPS by sending forwarded headers.
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        self.addCleanup(client.close)
        client.request("GET", "/unavailable", headers={"X-Forwarded-Proto": "https"})
        with self.assertRaises((OSError, http.client.RemoteDisconnected)):
            client.getresponse()

    def test_unknown_ca_and_wrong_host_are_rejected(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            self._client(trust=False).request("GET", "/unavailable")
        client = self._client()
        client.request("GET", "/unavailable", headers={"Host": "attacker.invalid"})
        self.assertEqual(client.getresponse().status, 400)

    def test_missing_tls_key_fails_before_listener_creation(self):
        with self.assertRaisesRegex(ManagedTransportUnavailable, "transport is unavailable"):
            build_managed_https_server(
                app=object(),
                host="127.0.0.1",
                port=0,
                certificate_file=self.certificate,
                private_key_file=self.directory / "missing.pem",
            )


def _certificate(directory):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Managed disposable fixture")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    certificate_file = directory / "certificate.pem"
    key_file = directory / "private.pem"
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    key_file.chmod(0o600)
    return certificate_file, key_file
