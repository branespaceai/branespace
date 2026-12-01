from __future__ import annotations

import base64
import json
import unittest
from unittest.mock import patch

from tools.web_shell_browser_support import protocol, runtime
from tools.web_shell_browser_support import web_shell_browser as browser


def _exchange(value: object, *, status: int = 200) -> protocol._HttpExchange:
    return protocol._HttpExchange(
        status=status,
        content_type="application/json",
        body=json.dumps({"value": value}, separators=(",", ":")).encode(),
    )


def _client() -> browser.WebDriverClient:
    client = browser.WebDriverClient(
        port=4444,
        expected_safari_version="26.0",
        timeout_seconds=2,
    )
    client._session_id = "session-1"
    client._session_generation = 1
    return client


def _element(identifier: str = "element-1") -> browser.WebDriverElement:
    return browser.WebDriverElement(identifier, 1)


class WebDriverFixedMatrixPrimitiveTests(unittest.TestCase):
    def test_primitives_use_only_their_exact_w3c_routes_and_payloads(self) -> None:
        responses = iter(
            (
                _exchange("http://127.0.0.1:8766/#private-fragment"),
                _exchange(None),
                _exchange(
                    [
                        {protocol.ELEMENT_KEY: "element-1"},
                        {protocol.ELEMENT_KEY: "element-2"},
                    ]
                ),
                _exchange("Visible\ntext"),
                _exchange("dialog"),
                _exchange(None),
                _exchange({"checked": True}),
                _exchange({protocol.ELEMENT_KEY: "element-2"}),
                _exchange(None),
                _exchange(None),
                _exchange({"done": True}),
                _exchange("Prompt text"),
                _exchange(None),
                _exchange(None),
                _exchange(None),
            )
        )
        requests: list[dict[str, object]] = []

        def exchange(**kwargs: object) -> protocol._HttpExchange:
            requests.append(kwargs)
            return next(responses)

        with patch.object(protocol, "_run_http_exchange", side_effect=exchange):
            client = _client()
            self.assertEqual(
                client.current_url(),
                "http://127.0.0.1:8766/#private-fragment",
            )
            client.refresh()
            elements = client.find_css_all("[data-kind='private']")
            self.assertEqual(len(elements), 2)
            self.assertNotIn("element-1", repr(elements[0]))
            self.assertEqual(client.element_text(elements[0]), "Visible\ntext")
            self.assertEqual(client.element_attribute(elements[0], "aria-label"), "dialog")
            self.assertIsNone(client.element_attribute(elements[0], "data-missing"))
            self.assertEqual(
                client.element_property(elements[0], "privateState"),
                {"checked": True},
            )
            active = client.active_element()
            self.assertNotIn("element-2", repr(active))
            client.send_keys(elements[0], "/private/fixture/upload.txt")
            client.press_key(
                browser.WebDriverKey.TAB,
                modifiers=(browser.WebDriverKey.SHIFT,),
            )
            self.assertEqual(
                client.execute_async_script(
                    "window.setTimeout(arguments[arguments.length - 1], 0)",
                    arguments=({"private": "argument"},),
                    timeout_seconds=0.25,
                ),
                {"done": True},
            )
            self.assertEqual(client.alert_text(), "Prompt text")
            client.set_alert_text("private answer")
            client.accept_alert()
            client.dismiss_alert()

        self.assertEqual(
            [(request["method"], request["path"]) for request in requests],
            [
                ("GET", "/session/session-1/url"),
                ("POST", "/session/session-1/refresh"),
                ("POST", "/session/session-1/elements"),
                ("GET", "/session/session-1/element/element-1/text"),
                ("GET", "/session/session-1/element/element-1/attribute/aria-label"),
                ("GET", "/session/session-1/element/element-1/attribute/data-missing"),
                ("GET", "/session/session-1/element/element-1/property/privateState"),
                ("GET", "/session/session-1/element/active"),
                ("POST", "/session/session-1/element/element-1/value"),
                ("POST", "/session/session-1/actions"),
                ("POST", "/session/session-1/execute/async"),
                ("GET", "/session/session-1/alert/text"),
                ("POST", "/session/session-1/alert/text"),
                ("POST", "/session/session-1/alert/accept"),
                ("POST", "/session/session-1/alert/dismiss"),
            ],
        )
        self.assertEqual(json.loads(requests[1]["body"]), {})
        self.assertEqual(
            json.loads(requests[2]["body"]),
            {"using": "css selector", "value": "[data-kind='private']"},
        )
        self.assertEqual(
            json.loads(requests[8]["body"]),
            {"text": "/private/fixture/upload.txt"},
        )
        self.assertEqual(
            json.loads(requests[9]["body"]),
            {
                "actions": [
                    {
                        "actions": [
                            {"type": "keyDown", "value": "\ue008"},
                            {"type": "keyDown", "value": "\ue004"},
                            {"type": "keyUp", "value": "\ue004"},
                            {"type": "keyUp", "value": "\ue008"},
                        ],
                        "id": "keyboard",
                        "type": "key",
                    }
                ]
            },
        )
        self.assertEqual(requests[10]["timeout_seconds"], 0.25)
        self.assertEqual(json.loads(requests[12]["body"]), {"text": "private answer"})
        for request in requests:
            body = request["body"]
            protocol._decode_worker_request(
                {
                    "method": request["method"],
                    "path": request["path"],
                    "body_base64": (
                        None if body is None else base64.b64encode(body).decode("ascii")
                    ),
                }
            )

    def test_read_responses_are_bounded_well_formed_and_secret_safe(self) -> None:
        client = _client()
        with patch.object(
            protocol,
            "_run_http_exchange",
            return_value=_exchange("about:blank"),
        ):
            self.assertEqual(client.current_url(), "about:blank")

        cases = (
            (
                "current URL",
                "https://private.example.invalid/",
                lambda client: client.current_url(),
            ),
            (
                "element collection",
                [{protocol.ELEMENT_KEY: "private/invalid"}],
                lambda client: client.find_css_all(".item"),
            ),
            (
                "element text",
                42,
                lambda client: client.element_text(_element()),
            ),
            (
                "element attribute",
                False,
                lambda client: client.element_attribute(_element(), "role"),
            ),
            (
                "active element",
                {protocol.ELEMENT_KEY: "private/invalid"},
                lambda client: client.active_element(),
            ),
            (
                "alert text",
                "\ud800",
                lambda client: client.alert_text(),
            ),
        )
        for label, response, invoke in cases:
            with self.subTest(label=label):
                client = _client()
                with (
                    patch.object(protocol, "_run_http_exchange", return_value=_exchange(response)),
                    self.assertRaises(browser.WebShellBrowserError) as failure,
                ):
                    invoke(client)
                self.assertNotIn("private", str(failure.exception))
                self.assertFalse(client._poisoned)

        client = _client()
        oversized = [{protocol.ELEMENT_KEY: "element-1"}] * 4097
        with (
            patch.object(protocol, "_run_http_exchange", return_value=_exchange(oversized)),
            self.assertRaisesRegex(browser.WebShellBrowserError, "malformed"),
        ):
            client.find_css_all(".item")
        self.assertFalse(client._poisoned)

        client = _client()
        with (
            patch.object(
                protocol,
                "_run_http_exchange",
                return_value=_exchange("x" * (512 * 1024 + 1)),
            ),
            self.assertRaisesRegex(browser.WebShellBrowserError, "malformed"),
        ):
            client.element_text(_element())
        self.assertFalse(client._poisoned)

    def test_remote_element_values_remain_opaque_and_session_bound(self) -> None:
        client = _client()
        response = {
            "nested": [{protocol.ELEMENT_KEY: "private-element-identifier"}],
        }
        with patch.object(
            protocol,
            "_run_http_exchange",
            return_value=_exchange(response),
        ):
            value = client.execute_script("return document.activeElement")
        self.assertIsInstance(value, dict)
        remote_element = value["nested"][0]  # type: ignore[index]
        self.assertIsInstance(remote_element, browser.WebDriverElement)
        self.assertNotIn("private-element-identifier", repr(remote_element))

        with patch.object(protocol, "_run_http_exchange", return_value=_exchange(None)):
            client.click(remote_element)

    def test_invalid_names_keys_and_payloads_never_reach_transport(self) -> None:
        client = _client()
        element = _element()
        invalid_calls = (
            lambda: client.element_attribute(element, "../private"),
            lambda: client.element_property(element, "private/name"),
            lambda: client.send_keys(element, "private\npath"),
            lambda: client.press_key("\ue004"),  # type: ignore[arg-type]
            lambda: client.press_key(
                browser.WebDriverKey.TAB,
                modifiers=(browser.WebDriverKey.TAB,),
            ),
            lambda: client.press_key(
                browser.WebDriverKey.TAB,
                modifiers=(browser.WebDriverKey.SHIFT, browser.WebDriverKey.SHIFT),
            ),
        )
        with patch.object(protocol, "_run_http_exchange") as exchange:
            for invoke in invalid_calls:
                with (
                    self.subTest(invoke=invoke),
                    self.assertRaises(browser.WebShellBrowserError) as failure,
                ):
                    invoke()
                self.assertNotIn("private", str(failure.exception))
        exchange.assert_not_called()
        self.assertFalse(client._poisoned)

    def test_every_ambiguous_effect_is_single_attempt_and_poisons_on_transport_loss(self) -> None:
        invocations = (
            ("refresh", lambda client: client.refresh()),
            ("send keys", lambda client: client.send_keys(_element(), "private")),
            ("keyboard", lambda client: client.press_key(browser.WebDriverKey.TAB)),
            (
                "async script",
                lambda client: client.execute_async_script("return 'private'"),
            ),
            ("alert input", lambda client: client.set_alert_text("private")),
            ("alert acceptance", lambda client: client.accept_alert()),
            ("alert dismissal", lambda client: client.dismiss_alert()),
        )
        for label, invoke in invocations:
            with self.subTest(label=label):
                client = _client()
                with patch.object(
                    protocol,
                    "_run_http_exchange",
                    side_effect=browser.WebShellBrowserError("private transport detail"),
                ) as exchange:
                    with self.assertRaises(browser.WebShellBrowserError) as failure:
                        invoke(client)
                    self.assertNotIn("private", str(failure.exception))
                    with self.assertRaisesRegex(browser.WebShellBrowserError, "unusable"):
                        client.current_url()
                self.assertEqual(exchange.call_count, 1)

    def test_effect_protocol_and_malformed_success_outcomes_poison(self) -> None:
        protocol_failure = _exchange(
            {"error": "no such alert", "message": "private body"},
            status=404,
        )
        client = _client()
        with (
            patch.object(protocol, "_run_http_exchange", return_value=protocol_failure),
            self.assertRaises(browser.WebDriverProtocolError) as failure,
        ):
            client.accept_alert()
        self.assertEqual(failure.exception.error_code, "no such alert")
        self.assertNotIn("private", str(failure.exception))
        self.assertTrue(client._poisoned)

        client = _client()
        with (
            patch.object(
                protocol,
                "_run_http_exchange",
                return_value=_exchange({protocol.ELEMENT_KEY: "private/invalid"}),
            ),
            self.assertRaises(browser.WebShellBrowserError) as failure,
        ):
            client.execute_async_script("return arguments[arguments.length - 1]()")
        self.assertNotIn("private", str(failure.exception))
        self.assertTrue(client._poisoned)

        client = _client()
        with (
            patch.object(
                protocol,
                "_run_http_exchange",
                return_value=_exchange({"private": "non-null"}),
            ),
            self.assertRaises(browser.WebShellBrowserError) as failure,
        ):
            client.refresh()
        self.assertNotIn("private", str(failure.exception))
        self.assertTrue(client._poisoned)

    def test_async_script_deadline_and_payload_validation_happen_before_effect(self) -> None:
        client = _client()
        with patch.object(protocol, "_run_http_exchange") as exchange:
            with self.assertRaises(browser.WebShellBrowserError):
                client.execute_async_script(
                    "return arguments[arguments.length - 1]()",
                    timeout_seconds=runtime.MAX_COMMAND_TIMEOUT_SECONDS + 1,
                )
            with self.assertRaises(browser.WebShellBrowserError):
                client.execute_async_script(
                    "return arguments[arguments.length - 1]()",
                    arguments=(object(),),
                )
        exchange.assert_not_called()
        self.assertFalse(client._poisoned)

    def test_http_worker_accepts_only_fixed_method_route_and_body_shapes(self) -> None:
        body = base64.b64encode(b"{}").decode("ascii")
        accepted = (
            ("GET", "/status", None),
            ("POST", "/session", body),
            ("GET", "/session/session-1/url", None),
            ("POST", "/session/session-1/element/element-1/value", body),
            ("GET", "/session/session-1/element/element-1/attribute/aria-label", None),
            ("POST", "/session/session-1/alert/accept", body),
            ("POST", "/session/session-1/window/rect", body),
        )
        for method, path, encoded_body in accepted:
            with self.subTest(method=method, path=path):
                self.assertEqual(
                    protocol._decode_worker_request(
                        {"method": method, "path": path, "body_base64": encoded_body}
                    ),
                    (method, path, None if encoded_body is None else b"{}"),
                )

        rejected = (
            ("PUT", "/session/session-1/url", body),
            ("GET", "/private", None),
            ("GET", "/status?private=1", None),
            ("GET", "/session/session-1/url", body),
            ("POST", "/session/session-1/refresh", None),
            ("POST", "/session/session-1/window/rect", None),
            ("GET", "/session/session-1/window/rect", None),
            ("POST", "/session/session-1/window", body),
            ("GET", "/session/private%2Fsession/url", None),
            ("GET", "/session/session-1/element/element-1/attribute/private%2Fname", None),
        )
        for method, path, encoded_body in rejected:
            with self.subTest(method=method, path=path), self.assertRaises(protocol._WorkerError):
                protocol._decode_worker_request(
                    {"method": method, "path": path, "body_base64": encoded_body}
                )


if __name__ == "__main__":
    unittest.main()
