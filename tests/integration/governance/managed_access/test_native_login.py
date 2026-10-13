from __future__ import annotations

import contextlib
import http.client
import io
import socket
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.parse import urlsplit

from branespace.app.runtime.managed.login import NativeManagedLogin
from branespace.app.services.governance.managed_access.config import (
    ManagedAuthenticationError,
    OidcClientConfiguration,
)

from .issuer_fixture import ProtocolIssuer


class NativeManagedLoginTests(unittest.TestCase):
    def setUp(self):
        self.issuer = ProtocolIssuer()
        self.addCleanup(self.issuer.close)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        self.configuration = OidcClientConfiguration(
            context_id="native-login-proof",
            issuer=self.issuer.url,
            discovery_url=self.issuer.url + "/.well-known/openid-configuration",
            client_id=self.issuer.client_id,
            redirect_uri=f"http://127.0.0.1:{port}/oidc/callback",
            signing_algorithm="ES256",
            resource=self.issuer.resource,
            allow_insecure_loopback=True,
            login_timeout_seconds=5,
        )

    def request(self, url, *, host=None):
        parsed = urlsplit(url)
        client = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
        try:
            headers = {"Host": host} if host is not None else {}
            client.request("GET", parsed.path + "?" + parsed.query, headers=headers)
            response = client.getresponse()
            return response.status, dict(response.getheaders()), response.read().decode()
        finally:
            client.close()

    def challenge(self, login):
        urls = []
        login.open_browser(lambda url: urls.append(url) or True)
        self.assertEqual(len(urls), 1)
        return self.issuer.callback(urls[0])

    def test_real_listener_completes_once_and_never_logs_callback_credentials(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output), NativeManagedLogin(self.configuration) as login:
            callback = self.challenge(login)
            status, headers, body = self.request(callback)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            result = login.wait()
            self.assertEqual(result.identity.subject, "case-Sensitive-Subject")
            self.assertNotIn(result.access_token, body)
            self.assertNotIn(result.access_token, repr(result))
            self.assertEqual(self.request(callback)[0], 400)
            self.assertEqual(self.issuer.token_requests, 1)
        self.assertEqual(output.getvalue(), "")
        with self.assertRaises(ManagedAuthenticationError):
            login.wait()

    def test_wrong_host_path_state_and_duplicate_state_cannot_consume_valid_login(self):
        with NativeManagedLogin(self.configuration) as login:
            callback = self.challenge(login)
            for invalid, host in (
                (callback, "attacker.invalid"),
                (callback.replace("/oidc/callback", "/wrong"), None),
                (callback + "&state=duplicate", None),
                (self.configuration.redirect_uri + "?state=unknown&code=unknown", None),
            ):
                self.assertEqual(self.request(invalid, host=host)[0], 400)
            self.assertEqual(self.issuer.token_requests, 0)
            self.assertEqual(self.request(callback)[0], 200)

    def test_concurrent_callbacks_do_not_exchange_twice(self):
        with NativeManagedLogin(self.configuration) as login:
            callback = self.challenge(login)
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda _: self.request(callback)[0], range(2)))
            self.assertEqual(sorted(results), [200, 400])
            self.assertEqual(self.issuer.token_requests, 1)

    def test_close_during_exchange_does_not_wait_for_issuer_or_publish_late_login(self):
        exchange_entered = threading.Event()
        release_exchange = threading.Event()
        handler = self.issuer.server.RequestHandlerClass
        original_post = handler.do_POST

        def gated_post(request):
            exchange_entered.set()
            release_exchange.wait(timeout=5)
            original_post(request)

        handler.do_POST = gated_post
        try:
            with NativeManagedLogin(self.configuration) as login:
                callback = self.challenge(login)
                with ThreadPoolExecutor(max_workers=2) as executor:
                    result = executor.submit(self.request, callback)
                    self.assertTrue(exchange_entered.wait(timeout=2))
                    closing = executor.submit(login.close)
                    try:
                        closing.result(timeout=2)
                        self.assertFalse(release_exchange.is_set())
                    finally:
                        release_exchange.set()
                    self.assertEqual(result.result(timeout=5)[0], 400)
                with self.assertRaises(ManagedAuthenticationError):
                    login.wait()
                self.assertEqual(self.issuer.token_requests, 1)
        finally:
            release_exchange.set()
            handler.do_POST = original_post

    def test_busy_callback_port_fails_before_browser_or_issuer_requests(self):
        with (
            NativeManagedLogin(self.configuration),
            self.assertRaises(ManagedAuthenticationError),
            NativeManagedLogin(self.configuration),
        ):
            self.fail("The occupied callback was replaced.")
        self.assertEqual(self.issuer.token_requests, 0)

    def test_failed_browser_and_timeout_require_new_ceremony(self):
        with NativeManagedLogin(replace(self.configuration, login_timeout_seconds=1)) as login:
            with self.assertRaisesRegex(ManagedAuthenticationError, "external sign-in browser"):
                login.open_browser(lambda _url: False)
            with self.assertRaises(ManagedAuthenticationError):
                login.open_browser(lambda _url: True)
            with self.assertRaisesRegex(ManagedAuthenticationError, "timed out"):
                login.wait()

    def test_callback_must_be_numeric_loopback_with_explicit_port(self):
        for callback in (
            "https://example.invalid/callback",
            "https://127.0.0.1:31337/callback",
            "http://127.0.0.1/callback",
            "http://127.0.0.1:31337",
        ):
            with self.subTest(callback=callback), self.assertRaises(ManagedAuthenticationError):
                NativeManagedLogin(replace(self.configuration, redirect_uri=callback))
