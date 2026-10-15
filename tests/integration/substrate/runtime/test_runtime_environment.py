"""Real TLS and clean-exec propagation, with disposable private roots only."""

import contextlib
import hashlib
import io
import json
import os
import socket
import ssl
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx2

from branespace.app.runtime.agent_worker import session as worker_session
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerLaunchFailedError,
    launch_agent_run_sequential_worker,
)
from branespace.app.runtime.desktop import tls
from branespace.app.runtime.inspection.environment import tls_trust_store_status
from branespace.app.runtime.managed.issuer_transport import BoundedHttpsTransport, ManagedHttpsError
from branespace.app.runtime.oauth.metadata_http import open_oauth_pinned_connection
from branespace.app.runtime.plugins.registry_http import _build_registry_opener
from tests.integration.extensions.runtime_agents.test_sequential_agent_worker_bootstrap import (
    stage_recipe,
)
from tests.integration.governance.managed_access.issuer_fixture import ProtocolIssuer
from tools.web_shell.distribution.desktop_dependencies import TLS_PROBE


class RuntimeEnvironmentTests(unittest.TestCase):
    @patch("branespace.app.runtime.inspection.environment.ssl.create_default_context")
    def test_tls_trust_store_status_is_available_with_ca_certificates(
        self, create_default_context: Mock
    ) -> None:
        create_default_context.return_value.cert_store_stats.return_value = {"x509_ca": 1}

        self.assertEqual(tls_trust_store_status(), "available")

    @patch("branespace.app.runtime.inspection.environment.ssl.create_default_context")
    def test_tls_trust_store_status_is_unavailable_without_ca_certificates(
        self, create_default_context: Mock
    ) -> None:
        create_default_context.return_value.cert_store_stats.return_value = {"x509_ca": 0}

        self.assertEqual(tls_trust_store_status(), "unavailable")

    @patch("branespace.app.runtime.inspection.environment.ssl.create_default_context")
    def test_tls_trust_store_status_is_unavailable_when_loading_fails(
        self, create_default_context: Mock
    ) -> None:
        create_default_context.side_effect = OSError("certificate store unavailable")

        self.assertEqual(tls_trust_store_status(), "unavailable")


class BundledTlsIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        (self.runtime / "desktop-runtime.json").write_text('{"release_qualified":false}')
        (self.runtime / tls.CA_DIRECTORY).mkdir()
        self.issuer = ProtocolIssuer(tls=True)
        self.addCleanup(self.issuer.close)
        (self.runtime / tls.CA_BUNDLE).write_bytes(Path(self.issuer.ca_file).read_bytes())

    def environment(self):
        with patch.object(tls.sys, "base_prefix", str(self.runtime)):
            return tls.bundled_tls_environment()

    def connect(self, context, *, hostname="127.0.0.1", issuer=None):
        issuer = issuer or self.issuer
        with (
            socket.create_connection(("127.0.0.1", issuer.server.server_port), timeout=2) as raw,
            context.wrap_socket(raw, server_hostname=hostname) as connection,
        ):
            self.assertIn(connection.version(), {"TLSv1.2", "TLSv1.3"})
            connection.sendall(b"GET /jwks HTTP/1.0\r\nHost: fixture\r\n\r\n")
            with connection.makefile("rb") as response:
                self.assertTrue(response.read(8192).startswith(b"HTTP/1.0 200"))

    def test_selected_roots_verify_chain_and_still_reject_wrong_hostname_and_unknown_ca(self):
        other = ProtocolIssuer(tls=True)
        self.addCleanup(other.close)
        with patch.dict(os.environ, self.environment(), clear=True):
            context = ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])
            self.connect(context)
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.connect(context, hostname="not-the-server.invalid")
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.connect(context, issuer=other)
            explicit = ssl.create_default_context(cafile=other.ca_file)
            self.connect(explicit, issuer=other)
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.connect(explicit)

    def test_prepared_registry_and_oauth_clients_do_not_load_supplemental_host_roots(self):
        pin = SimpleNamespace(
            addresses=("127.0.0.1",), host="127.0.0.1", port=self.issuer.server.server_port
        )
        with (
            patch.object(tls.sys, "base_prefix", str(self.runtime)),
            patch.dict(os.environ, {"SSL_CERT_FILE": "/unwanted/ambient-ca"}),
            patch.object(
                ssl.SSLContext, "load_default_certs", side_effect=AssertionError("host roots used")
            ),
        ):
            self.assertEqual(tls_trust_store_status(), "available")
            with _build_registry_opener().open(self.issuer.url + "/jwks", timeout=2) as response:
                self.assertEqual(response.status, 200)
            with open_oauth_pinned_connection(pin, remaining=lambda: 2) as connection:
                self.assertEqual(connection.context.cert_store_stats()["x509_ca"], 1)
                connection.sendall(b"GET /jwks HTTP/1.0\r\nHost: fixture\r\n\r\n")
                with connection.makefile("rb") as response:
                    self.assertTrue(response.read(8192).startswith(b"HTTP/1.0 200"))

    def test_application_preparation_probe_checks_only_the_selected_roots(self):
        output = io.StringIO()
        with (
            patch.object(tls.sys, "base_prefix", str(self.runtime)),
            patch.dict(os.environ, {}, clear=True),
            patch.object(
                ssl.SSLContext, "load_default_certs", side_effect=AssertionError("host roots used")
            ),
            contextlib.redirect_stdout(output),
        ):
            exec(compile(TLS_PROBE, "<runtime TLS preparation probe>", "exec"), {})
        self.assertEqual(
            json.loads(output.getvalue()),
            {
                "sha256": hashlib.sha256((self.runtime / tls.CA_BUNDLE).read_bytes()).hexdigest(),
                "certificates": 1,
            },
        )

    def test_managed_worker_request_carries_the_selected_ca_file(self):
        for explicit in (None, self.issuer.ca_file):
            with (
                self.subTest(explicit=explicit),
                patch.object(tls.sys, "base_prefix", str(self.runtime)),
                BoundedHttpsTransport(
                    validate_endpoint=lambda value: None, ca_file=explicit, timeout_seconds=2
                ) as transport,
            ):
                request = json.loads(
                    transport._encode_request(httpx2.Request("GET", self.issuer.url))
                )
                self.assertEqual(request["ca_file"], explicit or str(self.runtime / tls.CA_BUNDLE))

    def test_real_managed_child_uses_selected_roots_and_explicit_ca_retains_precedence(self):
        other = ProtocolIssuer(tls=True)
        self.addCleanup(other.close)
        url = self.issuer.url + "/.well-known/openid-configuration"
        for ca_file, accepted in (
            (None, True),
            (other.ca_file, False),
            (self.issuer.ca_file, True),
        ):
            with (
                self.subTest(ca_file=ca_file),
                patch.object(tls.sys, "base_prefix", str(self.runtime)),
                patch.dict(
                    os.environ,
                    {"SSL_CERT_FILE": other.ca_file, "SSLKEYLOGFILE": "/unwanted/keylog"},
                ),
                httpx2.Client(
                    transport=BoundedHttpsTransport(
                        validate_endpoint=lambda value: self.assertEqual(value, url),
                        ca_file=ca_file,
                        timeout_seconds=3,
                    ),
                    trust_env=False,
                ) as client,
            ):
                if accepted:
                    self.assertEqual(client.get(url).status_code, 200)
                else:
                    with self.assertRaises(ManagedHttpsError):
                        client.get(url)

    def test_actual_agent_worker_receives_trust_without_ambient_environment(self):
        environment = self.environment()
        # Inert fixture code checks child process composition during its admitted
        # bootstrap. It performs no effect and never invokes a model or handler.
        source = (
            "import os, ssl\n"
            f"assert os.environ['SSL_CERT_FILE'] == {environment['SSL_CERT_FILE']!r}\n"
            f"assert os.environ['SSL_CERT_DIR'] == {environment['SSL_CERT_DIR']!r}\n"
            "assert 'SSLKEYLOGFILE' not in os.environ\n"
            "assert 'PRIVATE_AMBIENT_CANARY' not in os.environ\n"
            "context = ssl.create_default_context(cafile=os.environ['SSL_CERT_FILE'])\n"
            "assert context.cert_store_stats()['x509_ca'] == 1\n"
            "def handle(request, context):\n    return None\n"
        )
        home, recipe = stage_recipe(self.root, {"sequential.py": source})
        with (
            patch.object(tls.sys, "base_prefix", str(self.runtime)),
            patch.dict(
                os.environ,
                {"PRIVATE_AMBIENT_CANARY": "not inherited", "SSLKEYLOGFILE": "/unwanted/keylog"},
            ),
        ):
            session = launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
        try:
            self.assertTrue(session.is_ready)
            self.assertNotEqual(session.exact_pid, os.getpid())
        finally:
            session.close()

    def test_missing_trust_is_a_definite_pre_spawn_refusal(self):
        (self.runtime / tls.CA_BUNDLE).unlink()
        home, recipe = stage_recipe(
            self.root, {"sequential.py": "def handle(request, context):\n    return None\n"}
        )
        with (
            patch.object(tls.sys, "base_prefix", str(self.runtime)),
            patch.object(worker_session.subprocess, "Popen") as spawn,
            self.assertRaises(AgentRunSequentialWorkerLaunchFailedError),
        ):
            launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
        spawn.assert_not_called()
