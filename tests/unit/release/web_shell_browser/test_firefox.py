from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from tools.web_shell_browser_support import firefox, protocol, runtime

_BROWSER = Path("/usr/lib/firefox-esr/firefox-esr")
_DRIVER = Path("/opt/test-tools/geckodriver")
_VERSION = "153.5.0"
_BUILD = "20261006170429"
_METADATA = f"[App]\nName=Firefox\nVendor=Mozilla\nVersion={_VERSION}\nBuildID={_BUILD}\n".encode()


def _snapshot(path: Path, digest: str) -> runtime._ExecutableSnapshot:
    return runtime._ExecutableSnapshot(str(path), str(path), "0755", 0, 0, 1024, 1, 2, digest)


def _coordinates() -> firefox.FirefoxRuntimeCoordinates:
    return firefox.FirefoxRuntimeCoordinates(
        _snapshot(_BROWSER, "sha256:" + "a" * 64),
        _snapshot(_DRIVER, "sha256:" + "b" * 64),
        _VERSION,
        _BUILD,
        "arm64",
        "sha256:" + "c" * 64,
        "sha256:" + "d" * 64,
        "0.37.1",
        "sha256:" + "e" * 64,
    )


def _response(value: object) -> protocol._HttpExchange:
    return protocol._HttpExchange(
        status=200, content_type="application/json", body=json.dumps({"value": value}).encode()
    )


def _client() -> protocol.WebDriverClient:
    return protocol.WebDriverClient(
        port=4444, firefox=protocol.FirefoxSelection(_BROWSER, _VERSION, _BUILD)
    )


def _session(**changes: object) -> dict:
    capabilities = {
        "browserName": "firefox",
        "browserVersion": _VERSION,
        "platformName": "linux",
        "moz:buildID": _BUILD,
    }
    capabilities.update(changes)
    return {"sessionId": "private-session", "capabilities": capabilities}


class FirefoxProtocolTests(unittest.TestCase):
    def test_session_requests_explicit_headless_binary_and_checks_actual_build(self):
        with patch.object(
            protocol,
            "_run_http_exchange",
            side_effect=(_response(_session()), _response(None), _response(None)),
        ) as transport:
            client = _client()
            session = client.create_session()
            client.close_session()
        self.assertEqual(session.browser_name, "firefox")
        self.assertEqual(session.browser_version, _VERSION)
        self.assertEqual(session.platform_name, "linux")
        self.assertNotIn("private-session", repr(session))
        self.assertEqual(
            json.loads(transport.call_args_list[0].kwargs["body"]),
            {
                "capabilities": {
                    "alwaysMatch": {
                        "browserName": "firefox",
                        "moz:firefoxOptions": {"binary": str(_BROWSER), "args": ["-headless"]},
                    },
                    "firstMatch": [{}],
                }
            },
        )

    def test_mismatched_or_missing_browser_facts_poison_without_recreation(self):
        for change in (
            {"browserName": "safari"},
            {"browserVersion": "153.6.0"},
            {"platformName": "windows"},
            {"moz:buildID": "20261006170430"},
            {"moz:buildID": None},
        ):
            with (
                self.subTest(change=change),
                patch.object(
                    protocol, "_run_http_exchange", return_value=_response(_session(**change))
                ) as transport,
            ):
                client = _client()
                with self.assertRaisesRegex(runtime.WebShellBrowserError, "selected browser"):
                    client.create_session()
                with self.assertRaises(runtime.WebShellBrowserError):
                    client.create_session()
                transport.assert_called_once()

    def test_ambiguous_creation_is_single_attempt_and_never_retried(self):
        with patch.object(protocol, "_run_http_exchange", side_effect=TimeoutError) as transport:
            client = _client()
            for _attempt in range(2):
                with self.assertRaises(runtime.WebShellBrowserError):
                    client.create_session()
        transport.assert_called_once()

    def test_selection_requires_one_browser_and_closed_native_coordinates(self):
        for kwargs in (
            {},
            {
                "expected_safari_version": "26.0",
                "firefox": protocol.FirefoxSelection(_BROWSER, _VERSION, _BUILD),
            },
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(runtime.WebShellBrowserError):
                protocol.WebDriverClient(port=4444, **kwargs)
        for binary, version, build in (
            (Path("relative"), _VERSION, _BUILD),
            (Path("/usr/../firefox"), _VERSION, _BUILD),
            (_BROWSER, "153.5beta", _BUILD),
            (_BROWSER, _VERSION, "bad"),
            (_BROWSER, _VERSION, "２０２６１００６１７０４２９"),
        ):
            with (
                self.subTest(binary=binary, version=version, build=build),
                self.assertRaises(runtime.WebShellBrowserError),
            ):
                protocol.FirefoxSelection(binary, version, build)


class FirefoxCoordinateTests(unittest.TestCase):
    def capture(self, *, metadata=_METADATA, outputs=None, changed=False):
        coordinates = _coordinates()
        snapshots = [
            coordinates.browser,
            coordinates.driver,
            coordinates.browser,
            coordinates.driver,
        ]
        if changed:
            snapshots[2] = replace(coordinates.browser, sha256="sha256:" + "f" * 64)
        with ExitStack() as stack:
            stack.enter_context(patch.object(firefox.sys, "platform", "linux"))
            stack.enter_context(patch.object(firefox.platform, "machine", return_value="aarch64"))
            stack.enter_context(patch.object(firefox, "_native_executable", side_effect=snapshots))
            stack.enter_context(
                patch.object(runtime, "_read_bounded_regular_file", return_value=metadata)
            )
            runner = stack.enter_context(
                patch.object(
                    firefox,
                    "run_captured_process_bytes",
                    autospec=True,
                    side_effect=outputs
                    or (b"Mozilla Firefox 153.5.0esr\n", b"geckodriver 0.37.1 (revision)\n"),
                )
            )
            result = firefox.capture_firefox_runtime_coordinates(_BROWSER, _DRIVER)
            for call in runner.call_args_list:
                self.assertEqual(call.kwargs["maximum_bytes"], 4096)
                self.assertEqual(call.kwargs["child_umask"], 0o077)
                self.assertNotIn("DISPLAY", call.kwargs["environment"])
                self.assertFalse(call.kwargs["cwd"].exists())
            return result

    def test_capture_keeps_file_custody_outside_stable_browser_identity(self):
        coordinates = self.capture()
        identity = coordinates.manifest_identity()
        self.assertEqual(identity["name"], "firefox")
        self.assertEqual(identity["platform"], "linux")
        self.assertEqual(identity["architecture"], "arm64")
        self.assertEqual(identity["version"], _VERSION)
        self.assertEqual(identity["build"], _BUILD)
        self.assertEqual(identity["geckodriver_version"], "0.37.1")
        self.assertEqual(len(identity), 11)
        self.assertNotIn("fixed_path", identity)
        self.assertEqual(coordinates.as_dict()["browser_executable"]["uid"], 0)

    def test_capture_rejects_changed_binary_or_different_product(self):
        cases = (
            {"changed": True},
            {"metadata": _METADATA.replace(b"Mozilla", b"Other")},
            {"metadata": _METADATA.replace(_BUILD.encode(), b"not-a-build")},
            {"outputs": (b"Mozilla Firefox 154.0\n", b"geckodriver 0.37.1 (revision)\n")},
            {"outputs": (b"Mozilla Firefox 153.5.0esr\n", b"unknown driver\n")},
        )
        for case in cases:
            with self.subTest(case=case), self.assertRaises(runtime.WebShellBrowserError):
                self.capture(**case)

    def test_capture_rejects_foreign_host_before_running_any_binary(self):
        for system, machine in (("darwin", "arm64"), ("linux", "i686")):
            with (
                self.subTest(system=system, machine=machine),
                patch.object(firefox.sys, "platform", system),
                patch.object(firefox.platform, "machine", return_value=machine),
                patch.object(firefox, "run_captured_process_bytes") as runner,
                self.assertRaises(runtime.WebShellBrowserError),
            ):
                firefox.capture_firefox_runtime_coordinates(_BROWSER, _DRIVER)
            runner.assert_not_called()

    def test_native_elf_requires_canonical_executable_matching_host_architecture(self):
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary).resolve() / "firefox"
            header = b"\x7fELF\x02\x01\x01" + b"\x00" * 11 + (183).to_bytes(2, "little")
            binary.write_bytes(header)
            alias = binary.with_name("alias")
            alias.symlink_to(binary)
            snapshot = _snapshot(binary, "sha256:" + "a" * 64)
            with patch.object(runtime, "_snapshot_executable", return_value=snapshot):
                self.assertEqual(
                    firefox._native_executable(binary, "arm64", label="test"), snapshot
                )
                for path, architecture in (
                    (alias, "arm64"),
                    (binary, "x86_64"),
                    (binary.with_name("missing"), "arm64"),
                ):
                    with (
                        self.subTest(path=path, architecture=architecture),
                        self.assertRaises(runtime.WebShellBrowserError),
                    ):
                        firefox._native_executable(path, architecture, label="test")
                binary.write_bytes(b"#!/bin/sh\n")
                with self.assertRaises(runtime.WebShellBrowserError):
                    firefox._native_executable(binary, "arm64", label="test")


class FirefoxCustodyTests(unittest.TestCase):
    def test_close_attempts_all_cleanup_steps_once_after_session_failure(self):
        client = Mock()
        client.close_session.side_effect = runtime.WebShellBrowserError("session unavailable")
        coordinates = _coordinates()
        process, workspace = Mock(), Path("/private/disposable-workspace")
        driver = firefox.FirefoxWebDriver(process, workspace, client, coordinates, 2)
        with (
            patch.object(runtime, "terminate_process_group") as terminate,
            patch.object(
                firefox, "capture_firefox_runtime_coordinates", return_value=coordinates
            ) as capture,
            patch.object(runtime, "remove_private_workspace") as remove,
        ):
            with self.assertRaisesRegex(runtime.WebShellBrowserError, "session unavailable"):
                driver.close()
            driver.close()
        terminate.assert_called_once_with(process, grace_seconds=3)
        capture.assert_called_once_with(_BROWSER, _DRIVER, timeout_seconds=2)
        remove.assert_called_once_with(workspace)
        client.close_session.assert_called_once()

    def test_close_rejects_changed_browser_and_still_removes_profile(self):
        coordinates = _coordinates()
        driver = firefox.FirefoxWebDriver(
            Mock(), Path("/private/disposable"), Mock(), coordinates, 2
        )
        with (
            patch.object(runtime, "terminate_process_group"),
            patch.object(
                firefox,
                "capture_firefox_runtime_coordinates",
                return_value=replace(coordinates, build="20261006170430"),
            ),
            patch.object(runtime, "remove_private_workspace") as remove,
            self.assertRaisesRegex(runtime.WebShellBrowserError, "changed"),
        ):
            driver.close()
        remove.assert_called_once()

    def test_supervisor_passes_only_selected_numeric_loopback_driver(self):
        with (
            patch.object(
                firefox, "capture_firefox_runtime_coordinates", return_value=_coordinates()
            ),
            patch.object(runtime, "supervise_driver_process", return_value=0) as supervise,
        ):
            self.assertEqual(
                firefox._main(
                    ["--supervise", "123", "4444", "/tmp/private", str(_BROWSER), str(_DRIVER)]
                ),
                0,
            )
        self.assertEqual(
            supervise.call_args.kwargs,
            {
                "parent_pid": 123,
                "workspace": Path("/tmp/private"),
                "arguments": (
                    str(_DRIVER),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "4444",
                    "--binary",
                    str(_BROWSER),
                    "--log",
                    "fatal",
                ),
            },
        )
