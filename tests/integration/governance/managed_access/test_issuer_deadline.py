"""Own the real issuer network lifecycle across timeout and cancellation."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import ssl
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx2

from branespace.app.runtime.managed import issuer_transport as transport
from branespace.app.services.governance.managed_access.config import (
    ManagedAuthenticationError,
    OidcClientConfiguration,
)
from branespace.app.services.governance.managed_access.oidc import OidcRelyingClient

from .issuer_fixture import ProtocolIssuer


class IssuerDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.issuer = ProtocolIssuer(tls=True)
        self.addCleanup(self.issuer.close)
        self.configuration = OidcClientConfiguration(
            context_id="issuer-deadline-proof",
            issuer=self.issuer.url,
            discovery_url=self.issuer.url + "/.well-known/openid-configuration",
            client_id=self.issuer.client_id,
            redirect_uri="http://127.0.0.1:31337/callback",
            signing_algorithm="ES256",
            resource=self.issuer.resource,
            tls_ca_file=self.issuer.ca_file,
        )
        self.fault = None
        self.fault_path = "/.well-known/openid-configuration"
        self.response_started = threading.Event()
        self.response_finished = threading.Event()
        self.last_headers = {}
        self.entered = threading.Condition()
        self.gated_requests = 0
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        owner = self
        handler = self.issuer.server.RequestHandlerClass
        original = handler.send_json

        def send_json(request, payload, *, status=200, chunked=False):
            owner.last_headers = dict(request.headers)
            fault = owner.fault if request.path == owner.fault_path else None
            try:
                if fault is None:
                    original(request, payload, status=status, chunked=chunked)
                    return
                owner.response_started.set()
                if fault == "gate":
                    with owner.entered:
                        owner.gated_requests += 1
                        owner.entered.notify_all()
                    owner.release.wait(timeout=5)
                    original(request, payload, status=status, chunked=chunked)
                    return
                body = json.dumps(payload).encode()
                header = (
                    f"HTTP/1.1 {status} OK\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n"
                ).encode()
                if fault == "headers":
                    streamed, remainder = header, body
                else:
                    request.wfile.write(header)
                    request.wfile.flush()
                    streamed, remainder = body, b""
                for byte in streamed:
                    if owner.release.wait(timeout=0.03):
                        return
                    request.wfile.write(bytes([byte]))
                    request.wfile.flush()
                request.wfile.write(remainder)
            except OSError, ssl.SSLError:
                pass
            finally:
                if fault is not None:
                    owner.response_finished.set()

        handler.send_json = send_json

    @contextlib.contextmanager
    def children(self):
        original = transport.subprocess.Popen
        children, launches = [], []

        def launch(*args, **kwargs):
            child = original(*args, **kwargs)
            children.append(child)
            launches.append((args, kwargs.get("env")))
            return child

        try:
            with patch.object(transport.subprocess, "Popen", side_effect=launch):
                yield children, launches
        finally:
            live = [child for child in children if child.poll() is None]
            for child in live:
                child.kill()
                child.wait(timeout=2)
            self.assertTrue(children, "The issuer transport must use its owned worker.")
            self.assertFalse(live, "Request completion must reap its worker before returning.")

    def document(self):
        with transport.issuer_client(self.configuration) as client:
            return transport.issuer_document(client, self.configuration.discovery_url)

    def callback(self, challenge):
        trust = ssl.create_default_context(cafile=self.issuer.ca_file)
        with httpx2.Client(
            verify=trust, trust_env=False, follow_redirects=False, timeout=2
        ) as client:
            response = client.get(challenge.authorization_url)
            self.assertEqual(response.status_code, 302)
            return response.headers["Location"]

    def assert_drip_deadline(self, fault):
        self.fault = fault
        started = time.monotonic()
        output = io.StringIO()
        with (
            patch.object(transport, "ISSUER_REQUEST_TIMEOUT_SECONDS", 0.5),
            self.children(),
            contextlib.redirect_stderr(output),
            self.assertRaises(ManagedAuthenticationError),
        ):
            self.document()
        elapsed = time.monotonic() - started
        self.assertTrue(self.response_started.is_set(), "The TLS peer must actually send data.")
        self.assertLess(elapsed, 1.5, "Active response bytes must not renew the whole deadline.")
        self.release.set()
        self.assertTrue(self.response_finished.wait(timeout=2))
        self.assertEqual(output.getvalue(), "")

    def test_real_tls_header_drip_expires_and_worker_is_reaped(self):
        self.assert_drip_deadline("headers")

    def test_real_tls_body_drip_expires_and_worker_is_reaped(self):
        self.assert_drip_deadline("body")

    def test_stalled_dns_is_killed_and_reaped_within_request_deadline(self):
        with tempfile.TemporaryDirectory(prefix="issuer-stalled-dns-") as directory:
            wrapper = Path(directory) / "resolver_fault.py"
            marker = Path(directory) / "resolver-entered"
            wrapper.write_text(
                "import runpy, socket, time\n"
                "from pathlib import Path\n"
                "def stalled(*args, **kwargs):\n"
                f"    Path({str(marker)!r}).write_text('entered')\n"
                "    time.sleep(5)\n"
                "    raise socket.gaierror('Synthetic resolver wait ended.')\n"
                "socket.getaddrinfo = stalled\n"
                f"runpy.run_path({str(transport.ISSUER_WORKER_PATH)!r}, run_name='__main__')\n"
            )
            started = time.monotonic()
            with (
                patch.object(transport, "ISSUER_WORKER_PATH", wrapper),
                patch.object(transport, "ISSUER_REQUEST_TIMEOUT_SECONDS", 0.5),
                self.children(),
                self.assertRaises(ManagedAuthenticationError),
            ):
                self.document()
            self.assertLess(time.monotonic() - started, 1.5)
            self.assertTrue(marker.exists(), "The worker must actually enter name resolution.")
            self.assertFalse(self.response_started.is_set())

    def test_timeout_after_token_consumption_cannot_retry_or_publish_late_login(self):
        relying = OidcRelyingClient(self.configuration)
        callback = self.callback(relying.begin())
        self.fault, self.fault_path = "gate", "/token"
        with (
            patch.object(transport, "ISSUER_REQUEST_TIMEOUT_SECONDS", 0.5),
            self.children() as (children, _),
        ):
            with self.assertRaises(ManagedAuthenticationError):
                relying.complete(callback)
            self.assertTrue(self.response_started.is_set())
            self.assertFalse(self.release.is_set())
            self.assertEqual(self.issuer.token_requests, 1)
            self.assertEqual(len(children), 1)
            with self.assertRaises(ManagedAuthenticationError):
                relying.complete(callback)
            self.assertEqual(len(children), 1, "Consumed login must not start another exchange.")
            self.release.set()
            self.assertTrue(self.response_finished.wait(timeout=2))
            with self.assertRaises(ManagedAuthenticationError):
                relying.complete(callback)
            self.assertEqual(self.issuer.token_requests, 1)
        self.fault = None
        self.assertEqual(self.document()["issuer"], self.issuer.url)

    def test_transport_close_kills_active_worker_and_caller_reaps_it(self):
        self.fault = "gate"
        client = transport.issuer_client(self.configuration)
        self.addCleanup(client.close)
        with self.children() as (children, _), ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(
                transport.issuer_document, client, self.configuration.discovery_url
            )
            self.assertTrue(self.response_started.wait(timeout=2))
            started = time.monotonic()
            client.close()
            self.assertLess(time.monotonic() - started, 1)
            with self.assertRaises(ManagedAuthenticationError):
                result.result(timeout=2)
            self.assertFalse(self.release.is_set())
            self.assertTrue(all(child.poll() is not None for child in children))
            self.release.set()
        self.assertTrue(self.response_finished.wait(timeout=2))

    def test_capacity_rejects_immediately_without_starting_or_queueing_an_extra_worker(self):
        self.fault = "gate"
        capacity = transport.MAX_CONCURRENT_ISSUER_REQUESTS
        with (
            self.children() as (children, _),
            ThreadPoolExecutor(max_workers=capacity) as executor,
        ):
            pending = [executor.submit(self.document) for _ in range(capacity)]
            try:
                with self.entered:
                    self.assertTrue(
                        self.entered.wait_for(lambda: self.gated_requests == capacity, timeout=3)
                    )
                self.assertEqual(len(children), capacity)
                started = time.monotonic()
                with self.assertRaises(ManagedAuthenticationError):
                    self.document()
                self.assertLess(time.monotonic() - started, 0.5)
                self.assertEqual(len(children), capacity)
            finally:
                self.release.set()
            for request in pending:
                self.assertEqual(request.result(timeout=3)["issuer"], self.issuer.url)
        self.assertEqual(self.document()["issuer"], self.issuer.url)

    def test_synchronous_authlib_request_works_inside_running_event_loop_without_secret_arguments(
        self,
    ):
        marker = "synthetic-private-request-header"

        async def request():
            with transport.issuer_client(self.configuration) as client:
                client.headers["X-Private-Test"] = marker
                return transport.issuer_document(client, self.configuration.discovery_url)

        with self.children() as (_, launches):
            result = asyncio.run(request())
        self.assertEqual(result["issuer"], self.issuer.url)
        self.assertEqual(self.last_headers["X-Private-Test"], marker)
        for args, environment in launches:
            self.assertIn("-B", args[0][1:-1], "Keep bytecode out of the signed runtime.")
            self.assertNotIn(marker, repr(args))
            self.assertNotIn(marker, repr(environment))
            self.assertNotIn(self.issuer.url, repr(args))
