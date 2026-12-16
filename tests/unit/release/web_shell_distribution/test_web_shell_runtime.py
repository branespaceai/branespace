from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import importlib.util
import json
import os
import queue
import select
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from branespace.app.runtime.web_shell.protocol import WEB_SHELL_READY_TIMEOUT_SECONDS
from tests.unit.release.web_shell_distribution.web_shell_fixtures import (
    WebShellArtifactFixture,
    materialize_artifact,
)
from tools.web_shell.artifact import web_shell_artifact
from tools.web_shell.artifact._web_shell_artifact_support import REPOSITORY_ROOT, runtime_module

_HTTP_RUNTIME: ModuleType | None = None
_SUPERVISED_SHELL_BOOTSTRAP = (
    "import runpy,sys;"
    "root=sys.argv.pop(1);"
    "sys.path.insert(0,root);"
    "runpy.run_path(root+'/server.py',run_name='__main__')"
)


class _CoreHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    captures: queue.Queue[dict[str, object]] = queue.Queue()

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.captures.put(
            {
                "body": body,
                "headers": dict(self.headers.items()),
                "method": self.command,
                "path": self.path,
                "shell_host_values": self.headers.get_all("Branespace-Shell-Host"),
            }
        )
        response = b'{"proxied":true}'
        self.send_response_only(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.send_header("Cache-Control", "public")
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, _format: str, *args: object) -> None:
        pass


class _StreamingCoreHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    first_sent = threading.Event()
    release_second = threading.Event()

    def do_GET(self) -> None:  # noqa: N802
        self.send_response_only(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(b"first")
        self.wfile.flush()
        self.first_sent.set()
        self.release_second.wait(timeout=2)
        self.wfile.write(b"second")
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, _format: str, *args: object) -> None:
        pass


class WebShellRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = WebShellArtifactFixture()
        self.built = web_shell_artifact.build_artifact(self.fixture.spec("shell.tar.gz"))
        self.artifact_root = materialize_artifact(
            self.built.path,
            self.fixture.root / "materialized",
        )
        self.core = ThreadingHTTPServer(("127.0.0.1", 0), _CoreHandler)
        self.core_thread = threading.Thread(target=self.core.serve_forever, daemon=True)
        self.core_thread.start()
        self.shell = _runtime_http().create_server(
            artifact_root=self.artifact_root,
            host="127.0.0.1",
            port=_unused_loopback_port(),
            core_origin=f"http://127.0.0.1:{self.core.server_address[1]}",
        )
        self.shell_thread = threading.Thread(target=self.shell.serve_forever, daemon=True)
        self.shell_thread.start()

    def tearDown(self) -> None:
        self.shell.shutdown()
        self.shell.server_close()
        self.shell_thread.join(timeout=2)
        self.core.shutdown()
        self.core.server_close()
        self.core_thread.join(timeout=2)
        self.fixture.close()

    def test_static_get_head_spa_cache_mime_security_and_host_bounds(self) -> None:
        original_index = (self.artifact_root / "dist/index.html").read_bytes()
        response, body = self._request("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertIn(b"doctype html", body)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(response.getheader("Content-Length"), str(len(body)))
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.getheader("Cross-Origin-Resource-Policy"), "same-origin")
        policy = response.getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", policy)
        self.assertIn("script-src 'self'", policy)
        self.assertIn("frame-src 'self'", policy)
        self.assertEqual(response.getheader("X-Frame-Options"), "DENY")
        script_sources = policy.split("script-src ", 1)[1].split(";", 1)[0]
        self.assertNotIn("nonce-", script_sources)
        self.assertNotIn("unsafe-eval", script_sources)
        self.assertNotIn("blob:", script_sources)
        self.assertNotIn("data:", script_sources)

        second_response, second_body = self._request("GET", "/")
        self.assertEqual(second_response.status, 200)
        self.assertEqual(second_body, body)

        head_response, head_body = self._request("HEAD", "/")
        self.assertEqual(head_response.status, 200)
        self.assertEqual(head_body, b"")
        self.assertEqual(head_response.getheader("Content-Length"), str(len(body)))
        self.assertEqual(body, original_index)

        response, body = self._request("HEAD", "/assets/app-12345678.js")
        self.assertEqual(response.status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(response.getheader("Content-Type"), "text/javascript; charset=utf-8")
        self.assertEqual(
            response.getheader("Cache-Control"),
            "public, max-age=31536000, immutable",
        )
        self.assertNotIn("nonce-", response.getheader("Content-Security-Policy"))

        response, body = self._request("GET", "/sessions/fixture", headers={"Accept": "text/html"})
        self.assertEqual(response.status, 200)
        self.assertIn(b"doctype html", body)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(body, original_index)
        self.assertEqual((self.artifact_root / "dist/index.html").read_bytes(), original_index)
        self.assertEqual(
            self._request("GET", "/missing.js", headers={"Accept": "text/html"})[0].status, 404
        )
        self.assertEqual(self._request("GET", "/%2e%2e/server.py")[0].status, 404)
        self.assertEqual(self._request("POST", "/", body=b"ignored")[0].status, 405)

        connection = http.client.HTTPConnection(*self.shell.server_address, timeout=2)
        connection.putrequest("GET", "/", skip_host=True)
        connection.putheader("Host", "attacker.invalid")
        connection.endheaders()
        rejected = connection.getresponse()
        self.assertEqual(rejected.status, 421)
        rejected.read()
        connection.close()

    def test_restart_adopts_the_same_already_activated_listener(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        server = _runtime_http().create_server_from_listener(
            artifact_root=self.artifact_root,
            listener=listener,
            core_origin=f"http://127.0.0.1:{self.core.server_address[1]}",
            allow_activated=True,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection(*server.server_address, timeout=2)
            connection.request("GET", "/")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b"doctype html", response.read())
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_plugin_view_host_is_exact_non_fallback_and_has_child_only_policy(self) -> None:
        expected = (self.artifact_root / "dist/plugin-view-host.html").read_bytes()
        response, body = self._request("GET", "/plugin-view-host.html")

        self.assertEqual(response.status, 200)
        self.assertEqual(body, expected)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(response.getheader("X-Frame-Options"), "SAMEORIGIN")
        policy = response.getheader("Content-Security-Policy")
        self.assertIn("script-src 'unsafe-inline' 'unsafe-eval'", policy)
        self.assertIn("frame-ancestors 'self'", policy)
        script_sources = policy.split("script-src ", 1)[1].split(";", 1)[0]
        for forbidden in ("'self'", "nonce-", "sha256-", "blob:", "data:"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, script_sources)
        head, head_body = self._request("HEAD", "/plugin-view-host.html")
        self.assertEqual(head.status, 200)
        self.assertEqual(head_body, b"")
        self.assertEqual(head.getheader("Content-Length"), str(len(expected)))
        self.assertEqual(
            self._request("GET", "/plugin-view-host.html?unexpected=1")[0].status,
            404,
        )

    def test_plugin_app_hosts_bind_shared_bootstrap_and_keep_worker_authority_separate(
        self,
    ) -> None:
        bootstrap = (self.artifact_root / "dist/plugin-app-bootstrap.js").read_bytes()
        digest = base64.b64encode(hashlib.sha256(bootstrap).digest()).decode("ascii")
        for name, workers in (
            ("plugin-app-host.html", "'none'"),
            ("plugin-worker-app-host.html", "blob:"),
        ):
            with self.subTest(name=name):
                response, body = self._request("GET", f"/{name}")
                self.assertEqual(response.status, 200)
                self.assertEqual(body, (self.artifact_root / "dist" / name).read_bytes())
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.assertEqual(response.getheader("X-Frame-Options"), "SAMEORIGIN")
                self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
                policy = response.getheader("Content-Security-Policy")
                self.assertIn(f"script-src 'sha256-{digest}' 'unsafe-eval'", policy)
                self.assertIn(f"worker-src {workers}", policy)
                self.assertIn("connect-src 'none'", policy)
                self.assertIn("img-src data: blob:", policy)
                self.assertIn("font-src blob:; media-src blob:", policy)
                head, head_body = self._request("HEAD", f"/{name}")
                self.assertEqual(head.status, 200)
                self.assertEqual(head_body, b"")
                self.assertEqual(head.getheader("Content-Length"), str(len(body)))
                for path in (f"/{name}?unexpected=1", f"/{name}?", f"/%70{name[1:]}"):
                    self.assertEqual(self._request("GET", path)[0].status, 404)
                self.assertEqual(self._request("POST", f"/{name}", body=b"")[0].status, 405)

        response, body = self._request("GET", "/plugin-app-bootstrap.js")
        self.assertEqual(body, bootstrap)
        self.assertEqual(response.getheader("Content-Type"), "text/javascript; charset=utf-8")
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "*")
        self.assertEqual(response.getheader("Cross-Origin-Resource-Policy"), "cross-origin")
        for path in ("/plugin-app-bootstrap.js?unexpected=1", "/%70lugin-app-bootstrap.js"):
            self.assertEqual(self._request("GET", path)[0].status, 404)
        (self.artifact_root / "dist/plugin-app-host.html").unlink()
        self.assertNotEqual(self._request("GET", "/plugin-app-host.html")[0].status, 200)

    def test_proxy_preserves_method_path_body_and_security_headers_without_caching(self) -> None:
        request_body = b'{"secret_reference":"vault:item"}'
        headers = {
            "Authorization": "Bearer opaque-test-token",
            "Branespace-Presenter-Session-Id": "presenter-session",
            "Content-Type": "application/json",
            "Idempotency-Key": "fixture-idempotency",
            "Origin": f"http://127.0.0.1:{self.shell.server_address[1]}",
            "Branespace-Shell-Host": "attacker.invalid:9999",
        }
        response, body = self._request(
            "POST",
            "/api/v1/fixture?order=exact%20bytes",
            body=request_body,
            headers=headers,
        )
        self.assertEqual(response.status, 201)
        self.assertEqual(body, b'{"proxied":true}')
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertIsNone(response.getheader("Authorization"))
        self.assertNotIn("nonce-", response.getheader("Content-Security-Policy"))
        self.assertNotIn(b"branespace-shell-csp-nonce", body)

        captured = _CoreHandler.captures.get(timeout=1)
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["path"], "/api/v1/fixture?order=exact%20bytes")
        self.assertEqual(captured["body"], request_body)
        self.assertEqual(captured["headers"]["Authorization"], headers["Authorization"])
        self.assertEqual(captured["headers"]["Origin"], headers["Origin"])
        self.assertEqual(captured["headers"]["Idempotency-Key"], headers["Idempotency-Key"])
        self.assertEqual(
            captured["headers"]["Branespace-Presenter-Session-Id"],
            headers["Branespace-Presenter-Session-Id"],
        )
        self.assertEqual(
            captured["headers"]["Host"],
            f"127.0.0.1:{self.core.server_address[1]}",
        )
        self.assertEqual(
            captured["shell_host_values"],
            [f"127.0.0.1:{self.shell.server_address[1]}"],
        )

    def test_setup_waits_for_response_headers_once_and_preserves_other_io_timeouts(self) -> None:
        calls = []

        def delayed(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length", "0")))
            calls.append((handler.command, handler.path))
            delay_body = handler.headers.get("X-Test-Delay") == "body"
            close = handler.headers.get("X-Test-Close") == "yes"
            if not delay_body:
                time.sleep(0.4)
            with contextlib.suppress(ConnectionError):
                handler.send_response_only(200)
                handler.send_header("Content-Length", "2")
                if close:
                    handler.send_header("Connection", "close")
                handler.end_headers()
                if delay_body:
                    time.sleep(0.4)
                handler.wfile.write(b"{}")
            handler.close_connection = close

        cases = (
            ("POST", "/api/v1/storage-setup/inspect", 200),
            ("POST", "/api/v1/onboarding/prepare-provider", 200),
            ("POST", "/api/v1/onboarding/apply", 200),
            ("POST", "/api/v1/onboarding/apply-chat-only", 200),
            ("GET", "/api/v1/onboarding/apply", 502),
            ("POST", "/api/v1/onboarding/apply?other=1", 502),
            ("POST", "/api/v1/storage-setup/create", 502),
        )
        runtime = _runtime_http()
        with (
            patch.object(runtime, "PROXY_TIMEOUT_SECONDS", 0.15),
            patch.object(runtime, "SETUP_RESPONSE_TIMEOUT_SECONDS", 3.0),
            patch.object(_CoreHandler, "do_POST", delayed),
            patch.object(_CoreHandler, "do_GET", delayed, create=True),
        ):
            for method, path, status in cases:
                with self.subTest(method=method, path=path):
                    response, body = self._request(method, path)
                    self.assertEqual(response.status, status)
                    self.assertEqual(body, b"{}" if status == 200 else b"Core is unavailable.")
            for close in ("yes", "no"):
                with self.subTest(close=close), self.assertRaises(http.client.IncompleteRead):
                    self._request(
                        "POST",
                        "/api/v1/onboarding/apply",
                        headers={"X-Test-Delay": "body", "X-Test-Close": close},
                    )
        self.assertEqual(
            calls,
            [(method, path) for method, path, _ in cases]
            + [("POST", "/api/v1/onboarding/apply")] * 2,
        )

    def test_preparation_credential_is_forwarded_only_for_one_exact_activation(self) -> None:
        path = "/api/v1/plugins/ai.branespace.cutroom/activate"
        header = "Branespace-Preparation-Token"
        seed = "p" * 42 + "A"
        self.assertEqual(self._request("POST", path, headers={header: seed})[0].status, 201)
        captured = _CoreHandler.captures.get(timeout=1)
        self.assertEqual(captured["headers"][header], seed)
        for method, target, tokens in (
            ("GET", path, [seed]),
            ("POST", "/" + path, [seed]),
            ("POST", path + "?", [seed]),
            ("POST", "/api/v1/plugins/alias/../ai.branespace.cutroom/activate", [seed]),
            ("GET", "/plugin-app-host.html", [seed]),
            ("POST", path, [seed, seed]),
            ("POST", path, ["short"]),
        ):
            with self.subTest(method=method, path=target, count=len(tokens)):
                fields = "".join(f"{header}: {value}\r\n" for value in tokens)
                raw = (
                    f"{method} {target} HTTP/1.1\r\nHost: 127.0.0.1:{self.shell.server_port}\r\n"
                    f"{fields}Content-Length: 0\r\n\r\n"
                )
                self.assertTrue(self._raw_exchange(raw.encode("ascii")).startswith(b"HTTP/1.1 400"))
        self.assertTrue(_CoreHandler.captures.empty())

    def test_rejections_close_before_unread_body_can_be_reparsed(self) -> None:
        expected_host = f"127.0.0.1:{self.shell.server_address[1]}"
        smuggled = (
            b"POST /api/v1/fixture HTTP/1.1\r\n"
            + f"Host: {expected_host}\r\n".encode("ascii")
            + b"Content-Length: 0\r\n\r\n"
        )
        cases = (
            (
                "unsupported static method",
                405,
                f"POST / HTTP/1.1\r\nHost: {expected_host}\r\n".encode("ascii")
                + f"Content-Length: {len(smuggled)}\r\n\r\n".encode("ascii")
                + smuggled,
            ),
            (
                "misdirected host",
                421,
                b"POST / HTTP/1.1\r\nHost: attacker.invalid\r\n"
                + f"Content-Length: {len(smuggled)}\r\n\r\n".encode("ascii")
                + smuggled,
            ),
            (
                "oversized proxy body",
                413,
                f"POST /api/v1/fixture HTTP/1.1\r\nHost: {expected_host}\r\n".encode("ascii")
                + f"Content-Length: {_runtime_http().MAX_PROXY_REQUEST_BYTES + 1}\r\n\r\n".encode(
                    "ascii"
                )
                + smuggled,
            ),
        )
        for label, status, request in cases:
            with self.subTest(label=label):
                _drain_core_captures()
                response = self._raw_exchange(request)
                self.assertTrue(response.startswith(f"HTTP/1.1 {status} ".encode("ascii")))
                self.assertIn(b"Connection: close\r\n", response)
                self.assertEqual(response.count(b"HTTP/1.1 "), 1)
                with self.assertRaises(queue.Empty):
                    _CoreHandler.captures.get(timeout=0.05)

    def test_static_get_with_a_body_is_rejected_and_cannot_desynchronize(self) -> None:
        expected_host = f"127.0.0.1:{self.shell.server_address[1]}"
        smuggled = (
            b"POST /api/v1/fixture HTTP/1.1\r\n"
            + f"Host: {expected_host}\r\n".encode("ascii")
            + b"Content-Length: 0\r\n\r\n"
        )
        request = (
            f"GET / HTTP/1.1\r\nHost: {expected_host}\r\n".encode("ascii")
            + f"Content-Length: {len(smuggled)}\r\n\r\n".encode("ascii")
            + smuggled
        )
        _drain_core_captures()

        response = self._raw_exchange(request)

        self.assertTrue(response.startswith(b"HTTP/1.1 400 "))
        self.assertIn(b"Connection: close\r\n", response)
        self.assertEqual(response.count(b"HTTP/1.1 "), 1)
        with self.assertRaises(queue.Empty):
            _CoreHandler.captures.get(timeout=0.05)

    def test_proxy_streams_before_the_upstream_response_completes(self) -> None:
        streaming_core = ThreadingHTTPServer(("127.0.0.1", 0), _StreamingCoreHandler)
        streaming_thread = threading.Thread(target=streaming_core.serve_forever, daemon=True)
        streaming_thread.start()
        shell = _runtime_http().create_server(
            artifact_root=self.artifact_root,
            host="127.0.0.1",
            port=_unused_loopback_port(),
            core_origin=f"http://127.0.0.1:{streaming_core.server_address[1]}",
        )
        shell_thread = threading.Thread(target=shell.serve_forever, daemon=True)
        shell_thread.start()
        try:
            connection = http.client.HTTPConnection(*shell.server_address, timeout=2)
            connection.request("GET", "/api/v1/events")
            response = connection.getresponse()
            first: queue.Queue[bytes] = queue.Queue()
            reader = threading.Thread(target=lambda: first.put(response.read(5)), daemon=True)
            reader.start()
            self.assertTrue(_StreamingCoreHandler.first_sent.wait(timeout=1))
            self.assertEqual(first.get(timeout=1), b"first")
            _StreamingCoreHandler.release_second.set()
            self.assertEqual(response.read(), b"second")
            reader.join(timeout=1)
            connection.close()
        finally:
            _StreamingCoreHandler.release_second.set()
            shell.shutdown()
            shell.server_close()
            shell_thread.join(timeout=2)
            streaming_core.shutdown()
            streaming_core.server_close()
            streaming_thread.join(timeout=2)

    def test_runtime_rejects_unsafe_origins_symlinks_and_post_start_asset_mutation(self) -> None:
        for origin in (
            "http://localhost:8765",
            "http://127.0.0.1:8765/path",
            "http://user:secret@127.0.0.1:8765",
            "https://127.0.0.1:8765",
        ):
            with (
                self.subTest(origin=origin),
                self.assertRaisesRegex(
                    runtime_module().ArtifactError,
                    "Core origin",
                ),
            ):
                _runtime_http().parse_core_origin(origin)

        target = self.artifact_root / "dist/assets/app-12345678.js"
        target.unlink()
        target.write_text("mutated", encoding="utf-8")
        response, body = self._request("GET", "/assets/app-12345678.js")
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"mutated", body)

        second_root = materialize_artifact(self.built.path, self.fixture.root / "unsafe-root")
        unsafe = second_root / "dist/assets/app-12345678.js"
        unsafe.unlink()
        unsafe.symlink_to(second_root / "manifest.json")
        with self.assertRaises(runtime_module().ArtifactError):
            _runtime_http().create_server(
                artifact_root=second_root,
                host="127.0.0.1",
                port=_unused_loopback_port(),
                core_origin=f"http://127.0.0.1:{self.core.server_address[1]}",
            )

    def test_shutdown_closes_the_listener_and_runtime_owns_no_core_child(self) -> None:
        address = self.shell.server_address
        self.shell.shutdown()
        self.shell.server_close()
        self.shell_thread.join(timeout=2)
        self.assertFalse(self.shell_thread.is_alive())
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
            connection.settimeout(0.25)
            self.assertNotEqual(connection.connect_ex(address), 0)

    def test_supervised_listener_ready_frame_and_parent_death_protocol(self) -> None:
        for parent_signal in (b"", b"parent-lost"):
            with self.subTest(parent_signal=parent_signal):
                process, ready_read, parent_write, port = self._spawn_supervised_shell()
                try:
                    try:
                        ready, ready_bytes = _read_ready_frame(ready_read)
                    except AssertionError as exc:
                        stdout, stderr = process.communicate(timeout=1)
                        self.fail(
                            f"{exc}; returncode={process.returncode}; "
                            f"stdout={stdout!r}; stderr={stderr!r}"
                        )
                    expected = {
                        "schema_id": "branespace.web_shell_server_ready.v1",
                        "shell_origin": f"http://127.0.0.1:{port}",
                    }
                    self.assertEqual(ready, expected)
                    self.assertEqual(
                        ready_bytes,
                        _canonical_ready_bytes(expected),
                    )
                    response = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                    response.request("GET", "/")
                    served = response.getresponse()
                    self.assertEqual(served.status, 200)
                    served.read()
                    response.close()

                    if parent_signal:
                        os.write(parent_write, parent_signal)
                    else:
                        os.close(parent_write)
                        parent_write = -1
                    self.assertEqual(process.wait(timeout=3), 0)
                    if parent_write >= 0:
                        with self.assertRaises(BrokenPipeError):
                            os.write(parent_write, b"after-shutdown")
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                        probe.settimeout(0.25)
                        self.assertNotEqual(probe.connect_ex(("127.0.0.1", port)), 0)
                    stdout, stderr = process.communicate(timeout=1)
                    self.assertEqual(stdout, b"")
                    self.assertEqual(stderr, b"")
                finally:
                    _close_test_fd(ready_read)
                    _close_test_fd(parent_write)
                    _stop_process(process)

    def test_supervised_argument_errors_close_ready_without_disclosure(self) -> None:
        secret_origin = "http://user:do-not-echo@127.0.0.1:8765"
        ready_read, ready_write = os.pipe()
        process = subprocess.Popen(
            (
                *_supervised_shell_prefix(self.artifact_root),
                "--ready-fd",
                str(ready_write),
                "--core-origin",
                secret_origin,
            ),
            cwd="/",
            env=_closed_subprocess_environment(self.artifact_root),
            pass_fds=(ready_write,),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        os.close(ready_write)
        try:
            self.assertEqual(process.wait(timeout=2), 2)
            self.assertEqual(_read_until_eof(ready_read), b"")
            stdout, stderr = process.communicate(timeout=1)
            self.assertEqual(stdout, b"")
            self.assertEqual(stderr, b"Branespace Web Shell failed.\n")
            self.assertNotIn(secret_origin.encode("utf-8"), stderr)
        finally:
            _close_test_fd(ready_read)
            _stop_process(process)

    def test_supervised_invalid_core_origin_closes_ready_without_disclosure(self) -> None:
        secret_origin = "http://user:do-not-echo@127.0.0.1:8765"
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        ready_read, ready_write = os.pipe()
        parent_read, parent_write = os.pipe()
        process = subprocess.Popen(
            (
                *_supervised_shell_prefix(self.artifact_root),
                "--listen-fd",
                str(listener.fileno()),
                "--ready-fd",
                str(ready_write),
                "--parent-death-fd",
                str(parent_read),
                "--core-origin",
                secret_origin,
            ),
            cwd="/",
            env=_closed_subprocess_environment(self.artifact_root),
            pass_fds=(listener.fileno(), ready_write, parent_read),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        listener.close()
        os.close(ready_write)
        os.close(parent_read)
        try:
            self.assertEqual(process.wait(timeout=2), 2)
            self.assertEqual(_read_until_eof(ready_read), b"")
            stdout, stderr = process.communicate(timeout=1)
            self.assertEqual(stdout, b"")
            self.assertEqual(stderr, b"Branespace Web Shell failed.\n")
            self.assertNotIn(secret_origin.encode("utf-8"), stderr)
        finally:
            _close_test_fd(ready_read)
            _close_test_fd(parent_write)
            _stop_process(process)

    def test_supervised_rejects_invalid_modes_roles_and_listeners(self) -> None:
        for label, include_ordinary_cli, prelisten, host, socket_type, role_overlap in (
            ("mixed CLI", True, False, "127.0.0.1", socket.SOCK_STREAM, None),
            ("duplicate role number", False, False, "127.0.0.1", socket.SOCK_STREAM, "same"),
            ("aliased role descriptors", False, False, "127.0.0.1", socket.SOCK_STREAM, "dup"),
            ("pre-listening socket", False, True, "127.0.0.1", socket.SOCK_STREAM, None),
            ("wildcard socket", False, False, "0.0.0.0", socket.SOCK_STREAM, None),
            ("datagram socket", False, False, "127.0.0.1", socket.SOCK_DGRAM, None),
        ):
            with self.subTest(label=label):
                listener = socket.socket(socket.AF_INET, socket_type)
                listener.bind((host, 0))
                if prelisten:
                    listener.listen(1)
                ready_read, ready_write = os.pipe()
                parent_read, parent_write = os.pipe()
                aliased_parent_role = os.dup(ready_write) if role_overlap == "dup" else -1
                if role_overlap == "same":
                    parent_role = ready_write
                elif role_overlap == "dup":
                    parent_role = aliased_parent_role
                else:
                    parent_role = parent_read
                argv = [
                    *_supervised_shell_prefix(self.artifact_root),
                    "--listen-fd",
                    str(listener.fileno()),
                    "--ready-fd",
                    str(ready_write),
                    "--parent-death-fd",
                    str(parent_role),
                    "--core-origin",
                    f"http://127.0.0.1:{self.core.server_address[1]}",
                ]
                if include_ordinary_cli:
                    argv.extend(("--host", "127.0.0.1", "--port", "8765"))
                process = subprocess.Popen(
                    argv,
                    cwd="/",
                    env=_closed_subprocess_environment(self.artifact_root),
                    pass_fds=tuple(sorted({listener.fileno(), ready_write, parent_role})),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                listener.close()
                os.close(ready_write)
                os.close(parent_read)
                _close_test_fd(aliased_parent_role)
                try:
                    self.assertEqual(process.wait(timeout=2), 2)
                    self.assertEqual(_read_until_eof(ready_read), b"")
                    stdout, stderr = process.communicate(timeout=1)
                    self.assertEqual(stdout, b"")
                    self.assertEqual(stderr, b"Branespace Web Shell failed.\n")
                finally:
                    _close_test_fd(ready_read)
                    _close_test_fd(parent_write)
                    _stop_process(process)

    def test_bind_keeps_the_literal_loopback_address(self) -> None:
        with (
            patch("socket.getfqdn", side_effect=AssertionError("unexpected reverse lookup")),
            _runtime_http().create_server(
                artifact_root=self.artifact_root,
                host="127.0.0.1",
                port=_unused_loopback_port(),
                core_origin=f"http://127.0.0.1:{self.core.server_address[1]}",
            ) as server,
        ):
            self.assertEqual((server.server_name, server.server_port), server.server_address)

    def test_ordinary_host_port_cli_remains_available(self) -> None:
        port = _unused_loopback_port()
        process = subprocess.Popen(
            (
                sys.executable,
                "-I",
                "-S",
                "-B",
                str(self.artifact_root / "server.py"),
                "--artifact-root",
                str(self.artifact_root),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--core-origin",
                f"http://127.0.0.1:{self.core.server_address[1]}",
            ),
            cwd=self.fixture.root,
            env=_closed_subprocess_environment(self.artifact_root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            announcements = _read_process_lines(process, count=2)
            self.assertEqual(
                announcements,
                (
                    f"Branespace Web Shell: http://127.0.0.1:{port}\n".encode("ascii"),
                    f"Core proxy: http://127.0.0.1:{self.core.server_address[1]}\n".encode("ascii"),
                ),
            )
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            connection.request("GET", "/")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            response.read()
            connection.close()
            process.terminate()
            stdout, stderr = process.communicate(timeout=2)
            self.assertEqual(process.returncode, 0)
            self.assertEqual(stdout, b"")
            self.assertEqual(stderr, b"")
        finally:
            _stop_process(process)

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[http.client.HTTPResponse, bytes]:
        with contextlib.closing(
            http.client.HTTPConnection(*self.shell.server_address, timeout=2)
        ) as connection:
            connection.request(method, path, body=body, headers={} if headers is None else headers)
            response = connection.getresponse()
            return response, response.read()

    def _raw_exchange(self, request: bytes) -> bytes:
        with socket.create_connection(self.shell.server_address, timeout=2) as connection:
            connection.settimeout(2)
            connection.sendall(request)
            connection.shutdown(socket.SHUT_WR)
            chunks: list[bytes] = []
            while True:
                chunk = connection.recv(64 * 1024)
                if not chunk:
                    return b"".join(chunks)
                chunks.append(chunk)

    def _spawn_supervised_shell(
        self,
    ) -> tuple[subprocess.Popen[bytes], int, int, int]:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        ready_read, ready_write = os.pipe()
        parent_read, parent_write = os.pipe()
        try:
            process = subprocess.Popen(
                (
                    *_supervised_shell_prefix(self.artifact_root),
                    "--listen-fd",
                    str(listener.fileno()),
                    "--ready-fd",
                    str(ready_write),
                    "--parent-death-fd",
                    str(parent_read),
                    "--core-origin",
                    f"http://127.0.0.1:{self.core.server_address[1]}",
                ),
                cwd="/",
                env=_closed_subprocess_environment(self.artifact_root),
                pass_fds=(listener.fileno(), ready_write, parent_read),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except Exception:
            _close_test_fd(ready_read)
            _close_test_fd(parent_write)
            raise
        finally:
            listener.close()
            _close_test_fd(ready_write)
            _close_test_fd(parent_read)
        return process, ready_read, parent_write, port


def _runtime_http() -> ModuleType:
    global _HTTP_RUNTIME
    if _HTTP_RUNTIME is not None:
        return _HTTP_RUNTIME
    runtime_module()
    path = REPOSITORY_ROOT / "shell/runtime/_web_shell_http.py"
    spec = importlib.util.spec_from_file_location("_web_shell_http", path)
    if spec is None or spec.loader is None:
        raise AssertionError("Web Shell HTTP runtime cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _HTTP_RUNTIME = module
    return module


def _unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _drain_core_captures() -> None:
    while True:
        try:
            _CoreHandler.captures.get_nowait()
        except queue.Empty:
            return


def _read_ready_frame(descriptor: int) -> tuple[dict[str, str], bytes]:
    header = _read_fd_exact(descriptor, 4)
    length = int.from_bytes(header, byteorder="big")
    if not 1 <= length <= 16 * 1024:
        raise AssertionError(f"ready-frame length is invalid: {length}")
    payload = _read_fd_exact(descriptor, length)
    if _read_until_eof(descriptor):
        raise AssertionError("ready pipe contained trailing bytes")
    value = json.loads(payload)
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and isinstance(item, str) for key, item in value.items()
    ):
        raise AssertionError("ready-frame payload is invalid")
    return value, payload


def _read_fd_exact(descriptor: int, size: int) -> bytes:
    deadline = time.monotonic() + 2
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        timeout = deadline - time.monotonic()
        if timeout <= 0 or not select.select((descriptor,), (), (), timeout)[0]:
            raise AssertionError("timed out reading supervised Shell frame")
        chunk = os.read(descriptor, remaining)
        if not chunk:
            raise AssertionError("supervised Shell frame ended early")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _read_until_eof(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    while True:
        readable, _, _ = select.select((descriptor,), (), (), 2)
        if not readable:
            raise AssertionError("timed out waiting for descriptor closure")
        chunk = os.read(descriptor, 64 * 1024)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def _canonical_ready_bytes(value: dict[str, str]) -> bytes:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _supervised_shell_prefix(artifact_root: Path) -> tuple[str, ...]:
    return (
        sys.executable,
        "-I",
        "-S",
        "-B",
        "-c",
        _SUPERVISED_SHELL_BOOTSTRAP,
        str(artifact_root),
        "--artifact-root",
        str(artifact_root),
    )


def _closed_subprocess_environment(private_root: Path) -> dict[str, str]:
    return {
        "HOME": str(private_root),
        "LANG": "C",
        "LC_ALL": "C",
        "PATH": "/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "TMPDIR": str(private_root),
    }


def _read_process_lines(
    process: subprocess.Popen[bytes],
    *,
    count: int,
) -> tuple[bytes, ...]:
    if process.stdout is None:
        raise AssertionError("child stdout is unavailable")
    deadline = time.monotonic() + WEB_SHELL_READY_TIMEOUT_SECONDS
    contents = bytearray()
    while contents.count(b"\n") < count:
        timeout = deadline - time.monotonic()
        if timeout <= 0 or not select.select((process.stdout.fileno(),), (), (), timeout)[0]:
            raise AssertionError("timed out waiting for child startup lines")
        chunk = os.read(process.stdout.fileno(), 4096)
        if not chunk:
            raise AssertionError("child stdout ended before startup completed")
        contents.extend(chunk)
    lines = tuple(bytes(contents).splitlines(keepends=True))
    if len(lines) != count:
        raise AssertionError("child emitted unexpected startup output")
    return lines


def _close_test_fd(descriptor: int) -> None:
    if descriptor < 0:
        return
    with contextlib.suppress(OSError):
        os.close(descriptor)


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)
    for stream in (process.stdout, process.stderr):
        if stream is not None:
            stream.close()


if __name__ == "__main__":
    unittest.main()
