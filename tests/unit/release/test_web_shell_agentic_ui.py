from __future__ import annotations

import unittest
from dataclasses import dataclass
from types import SimpleNamespace

from tools.web_shell_acceptance_phases.agentic_ui import AgenticUi
from tools.web_shell_browser_support.web_shell_browser import WebDriverProtocolError

ACTIVE = ".agentic-workspace:not([aria-hidden='true'])"
STATE = f"{ACTIVE} .agentic-session-message--assistant .agentic-session-turn-state"
USER = f"{ACTIVE} .agentic-session-message--user .agentic-session-message__content"
ASSISTANT = f"{ACTIVE} .agentic-session-message--assistant .agentic-session-message__content"
OUTPUT = f"{ACTIVE} .agentic-session-message--assistant .agentic-markdown"
SESSION_ID = "11111111-1111-4111-8111-111111111111"


@dataclass(frozen=True, slots=True)
class _Element:
    name: str


class _Driver:
    def __init__(self) -> None:
        self.elements: dict[str, tuple[_Element, ...]] = {}
        self.text: dict[_Element, str] = {}
        self.attributes: dict[tuple[_Element, str], str | None] = {}
        self.properties: dict[tuple[_Element, str], object] = {}
        self.scripts: list[str] = []
        self.mutation_count = 0

    def current_url(self) -> str:
        return f"http://127.0.0.1:8765/?session={SESSION_ID}"

    def find_css(self, selector: str) -> _Element:
        found = self.find_css_all(selector)
        if not found:
            raise WebDriverProtocolError(operation="element query", error_code="no such element")
        return found[0]

    def find_css_all(self, selector: str) -> tuple[_Element, ...]:
        return self.elements.get(selector, ())

    def element_text(self, element: _Element) -> str:
        return self.text[element]

    def element_attribute(self, element: _Element, name: str) -> str | None:
        return self.attributes.get((element, name))

    def element_property(self, element: _Element, name: str) -> object:
        return self.properties[(element, name)]

    def execute_script(self, script: str, *, arguments=()):  # type: ignore[no-untyped-def]
        del arguments
        self.scripts.append(script)
        if "TurnFaultInstalled" in script:
            return True
        if "TurnMutationCount" in script:
            return self.mutation_count
        raise AssertionError("unexpected script")


def _ui(driver: _Driver) -> AgenticUi:
    browser = SimpleNamespace(driver=driver)
    return AgenticUi(browser)  # type: ignore[arg-type]


class AgenticUiTests(unittest.TestCase):
    def test_reads_exact_visible_state_and_sensitive_transcript_only_in_memory(self) -> None:
        driver = _Driver()
        user = _Element("user")
        assistant = _Element("assistant")
        state = _Element("state")
        output = _Element("output")
        driver.elements = {
            USER: (user,),
            ASSISTANT: (assistant,),
            STATE: (state,),
            OUTPUT: (output,),
        }
        driver.text = {
            user: "private-prompt-marker",
            assistant: "State completed private-response-marker",
            state: "State completed",
            output: "private-response-marker",
        }
        driver.attributes[(state, "data-state")] = "completed"

        ui = _ui(driver)
        transcript = ui.transcript()

        self.assertEqual(ui.session_id(), SESSION_ID)
        self.assertEqual(transcript.states, ("completed",))
        self.assertEqual(transcript.user, ("private-prompt-marker",))
        self.assertEqual(ui.latest_output(), "private-response-marker")
        self.assertNotIn("private-prompt-marker", repr(ui))
        self.assertNotIn("private-response-marker", repr(transcript))

    def test_waits_for_the_public_exact_state_and_reads_one_mutation_count(self) -> None:
        driver = _Driver()
        state = _Element("state")
        driver.elements[STATE] = (state,)
        driver.attributes[(state, "data-state")] = "outcome_unknown"
        driver.mutation_count = 1
        ui = _ui(driver)

        self.assertEqual(
            ui.wait_latest_state(
                {"outcome_unknown"},
                previous_turn_count=0,
                timeout_seconds=0.1,
            ),
            "outcome_unknown",
        )
        ui.install_lost_turn_response_fault()
        self.assertEqual(ui.turn_mutation_count(), 1)
        self.assertEqual(len(driver.scripts), 2)

    def test_reads_separate_history_grants_and_exact_attachment_disclosure(self) -> None:
        driver = _Driver()
        authority = _Element("authority")
        item = _Element("attachment")
        exclusion = _Element("exclusion")
        authority_selector = f"{ACTIVE} .agentic-authority-status"
        item_selector = f"{ACTIVE} .agentic-attachment-item"
        exclusion_selector = f"{ACTIVE} .agentic-attachment-remove"
        driver.elements = {
            authority_selector: (authority,),
            item_selector: (item,),
            exclusion_selector: (exclusion,),
        }
        driver.text = {
            authority: (
                "Authorization required. Eligible completed conversation files are included by default. "
                "Leaf-model authorization is active. "
                "Conversation-context authorization is revoked. "
                "Authorizing does not start a run."
            ),
            item: "current.png 68 bytes",
        }
        driver.attributes[(item, "title")] = "current.png · image/png · 68 bytes"
        driver.attributes[(exclusion, "title")] = (
            "Remove current.png before sending. The imported file remains stored in Branespace."
        )
        ui = _ui(driver)

        self.assertTrue(ui.history_grant_conjunction_visible())
        self.assertTrue(ui.history_revoke_separation_visible())
        self.assertTrue(
            ui.attachment_contract_visible(
                display_name="current.png",
                media_type="image/png",
                content_size_bytes=68,
                destination="the local Ollama provider",
            )
        )


if __name__ == "__main__":
    unittest.main()
