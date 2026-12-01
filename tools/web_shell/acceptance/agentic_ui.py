"""Bounded, content-safe Safari interactions for the Agentic product surface."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from tools.web_shell.acceptance.onboarding_system_ui import (
    SYSTEM_SETTINGS_MENU,
    ProductUi,
    close_system,
    open_system,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import BrowserPhase
from tools.web_shell_browser_support.web_shell_browser import (
    SafariWebDriver,
    WebDriverElement,
    WebDriverProtocolError,
)

UI_WAIT_SECONDS = 20.0
TURN_WAIT_SECONDS = 240.0
POLL_SECONDS = 0.05

_ACTIVE = ".agentic-workspace:not([aria-hidden='true'])"
_SEND = f"{_ACTIVE} button.agentic-run-action[aria-label='Send message']"
_MANAGE_AUTHORITY = f"{_ACTIVE} button.agentic-authority-management-action:not([hidden]):enabled"
_AUTHORITY_DIALOG = ".agentic-authority-dialog[role='dialog']"
_TAB = ".workspace-tab-list [role='tab']"
_SELECTED_TAB = f"{_TAB}[aria-selected='true']"
_SESSION_DIALOG = ".workspace-session-action-dialog[data-expanded]"
_STATE = f"{_ACTIVE} .agentic-session-message--assistant .agentic-session-turn-state"
_USER_CONTENT = f"{_ACTIVE} .agentic-session-message--user .agentic-session-message__content"
_ASSISTANT_CONTENT = (
    f"{_ACTIVE} .agentic-session-message--assistant .agentic-session-message__content"
)
# Activity disclosures contain ephemeral updates and may close on reload. Preserve
# the rendered message, notices and attachments in their original turn order.
_DURABLE_ASSISTANT_TEXT = (
    "return Array.from(document.querySelectorAll(arguments[0]), row => "
    "Array.from(row.children).filter(child => !child.matches('details.agentic-live-activity') "
    "&& child.getClientRects().length > 0).map(child => child.innerText).join('\\n'));"
)
_ASSISTANT_OUTPUT = f"{_ACTIVE} .agentic-session-message--assistant .agentic-markdown"
# Streaming replaces the message card. Read identity, state and both text projections
# in one browser task so a later delta cannot change the element between reads.
_PROVISIONAL_SNAPSHOT = """
const [active, session] = arguments;
const selected = new URLSearchParams(location.search).getAll('session');
if (selected.length !== 1 || selected[0] !== session) return false;
const panes = document.querySelectorAll(active);
if (!panes.length) return null;
if (panes.length !== 1) return false;
const cards = panes[0].querySelectorAll('article[data-role="assistant"][data-turn-id]');
const outputs = panes[0].querySelectorAll('.agentic-session-live-output');
if (!cards.length && !outputs.length) return null;
if (cards.length !== 1 || outputs.length > 1) return false;
const card = cards[0];
const states = card.querySelectorAll('.agentic-session-turn-state[data-state]');
if (states.length !== 1) return false;
const visibility = {opacityProperty: true, visibilityProperty: true};
if (!card.checkVisibility(visibility)) return null;
const identity = [card.dataset.turnId, states[0].dataset.state];
if (!outputs.length) return [...identity, null, null];
const output = outputs[0];
if (!card.contains(output)) return false;
if (!output.checkVisibility(visibility)) return null;
return [...identity, output.textContent, output.innerText];
""".strip().replace("\n", " ")
_PENDING_COMPUTER_REVIEW = """
const panels = document.querySelectorAll(arguments[0]);
return Array.from(panels).filter(panel => {
    const buttons = ['approve', 'deny'].map(name =>
        panel.querySelector('button.agentic-operation-approval__' + name));
    return panel.getClientRects().length > 0 && buttons.every(button =>
        button && !button.hidden && !button.disabled && button.getClientRects().length > 0);
}).map(panel => panel.dataset.approvalId);
""".strip().replace("\n", " ")
_REVIEW_PANEL = f"{_ACTIVE} section.agentic-operation-approval[role='region'][data-approval-id]"
_RUNNING_TURN = (
    f"{_ACTIVE} .agentic-session-message--assistant[data-turn-id]"
    ":has(.agentic-session-turn-state[data-state='running'])"
)
_CORE_STATUS_LABEL = f'{_ACTIVE} [data-activity-kind="status"] .agentic-session-activity__label'
_ACTIVITY_SUMMARY = f"{_ACTIVE} details.agentic-live-activity:not([open]) > summary"
_INSERT_DRAFT_TEXT = """
const [field, text] = arguments;
if (!(field instanceof HTMLTextAreaElement) || document.activeElement !== field ||
    !field.isConnected || field.disabled || field.readOnly || field.value !== '' ||
    (field.maxLength >= 0 && text.length > field.maxLength) ||
    typeof document.execCommand !== 'function') return false;
let edits = 0;
const observe = event => {
    if (event.isTrusted && event.target === field && event.inputType === 'insertText') edits++;
};
field.addEventListener('input', observe);
try {
    return document.execCommand('insertText', false, text) && edits === 1 && field.value === text;
} finally {
    field.removeEventListener('input', observe);
}
""".strip().replace("\n", " ")
_RESUME_OBSERVER = """
if (window.__branespaceLiveResumeSeen) return false;
const path = '/api/v1/agent-sessions/' + arguments[0] + '/stream';
const turn = arguments[1];
const fetchRequest = window.fetch;
const state = {resumed: false};
window.fetch = function(input, init) {
  const url = new URL(input instanceof Request ? input.url : input, location.origin);
  const response = fetchRequest.call(this, input, init);
  if (url.origin === location.origin && url.pathname === path &&
      url.searchParams.getAll('activity_after').some(value => {
        const [id, seq] = value.split(':');
        return id === turn && /^[1-9][0-9]*$/.test(seq);
      })) {
    response.then(r => {state.resumed = r.ok;}, () => {});
  }
  return response;
};
window.__branespaceLiveResumeSeen = () => {
  if (state.resumed) {
    window.fetch = fetchRequest;
    delete window.__branespaceLiveResumeSeen;
  }
  return state.resumed;
};
return true;
""".strip().replace("\n", " ")
_LIVE_ACTIVITY_WAIT_SECONDS = 30.0
_LIVE_BUFFER_ITEMS = 512
_CANONICAL_STATES = frozenset(
    {
        "queued",
        "running",
        "cancellation_requested",
        "cancelled",
        "completed",
        "failed",
        "outcome_unknown",
    }
)
_TERMINAL_STATES = frozenset({"cancelled", "completed", "failed", "outcome_unknown"})
_LOST_TURN_RESPONSE_SCRIPT = "".join(
    (
        "return (()=>{",
        "if(window.__branespaceAcceptanceTurnFaultInstalled===true)return false;",
        "const original=window.fetch.bind(window);",
        "window.__branespaceAcceptanceTurnMutationCount=0;",
        "window.__branespaceAcceptanceTurnFaultInstalled=true;",
        "window.fetch=async(input,init)=>{",
        "const raw=typeof input==='string'?input:input.url;",
        "const method=String(init?.method??(typeof input==='string'?'GET':input.method??'GET')).toUpperCase();",
        "const path=new URL(raw,location.origin).pathname;",
        "const match=method==='POST'&&/^\\/api\\/v1\\/agent-sessions\\/[^/]+\\/turns$/.test(path);",
        "if(!match)return original(input,init);",
        "window.__branespaceAcceptanceTurnMutationCount+=1;",
        "const response=await original(input,init);",
        "if(window.__branespaceAcceptanceTurnMutationCount===1){",
        "throw new TypeError('acceptance response loss');}",
        "return response;};",
        "return true;",
        "})()",
    )
)


@dataclass(frozen=True, slots=True, repr=False)
class Transcript:
    """Sensitive in-memory DOM projection; never include it in evidence or errors."""

    user: tuple[str, ...]
    assistant: tuple[str, ...]
    states: tuple[str, ...]


@dataclass(slots=True, repr=False)
class AgenticUi:
    browser: BrowserPhase

    def __repr__(self) -> str:
        return "AgenticUi(browser=<private>)"

    @property
    def driver(self) -> SafariWebDriver:
        return self.browser.driver

    def wait_ready(self) -> None:
        self._wait(
            lambda: self._text_or_none(f"{_ACTIVE} .agentic-status") == "Ready",
            label="Agentic workspace readiness",
        )
        self._wait(
            lambda: self._optional(f"{_ACTIVE} .agentic-field--goal textarea") is not None,
            label="Agentic composer",
        )

    def session_id(self) -> str:
        query = parse_qs(urlsplit(self.driver.current_url()).query, strict_parsing=True)
        values = query.get("session")
        if values is None or len(values) != 1 or not _canonical_session_id(values[0]):
            raise WebShellAcceptanceError("Agentic session URL selection was invalid")
        return values[0]

    def wait_session(self, expected: str | None = None) -> str:
        found: str | None = None

        def selected() -> bool:
            nonlocal found
            try:
                found = self.session_id()
            except WebShellAcceptanceError:
                return False
            return expected is None or found == expected

        self._wait(selected, label="Agentic session selection")
        assert found is not None
        return found

    def active_title(self) -> str:
        element = self._require(f"{_SELECTED_TAB} .workspace-tab__label", label="active tab title")
        title = self.driver.element_text(element).strip()
        if not title:
            raise WebShellAcceptanceError("Agentic active tab title was invalid")
        return title

    def _turn_states(self) -> tuple[str, ...]:
        states = tuple(
            self.driver.element_attribute(element, "data-state") or ""
            for element in self.driver.find_css_all(_STATE)
        )
        if any(state not in _CANONICAL_STATES for state in states):
            raise WebShellAcceptanceError("Agentic turn state projection was invalid")
        return states

    def transcript(self) -> Transcript:
        states = self._turn_states()
        assistant = self.driver.execute_script(
            _DURABLE_ASSISTANT_TEXT, arguments=(_ASSISTANT_CONTENT,)
        )
        if not isinstance(assistant, list) or any(type(text) is not str for text in assistant):
            raise WebShellAcceptanceError(
                "Agentic durable assistant message projection was invalid"
            )
        return Transcript(
            user=tuple(
                self.driver.element_text(element)
                for element in self.driver.find_css_all(_USER_CONTENT)
            ),
            assistant=tuple(assistant),
            states=states,
        )

    def latest_output(self) -> str:
        outputs = self.driver.find_css_all(_ASSISTANT_OUTPUT)
        if not outputs:
            raise WebShellAcceptanceError("Agentic completed response was unavailable")
        output = outputs[-1]
        # Safari's WebDriver includes Markdown layout whitespace in its visible-text
        # result. Keep its visibility check and compare the rendered answer verbatim.
        value = self.driver.element_property(output, "innerText")
        if (
            not isinstance(value, str)
            or not value.strip()
            or not self.driver.element_text(output).strip()
        ):
            raise WebShellAcceptanceError("Agentic completed response was empty")
        return value

    def output_count(self) -> int:
        return len(self.driver.find_css_all(_ASSISTANT_OUTPUT))

    def set_goal(self, value: str) -> None:
        if (
            type(value) is not str
            or not value
            or len(value) > 16_384
            or any(char < " " or "\ud800" <= char <= "\udfff" for char in value)
        ):
            raise WebShellAcceptanceError("Agentic acceptance goal was invalid")
        goal = self._control(f"{_ACTIVE} .agentic-field--goal textarea:not([readonly])")
        if self.driver.element_property(goal, "value") != "":
            raise WebShellAcceptanceError("Agentic acceptance draft was not empty")
        self.driver.click(goal)
        # A burst of synthesized Safari keystrokes can omit initial input events on first focus.
        # One native edit follows the textarea's ordinary input path without touching the clipboard.
        edited = self.driver.execute_script(_INSERT_DRAFT_TEXT, arguments=(goal, value))
        if edited is not True or self.driver.element_property(goal, "value") != value:
            raise WebShellAcceptanceError("Agentic goal input did not retain exact text")

    def send_disabled(self) -> bool:
        return self._boolean_property(self._require(_SEND, label="Send message"), "disabled")

    def submit(self) -> int:
        before = len(self.transcript().states)
        button = self._require(_SEND, label="Send message")
        if self._boolean_property(button, "disabled"):
            raise WebShellAcceptanceError("Agentic send action was unexpectedly disabled")
        self.driver.click(button)
        return before

    def resume_empty_queue(self, *, after: str) -> None:
        session = self.session_id()
        states = self._turn_states()
        if after not in {"failed", "cancelled"} or not states or states[-1] != after:
            raise WebShellAcceptanceError("The latest turn did not match the reviewed queue stop")
        panel = f"{_ACTIVE} .agentic-queue[aria-label='Pending prompts']"
        paused = f"{panel}[data-paused='true']:not([hidden])"
        button = self._control(f"{paused} .agentic-queue__notice button", text="Resume queue")
        if self.session_id() != session or self.driver.find_css_all(f"{panel} ol > li"):
            raise WebShellAcceptanceError(
                "Resuming requires the same conversation and an empty queue"
            )
        self.driver.click(button)
        self._wait(
            lambda: self._optional(f"{panel}[data-paused='false']") is not None,
            label="reviewed empty queue resume",
        )
        if self.session_id() != session or self._turn_states() != states:
            raise WebShellAcceptanceError("Resuming the empty queue changed conversation turns")

    def wait_latest_state(
        self,
        expected: Collection[str],
        *,
        previous_turn_count: int,
        timeout_seconds: float = TURN_WAIT_SECONDS,
    ) -> str:
        allowed = frozenset(expected)
        if not allowed or not allowed <= _CANONICAL_STATES:
            raise WebShellAcceptanceError("Agentic expected turn states were invalid")
        found: str | None = None

        def observed() -> bool:
            nonlocal found
            try:
                states = self._turn_states()
            except WebDriverProtocolError as exc:
                if exc.error_code != "stale element reference":
                    raise
                # A render detached a turn between the CSS and attribute reads.
                # Discard this sample; the next poll selects fresh elements.
                return False
            if len(states) != previous_turn_count + 1:
                return False
            found = states[-1]
            return found in allowed

        self._wait(
            observed,
            label="Agentic exact turn state",
            timeout_seconds=timeout_seconds,
        )
        assert found is not None
        return found

    def wait_terminal(
        self,
        *,
        previous_turn_count: int,
        timeout_seconds: float = TURN_WAIT_SECONDS,
    ) -> str:
        return self.wait_latest_state(
            _TERMINAL_STATES,
            previous_turn_count=previous_turn_count,
            timeout_seconds=timeout_seconds,
        )

    def authorize(self) -> None:
        self.driver.click(self._button("Authorize this profile", selector=f"{_ACTIVE} button"))
        self.wait_authority_active()

    def wait_authority_required(self) -> None:
        self._wait(
            lambda: (
                "Authorization required" in self.authority_status()
                and not self._boolean_property(
                    self._button("Authorize this profile", selector=f"{_ACTIVE} button"),
                    "hidden",
                )
            ),
            label="Agentic profile authorization requirement",
        )

    def wait_authority_active(self) -> None:
        self._wait(
            lambda: (
                self._optional(_MANAGE_AUTHORITY) is not None
                and self._optional(f"{_ACTIVE} .agentic-run-details[open]:not([hidden])") is None
            ),
            label="Agentic active profile authorization",
        )
        self._open_authority_management()
        try:
            status = self._text_or_none(f"{_AUTHORITY_DIALOG} .agentic-authority-status") or ""
            if "Authorized for this exact profile" in status:
                return
            rows = f"{_AUTHORITY_DIALOG} [role='listitem']"
            labels = [
                self.driver.element_text(item).strip()
                for item in self.driver.find_css_all(f"{rows} .agentic-authority-grant-row__label")
            ]
            states = [
                self.driver.element_text(item).strip().casefold()
                for item in self.driver.find_css_all(f"{rows} .agentic-authority-grant-row__state")
            ]
            if not (
                {"Leaf model", "Conversation context"}.issubset(labels)
                and len(labels)
                == len(set(labels))
                == len(states)
                == len(self.driver.find_css_all(rows))
                and all(state == "active" for state in states)
            ):
                raise WebShellAcceptanceError(
                    "The selected profile did not show all its grants active"
                )
        finally:
            self.driver.click(
                self._require(
                    f"{_AUTHORITY_DIALOG} button[aria-label='Close model data access']",
                    label="model data access close",
                )
            )
            self._wait(
                lambda: self._optional(_AUTHORITY_DIALOG) is None, label="model data access close"
            )

    def revoke_history(self) -> None:
        self._open_authority_management()
        controls = self.driver.find_css_all(
            f"{_AUTHORITY_DIALOG} button.agentic-history-authority-revoke:not([hidden]):enabled, "
            f"{_AUTHORITY_DIALOG} button[data-authority-grant-kind='conversation_history']:enabled"
        )
        if len(controls) != 1:
            raise WebShellAcceptanceError(
                "Agentic history revoke action was unavailable or ambiguous"
            )
        self.driver.click(controls[0])
        self._wait(
            self.history_revoke_separation_visible,
            label="Agentic history revoke separation",
        )

    def _open_authority_management(self) -> None:
        opener = self._require(_MANAGE_AUTHORITY, label="model data access")
        expected = self.driver.element_attribute(opener, "aria-controls")
        if not expected:
            raise WebShellAcceptanceError(
                "The selected profile did not identify its data access dialog"
            )
        self.driver.click(opener)
        self._wait(
            lambda: self._optional(_AUTHORITY_DIALOG) is not None, label="model data access dialog"
        )
        dialogs = self.driver.find_css_all(_AUTHORITY_DIALOG)
        if len(dialogs) != 1 or self.driver.element_attribute(dialogs[0], "id") != expected:
            raise WebShellAcceptanceError(
                "The data access dialog did not belong to the selected profile"
            )

    def authority_status(self) -> str:
        return self._text_or_none(f"{_ACTIVE} .agentic-authority-status") or ""

    def history_revoke_separation_visible(self) -> bool:
        value = self.authority_status()
        return (
            "Leaf-model authorization is active." in value
            and "Conversation-context authorization is revoked." in value
        ) or ("Leaf model is active" in value and "Conversation context is revoked" in value)

    def history_grant_conjunction_visible(self) -> bool:
        value = self.authority_status()
        traditional = (
            "Leaf-model authorization is " in value
            and "Conversation-context authorization is " in value
            and "Eligible completed conversation files are included by default." in value
        )
        autonomous = (
            "Leaf model is " in value
            and "Conversation context is " in value
            and "selected files" in value
        )
        return "Authorizing does not start a run." in value and (traditional or autonomous)

    def import_attachment(self, path: Path, *, display_name: str) -> None:
        if not path.is_absolute() or path.name != display_name:
            raise WebShellAcceptanceError("Agentic attachment fixture was invalid")
        input_element = self._require(
            f"{_ACTIVE} input[type='file']",
            label="attachment input",
        )
        self.driver.send_keys(input_element, str(path))
        self._wait(
            lambda: display_name in self.attachment_names(),
            label="Agentic attachment import",
        )

    def attachment_names(self) -> tuple[str, ...]:
        return tuple(
            self.driver.element_text(element)
            for element in self.driver.find_css_all(f"{_ACTIVE} .agentic-attachment-name")
        )

    def turn_attachment_names(self) -> tuple[str, ...]:
        return tuple(
            self.driver.element_text(element)
            for element in self.driver.find_css_all(f"{_ACTIVE} .agentic-turn-attachment__name")
        )

    def set_transcript_artifact_context(
        self,
        *,
        display_name: str,
        include: bool,
    ) -> None:
        action = "include" if include else "exclude"
        expected_label = (
            f"Use in next prompt: {display_name}"
            if include
            else f"Don’t use in next prompt: {display_name}"
        )
        matching = tuple(
            button
            for button in self.driver.find_css_all(
                f"{_ACTIVE} button[data-artifact-context-action='{action}']"
            )
            if self.driver.element_attribute(button, "aria-label") == expected_label
        )
        if not matching:
            raise WebShellAcceptanceError(
                f"transcript artifact context action was unavailable for {display_name}"
            )
        self.driver.click(matching[-1])
        opposite = "exclude" if include else "include"
        self._wait(
            lambda: any(
                self.driver.element_attribute(button, "aria-label")
                == (
                    f"Don’t use in next prompt: {display_name}"
                    if include
                    else f"Use in next prompt: {display_name}"
                )
                for button in self.driver.find_css_all(
                    f"{_ACTIVE} button[data-artifact-context-action='{opposite}']"
                )
            ),
            label="transcript artifact context update",
        )

    def attachment_contract_visible(
        self,
        *,
        display_name: str,
        media_type: str,
        content_size_bytes: int,
        destination: str,
    ) -> bool:
        if (
            not display_name
            or not media_type
            or type(content_size_bytes) is not int
            or content_size_bytes < 0
            or not destination
        ):
            raise WebShellAcceptanceError("Agentic attachment expectation was invalid")
        expected = f"{display_name} · {media_type} · {_human_file_size(content_size_bytes)}"
        exact_metadata = any(
            self.driver.element_attribute(item, "data-ui-tooltip") == expected
            for item in self.driver.find_css_all(f"{_ACTIVE} .agentic-attachment-item")
        )
        remove_label = f"Remove {display_name} before sending"
        remove_disclosure = f"{remove_label}. The imported file remains stored in Branespace."
        return exact_metadata and any(
            self.driver.element_attribute(button, "aria-label") == remove_label
            and self.driver.element_attribute(button, "data-ui-tooltip") == remove_disclosure
            for button in self.driver.find_css_all(f"{_ACTIVE} .agentic-attachment-remove")
        )

    def navigate_away_and_back(self) -> None:
        session_id = self.session_id()
        product = ProductUi(self.browser)
        open_system(product)
        close_system(product)
        self._wait(
            lambda: self._optional(f"{_ACTIVE} .agentic-field--goal textarea") is not None,
            label="Agentic return from Settings",
        )
        self.wait_session(session_id)

    def refresh(self) -> None:
        self.driver.refresh()
        self.wait_ready()

    def stop_active_turn(self) -> None:
        self.driver.click(self._control(f"{_ACTIVE} button.agentic-stop-action[aria-label='Stop']"))

    def reload_running_turn_at_computer_review(self, session_id: str) -> None:
        def observed() -> bool:
            found = self.driver.execute_script(_PENDING_COMPUTER_REVIEW, arguments=(_REVIEW_PANEL,))
            if (
                not isinstance(found, list)
                or len(found) > 1
                or (found and not _canonical_session_id(found[0]))
            ):
                raise WebShellAcceptanceError("Agentic pending computer review was invalid")
            return bool(found)

        self._wait(
            observed, label="Agentic pending computer review", timeout_seconds=TURN_WAIT_SECONDS
        )
        current = self.driver.element_attribute(self._control(_RUNNING_TURN), "data-turn-id")
        if not _canonical_session_id(current):
            raise WebShellAcceptanceError("Agentic pending review turn identity was invalid")
        # A fresh document may stop its durable turn. It does not acquire the
        # original page's authority to approve the waiting computer operation.
        self.driver.refresh()
        self.wait_session(session_id)
        if self.driver.element_attribute(self._control(_RUNNING_TURN), "data-turn-id") != current:
            raise WebShellAcceptanceError("Agentic reload changed the pending review turn")

    def rename_active(self, new_title: str) -> None:
        title = self.active_title()
        session_id = self.session_id()
        self._open_tab_action("Rename", title)
        dialog = f"{_SESSION_DIALOG}[role='dialog']"
        selector = f"{dialog} input.br-input[required]"
        field = self._control(selector)
        if self.driver.element_property(field, "value") != title:
            raise WebShellAcceptanceError("Agentic rename opened for a different title")
        self.driver.click(field)
        selected = self.driver.execute_script(
            "const field=document.activeElement;"
            "if (!(field instanceof HTMLInputElement)||!field.matches(arguments[0])) return false;"
            "field.select();return field.selectionStart===0 && field.selectionEnd===field.value.length;",
            arguments=(selector,),
        )
        if selected is not True:
            raise WebShellAcceptanceError("Agentic rename input was not selected")
        self.driver.send_keys(field, new_title)
        if self.driver.element_property(field, "value") != new_title:
            raise WebShellAcceptanceError("Agentic rename input did not retain the requested title")
        self.driver.click(self._control(f"{dialog} button[type='submit']", text="Save name"))
        self._wait(lambda: self.active_title() == new_title, label="Agentic session rename")
        self.wait_session(session_id)

    def archive_active(self, title: str) -> None:
        tab_id = self._open_tab_action("Archive", title)
        dialog = f"{_SESSION_DIALOG}[role='alertdialog']"
        self._control(f"{dialog} .br-dialog-window__title", text=f"Archive “{title}”?")
        self.driver.click(
            self._control(f"{dialog} button[type='submit']", text="Archive conversation")
        )
        self._wait_tab_closed(tab_id)

    def restore_archived(self, title: str, *, session_id: str) -> None:
        if not _canonical_session_id(session_id):
            raise WebShellAcceptanceError("Agentic archived session identity was invalid")
        ProductUi(self.browser).open_settings_menu()
        inventory = self._control(
            f"{SYSTEM_SETTINGS_MENU} [role='menuitem'][aria-haspopup='dialog']",
            matches=lambda item: (
                re.fullmatch(
                    r"Archived conversations \([0-9]+\)", self.driver.element_text(item).strip()
                )
                is not None
            ),
        )
        self.driver.click(inventory)
        compact_id = session_id.replace("-", "")
        # The archive dialog lengthens the visible suffix until it uniquely identifies a session.
        identities = [f"…{compact_id[-size:]}" for size in range(8, 32, 4)] + [compact_id]
        labels = {f"Restore and open archived session {title}, ID {value}" for value in identities}
        restore = self._control(
            ".workspace-archive-dialog[role='dialog'][data-expanded] "
            ".workspace-archive-dialog__item button[aria-label^='Restore and open archived session ']",
            matches=lambda item: self.driver.element_attribute(item, "aria-label") in labels,
        )
        self.driver.click(restore)
        self.wait_session(session_id)
        self._wait(lambda: self.active_title() == title, label="Agentic restored session title")

    def close_active(self, title: str) -> None:
        self._wait_tab_closed(self._open_tab_action("Close", title))

    def open_new_session(self) -> str:
        previous = self.session_id()
        self.driver.click(
            self._require("button[aria-label='Choose a view type']", label="view menu")
        )
        menu = ".workspace-view-menu__items[role='menu']"
        self._wait(lambda: self._optional(menu) is not None, label="open view menu")
        # Installed modules have a named group and can also offer a view called Conversation.
        labels = self.driver.find_css_all(
            f"{menu} > [role='group']:not([aria-labelledby]) "
            "[role='menuitem']:not([aria-disabled='true']) strong"
        )
        choices = [
            item for item in labels if self.driver.element_text(item).strip() == "Conversation"
        ]
        if len(choices) != 1:
            raise WebShellAcceptanceError("Built-in Conversation view was unavailable or ambiguous")
        self.driver.click(choices[0])
        selected: str | None = None

        def changed() -> bool:
            nonlocal selected
            try:
                selected = self.session_id()
            except WebShellAcceptanceError:
                return False
            return selected != previous

        self._wait(changed, label="new Agentic session")
        self.wait_ready()
        assert selected is not None
        return selected

    def install_lost_turn_response_fault(self) -> None:
        if self.driver.execute_script(_LOST_TURN_RESPONSE_SCRIPT) is not True:
            raise WebShellAcceptanceError("Agentic ambiguity fault was not installed")

    def turn_mutation_count(self) -> int:
        value = self.driver.execute_script(
            "return window.__branespaceAcceptanceTurnMutationCount ?? -1;"
        )
        if type(value) is not int or value < 0:
            raise WebShellAcceptanceError("Agentic mutation count was invalid")
        return value

    def _open_tab_action(self, action: str, title: str) -> str:
        tab = self._control(_SELECTED_TAB)
        tab_id = self.driver.element_attribute(tab, "id")
        if not tab_id or self.active_title() != title:
            raise WebShellAcceptanceError("Agentic action did not match the selected tab")
        # Hover the selected tab through a real pointer action to expose its menu.
        self.driver.click(tab)
        label = f"Session options for {title}"
        trigger = self._control(
            ".workspace-tab-wrap:has(> [role='tab'][aria-selected='true']) "
            "button.workspace-tab-menu__trigger",
            matches=lambda item: self.driver.element_attribute(item, "aria-label") == label,
        )
        self.driver.click(trigger)
        menu = ".workspace-tab-menu__items[role='menu'][data-expanded]"
        self._control(
            menu, matches=lambda item: self.driver.element_attribute(item, "aria-label") == label
        )
        # Archive includes a visible keyboard shortcut. Its accessible label names the exact session.
        if action == "Archive":
            item = self._control(
                f"{menu} [role='menuitem']",
                matches=lambda item: (
                    self.driver.element_attribute(item, "aria-label")
                    == f"Archive {title} and preserve its history"
                ),
            )
        else:
            item = self._control(f"{menu} [role='menuitem']", text=action)
        self.driver.click(item)
        return tab_id

    def _wait_tab_closed(self, tab_id: str) -> None:
        self._wait(
            lambda: all(
                self.driver.element_attribute(tab, "id") != tab_id
                for tab in self.driver.find_css_all(_TAB)
            ),
            label="Agentic tab removal",
        )

    def _control(
        self,
        selector: str,
        *,
        text: str | None = None,
        matches: Callable[[WebDriverElement], bool] | None = None,
    ) -> WebDriverElement:
        return ProductUi(self.browser).wait_control(selector, text=text, matches=matches)

    def _button(self, text: str, *, selector: str) -> WebDriverElement:
        for element in self.driver.find_css_all(selector):
            if self.driver.element_text(element).strip() == text:
                return element
        raise WebShellAcceptanceError("Agentic UI action was unavailable")

    def _require(self, selector: str, *, label: str) -> WebDriverElement:
        element = self._optional(selector)
        if element is None:
            raise WebShellAcceptanceError(f"{label} was unavailable")
        return element

    def _optional(self, selector: str) -> WebDriverElement | None:
        try:
            return self.driver.find_css(selector)
        except WebDriverProtocolError as exc:
            if exc.error_code == "no such element":
                return None
            raise WebShellAcceptanceError("Agentic UI query failed") from exc

    def _text_or_none(self, selector: str) -> str | None:
        element = self._optional(selector)
        return None if element is None else self.driver.element_text(element)

    def _boolean_property(self, element: WebDriverElement, name: str) -> bool:
        value = self.driver.element_property(element, name)
        if type(value) is not bool:
            raise WebShellAcceptanceError("Agentic UI boolean state was invalid")
        return value

    def _wait(
        self,
        predicate: Callable[[], bool],
        *,
        label: str,
        timeout_seconds: float = UI_WAIT_SECONDS,
    ) -> None:
        deadline = time.monotonic() + timeout_seconds
        while True:
            if predicate():
                return
            if time.monotonic() >= deadline:
                raise WebShellAcceptanceError(f"{label} timed out")
            time.sleep(POLL_SECONDS)


@dataclass(slots=True, repr=False)
class LiveActivityUi:
    """Observe genuine transient UI without retaining prompt or output content."""

    agentic: AgenticUi
    _observed_turn: tuple[str, str] | None = field(default=None, init=False)

    def __repr__(self) -> str:
        return "LiveActivityUi(agentic=<private>)"

    def wait_core_status(self) -> None:
        def present() -> bool:
            closed = self.agentic.driver.find_css_all(_ACTIVITY_SUMMARY)
            if closed:
                self.agentic.driver.click(closed[0])
            return any(
                self.agentic.driver.element_text(element).strip() == "Core"
                for element in self.agentic.driver.find_css_all(_CORE_STATUS_LABEL)
            )

        self._wait(present, label="Core live status")

    def revisit_session_tab(self) -> None:
        ui = self.agentic
        selected = ui._control(_SELECTED_TAB)
        tab_id = ui.driver.element_attribute(selected, "id")
        session_id = ui.session_id()
        if not tab_id:
            raise WebShellAcceptanceError("live-activity selected tab was unavailable")
        others = ui.driver.find_css_all(f"{_TAB}[aria-selected='false']")
        if others:
            ui.driver.click(others[0])
            self._wait(
                lambda: ui.driver.element_attribute(ui._control(_SELECTED_TAB), "id") != tab_id,
                label="live-activity tab departure",
            )
        else:
            ui.open_new_session()
        ui.driver.click(
            ui._control(
                _TAB, matches=lambda item: ui.driver.element_attribute(item, "id") == tab_id
            )
        )
        ui.wait_session(session_id)

    def reconnect_current_stream(self) -> None:
        ui = self.agentic
        session_id = ui.session_id()
        region = ui._control(f"{_ACTIVE} details.agentic-live-activity[data-turn-id]")
        turn_id = ui.driver.element_attribute(region, "data-turn-id")
        if not turn_id or not ui.driver.execute_script(
            _RESUME_OBSERVER, arguments=(session_id, turn_id)
        ):
            raise WebShellAcceptanceError("live-activity selected stream was unavailable")
        self.revisit_session_tab()
        self._wait(
            lambda: ui.driver.execute_script("return window.__branespaceLiveResumeSeen();") is True,
            label="same-turn activity cursor replay",
        )

    def wait_provisional_exact(self, expected: str) -> None:
        _private_text(expected)
        self._wait_provisional(expected, label="exact provisional model output")

    def wait_evicted_unit_output(self, *, unit: str, original_count: int) -> int:
        _private_text(unit)
        if len(unit) != 1 or not 513 <= original_count <= 640:
            raise WebShellAcceptanceError("live-activity eviction expectation is invalid")
        observed = self._wait_provisional(
            unit * _LIVE_BUFFER_ITEMS, label="evicted provisional model output"
        )
        assert observed is not None
        return len(observed)

    def wait_no_provisional_output(self) -> None:
        self._wait_provisional(None, label="provisional model output removal")

    def require_private_fragments_absent(self, fragments: Collection[str]) -> None:
        private = tuple(fragments)
        if not private or any(_invalid_private_fragment(value) for value in private):
            raise WebShellAcceptanceError("live-activity private-fragment probe is invalid")
        root = self.agentic.driver.find_css(_ACTIVE)
        visible = self.agentic.driver.element_text(root)
        if any(fragment in visible for fragment in private):
            raise WebShellAcceptanceError("transient provider material survived reconciliation")

    def _wait_provisional(self, expected: str | None, *, label: str) -> str | None:
        session = self.agentic.session_id()
        observed = None

        def matches() -> bool:
            nonlocal observed
            row = self.agentic.driver.execute_script(
                _PROVISIONAL_SNAPSHOT, arguments=(_ACTIVE, session)
            )
            if row is None:
                return False
            if not isinstance(row, list) or len(row) != 4:
                raise WebShellAcceptanceError("live-activity provisional projection was invalid")
            turn, state, raw, rendered = row
            if (
                not isinstance(turn, str)
                or not turn
                or not isinstance(state, str)
                or state not in _CANONICAL_STATES
            ):
                raise WebShellAcceptanceError("live-activity provisional turn was invalid")
            if (
                self._observed_turn
                and self._observed_turn[0] == session
                and self._observed_turn[1] != turn
            ):
                raise WebShellAcceptanceError("live-activity observed a different turn")
            self._observed_turn = (session, turn)
            if (raw is not None or rendered is not None) and (
                not isinstance(raw, str)
                or not raw
                or not isinstance(rendered, str)
                or rendered.strip() != raw.strip()
            ):
                raise WebShellAcceptanceError("live-activity provisional output was not visible")
            observed = raw
            states = _TERMINAL_STATES if expected is None else {"running", "queued"}
            return state in states and observed == expected

        self._wait(matches, label=label)
        return observed

    def _wait(self, predicate: Callable[[], bool], *, label: str) -> None:
        deadline = time.monotonic() + _LIVE_ACTIVITY_WAIT_SECONDS
        while True:
            if predicate():
                return
            if time.monotonic() >= deadline:
                raise WebShellAcceptanceError(f"{label} timed out")
            time.sleep(POLL_SECONDS)


def _private_text(value: object) -> str:
    if type(value) is not str or not value or len(value.encode("utf-8")) > 2 * 1024 * 1024:
        raise WebShellAcceptanceError("live-activity private text is invalid")
    return value


def _invalid_private_fragment(value: object) -> bool:
    return type(value) is not str or not value or len(value.encode("utf-8")) > 65_536


def _canonical_session_id(value: object) -> bool:
    if type(value) is not str or len(value) != 36:
        return False
    parts = value.split("-")
    return (
        tuple(map(len, parts)) == (8, 4, 4, 4, 12)
        and parts[2][0] in "12345"
        and parts[3][0] in "89ab"
        and all(character in "0123456789abcdef" for character in "".join(parts))
    )


def _human_file_size(size: int) -> str:
    if size < 1_024:
        return f"{size} {'byte' if size == 1 else 'bytes'}"
    if size < 1_024 * 1_024:
        return f"{size / 1_024:.1f} KiB"
    return f"{size / (1_024 * 1_024):.1f} MiB"


__all__ = ("AgenticUi", "LiveActivityUi", "Transcript")
