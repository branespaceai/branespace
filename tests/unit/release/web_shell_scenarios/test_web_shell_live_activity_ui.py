from __future__ import annotations

import unittest
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tools.web_shell.acceptance.agentic_ui import AgenticUi, LiveActivityUi
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_browser_support.protocol import WebDriverClient, WebShellBrowserError

ACTIVE = ".agentic-workspace:not([aria-hidden='true'])"
SESSION = "bf682f3e-df4e-4e98-9471-1731dc32b0d1"
CORE_STATUS = f'{ACTIVE} [data-activity-kind="status"] .agentic-session-activity__label'
ACTIVITY_SUMMARY = f"{ACTIVE} details.agentic-live-activity:not([open]) > summary"


@dataclass(frozen=True, slots=True)
class _Element:
    name: str


class _Driver:
    def __init__(self) -> None:
        self.elements: dict[str, tuple[_Element, ...]] = {}
        self.text: dict[_Element, str] = {}
        self.disabled: dict[_Element, list[bool]] = {}
        self.execute_script = Mock()

    def current_url(self) -> str:
        return f"http://127.0.0.1/?session={SESSION}"

    def find_css(self, selector: str) -> _Element:
        return self.elements[selector][0]

    def find_css_all(self, selector: str) -> tuple[_Element, ...]:
        return self.elements.get(selector, ())

    def element_text(self, element: _Element) -> str:
        return self.text[element]

    def element_property(self, element: _Element, name: str) -> object:
        if name != "disabled":
            raise AssertionError("unexpected property")
        values = self.disabled[element]
        return values.pop(0) if len(values) > 1 else values[0]

    def click(self, element: _Element) -> None:
        if element not in self.disabled:
            raise AssertionError("unexpected click")


def _ui(driver: _Driver) -> LiveActivityUi:
    browser = SimpleNamespace(driver=driver)
    return LiveActivityUi(AgenticUi(browser))  # type: ignore[arg-type]


class LiveActivityUiTests(unittest.TestCase):
    def test_observes_core_status_exact_provisional_and_buffer_eviction(self) -> None:
        driver = _Driver()
        root = _Element("root")
        core = _Element("core")
        summary = _Element("summary")
        driver.elements = {
            ACTIVE: (root,),
            CORE_STATUS: (core,),
            ACTIVITY_SUMMARY: (summary,),
        }
        driver.text = {
            root: "Core private-stream-marker",
            core: "Core",
            summary: "Activity",
        }
        driver.disabled[summary] = [False]
        ui = _ui(driver)

        ui.wait_core_status()
        # A detached card, its zero-opacity entrance frame and a partial delta are not proof.
        driver.execute_script.side_effect = [
            None,
            None,
            ["turn", "running", "private-", "private-"],
            ["turn", "running", "private-stream-marker", "private-stream-marker"],
        ]
        with patch("tools.web_shell.acceptance.agentic_ui.time.sleep"):
            ui.wait_provisional_exact("private-stream-marker")
        self.assertEqual(driver.execute_script.call_count, 4)
        for read in driver.execute_script.call_args_list:
            self.assertEqual(read.kwargs["arguments"], (ACTIVE, SESSION))
        agentic = Mock(spec=AgenticUi)
        agentic._control.side_effect = ("live", "selected", "original-tab")
        agentic.session_id.return_value = "session-a"
        agentic.driver.element_attribute.side_effect = ("same-turn", "first-tab")
        agentic.driver.find_css_all.return_value = ()
        client = WebDriverClient(port=12345, expected_safari_version="27.0")
        agentic.driver.execute_script.side_effect = client.execute_script
        with (
            patch.object(client, "_require_session", return_value="synthetic"),
            patch.object(client, "_request", side_effect=(True, False, True)) as request,
        ):
            LiveActivityUi(agentic).reconnect_current_stream()
            with self.assertRaisesRegex(WebShellBrowserError, "script is invalid"):
                client.execute_script("return\x00true;")
        self.assertEqual(request.call_count, 3)
        agentic.open_new_session.assert_called_once_with()
        agentic.driver.click.assert_called_once_with("original-tab")
        agentic.wait_session.assert_called_once_with("session-a")
        observed = agentic.driver.execute_script.call_args_list
        self.assertIn("activity_after", observed[0].args[0])
        self.assertEqual(observed[0].kwargs["arguments"], ("session-a", "same-turn"))
        self.assertEqual(observed[-1], call("return window.__branespaceLiveResumeSeen();"))
        driver.execute_script.side_effect = None
        driver.execute_script.return_value = ["turn", "running", "x" * 512, "x" * 512]
        self.assertEqual(ui.wait_evicted_unit_output(unit="x", original_count=520), 512)
        self.assertNotIn("private-stream-marker", repr(ui))

    def test_requires_terminal_reconciliation_and_rejects_surviving_private_content(self) -> None:
        driver = _Driver()
        root = _Element("root")
        driver.elements = {ACTIVE: (root,)}
        driver.text[root] = "State failed Safe closed diagnosis"
        ui = _ui(driver)

        # A missing card or a running turn without text is insufficient terminal evidence.
        driver.execute_script.side_effect = [
            None,
            ["turn", "running", None, None],
            ["turn", "failed", None, None],
        ]
        with patch("tools.web_shell.acceptance.agentic_ui.time.sleep"):
            ui.wait_no_provisional_output()
        self.assertEqual(driver.execute_script.call_count, 3)
        driver.execute_script.side_effect = None
        for projection, message in (
            (False, "projection was invalid"),
            (["other", "failed", None, None], "different turn"),
            (["turn", "running", "partial", ""], "was not visible"),
            (["turn", {}, None, None], "turn was invalid"),
        ):
            with self.subTest(message=message):
                driver.execute_script.return_value = projection
                with self.assertRaisesRegex(WebShellAcceptanceError, message):
                    ui.wait_no_provisional_output()
        driver.execute_script.return_value = None
        with (
            patch("tools.web_shell.acceptance.agentic_ui.time.monotonic", side_effect=[0, 31]),
            self.assertRaisesRegex(WebShellAcceptanceError, "removal timed out"),
        ):
            ui.wait_no_provisional_output()
        driver.execute_script.reset_mock()
        driver.execute_script.side_effect = WebShellBrowserError("session unavailable")
        with self.assertRaisesRegex(WebShellBrowserError, "session unavailable"):
            ui.wait_provisional_exact("expected")
        driver.execute_script.assert_called_once()
        ui.require_private_fragments_absent(("provider-private-body", "provisional only"))

        driver.text[root] = "State failed provider-private-body"
        with self.assertRaisesRegex(
            WebShellAcceptanceError,
            "transient provider material survived",
        ):
            ui.require_private_fragments_absent(("provider-private-body",))


if __name__ == "__main__":
    unittest.main()
