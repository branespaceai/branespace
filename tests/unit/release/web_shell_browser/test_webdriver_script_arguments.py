"""Round-trip opaque element handles through the release client's W3C script routes."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from tools.web_shell_browser_support import protocol


class WebDriverScriptArgumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sessions = 0
        self.scripts = 0
        self.reference = {protocol.ELEMENT_KEY: "private-element"}
        self.transport = patch.object(protocol, "_run_http_exchange", side_effect=self.exchange)
        self.transport.start()
        self.addCleanup(self.transport.stop)
        self.client = self.open_client()

    def open_client(self) -> protocol.WebDriverClient:
        client = protocol.WebDriverClient(port=4444, expected_safari_version="26.0")
        client.create_session()
        return client

    def exchange(self, *, path: str, body: bytes | None, **_: object) -> protocol._HttpExchange:
        value = None
        if path == "/session":
            self.sessions += 1
            value = {
                "sessionId": f"private-session-{self.sessions}",
                "capabilities": {
                    "browserName": "safari",
                    "browserVersion": "26.0",
                    "platformName": "mac",
                },
            }
        elif path.endswith("/element"):
            value = self.reference
        elif "/execute/" in path:
            self.scripts += 1
            value = json.loads(body)["args"]
        return protocol._HttpExchange(
            status=200, content_type="application/json", body=json.dumps({"value": value}).encode()
        )

    def test_elements_and_json_round_trip_through_both_script_commands(self) -> None:
        element = self.client.find_css("input")
        arguments = (element, {"nested": (element, "text", 7, None, False)})
        for execute in (self.client.execute_script, self.client.execute_async_script):
            value = execute("return arguments", arguments=arguments)
            self.assertEqual(value, [element, {"nested": [element, "text", 7, None, False]}])
            self.assertNotIn("private-element", repr(value))
        self.assertEqual(self.scripts, 2)

    def test_stale_foreign_and_raw_references_fail_before_script_dispatch(self) -> None:
        other = self.open_client()
        foreign = other.find_css("input")
        stale = self.client.find_css("input")
        with self.assertRaises(protocol.WebShellBrowserError) as error:
            self.client.execute_script("return arguments", arguments=(foreign,))
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.scripts, 0)
        self.client.close_session()
        self.client.create_session()
        current = self.client.find_css("input")

        for execute in (self.client.execute_script, self.client.execute_async_script):
            for invalid in (stale, foreign, self.reference):
                with self.assertRaises(protocol.WebShellBrowserError) as error:
                    execute("return arguments", arguments=([{"nested": invalid}],))
                self.assertNotIn("private", str(error.exception))
            self.assertEqual(self.scripts, 0)
        self.assertEqual(
            self.client.execute_script("return arguments", arguments=(current,)), [current]
        )
        self.assertEqual(self.scripts, 1)

    def test_invalid_and_oversized_arguments_stay_local(self) -> None:
        cyclic = []
        cyclic.append(cyclic)
        invalid = (
            cyclic,
            [None] * 16_385,
            "x" * (1024 * 1024),
            {"private": float("nan")},
        )
        for argument in invalid:
            with self.assertRaises(protocol.WebShellBrowserError) as error:
                self.client.execute_script("return arguments", arguments=(argument,))
            self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.scripts, 0)
        self.assertEqual(self.client.execute_script("return arguments", arguments=()), [])
