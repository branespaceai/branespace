from __future__ import annotations

import json
import os
import struct
import threading
import unittest

from branespace.app.runtime.web_shell_protocol import (
    TrustedWebShellLaunch,
    WebShellCoreReady,
    WebShellCoreReadyV2,
    WebShellProtocolError,
    receive_core_ready_frame,
    receive_core_ready_v2_frame,
    receive_shell_ready_frame,
    send_core_ready_frame,
    send_core_ready_v2_frame,
    send_shell_ready_frame,
    start_parent_death_watcher,
)

SHELL_ORIGIN = "http://127.0.0.1:49152"
CORE_ORIGIN = "http://127.0.0.1:49153"
TRUSTED_URL = (
    f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}&branespace_presenter_handoff={'b' * 43}"
)


class WebShellProtocolTests(unittest.TestCase):
    def test_v2_core_ready_makes_initial_pairing_explicit_and_optional(self) -> None:
        for launch in (TrustedWebShellLaunch(TRUSTED_URL), None):
            with self.subTest(initial_launch=launch is not None):
                read_descriptor, write_descriptor = os.pipe()
                send_core_ready_v2_frame(
                    write_descriptor,
                    WebShellCoreReadyV2(
                        core_origin=CORE_ORIGIN,
                        initial_trusted_launch=launch,
                    ),
                )

                observed = receive_core_ready_v2_frame(
                    read_descriptor,
                    shell_origin=SHELL_ORIGIN,
                    timeout_seconds=1.0,
                )

                self.assertEqual(observed.core_origin, CORE_ORIGIN)
                self.assertEqual(
                    None
                    if observed.initial_trusted_launch is None
                    else observed.initial_trusted_launch.url,
                    None if launch is None else launch.url,
                )
                self.assertNotIn(TRUSTED_URL, repr(observed))

    def test_core_ready_round_trip_and_repr_never_disclose_launch(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        ready = WebShellCoreReady(
            core_origin=CORE_ORIGIN,
            trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
        )

        send_core_ready_frame(write_descriptor, ready)
        observed = receive_core_ready_frame(
            read_descriptor,
            shell_origin=SHELL_ORIGIN,
            timeout_seconds=1.0,
        )

        self.assertEqual(observed.core_origin, CORE_ORIGIN)
        self.assertEqual(observed.trusted_launch.url, TRUSTED_URL)
        self.assertNotIn(TRUSTED_URL, repr(ready))
        self.assertNotIn(TRUSTED_URL, repr(observed))
        self.assertNotIn(TRUSTED_URL, repr(observed.trusted_launch))

    def test_shell_ready_round_trip_requires_reserved_origin(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        send_shell_ready_frame(write_descriptor, shell_origin=SHELL_ORIGIN)

        observed = receive_shell_ready_frame(
            read_descriptor,
            expected_shell_origin=SHELL_ORIGIN,
            timeout_seconds=1.0,
        )

        self.assertEqual(observed.shell_origin, SHELL_ORIGIN)

        read_descriptor, write_descriptor = os.pipe()
        send_shell_ready_frame(write_descriptor, shell_origin=SHELL_ORIGIN)
        with self.assertRaisesRegex(WebShellProtocolError, "reserved listener"):
            receive_shell_ready_frame(
                read_descriptor,
                expected_shell_origin="http://127.0.0.1:49154",
                timeout_seconds=1.0,
            )

    def test_wrong_trusted_origin_is_content_free(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        send_core_ready_frame(
            write_descriptor,
            WebShellCoreReady(
                core_origin=CORE_ORIGIN,
                trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
            ),
        )

        with self.assertRaises(WebShellProtocolError) as raised:
            receive_core_ready_frame(
                read_descriptor,
                shell_origin="http://127.0.0.1:49154",
                timeout_seconds=1.0,
            )

        self.assertNotIn(TRUSTED_URL, str(raised.exception))
        self.assertNotIn("a" * 43, str(raised.exception))

    def test_trusted_launch_requires_exact_distinct_handoff_fragment(self) -> None:
        invalid_urls = (
            f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}",
            TRUSTED_URL + "&extra=value",
            (
                f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}"
                f"&branespace_presenter_handoff={'a' * 43}"
            ),
            TRUSTED_URL.replace("a" * 43, "percent%20encoded"),
        )
        for invalid_url in invalid_urls:
            with self.subTest(url=invalid_url[:40]):
                read_descriptor, write_descriptor = os.pipe()
                with self.assertRaises(WebShellProtocolError):
                    send_core_ready_frame(
                        write_descriptor,
                        WebShellCoreReady(
                            core_origin=CORE_ORIGIN,
                            trusted_launch=TrustedWebShellLaunch(invalid_url),
                        ),
                    )
                os.close(read_descriptor)

    def test_duplicate_noncanonical_trailing_and_oversized_frames_fail(self) -> None:
        cases = (
            b'{"schema_id":"first","schema_id":"second"}',
            json.dumps(
                {
                    "schema_id": "branespace.web_shell_server_ready.v1",
                    "shell_origin": SHELL_ORIGIN,
                },
                indent=2,
            ).encode(),
        )
        for payload in cases:
            with self.subTest(payload=payload[:20]):
                read_descriptor, write_descriptor = os.pipe()
                os.write(write_descriptor, struct.pack(">I", len(payload)) + payload)
                os.close(write_descriptor)
                with self.assertRaises(WebShellProtocolError):
                    receive_shell_ready_frame(
                        read_descriptor,
                        expected_shell_origin=SHELL_ORIGIN,
                        timeout_seconds=1.0,
                    )

        read_descriptor, write_descriptor = os.pipe()
        os.write(write_descriptor, struct.pack(">I", 20_000))
        os.close(write_descriptor)
        with self.assertRaisesRegex(WebShellProtocolError, "size"):
            receive_shell_ready_frame(
                read_descriptor,
                expected_shell_origin=SHELL_ORIGIN,
                timeout_seconds=1.0,
            )

        payload = (
            b'{"schema_id":"branespace.web_shell_server_ready.v1",'
            b'"shell_origin":"http://127.0.0.1:49152"}'
        )
        read_descriptor, write_descriptor = os.pipe()
        os.write(write_descriptor, struct.pack(">I", len(payload)) + payload + b"x")
        os.close(write_descriptor)
        with self.assertRaisesRegex(WebShellProtocolError, "trailing"):
            receive_shell_ready_frame(
                read_descriptor,
                expected_shell_origin=SHELL_ORIGIN,
                timeout_seconds=1.0,
            )

    def test_truncated_and_timeout_frames_are_bounded(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        os.write(write_descriptor, struct.pack(">I", 8) + b"short")
        os.close(write_descriptor)
        with self.assertRaisesRegex(WebShellProtocolError, "ended early"):
            receive_shell_ready_frame(
                read_descriptor,
                expected_shell_origin=SHELL_ORIGIN,
                timeout_seconds=1.0,
            )

        read_descriptor, write_descriptor = os.pipe()
        try:
            with self.assertRaisesRegex(WebShellProtocolError, "timed out"):
                receive_shell_ready_frame(
                    read_descriptor,
                    expected_shell_origin=SHELL_ORIGIN,
                    timeout_seconds=0.01,
                )
        finally:
            os.close(write_descriptor)

    def test_parent_death_watcher_uses_pipe_eof(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        requested = threading.Event()
        thread = start_parent_death_watcher(
            read_descriptor,
            request_shutdown=requested.set,
            thread_name="web-shell-protocol-test",
        )

        self.assertFalse(requested.wait(0.02))
        os.close(write_descriptor)
        self.assertTrue(requested.wait(1.0))
        thread.join(1.0)
        self.assertFalse(thread.is_alive())

        read_descriptor, write_descriptor = os.pipe()
        requested = threading.Event()
        thread = start_parent_death_watcher(
            read_descriptor,
            request_shutdown=requested.set,
            thread_name="web-shell-protocol-data-test",
        )
        os.write(write_descriptor, b"unexpected")
        self.assertTrue(requested.wait(1.0))
        os.close(write_descriptor)
        thread.join(1.0)


if __name__ == "__main__":
    unittest.main()
