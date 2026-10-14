from __future__ import annotations

import os
import socket
import stat
import tempfile
import threading
import unittest
from pathlib import Path

from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellControlRequest,
    WebShellControlResult,
    bind_installed_runtime_control,
    receive_control_payload,
    request_installed_runtime_control,
    send_control_payload,
)
from branespace.app.runtime.web_shell.protocol import TrustedWebShellLaunch

SHELL_ORIGIN = "http://127.0.0.1:49152"
REQUEST_ID = "10000000-0000-4000-8000-000000000001"
LAUNCH_ID = "10000000-0000-4000-8000-000000000002"
TRUSTED_URL = (
    f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}&branespace_presenter_handoff={'b' * 43}"
)


@unittest.skipUnless(os.name == "posix", "Unix-domain control requires POSIX")
class WebShellControlTests(unittest.TestCase):
    def test_long_control_address_is_rejected_before_creating_the_home(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            # Count bytes, including multibyte folder names, not just characters.
            home = Path(temporary) / ("instance-" + "é" * 50)
            with self.assertRaisesRegex(WebShellControlError, "path is too long"):
                bind_installed_runtime_control(home)
            self.assertFalse(home.exists())

    def test_private_socket_round_trip_is_exact_and_secret_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            listener = bind_installed_runtime_control(home)
            self.assertEqual(stat.S_IMODE(listener.path.stat().st_mode), 0o600)
            request = WebShellControlRequest(
                request_id=REQUEST_ID,
                operation="pair",
                target_browser="safari",
            )

            def serve_once() -> None:
                connection, _ = listener.socket.accept()
                with connection:
                    observed = WebShellControlRequest.from_payload(
                        receive_control_payload(connection)
                    )
                    self.assertEqual(observed, request)
                    send_control_payload(
                        connection,
                        WebShellControlResult(
                            request_id=observed.request_id,
                            operation=observed.operation,
                            state="ok",
                            shell_origin=SHELL_ORIGIN,
                            trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
                            pairing_launch_id=LAUNCH_ID,
                            expires_at="2026-09-05T12:05:00.000000Z",
                        ).to_payload(),
                    )

            server = threading.Thread(target=serve_once)
            server.start()
            try:
                result = request_installed_runtime_control(home, request)
            finally:
                server.join(timeout=2)
                listener.close()

            self.assertEqual(result.trusted_launch.url, TRUSTED_URL)
            self.assertNotIn(TRUSTED_URL, repr(result))
            self.assertFalse(listener.path.exists())

    def test_request_shapes_cannot_turn_open_into_implicit_pairing(self) -> None:
        with self.assertRaises(WebShellControlError):
            WebShellControlRequest(
                request_id=REQUEST_ID,
                operation="open",
                target_browser="safari",
            )
        with self.assertRaises(WebShellControlError):
            WebShellControlRequest(
                request_id=REQUEST_ID,
                operation="pair",
            )
        with self.assertRaises(WebShellControlError):
            WebShellControlRequest(
                request_id=REQUEST_ID,
                operation="origin_rebind",
                confirm_origin_rebind=False,
            )

    def test_pairing_result_must_belong_to_reported_shell_origin(self) -> None:
        other_origin_url = TRUSTED_URL.replace(SHELL_ORIGIN, "http://127.0.0.1:49153")

        with self.assertRaises(WebShellControlError):
            WebShellControlResult(
                request_id=REQUEST_ID,
                operation="pair",
                state="ok",
                shell_origin=SHELL_ORIGIN,
                trusted_launch=TrustedWebShellLaunch(other_origin_url),
                pairing_launch_id=LAUNCH_ID,
                expires_at="2026-09-05T12:05:00.000000Z",
            )

    def test_control_error_codes_are_closed(self) -> None:
        with self.assertRaises(WebShellControlError):
            WebShellControlResult(
                request_id=REQUEST_ID,
                operation="pair",
                state="error",
                shell_origin=SHELL_ORIGIN,
                error_code="secret-or-stack-detail",
            )

    def test_duplicate_keys_and_noncanonical_json_are_rejected(self) -> None:
        left, right = socket.socketpair()
        try:
            raw = b'{"version":1,"version":1}'
            left.sendall(len(raw).to_bytes(4, "big") + raw)
            with self.assertRaises(WebShellControlError):
                receive_control_payload(right)
        finally:
            left.close()
            right.close()


if __name__ == "__main__":
    unittest.main()
