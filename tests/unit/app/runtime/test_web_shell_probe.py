from __future__ import annotations

import threading
import time
import unittest
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.web_shell import installed_endpoints as endpoints
from branespace.app.runtime.web_shell.processes import WebShellLaunchError


class WebShellProbeTests(unittest.TestCase):
    def _serve(self, respond):
        requests = self.requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                requests.append(self.path)
                # The probe can close a rejected or expired response.
                with suppress(OSError):
                    respond(self)

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server.server_port

    def test_slow_status_within_startup_budget_is_requested_once(self):
        def respond(handler):
            if handler.path == "/api/v1/status":
                time.sleep(0.2)
            handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

        port = self._serve(respond)
        with (
            patch.object(endpoints, "WEB_SHELL_PROBE_TIMEOUT_SECONDS", 0.1),
            patch.object(endpoints, "WEB_SHELL_STARTUP_TIMEOUT_SECONDS", 1.0),
        ):
            endpoints._probe_shell(port)
        self.assertEqual(self.requests, ["/", "/api/v1/status"])

    def test_second_target_cannot_spend_a_second_startup_budget(self):
        elapsed = 0.0

        def respond(handler):
            nonlocal elapsed
            elapsed += endpoints.WEB_SHELL_STARTUP_TIMEOUT_SECONDS * 0.6
            handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

        port = self._serve(respond)
        clock = SimpleNamespace(monotonic=lambda: elapsed, sleep=time.sleep)
        with patch.object(endpoints, "time", clock), self.assertRaises(WebShellLaunchError):
            endpoints._probe_shell(port)
        self.assertEqual(self.requests, ["/", "/api/v1/status"])

    def test_trickling_headers_and_body_cannot_extend_the_shared_deadline(self):
        for prefix in (
            b"HTTP/1.1 200 OK\r\nX-Partial: ",
            b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n",
        ):
            with self.subTest(prefix=prefix):

                def respond(handler, prefix=prefix):
                    if handler.path == "/":
                        handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
                        return
                    handler.wfile.write(prefix)
                    for _ in range(100):
                        handler.wfile.write(b"x")
                        time.sleep(0.02)

                port = self._serve(respond)
                start = time.monotonic()
                with (
                    patch.object(endpoints, "WEB_SHELL_STARTUP_TIMEOUT_SECONDS", 0.25),
                    self.assertRaises(WebShellLaunchError),
                ):
                    endpoints._probe_shell(port)
                self.assertLess(time.monotonic() - start, 1.0)
                self.assertEqual(self.requests, ["/", "/api/v1/status"])

    def test_silent_stall_after_a_late_body_byte_uses_the_original_deadline(self):
        stalled = threading.Event()
        release = threading.Event()

        def respond(handler):
            if handler.path == "/":
                handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
                return
            handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nx")
            time.sleep(0.36)
            handler.wfile.write(b"y")
            stalled.set()
            release.wait(2.0)

        port = self._serve(respond)
        self.addCleanup(release.set)
        with patch.object(endpoints, "WEB_SHELL_STARTUP_TIMEOUT_SECONDS", 0.5):
            start = time.monotonic()
            with self.assertRaises(WebShellLaunchError):
                endpoints._probe_shell(port)
            elapsed = time.monotonic() - start
        self.assertTrue(stalled.is_set())
        self.assertEqual(self.requests, ["/", "/api/v1/status"])
        # A per-read timeout alone would expire around 0.86 s.
        self.assertLess(elapsed, 0.70)

    def test_partial_or_ambiguous_status_is_retried_before_readiness(self):
        complete = b"Content-Length: 2\r\n\r\n{}"
        rejected = (
            b"",
            b"Content-Le",
            b"Content-Length: 0\r\n",
            b"Connection: close\r\n\r\n{",
            b"Content-Length: 0\r\n\r\n",
            b"Content-Length: 2\r\n" + complete,
            b"Content-Length: 1\r\n" + complete,
            b"Transfer-Encoding: identity\r\n" + complete,
            b"Transfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n",
        )
        responses = iter((complete, *rejected, complete))
        port = self._serve(
            lambda handler: handler.wfile.write(b"HTTP/1.1 200 OK\r\n" + next(responses))
        )
        with (
            patch.object(endpoints, "WEB_SHELL_PROCESS_POLL_SECONDS", 0.01),
            patch.object(endpoints, "WEB_SHELL_STARTUP_TIMEOUT_SECONDS", 1.5),
        ):
            endpoints._probe_shell(port)
        self.assertEqual(self.requests, ["/"] + ["/api/v1/status"] * (len(rejected) + 1))

    def test_retries_errors_and_rejects_oversize_or_incomplete_responses(self):
        responses = iter(
            [
                b"",  # Closed before headers.
                b"HTTP/1.1 503 Retry\r\nContent-Length: 0\r\n\r\n",
                b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nxxx",
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nx",
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}",
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}",
            ]
        )
        port = self._serve(lambda handler: handler.wfile.write(next(responses)))
        with (
            patch.object(endpoints, "MAX_PROBE_BODY_BYTES", 2),
            patch.object(endpoints, "WEB_SHELL_STARTUP_TIMEOUT_SECONDS", 1.5),
        ):
            endpoints._probe_shell(port)
        self.assertEqual(self.requests, ["/"] * 5 + ["/api/v1/status"])
