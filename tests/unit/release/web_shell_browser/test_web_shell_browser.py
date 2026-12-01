from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import plistlib
import signal
import stat
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell_browser_support import protocol, runtime
from tools.web_shell_browser_support import web_shell_browser as browser


def _coordinates(**changes: object) -> browser.SafariRuntimeCoordinates:
    values: dict[str, object] = {
        "safaridriver_path": "/usr/bin/safaridriver",
        "safaridriver_resolved_path": "/System/Cryptexes/App/usr/bin/safaridriver",
        "safaridriver_mode": "0755",
        "safaridriver_uid": 0,
        "safaridriver_gid": 0,
        "safaridriver_size": 180_000,
        "safaridriver_device": 1,
        "safaridriver_inode": 2,
        "safaridriver_binary_sha256": "sha256:" + "a" * 64,
        "safaridriver_version": "Included with Safari 26.0",
        "safaridriver_version_output_sha256": "sha256:" + "b" * 64,
        "safari_bundle_path": "/Applications/Safari.app",
        "safari_executable_path": "/Applications/Safari.app/Contents/MacOS/Safari",
        "safari_executable_resolved_path": (
            "/System/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari"
        ),
        "safari_executable_mode": "0755",
        "safari_executable_uid": 0,
        "safari_executable_gid": 0,
        "safari_executable_size": 190_000,
        "safari_executable_device": 3,
        "safari_executable_inode": 4,
        "safari_executable_sha256": "sha256:" + "c" * 64,
        "safari_bundle_identifier": "com.apple.Safari",
        "safari_version": "26.0",
        "safari_build": "21622.1.1",
        "safari_info_plist_sha256": "sha256:" + "d" * 64,
    }
    values.update(changes)
    return browser.SafariRuntimeCoordinates(**values)


def _exchange(value: object, *, status: int = 200) -> protocol._HttpExchange:
    return protocol._HttpExchange(
        status=status,
        content_type="application/json",
        body=json.dumps({"value": value}, separators=(",", ":")).encode(),
    )


class _FakeProcess:
    def __init__(self, *, pid: int = 987_654, exits_on_term: bool = True) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.exits_on_term = exits_on_term
        self.wait_calls: list[float | None] = []

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self.wait_calls.append(timeout)
        if self.returncode is None:
            raise subprocess.TimeoutExpired(("fake",), timeout)
        return self.returncode


class _ProcessGroup:
    def __init__(self, process: _FakeProcess) -> None:
        self.process = process
        self.alive = True
        self.signals: list[int] = []
        self.terminal_returncode: int | None = None
        self.complete_calls = 0

    def killpg(self, process_group_id: int, signal_number: int) -> None:
        if process_group_id != self.process.pid:
            raise AssertionError("unexpected process group")
        self.signals.append(signal_number)
        if signal_number == 0:
            if not self.alive:
                raise ProcessLookupError
            return
        if signal_number == signal.SIGTERM and self.process.exits_on_term:
            self.alive = False
            self.terminal_returncode = -signal.SIGTERM
        if signal_number == signal.SIGKILL:
            self.alive = False
            self.terminal_returncode = -signal.SIGKILL

    def observe(self, _process: _FakeProcess) -> runtime._custody.RetainedLeader | None:
        if self.terminal_returncode is None:
            return None
        return runtime._custody.RetainedLeader(self.terminal_returncode)

    def complete(
        self,
        process: _FakeProcess,
        *,
        leader: runtime._custody.RetainedLeader,
        label: str,
    ) -> tuple[int, bool]:
        del label
        self.complete_calls += 1
        self.alive = False
        process.returncode = leader.returncode
        return leader.returncode, False


class _FakeResponse:
    def __init__(
        self,
        *,
        status: int,
        body: bytes,
        headers: tuple[tuple[str, str], ...] | None = None,
    ) -> None:
        self.status = status
        self._body = io.BytesIO(body)
        self.headers = Message()
        for name, value in headers or (
            ("Content-Type", "application/json"),
            ("Content-Length", str(len(body))),
        ):
            self.headers[name] = value
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        return self._body.read(size)

    def close(self) -> None:
        self.closed = True


class SafariRuntimeCoordinateTests(unittest.TestCase):
    def test_capture_binds_both_executables_versions_and_plist_digest(self) -> None:
        metadata = plistlib.dumps(
            {
                "CFBundleIdentifier": "com.apple.Safari",
                "CFBundleShortVersionString": "26.0",
                "CFBundleVersion": "21622.1.1",
            }
        )
        driver = runtime._ExecutableSnapshot(
            "/usr/bin/safaridriver",
            "/System/Cryptexes/App/usr/bin/safaridriver",
            "0755",
            0,
            0,
            123,
            1,
            2,
            "sha256:" + "a" * 64,
        )
        safari = runtime._ExecutableSnapshot(
            "/Applications/Safari.app/Contents/MacOS/Safari",
            "/System/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari",
            "0755",
            0,
            0,
            456,
            3,
            4,
            "sha256:" + "b" * 64,
        )
        with (
            patch.object(
                runtime,
                "_snapshot_executable",
                side_effect=(driver, safari, driver, safari),
            ),
            patch.object(runtime, "_read_bounded_regular_file", return_value=metadata),
            patch.object(
                runtime,
                "_capture_safaridriver_version",
                return_value=b"Included with Safari 26.0\n",
            ),
        ):
            coordinates = browser.capture_safari_runtime_coordinates()

        value = coordinates.as_dict()
        self.assertEqual(value["safaridriver_path"], "/usr/bin/safaridriver")
        self.assertEqual(value["safaridriver_binary_sha256"], "sha256:" + "a" * 64)
        self.assertEqual(value["safari_executable_sha256"], "sha256:" + "b" * 64)
        self.assertEqual(value["safari_version"], "26.0")
        self.assertEqual(value["safari_build"], "21622.1.1")
        self.assertEqual(value["safari_bundle_identifier"], "com.apple.Safari")
        self.assertEqual(value["safaridriver_size"], 123)
        self.assertEqual(len(value), 25)

    def test_capture_rejects_wrong_safari_bundle_before_running_version_command(self) -> None:
        metadata = plistlib.dumps(
            {
                "CFBundleIdentifier": "com.example.NotSafari",
                "CFBundleShortVersionString": "26.0",
                "CFBundleVersion": "1",
            }
        )
        snapshot = Mock()
        with (
            patch.object(runtime, "_snapshot_executable", return_value=snapshot),
            patch.object(runtime, "_read_bounded_regular_file", return_value=metadata),
            patch.object(runtime, "_capture_safaridriver_version") as version,
            self.assertRaises(browser.WebShellBrowserError),
        ):
            browser.capture_safari_runtime_coordinates()
        version.assert_not_called()


class WebDriverProtocolTests(unittest.TestCase):
    def test_window_size_uses_the_session_rectangle_and_validates_geometry(self) -> None:
        client = browser.WebDriverClient(port=4444, expected_safari_version="27.0.1")
        client._session_id = "session-1"
        with patch.object(protocol, "_run_http_exchange") as exchange:
            for value in (True, -1, 0, 2**31):
                with self.subTest(value=value), self.assertRaises(browser.WebShellBrowserError):
                    client.set_window_size(width=value, height=900)
            exchange.assert_not_called()
            exchange.return_value = _exchange({"x": -2, "y": 0, "width": 1200, "height": 800})
            client.set_window_size(width=1440, height=900)
            self.assertEqual(exchange.call_args.kwargs["method"], "POST")
            self.assertEqual(exchange.call_args.kwargs["path"], "/session/session-1/window/rect")
            self.assertEqual(
                json.loads(exchange.call_args.kwargs["body"]), {"width": 1440, "height": 900}
            )
            exchange.return_value = _exchange({"x": 0, "y": 0, "width": True, "height": 900})
            with self.assertRaisesRegex(browser.WebShellBrowserError, "rectangle"):
                client.set_window_size(width=1440, height=900)

    def test_session_navigation_query_click_script_and_delete_are_exact(self) -> None:
        responses = iter(
            (
                _exchange({"ready": True}),
                _exchange(
                    {
                        "sessionId": "session-1",
                        "capabilities": {
                            "browserName": "Safari",
                            "browserVersion": "27.0.1",
                            "platformName": "macOS",
                            "safari:platformBuildVersion": "26A434",
                            "safari:platformVersion": "27.0.1",
                        },
                    }
                ),
                _exchange(None),
                _exchange(None),
                _exchange({protocol.ELEMENT_KEY: "element-1"}),
                _exchange(None),
                _exchange({"observed": True}),
                _exchange(None),
            )
        )
        requests: list[dict[str, object]] = []

        def exchange(**kwargs: object) -> protocol._HttpExchange:
            requests.append(kwargs)
            return next(responses)

        with patch.object(protocol, "_run_http_exchange", side_effect=exchange):
            client = browser.WebDriverClient(
                port=4444,
                expected_safari_version="27.0.1",
                timeout_seconds=2,
            )
            self.assertTrue(client.status())
            session = client.create_session()
            self.assertEqual(
                (session.browser_name, session.browser_version, session.platform_name),
                ("Safari", "27.0.1", "macOS"),
            )
            expected_identity = f"sha256:{hashlib.sha256(b'session-1').hexdigest()}"
            self.assertEqual(session.session_id_sha256, expected_identity)
            self.assertEqual(len(session.session_id_sha256), 71)
            self.assertNotIn("session-1", repr(session))
            self.assertFalse(hasattr(session, "session_id"))
            client.navigate("http://127.0.0.1:8766/#private-launch-fragment")
            element = client.find_css("[data-private-selector='never-log']")
            self.assertNotIn("element-1", repr(element))
            client.click(element)
            result = client.execute_script(
                "return arguments[0]",
                arguments=({"private": "never-log"},),
            )
            self.assertEqual(result, {"observed": True})
            client.close_session()
            self.assertEqual(session.session_id_sha256, expected_identity)

        self.assertEqual(
            [(value["method"], value["path"]) for value in requests],
            [
                ("GET", "/status"),
                ("POST", "/session"),
                ("POST", "/session/session-1/timeouts"),
                ("POST", "/session/session-1/url"),
                ("POST", "/session/session-1/element"),
                ("POST", "/session/session-1/element/element-1/click"),
                ("POST", "/session/session-1/execute/sync"),
                ("DELETE", "/session/session-1"),
            ],
        )
        timeout_payload = json.loads(requests[2]["body"])
        self.assertEqual(timeout_payload, {"implicit": 0, "pageLoad": 2000, "script": 2000})
        self.assertEqual(
            json.loads(requests[1]["body"])["capabilities"]["alwaysMatch"],
            {"browserName": "safari"},
        )

    def test_navigation_is_numeric_loopback_only_and_never_echoes_input(self) -> None:
        client = browser.WebDriverClient(
            port=4444,
            expected_safari_version="26.0",
        )
        client._session_id = "session-1"
        for url in (
            "https://127.0.0.1:4444/",
            "http://localhost:4444/",
            "http://example.com:4444/",
            "http://user:private@127.0.0.1:4444/",
        ):
            with (
                self.subTest(url=url),
                self.assertRaisesRegex(browser.WebShellBrowserError, "numeric loopback") as failure,
            ):
                client.navigate(url)
            self.assertNotIn("private", str(failure.exception))

    def test_http_error_body_yields_only_allowlisted_w3c_code(self) -> None:
        response = _exchange(
            {
                "error": "no such element",
                "message": "private response body",
                "stacktrace": "private stacktrace",
            },
            status=404,
        )
        with patch.object(protocol, "_run_http_exchange", return_value=response):
            client = browser.WebDriverClient(
                port=4444,
                expected_safari_version="26.0",
            )
            client._session_id = "session-1"
            with self.assertRaises(browser.WebDriverProtocolError) as failure:
                client.find_css("#private-selector")
        self.assertEqual(failure.exception.error_code, "no such element")
        self.assertEqual(
            str(failure.exception),
            "WebDriver element query failed with protocol error 'no such element'",
        )
        self.assertNotIn("private", str(failure.exception))

    def test_ambiguous_effect_timeout_poison_session_without_retry(self) -> None:
        client = browser.WebDriverClient(
            port=4444,
            expected_safari_version="26.0",
        )
        client._session_id = "session-1"
        with (
            patch.object(
                protocol,
                "_run_http_exchange",
                side_effect=browser.WebShellBrowserError("private transport detail"),
            ) as exchange,
            self.assertRaises(browser.WebShellBrowserError) as failure,
        ):
            client.execute_script("return 'private script'")
        self.assertEqual(exchange.call_count, 1)
        self.assertNotIn("private", str(failure.exception))
        with self.assertRaisesRegex(browser.WebShellBrowserError, "unusable"):
            client.navigate("http://127.0.0.1:8766/")

    def test_malformed_successful_session_response_cannot_be_retried(self) -> None:
        client = browser.WebDriverClient(
            port=4444,
            expected_safari_version="26.0",
        )
        with patch.object(
            protocol,
            "_run_http_exchange",
            return_value=_exchange({"sessionId": "private/invalid", "capabilities": {}}),
        ) as exchange:
            with self.assertRaises(browser.WebShellBrowserError) as failure:
                client.create_session()
            with self.assertRaisesRegex(browser.WebShellBrowserError, "ambiguous"):
                client.create_session()
        self.assertEqual(exchange.call_count, 1)
        self.assertIsNone(client._session_id_sha256)
        self.assertFalse(hasattr(client, "session_id_sha256"))
        self.assertNotIn("private", str(failure.exception))

        selected = {"browserName": "Safari", "browserVersion": "27.0.1", "platformName": "macOS"}
        for mismatch in (
            {"browserName": "Safari Technology Preview"},
            {"browserName": "SAFARI"},
            {"browserName": "firefox"},
            {"platformName": "iOS"},
            {"platformName": "MACOS"},
            {"browserVersion": "27.0"},
            {"browserVersion": "27.0.10"},
        ):
            with self.subTest(mismatch=mismatch):
                client = browser.WebDriverClient(port=4444, expected_safari_version="27.0.1")
                response = _exchange(
                    {"sessionId": "session-1", "capabilities": selected | mismatch}
                )
                with patch.object(
                    protocol, "_run_http_exchange", return_value=response
                ) as exchange:
                    with self.assertRaisesRegex(browser.WebShellBrowserError, "do not match"):
                        client.create_session()
                    with self.assertRaisesRegex(browser.WebShellBrowserError, "unusable"):
                        client.navigate("http://127.0.0.1:8766/")
                self.assertEqual(exchange.call_count, 1)

    def test_public_session_rejects_unvalidated_identity_digest(self) -> None:
        with self.assertRaisesRegex(browser.WebShellBrowserError, "identity digest"):
            browser.WebDriverSession(
                browser_name="safari",
                browser_version="26.0",
                platform_name="mac",
                session_id_sha256="session-1",
            )

    def test_element_handle_is_session_bound(self) -> None:
        client = browser.WebDriverClient(
            port=4444,
            expected_safari_version="26.0",
        )
        client._session_id = "session-1"
        client._session_generation = 2
        stale = browser.WebDriverElement("element-private", 1)
        with self.assertRaisesRegex(browser.WebShellBrowserError, "active session") as failure:
            client.click(stale)
        self.assertNotIn("element-private", str(failure.exception))

    def test_http_worker_subprocess_has_absolute_bound_and_no_secret_argv(self) -> None:
        observed: dict[str, object] = {}

        def run(arguments: object, **kwargs: object) -> bytes:
            observed["arguments"] = arguments
            observed.update(kwargs)
            return protocol._canonical_json(
                {
                    "body_base64": base64.b64encode(b'{"value":null}').decode(),
                    "content_type": "application/json",
                    "status": 200,
                }
            )

        with patch(
            "tools.release_foundation.process.run_captured_process_bytes",
            side_effect=run,
        ):
            result = protocol._run_http_exchange(
                port=4444,
                method="POST",
                path="/session/session-1/execute/sync",
                body=b'{"script":"private-script","args":[]}',
                timeout_seconds=0.5,
                maximum_response_bytes=1024,
            )

        arguments = observed["arguments"]
        self.assertEqual(arguments[1:4], ("-I", "-S", "-B"))
        self.assertIn("--http-worker", arguments)
        self.assertNotIn("private-script", " ".join(arguments))
        self.assertNotIn("session-1", " ".join(arguments))
        self.assertEqual(observed["timeout_seconds"], 0.5)
        request_envelope = json.loads(observed["input_bytes"])
        self.assertIn(b"private-script", base64.b64decode(request_envelope["body_base64"]))
        self.assertEqual(result.body, b'{"value":null}')
        self.assertFalse(Path(observed["cwd"]).exists())

    def test_http_worker_timeout_is_secret_safe(self) -> None:
        with (
            patch(
                "tools.release_foundation.process.run_captured_process_bytes",
                side_effect=ReleaseValidationError("private diagnostic"),
            ),
            self.assertRaises(browser.WebShellBrowserError) as failure,
        ):
            protocol._run_http_exchange(
                port=4444,
                method="POST",
                path="/session/session-1/url",
                body=b'{"url":"http://127.0.0.1:1/#private"}',
                timeout_seconds=0.01,
                maximum_response_bytes=1024,
            )
        self.assertNotIn("private", str(failure.exception))

    def test_http_worker_acquisition_unknown_survives_effect_poisoning(self) -> None:
        unknown = "WebDriver HTTP command process acquisition outcome is unknown"
        with (
            patch(
                "tools.release_foundation.process.run_captured_process_bytes",
                side_effect=ReleaseValidationError(unknown),
            ),
            self.assertRaisesRegex(browser.WebShellBrowserError, "outcome is unknown"),
        ):
            protocol._run_http_exchange(
                port=4444,
                method="POST",
                path="/session/session-1/url",
                body=b'{"url":"http://127.0.0.1:1/"}',
                timeout_seconds=0.01,
                maximum_response_bytes=1024,
            )

        client = browser.WebDriverClient(port=4444, expected_safari_version="26.0")
        client._session_id = "session-1"
        with (
            patch.object(
                protocol,
                "_run_http_exchange",
                side_effect=browser.WebShellBrowserError(unknown),
            ) as exchange,
            self.assertRaisesRegex(browser.WebShellBrowserError, "outcome is unknown"),
        ):
            client.navigate("http://127.0.0.1:8766/")
        self.assertEqual(exchange.call_count, 1)
        self.assertTrue(client._poisoned)

    def test_urllib_transport_includes_bounded_4xx_body_and_rejects_bad_framing(self) -> None:
        error_body = b'{"value":{"error":"no such element","message":"private"}}'
        response = _FakeResponse(status=404, body=error_body)
        opener = Mock()
        opener.open.side_effect = urllib.error.HTTPError(
            "http://127.0.0.1:4444/session",
            404,
            "private reason",
            response.headers,
            response._body,
        )
        result = protocol._urllib_exchange(
            port=4444,
            method="POST",
            path="/session/session-1/element",
            body=b"{}",
            deadline=time.monotonic() + 1,
            maximum_response_bytes=1024,
            opener=opener,
        )
        self.assertEqual(result.status, 404)
        self.assertEqual(result.body, error_body)

        malformed = _FakeResponse(
            status=200,
            body=b'{"value":null}',
            headers=(
                ("Content-Type", "application/json"),
                ("Content-Length", "14"),
                ("Transfer-Encoding", "chunked"),
            ),
        )
        opener.open.side_effect = None
        opener.open.return_value = malformed
        with self.assertRaises(protocol._WorkerError):
            protocol._urllib_exchange(
                port=4444,
                method="GET",
                path="/status",
                body=None,
                deadline=time.monotonic() + 1,
                maximum_response_bytes=1024,
                opener=opener,
            )
        self.assertTrue(malformed.closed)

    def test_redirect_handler_refuses_every_redirect_without_exposing_target(self) -> None:
        handler = protocol._NoRedirectHandler()
        request = urllib.request.Request("http://127.0.0.1:4444/status")
        self.assertIsNone(
            handler.redirect_request(
                request,
                object(),
                302,
                "private",
                {},
                "http://example.invalid/private-target",
            )
        )


class SafariWebDriverLifecycleTests(unittest.TestCase):
    def test_launch_uses_closed_detached_supervisor_and_revalidates_on_close(self) -> None:
        process = _FakeProcess()
        group = _ProcessGroup(process)
        coordinates = _coordinates()
        observed: dict[str, object] = {}

        def start(arguments: object, **kwargs: object) -> _FakeProcess:
            observed["arguments"] = arguments
            observed.update(kwargs)
            workspace = Path(kwargs["cwd"])
            observed["workspace"] = workspace
            observed["workspace_mode"] = stat.S_IMODE(workspace.stat().st_mode)
            observed["home_mode"] = stat.S_IMODE((workspace / "home").stat().st_mode)
            return process

        responses = iter(
            (
                _exchange({"ready": True}),
                _exchange(
                    {
                        "sessionId": "session-1",
                        "capabilities": {
                            "browserName": "safari",
                            "browserVersion": "26.0",
                            "platformName": "mac",
                        },
                    }
                ),
                _exchange(None),
                _exchange(None),
            )
        )
        with (
            patch.object(
                browser, "capture_safari_runtime_coordinates", return_value=coordinates
            ) as capture,
            patch.object(browser, "start_detached_process", side_effect=start),
            patch.object(
                protocol, "_run_http_exchange", side_effect=lambda **_kwargs: next(responses)
            ),
            patch.object(browser, "process_has_exited", return_value=False),
            patch.object(runtime, "_observe_retained_process", side_effect=group.observe),
            patch.object(runtime._custody, "complete_process", side_effect=group.complete),
            patch.object(runtime.os, "killpg", side_effect=group.killpg),
            patch.dict(os.environ, {"OPENAI_API_KEY": "private-ambient-secret"}),
        ):
            driver = browser.SafariWebDriver.launch(
                port=4444,
                startup_timeout_seconds=1,
                command_timeout_seconds=1,
                cleanup_grace_seconds=0.1,
            )
            workspace = observed["workspace"]
            with self.assertRaises(KeyboardInterrupt), driver:
                driver.create_session()
                raise KeyboardInterrupt("private-interrupt-detail")

        arguments = observed["arguments"]
        self.assertEqual(arguments[1:4], ("-I", "-S", "-B"))
        self.assertEqual(arguments[5], "--supervise")
        self.assertTrue(observed["workspace_mode"] == observed["home_mode"] == 0o700)
        self.assertEqual(
            set(observed["environment"]),
            {"HOME", "LANG", "LC_ALL", "PATH", "TMPDIR"},
        )
        self.assertNotIn("OPENAI_API_KEY", observed["environment"])
        self.assertFalse(workspace.exists())
        self.assertEqual(group.signals, [signal.SIGTERM])
        self.assertEqual(group.complete_calls, 1)
        self.assertEqual(capture.call_count, 2)

    def test_close_fails_if_runtime_coordinates_change_but_still_cleans(self) -> None:
        process = _FakeProcess()
        group = _ProcessGroup(process)
        before = _coordinates()
        after = _coordinates(safari_build="changed")
        with (
            patch.object(
                browser, "capture_safari_runtime_coordinates", side_effect=(before, after)
            ),
            patch.object(browser, "start_detached_process", return_value=process),
            patch.object(protocol, "_run_http_exchange", return_value=_exchange({"ready": True})),
            patch.object(browser, "process_has_exited", return_value=False),
            patch.object(runtime, "_observe_retained_process", side_effect=group.observe),
            patch.object(runtime._custody, "complete_process", side_effect=group.complete),
            patch.object(runtime.os, "killpg", side_effect=group.killpg),
        ):
            driver = browser.SafariWebDriver.launch(
                port=4444,
                startup_timeout_seconds=1,
                command_timeout_seconds=1,
                cleanup_grace_seconds=0.1,
            )
            workspace = driver._workspace
            with self.assertRaisesRegex(browser.WebShellBrowserError, "changed"):
                driver.close()
        self.assertFalse(workspace.exists())

    def test_cleanup_escalates_term_to_kill_and_reaps(self) -> None:
        process = _FakeProcess(exits_on_term=False)
        group = _ProcessGroup(process)
        with (
            patch.object(runtime, "_observe_retained_process", side_effect=group.observe),
            patch.object(runtime._custody, "complete_process", side_effect=group.complete),
            patch.object(runtime.os, "killpg", side_effect=group.killpg),
        ):
            runtime.terminate_process_group(process, grace_seconds=0.02)
        self.assertEqual(
            [value for value in group.signals if value != 0],
            [signal.SIGTERM, signal.SIGKILL],
        )
        self.assertEqual(process.returncode, -signal.SIGKILL)
        self.assertEqual(group.complete_calls, 1)
        self.assertFalse(process.wait_calls)

    def test_supervisor_kills_its_detached_group_when_parent_disappears(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary).resolve()
            os.chmod(workspace, 0o700)
            (workspace / "home").mkdir(mode=0o700)
            (workspace / "tmp").mkdir(mode=0o700)
            process = _FakeProcess(pid=4321)
            observed: dict[str, object] = {}

            def popen(arguments: object, **kwargs: object) -> _FakeProcess:
                observed["arguments"] = arguments
                observed.update(kwargs)
                return process

            with (
                patch.object(runtime.os, "getppid", side_effect=(1234, 1)),
                patch.object(runtime.os, "getpgrp", return_value=5678),
                patch.object(runtime.os, "getpid", return_value=5678),
                patch.object(runtime.subprocess, "Popen", side_effect=popen),
                patch.object(runtime.os, "killpg", side_effect=OSError("synthetic")) as killpg,
                patch.object(runtime.os, "_exit", side_effect=SystemExit(2)) as exit_process,
                self.assertRaises(SystemExit),
            ):
                runtime.supervise_safaridriver("1234", "4444", str(workspace))

        self.assertEqual(
            observed["arguments"],
            ("/usr/bin/safaridriver", "--port", "4444"),
        )
        self.assertFalse(observed["start_new_session"])
        killpg.assert_called_once_with(5678, signal.SIGKILL)
        exit_process.assert_called_once_with(2)

    def test_process_acquisition_timeout_cleans_a_late_child(self) -> None:
        process = _FakeProcess()
        group = _ProcessGroup(process)
        cleaned = threading.Event()

        def popen(*_args: object, **_kwargs: object) -> _FakeProcess:
            time.sleep(0.03)
            return process

        def killpg(process_group_id: int, signal_number: int) -> None:
            group.killpg(process_group_id, signal_number)
            if signal_number == signal.SIGTERM:
                cleaned.set()

        with (
            patch.object(runtime.subprocess, "Popen", side_effect=popen),
            patch.object(runtime, "_observe_retained_process", side_effect=group.observe),
            patch.object(runtime._custody, "complete_process", side_effect=group.complete),
            patch.object(runtime.os, "killpg", side_effect=killpg),
        ):
            with self.assertRaisesRegex(browser.WebShellBrowserError, "outcome is unknown"):
                runtime.start_detached_process(
                    ("/usr/bin/true",),
                    cwd=Path("/tmp"),
                    environment={},
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout_seconds=0.01,
                )
            self.assertTrue(cleaned.wait(timeout=0.5))
        self.assertEqual(group.signals, [signal.SIGTERM])
        self.assertEqual(group.complete_calls, 1)

    def test_process_acquisition_start_interruption_cleans_a_late_child(self) -> None:
        class SyntheticCancellation(BaseException):
            pass

        process = _FakeProcess()
        group = _ProcessGroup(process)
        cleaned = threading.Event()
        real_thread = threading.Thread

        class InterruptingThread:
            def __init__(self, *args: object, **kwargs: object) -> None:
                self._thread = real_thread(*args, **kwargs)

            def start(self) -> None:
                self._thread.start()
                raise SyntheticCancellation

        def popen(*_args: object, **_kwargs: object) -> _FakeProcess:
            time.sleep(0.03)
            return process

        def killpg(process_group_id: int, signal_number: int) -> None:
            group.killpg(process_group_id, signal_number)
            if signal_number == signal.SIGTERM:
                cleaned.set()

        with (
            patch.object(runtime.threading, "Thread", InterruptingThread),
            patch.object(runtime.subprocess, "Popen", side_effect=popen),
            patch.object(runtime, "_observe_retained_process", side_effect=group.observe),
            patch.object(runtime._custody, "complete_process", side_effect=group.complete),
            patch.object(runtime.os, "killpg", side_effect=killpg),
        ):
            with self.assertRaises(SyntheticCancellation):
                runtime.start_detached_process(
                    ("/usr/bin/true",),
                    cwd=Path("/tmp"),
                    environment={},
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout_seconds=1,
                )
            self.assertTrue(cleaned.wait(timeout=0.5))
        self.assertEqual(group.signals, [signal.SIGTERM])
        self.assertEqual(group.complete_calls, 1)


if __name__ == "__main__":
    unittest.main()
