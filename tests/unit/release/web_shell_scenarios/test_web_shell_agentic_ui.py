from __future__ import annotations

import unittest
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import patch

from tools.web_shell.acceptance.agentic_ui import (
    _DURABLE_ASSISTANT_TEXT,
    _INSERT_DRAFT_TEXT,
    _PENDING_COMPUTER_REVIEW,
    _REVIEW_PANEL,
    _RUNNING_TURN,
    AgenticUi,
)
from tools.web_shell.acceptance.onboarding_system_ui import ProductUi
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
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
        self.projected_assistant: object = []
        self.mutation_count = 0
        self.clicks: list[_Element] = []

    def current_url(self) -> str:
        return f"http://127.0.0.1:8765/?session={SESSION_ID}"

    def find_css(self, selector: str) -> _Element:
        found = self.find_css_all(selector)
        if not found:
            raise WebDriverProtocolError(operation="element query", error_code="no such element")
        return found[0]

    def find_css_all(self, selector: str) -> tuple[_Element, ...]:
        return self.elements.get(selector, ())

    def click(self, element: _Element) -> None:
        self.clicks.append(element)

    def element_text(self, element: _Element) -> str:
        return self.text[element]

    def element_attribute(self, element: _Element, name: str) -> str | None:
        return self.attributes.get((element, name))

    def element_property(self, element: _Element, name: str) -> object:
        return self.properties.get((element, name))

    def execute_script(self, script: str, *, arguments=()):  # type: ignore[no-untyped-def]
        self.scripts.append(script)
        if script == _DURABLE_ASSISTANT_TEXT:
            if arguments != (ASSISTANT,):
                raise AssertionError("unscoped assistant transcript")
            return self.projected_assistant
        if "TurnFaultInstalled" in script:
            return True
        if "TurnMutationCount" in script:
            return self.mutation_count
        raise AssertionError("unexpected script")


def _ui(driver: _Driver) -> AgenticUi:
    browser = SimpleNamespace(driver=driver)
    return AgenticUi(browser)  # type: ignore[arg-type]


class AgenticUiTests(unittest.TestCase):
    def test_goal_uses_one_browser_edit_and_reads_back_the_exact_draft_without_submitting(
        self,
    ) -> None:
        driver = _Driver()
        ui, field = _ui(driver), _Element("goal")
        driver.elements[f"{ACTIVE} .agentic-field--goal textarea:not([readonly])"] = (field,)
        ascii_goal = (
            "Reply with exactly this identifier and nothing else: BRANE-" + "0123456789abcdef" * 2
        )
        self.assertEqual(len(ascii_goal), 91)
        for value in (ascii_goal, "Příliš — e\u0301 — 👩‍💻"):
            with self.subTest(value_length=len(value)):
                driver.properties[(field, "value")] = ""
                driver.clicks.clear()

                def edit(script: str, *, arguments: tuple[_Element, str]) -> bool:
                    self.assertEqual(driver.clicks, [field])
                    target, text = arguments
                    self.assertNotIn(text, script)
                    driver.properties[(target, "value")] = text
                    return True

                with patch.object(driver, "execute_script", side_effect=edit) as command:
                    ui.set_goal(value)
                    command.assert_called_once_with(_INSERT_DRAFT_TEXT, arguments=(field, value))
                self.assertEqual(driver.clicks, [field])

    def test_goal_preserves_existing_text_and_never_repeats_an_unconfirmed_edit(self) -> None:
        driver = _Driver()
        ui, field = _ui(driver), _Element("goal")
        driver.elements[f"{ACTIVE} .agentic-field--goal textarea:not([readonly])"] = (field,)
        with patch.object(driver, "execute_script") as command:
            driver.properties[(field, "value")] = "another draft"
            with self.assertRaisesRegex(WebShellAcceptanceError, "draft was not empty"):
                ui.set_goal("example")
            for value in ("", "line\nbreak", "\ud800", "a" * 16_385):
                with self.assertRaisesRegex(WebShellAcceptanceError, "goal was invalid"):
                    ui.set_goal(value)
            self.assertEqual(driver.clicks, [])
            command.assert_not_called()

        for reply, observed in ((False, "example"), (True, "ample")):
            with self.subTest(reply=reply):
                driver.clicks.clear()
                with (
                    patch.object(driver, "execute_script", return_value=reply) as command,
                    patch.object(AgenticUi, "_control", return_value=field),
                    patch.object(driver, "element_property", side_effect=("", observed)),
                    self.assertRaisesRegex(WebShellAcceptanceError, "did not retain exact text"),
                ):
                    ui.set_goal("example")
                command.assert_called_once_with(_INSERT_DRAFT_TEXT, arguments=(field, "example"))
                self.assertEqual(driver.clicks, [field])

        driver.properties[(field, "value")] = ""
        driver.clicks.clear()
        lost = WebDriverProtocolError(operation="script execution", error_code="unknown error")
        with patch.object(driver, "execute_script", side_effect=lost) as command:
            with self.assertRaises(WebDriverProtocolError):
                ui.set_goal("example")
            command.assert_called_once_with(_INSERT_DRAFT_TEXT, arguments=(field, "example"))
            self.assertEqual(driver.clicks, [field])

    def test_reads_all_grants_from_the_selected_dialog_then_closes_it_without_granting_again(
        self,
    ) -> None:
        driver = _Driver()
        manage, modal, close = map(_Element, ("manage", "modal", "close"))
        dialog = ".agentic-authority-dialog[role='dialog']"
        manager = f"{ACTIVE} button.agentic-authority-management-action:not([hidden]):enabled"
        rows = f"{dialog} [role='listitem']"
        labels = tuple(
            map(_Element, ("Leaf model", "Conversation context", "Private context retention"))
        )
        states = tuple(map(_Element, ("leaf state", "history state", "retention state")))
        driver.elements = {
            manager: (manage,),
            rows: tuple(map(_Element, ("leaf row", "history row", "retention row"))),
            f"{rows} .agentic-authority-grant-row__label": labels,
            f"{rows} .agentic-authority-grant-row__state": states,
            f"{dialog} button[aria-label='Close model data access']": (close,),
        }
        driver.attributes[(manage, "aria-controls")] = "selected-dialog"
        driver.attributes[(modal, "id")] = "selected-dialog"
        driver.text.update({label: label.name for label in labels})
        driver.text.update({state: "Active" for state in states})

        def visit(item: _Element) -> None:
            if item == manage:
                driver.elements[dialog] = (modal,)
            elif item == close:
                del driver.elements[dialog]
            else:
                self.fail("Reading a profile may only open and close its management dialog")

        ui = _ui(driver)
        with patch.object(driver, "click", create=True, side_effect=visit) as click:
            ui.wait_authority_active()
            self.assertEqual([call.args[0] for call in click.call_args_list], [manage, close])
            driver.text[states[-1]] = "Revoked"
            with self.assertRaisesRegex(WebShellAcceptanceError, "all its grants active"):
                ui.wait_authority_active()
            self.assertNotIn(dialog, driver.elements)
            driver.text[states[-1]] = "active"
            driver.text[labels[-1]] = "Leaf model"
            with self.assertRaisesRegex(WebShellAcceptanceError, "all its grants active"):
                ui.wait_authority_active()
            driver.attributes[(modal, "id")] = "unrelated-dialog"
            with self.assertRaisesRegex(WebShellAcceptanceError, "selected profile"):
                ui.wait_authority_active()
            self.assertEqual(click.call_args.args, (manage,))

    def test_send_uses_the_named_action_and_refuses_a_disabled_button(self) -> None:
        driver = _Driver()
        send = _Element("send")
        driver.elements[f"{ACTIVE} button.agentic-run-action[aria-label='Send message']"] = (send,)
        driver.properties[(send, "disabled")] = True
        ui = _ui(driver)
        with patch.object(driver, "click", create=True) as click:
            self.assertTrue(ui.send_disabled())
            with self.assertRaisesRegex(WebShellAcceptanceError, "disabled"):
                ui.submit()
            click.assert_not_called()
            driver.properties[(send, "disabled")] = False
            self.assertEqual(ui.submit(), 0)
            click.assert_called_once_with(send)

        panel = f"{ACTIVE} .agentic-queue[aria-label='Pending prompts']"
        resume = _Element("resume")
        paused = f"{panel}[data-paused='true']:not([hidden])"
        resume_controls = f"{paused} .agentic-queue__notice button"
        driver.elements[resume_controls] = (resume,)
        driver.text[resume] = "Resume queue"
        driver.elements[f"{panel} ol > li"] = (_Element("held prompt"),)
        last = _Element("last-turn")
        driver.elements[STATE] = (last,)
        driver.attributes[(last, "data-state")] = "completed"
        with patch.object(driver, "click", create=True) as click:
            for expected, observed in (
                ("failed", "completed"),
                ("cancelled", "failed"),
                ("outcome_unknown", "outcome_unknown"),
            ):
                driver.attributes[(last, "data-state")] = observed
                with (
                    self.subTest(expected=expected, observed=observed),
                    self.assertRaisesRegex(WebShellAcceptanceError, "reviewed queue stop"),
                ):
                    ui.resume_empty_queue(after=expected)
            for expected in ("cancelled", "failed"):
                driver.attributes[(last, "data-state")] = expected
                with self.assertRaisesRegex(WebShellAcceptanceError, "empty queue"):
                    ui.resume_empty_queue(after=expected)
            click.assert_not_called()
            del driver.elements[f"{panel} ol > li"]

            def resume_only(button: _Element) -> None:
                self.assertEqual(button, resume)
                driver.elements[f"{panel}[data-paused='false']"] = (_Element("empty"),)

            click.side_effect = resume_only
            for expected in ("cancelled", "failed"):
                driver.attributes[(last, "data-state")] = expected
                ui.resume_empty_queue(after=expected)
                click.assert_called_once_with(resume)
                click.reset_mock()

    def test_selects_one_enabled_builtin_conversation_and_waits_for_a_fresh_ready_session(
        self,
    ) -> None:
        driver = _Driver()
        trigger, menu, record, conversation = map(
            _Element, ("view", "menu", "records", "conversation")
        )
        portal = ".workspace-view-menu__items[role='menu']"
        builtin_labels = (
            f"{portal} > [role='group']:not([aria-labelledby]) "
            "[role='menuitem']:not([aria-disabled='true']) strong"
        )
        driver.elements = {
            "button[aria-label='Choose a view type']": (trigger,),
            portal: (menu,),
            builtin_labels: (record, conversation),
            f"{ACTIVE} .agentic-status": (_Element("status"),),
            f"{ACTIVE} .agentic-field--goal textarea": (_Element("composer"),),
        }
        driver.text = {record: "Records", conversation: "Conversation", _Element("status"): "Ready"}
        next_id = "22222222-2222-4222-8222-222222222222"
        selected = _ui(driver)
        with (
            patch.object(driver, "click", create=True) as click,
            patch.object(
                driver,
                "current_url",
                side_effect=[
                    f"http://127.0.0.1/?session={value}"
                    for value in (SESSION_ID, SESSION_ID, next_id)
                ],
            ),
        ):
            self.assertEqual(selected.open_new_session(), next_id)
            self.assertEqual(
                [call.args[0] for call in click.call_args_list], [trigger, conversation]
            )

        for choices in ((), (conversation, conversation)):
            with self.subTest(choices=choices), patch.object(driver, "click", create=True) as click:
                driver.elements[builtin_labels] = choices
                with self.assertRaisesRegex(WebShellAcceptanceError, "unavailable or ambiguous"):
                    selected.open_new_session()
                click.assert_called_once_with(trigger)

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
            output: "private-response-marker\n",
        }
        driver.attributes[(state, "data-state")] = "completed"
        driver.properties[(output, "innerText")] = "private-response-marker"
        driver.projected_assistant = ["private-response-marker"]

        ui = _ui(driver)
        transcript = ui.transcript()

        self.assertEqual(ui.session_id(), SESSION_ID)
        self.assertEqual(transcript.states, ("completed",))
        self.assertEqual(transcript.user, ("private-prompt-marker",))
        self.assertEqual(transcript.assistant, ("private-response-marker",))
        driver.text[assistant] = "Different transient activity private-response-marker"
        self.assertEqual(ui.transcript(), transcript)
        driver.projected_assistant = ["changed durable response"]
        self.assertNotEqual(ui.transcript(), transcript)
        for malformed in (None, "unscoped value", [None]):
            with self.subTest(malformed=type(malformed).__name__):
                driver.projected_assistant = malformed
                with self.assertRaisesRegex(
                    WebShellAcceptanceError, "assistant message projection"
                ):
                    ui.transcript()
        self.assertEqual(ui.latest_output(), "private-response-marker")
        self.assertNotIn("private-prompt-marker", repr(ui))
        self.assertNotIn("private-response-marker", repr(transcript))

        rendered = "First paragraph.\n\nSecond paragraph.  "
        driver.text[output] = rendered + "\n"
        driver.properties[(output, "innerText")] = rendered
        self.assertEqual(ui.latest_output(), rendered)

        for visible, inner in (("", rendered), ("Visible", " \n"), ("Visible", None)):
            with self.subTest(visible=bool(visible), inner_type=type(inner).__name__):
                driver.text[output] = visible
                driver.properties[(output, "innerText")] = inner
                with self.assertRaisesRegex(WebShellAcceptanceError, "empty"):
                    ui.latest_output()
        driver.elements[OUTPUT] = ()
        with self.assertRaisesRegex(WebShellAcceptanceError, "unavailable"):
            ui.latest_output()
        self.assertEqual(driver.clicks, [])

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
        self.assertTrue(driver.scripts[0].startswith("return "))

    def test_stale_turn_is_requeried_without_repeating_send(self) -> None:
        driver = _Driver()
        ui = _ui(driver)
        send, old, current = map(_Element, ("send", "removed state", "current state"))
        driver.elements[f"{ACTIVE} button.agentic-run-action[aria-label='Send message']"] = (send,)
        driver.properties[(send, "disabled")] = False
        previous = ui.submit()
        driver.elements[STATE] = (old,)
        driver.attributes[(current, "data-state")] = "completed"
        attribute = driver.element_attribute

        def read(element, name):
            if element == old:
                driver.elements[STATE] = (current,)
                raise WebDriverProtocolError(
                    operation="attribute", error_code="stale element reference"
                )
            return attribute(element, name)

        with (
            patch.object(driver, "element_attribute", side_effect=read) as queried,
            patch.object(
                driver, "element_text", side_effect=AssertionError("unnecessary text read")
            ),
            patch("time.sleep"),
        ):
            self.assertEqual(
                ui.wait_latest_state({"completed"}, previous_turn_count=previous), "completed"
            )
        self.assertEqual(
            [call.args for call in queried.call_args_list],
            [(old, "data-state"), (current, "data-state")],
        )
        self.assertEqual(driver.clicks, [send])

    def test_turn_wait_times_out_on_stale_wrong_states_and_wrong_counts(self) -> None:
        for case in ("stale", "running", "missing", "extra"):
            with self.subTest(case=case):
                driver = _Driver()
                ui = _ui(driver)
                count = {"missing": 0, "extra": 2}.get(case, 1)
                elements = tuple(_Element(str(index)) for index in range(count))
                driver.elements[STATE] = elements
                state = "running" if case == "running" else "completed"
                driver.attributes = {(element, "data-state"): state for element in elements}
                error = WebDriverProtocolError(
                    operation="attribute", error_code="stale element reference"
                )
                with (
                    patch.object(
                        driver,
                        "element_attribute",
                        wraps=driver.element_attribute,
                        side_effect=error if case == "stale" else None,
                    ),
                    patch("time.monotonic", side_effect=[0.0, 0.05, 0.1]),
                    patch("time.sleep") as sleep,
                    self.assertRaisesRegex(WebShellAcceptanceError, "exact turn state timed out"),
                ):
                    ui.wait_latest_state({"completed"}, previous_turn_count=0, timeout_seconds=0.1)
                sleep.assert_called_once()
                self.assertEqual(driver.clicks, [])

    def test_turn_wait_rejects_an_invalid_state_or_other_protocol_error_immediately(self) -> None:
        driver = _Driver()
        ui = _ui(driver)
        state = _Element("state")
        driver.elements[STATE] = (state,)
        driver.attributes[(state, "data-state")] = "unrecognized"
        with (
            patch("time.sleep") as sleep,
            self.assertRaisesRegex(WebShellAcceptanceError, "state projection was invalid"),
        ):
            ui.wait_latest_state({"completed"}, previous_turn_count=0)
        sleep.assert_not_called()
        error = WebDriverProtocolError(operation="attribute", error_code="invalid session id")
        with (
            patch.object(driver, "element_attribute", side_effect=error),
            patch("time.sleep") as sleep,
            self.assertRaises(WebDriverProtocolError) as raised,
        ):
            ui.wait_latest_state({"completed"}, previous_turn_count=0)
        self.assertIs(raised.exception, error)
        sleep.assert_not_called()
        self.assertEqual(driver.clicks, [])

    def test_stop_requires_one_visible_enabled_control_for_the_active_workspace(self) -> None:
        driver = _Driver()
        ui = _ui(driver)
        turn = _Element("running-turn")
        driver.elements[_RUNNING_TURN] = (turn,)
        driver.attributes[(turn, "data-turn-id")] = "7aaaaaaa-0000-4000-8000-000000000007"
        with (
            patch.object(driver, "execute_script", side_effect=[[], [SESSION_ID]]) as read,
            patch.object(driver, "refresh", create=True) as refresh,
            patch("time.sleep"),
        ):
            ui.reload_running_turn_at_computer_review(SESSION_ID)
            self.assertEqual(read.call_count, 2)
            read.assert_called_with(_PENDING_COMPUTER_REVIEW, arguments=(_REVIEW_PANEL,))
            refresh.assert_called_once_with()
        for invalid in ([SESSION_ID, SESSION_ID], ["unexpected"], None):
            with (
                self.subTest(review=invalid),
                patch.object(driver, "execute_script", return_value=invalid),
                self.assertRaises(WebShellAcceptanceError),
            ):
                ui.reload_running_turn_at_computer_review(SESSION_ID)
        with (
            patch.object(driver, "execute_script", return_value=[SESSION_ID]),
            patch.object(
                driver,
                "refresh",
                create=True,
                side_effect=lambda: driver.attributes.update({(turn, "data-turn-id"): SESSION_ID}),
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "changed the pending review turn"),
        ):
            ui.reload_running_turn_at_computer_review(SESSION_ID)
        self.assertEqual(driver.clicks, [])
        stop = _Element("stop")
        selector = f"{ACTIVE} button.agentic-stop-action[aria-label='Stop']"
        driver.elements[selector] = (stop,)
        ui.stop_active_turn()
        self.assertEqual(driver.clicks, [stop])
        for unavailable in ("hidden", "disabled"):
            with self.subTest(unavailable=unavailable):
                driver.properties[(stop, unavailable)] = True
                with (
                    patch("time.monotonic", side_effect=[0, 100]),
                    self.assertRaises(WebShellAcceptanceError),
                ):
                    ui.stop_active_turn()
                del driver.properties[(stop, unavailable)]
        driver.elements[selector] = (stop, _Element("second-stop"))
        with self.assertRaisesRegex(WebShellAcceptanceError, "ambiguous"):
            ui.stop_active_turn()
        self.assertEqual(driver.clicks, [stop])

    def test_restore_uses_the_displayed_title_and_session_id_and_refuses_ambiguity(self) -> None:
        title = 'Conversation "name"'
        driver = _Driver()
        ui = _ui(driver)
        menu = _Element("archive-list")
        target, namesake, other_title = (_Element(name) for name in ("target", "namesake", "other"))
        settings = ".system-menu__content[role='menu'][aria-label='Settings'][data-expanded]"
        driver.elements[f"{settings} [role='menuitem'][aria-haspopup='dialog']"] = (menu,)
        driver.text[menu] = "Archived conversations (3)"
        selector = (
            ".workspace-archive-dialog[role='dialog'][data-expanded] "
            ".workspace-archive-dialog__item button[aria-label^='Restore and open archived session ']"
        )
        driver.elements[selector] = (namesake, other_title, target)
        for item, name, suffix in (
            (target, title, "111111111111"),
            (namesake, title, "222211111111"),
            (other_title, title + " copy", "111111111111"),
        ):
            driver.attributes[(item, "aria-label")] = (
                f"Restore and open archived session {name}, ID …{suffix}"
            )

        with (
            patch.object(ProductUi, "open_settings_menu"),
            patch.object(AgenticUi, "active_title", return_value=title),
            patch.object(AgenticUi, "wait_session") as selected,
        ):
            ui.restore_archived(title, session_id=SESSION_ID)
            selected.assert_called_once_with(SESSION_ID)
            self.assertEqual(driver.clicks, [menu, target])
            driver.elements[selector] = (target, target)
            with self.assertRaisesRegex(WebShellAcceptanceError, "ambiguous"):
                ui.restore_archived(title, session_id=SESSION_ID)
            driver.elements[selector] = (namesake, other_title)
            with (
                patch("time.monotonic", side_effect=[0, 0, 100]),
                self.assertRaises(WebShellAcceptanceError),
            ):
                ui.restore_archived(title, session_id=SESSION_ID)
            with self.assertRaises(WebShellAcceptanceError):
                ui.restore_archived(title, session_id="bad-id")
        self.assertEqual(driver.clicks, [menu, target, menu, menu])

    def test_changed_selection_or_wrong_rename_dialog_cannot_confirm_a_mutation(self) -> None:
        driver = _Driver()
        ui = _ui(driver)
        selector = ".workspace-tab-list [role='tab'][aria-selected='true']"
        tab, title, field = (_Element(name) for name in ("tab", "selected-title", "name-input"))
        driver.elements[selector] = (tab,)
        driver.elements[f"{selector} .workspace-tab__label"] = (title,)
        driver.attributes[(tab, "id")] = "workspace-tab-one"
        driver.text[title] = "Actually selected"
        for action in (ui.archive_active, ui.close_active):
            with self.assertRaisesRegex(WebShellAcceptanceError, "did not match"):
                action("A different tab")
        driver.elements[
            ".workspace-session-action-dialog[data-expanded][role='dialog'] input.br-input[required]"
        ] = (field,)
        driver.properties[(field, "value")] = "Stale dialog"
        with (
            patch.object(AgenticUi, "_open_tab_action"),
            self.assertRaisesRegex(WebShellAcceptanceError, "different title"),
        ):
            ui.rename_active("New title")
        self.assertEqual(driver.clicks, [])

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
        driver.attributes[(item, "data-ui-tooltip")] = "current.png · image/png · 68 bytes"
        driver.attributes[(exclusion, "aria-label")] = "Remove current.png before sending"
        driver.attributes[(exclusion, "data-ui-tooltip")] = (
            "Remove current.png before sending. The imported file remains stored in Branespace."
        )
        ui = _ui(driver)

        self.assertTrue(ui.history_grant_conjunction_visible())
        self.assertTrue(ui.history_revoke_separation_visible())
        driver.text[authority] = (
            "Authorization required for the selected profile. Leaf model is active; "
            "Conversation context is revoked; Private context retention is active. "
            "Authorizing permits this exact profile to use bounded prior requests and selected files. "
            "Authorizing does not start a run."
        )
        self.assertTrue(ui.history_grant_conjunction_visible())
        self.assertTrue(ui.history_revoke_separation_visible())
        driver.text[authority] = driver.text[authority].replace(
            "Leaf model is active", "Leaf model is missing"
        )
        self.assertFalse(ui.history_revoke_separation_visible())
        expected = {
            "display_name": "current.png",
            "media_type": "image/png",
            "content_size_bytes": 68,
            "destination": "the local Ollama provider",
        }
        self.assertTrue(ui.attachment_contract_visible(**expected))
        for control, attribute in (
            (item, "data-ui-tooltip"),
            (exclusion, "data-ui-tooltip"),
            (exclusion, "aria-label"),
        ):
            with self.subTest(control=control, attribute=attribute):
                original = driver.attributes[(control, attribute)]
                driver.attributes[(control, "title")] = original
                driver.attributes[(control, attribute)] = original.replace(
                    "current.png", "other.png"
                )
                self.assertFalse(ui.attachment_contract_visible(**expected))
                driver.attributes[(control, attribute)] = original


if __name__ == "__main__":
    unittest.main()
