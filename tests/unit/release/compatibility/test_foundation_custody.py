from __future__ import annotations

import hashlib
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.support.http.raw_stall_server import RawHTTPStallServer
from tools.release_foundation.loopback_http import request_loopback_json
from tools.release_foundation.process import (
    run_captured_process_bytes,
    run_captured_process_result,
)
from tools.release_support.identity import ReleaseValidationError


class _RawResponseServer:
    def __init__(self, response: bytes) -> None:
        self.response = response
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self.base_url = ""

    def __enter__(self) -> _RawResponseServer:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(2)
        except BaseException:
            listener.close()
            raise
        self._listener = listener
        self.base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if self._listener is not None:
            self._listener.close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._error is not None and exc_type is None:
            raise AssertionError("raw response fixture failed") from self._error
        return False

    def _serve(self) -> None:
        try:
            if self._listener is None:
                return
            connection, _address = self._listener.accept()
            with connection:
                request = bytearray()
                while b"\r\n\r\n" not in request:
                    chunk = connection.recv(64 * 1024)
                    if not chunk:
                        return
                    request.extend(chunk)
                connection.sendall(self.response)
        except BaseException as exc:
            self._error = exc


class ReleaseFoundationCustodyTests(unittest.TestCase):
    def test_invalid_argv_with_input_bytes_does_not_leak_a_descriptor(self) -> None:
        before = len(os.listdir("/dev/fd"))
        for _index in range(20):
            with self.assertRaisesRegex(ReleaseValidationError, "arguments"):
                run_captured_process_bytes(
                    (),
                    cwd=Path.cwd().resolve(),
                    environment={},
                    timeout_seconds=1,
                    label="invalid capture",
                    input_bytes=b"private input",
                )
        for invalid_mask in (-1, 0o1000, True):
            with self.assertRaisesRegex(ReleaseValidationError, "bounds"):
                run_captured_process_result(
                    (sys.executable, "-B", "-c", "raise SystemExit(0)"),
                    cwd=Path.cwd().resolve(),
                    environment={"PATH": "/usr/bin:/bin"},
                    timeout_seconds=1,
                    label="invalid result capture",
                    input_bytes=b"private input",
                    child_umask=invalid_mask,
                )
        self.assertEqual(len(os.listdir("/dev/fd")), before)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            os.chmod(root, 0o700)
            created = root / "child-created"
            previous_mask = os.umask(0o077)
            try:
                captured = run_captured_process_result(
                    (
                        sys.executable,
                        "-B",
                        "-c",
                        (
                            "import os,pathlib,sys;"
                            "mask=os.umask(0o077);os.umask(mask);"
                            "pathlib.Path(sys.argv[1]).write_bytes(b'x');"
                            "print(f'{mask:03o}')"
                        ),
                        str(created),
                    ),
                    cwd=root,
                    environment={"PATH": "/usr/bin:/bin"},
                    timeout_seconds=5,
                    label="child umask capture",
                    child_umask=0o022,
                )
                self.assertEqual(os.umask(0o077), 0o077)
            finally:
                os.umask(previous_mask)
            root_mode = root.stat().st_mode & 0o777
            created_mode = created.stat().st_mode & 0o777
        self.assertEqual(captured.returncode, 0)
        self.assertEqual(captured.stdout, b"022\n")
        self.assertEqual(captured.stderr, b"")
        self.assertEqual(root_mode, 0o700)
        self.assertEqual(created_mode, 0o644)

    def test_loopback_transport_accepts_one_strict_closed_json_response(self) -> None:
        response = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 2\r\n"
            b"Connection: close\r\n\r\n{}"
        )
        for endpoint in ("/api/ps", "/api/version"):
            with self.subTest(endpoint=endpoint), _RawResponseServer(response) as server:
                captured = request_loopback_json(
                    server.base_url,
                    endpoint,
                    timeout_seconds=2,
                )
            self.assertEqual(captured.value, {})
            self.assertEqual(captured.raw_sha256, self._digest(b"{}"))

    def test_loopback_transport_rejects_wrong_endpoint_body_shapes_before_spawn(self) -> None:
        requests = (
            ("/api/version", {}),
            ("/api/tags", {"unexpected": True}),
            ("/api/show", None),
            ("/api/show", {"model": "qualified", "verbose": True}),
        )
        for endpoint, payload in requests:
            with (
                self.subTest(endpoint=endpoint, payload=payload),
                self.assertRaisesRegex(ReleaseValidationError, "request is invalid"),
            ):
                request_loopback_json(
                    "http://127.0.0.1:11434",
                    endpoint,
                    payload=payload,
                    timeout_seconds=1,
                )

    def test_loopback_transport_rejects_undeclared_trailing_bytes(self) -> None:
        responses = (
            (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                b"Content-Length: 2\r\n"
                b"Connection: close\r\n\r\n{}X"
            ),
            (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                b"Transfer-Encoding: chunked\r\n"
                b"Connection: close\r\n\r\n"
                b"2\r\n{}\r\n0\r\n\r\nX"
            ),
        )
        for response in responses:
            with (
                self.subTest(response=response),
                _RawResponseServer(response) as server,
                self.assertRaises(ReleaseValidationError),
            ):
                request_loopback_json(
                    server.base_url,
                    "/api/version",
                    timeout_seconds=2,
                )

    def test_loopback_transport_bounds_stalled_headers_and_body_and_reaps(self) -> None:
        for scenario in ("accepted_no_headers", "slow_headers", "slow_body"):
            server = RawHTTPStallServer(scenario)
            started = time.monotonic()
            with server:
                with self.assertRaises(ReleaseValidationError):
                    request_loopback_json(
                        server.url("/").removesuffix("/"),
                        "/api/version",
                        timeout_seconds=0.5,
                    )
                self.assertTrue(server.wait_for_request())
                self.assertTrue(server.wait_for_peer_disconnect())
            self.assertLess(time.monotonic() - started, 2.5)
            server.assert_clean()

    @staticmethod
    def _digest(value: bytes) -> str:
        return "sha256:" + hashlib.sha256(value).hexdigest()


if __name__ == "__main__":
    unittest.main()
