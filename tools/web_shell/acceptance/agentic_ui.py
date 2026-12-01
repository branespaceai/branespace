"""Bounded, content-safe Safari interactions for the Agentic product surface."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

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
_STATE = f"{_ACTIVE} .agentic-session-message--assistant .agentic-session-turn-state"
_USER_CONTENT = f"{_ACTIVE} .agentic-session-message--user .agentic-session-message__content"
_ASSISTANT_CONTENT = (
    f"{_ACTIVE} .agentic-session-message--assistant .agentic-session-message__content"
)
_ASSISTANT_OUTPUT = f"{_ACTIVE} .agentic-session-message--assistant .agentic-markdown"
_LIVE_OUTPUT = f"{_ACTIVE} .agentic-session-live-output"
_CORE_STATUS_LABEL = f'{_ACTIVE} [data-activity-kind="status"] .agentic-session-activity__label'
_HISTORY_CONTROLS = f"{_ACTIVE} .agentic-history-card button"
_LIVE_ACTIVITY_WAIT_SECONDS = 30.0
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
        "(()=>{",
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
        element = self._require("[role='tab'][aria-selected='true']", label="active tab")
        title = self.driver.element_text(element).strip()
        if not title:
            raise WebShellAcceptanceError("Agentic active tab title was invalid")
        return title

    def transcript(self) -> Transcript:
        states = tuple(
            self.driver.element_attribute(element, "data-state") or ""
            for element in self.driver.find_css_all(_STATE)
        )
        if any(state not in _CANONICAL_STATES for state in states):
            raise WebShellAcceptanceError("Agentic turn state projection was invalid")
        return Transcript(
            user=tuple(
                self.driver.element_text(element)
                for element in self.driver.find_css_all(_USER_CONTENT)
            ),
            assistant=tuple(
                self.driver.element_text(element)
                for element in self.driver.find_css_all(_ASSISTANT_CONTENT)
            ),
            states=states,
        )

    def latest_output(self) -> str:
        outputs = self.driver.find_css_all(_ASSISTANT_OUTPUT)
        if not outputs:
            raise WebShellAcceptanceError("Agentic completed response was unavailable")
        value = self.driver.element_text(outputs[-1])
        if not value.strip():
            raise WebShellAcceptanceError("Agentic completed response was empty")
        return value

    def output_count(self) -> int:
        return len(self.driver.find_css_all(_ASSISTANT_OUTPUT))

    def set_goal(self, value: str) -> None:
        if type(value) is not str or not value or len(value) > 16_384:
            raise WebShellAcceptanceError("Agentic acceptance goal was invalid")
        goal = self._require(
            f"{_ACTIVE} .agentic-field--goal textarea",
            label="goal input",
        )
        if self.driver.element_property(goal, "value") != "":
            raise WebShellAcceptanceError("Agentic acceptance draft was not empty")
        self.driver.click(goal)
        self.driver.send_keys(goal, value)
        if self.driver.element_property(goal, "value") != value:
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
            transcript = self.transcript()
            if len(transcript.states) != previous_turn_count + 1:
                return False
            found = transcript.states[-1]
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
                self.driver.element_text(item).strip()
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
            self.driver.element_attribute(element, "title") == expected
            for element in self.driver.find_css_all(f"{_ACTIVE} .agentic-attachment-item")
        )
        exclusion = self._optional(f"{_ACTIVE} .agentic-attachment-remove")
        return (
            exact_metadata
            and exclusion is not None
            and "before sending" in (self.driver.element_attribute(exclusion, "title") or "")
            and "remains stored" in (self.driver.element_attribute(exclusion, "title") or "")
        )

    def navigate_away_and_back(self) -> None:
        self.driver.click(self._require("[aria-label='Open System menu']", label="System menu"))
        self.driver.click(
            self._require(
                ".system-menu__settings > summary",
                label="Settings submenu",
            )
        )
        self.driver.click(self._button("All settings", selector=".system-menu button"))
        self._wait(
            lambda: self._optional(".system-surface") is not None,
            label="System settings navigation",
        )
        self.driver.click(
            self._require(
                "[aria-label='Close system settings']",
                label="System settings close action",
            )
        )
        self._wait(
            lambda: self._optional(f"{_ACTIVE} .agentic-field--goal textarea") is not None,
            label="Agentic return navigation",
        )

    def refresh(self) -> None:
        self.driver.refresh()
        self.wait_ready()

    def stop_active_turn(self) -> None:
        control = self._button("Stop", selector=f"{_ACTIVE} button")
        if self._boolean_property(control, "hidden"):
            raise WebShellAcceptanceError("Agentic stop action was hidden")
        self.driver.click(control)

    def rename_active(self, new_title: str) -> None:
        self._open_active_tab_menu()
        self.driver.click(
            self._button(
                "Rename",
                selector=".workspace-tab-menu[open] > .workspace-tab-menu__items button",
            )
        )
        self._wait_alert()
        self.driver.set_alert_text(new_title)
        self.driver.accept_alert()
        self._wait(
            lambda: self.active_title() == new_title,
            label="Agentic session rename",
        )

    def archive_active(self, title: str) -> None:
        self._open_active_tab_menu()
        self.driver.click(
            self._button(
                "Archive",
                selector=".workspace-tab-menu[open] > .workspace-tab-menu__items button",
            )
        )
        self._wait_alert()
        self.driver.accept_alert()
        self._wait(
            lambda: title not in self.tab_titles(),
            label="Agentic session archive",
        )

    def restore_archived(self, title: str) -> None:
        self.driver.click(
            self._require(
                ".workspace-archived-sessions > summary",
                label="archived-session menu",
            )
        )

        def restore_button() -> WebDriverElement | None:
            for element in self.driver.find_css_all(
                ".workspace-archived-sessions button[aria-label^='Restore archived session']"
            ):
                label = self.driver.element_attribute(element, "aria-label") or ""
                if title in label:
                    return element
            return None

        found: WebDriverElement | None = None

        def available() -> bool:
            nonlocal found
            found = restore_button()
            return found is not None

        self._wait(available, label="Agentic archived-session restoration")
        assert found is not None
        self.driver.click(found)
        self._wait(
            lambda: self.active_title() == title,
            label="Agentic restored session selection",
        )

    def close_active(self, title: str) -> None:
        self._open_active_tab_menu()
        self.driver.click(
            self._button(
                "Close",
                selector=".workspace-tab-menu[open] > .workspace-tab-menu__items button",
            )
        )
        self._wait(
            lambda: title not in self.tab_titles(),
            label="Agentic tab close",
        )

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

    def tab_titles(self) -> tuple[str, ...]:
        return tuple(
            self.driver.element_text(element).strip()
            for element in self.driver.find_css_all("[role='tab']")
        )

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

    def _open_active_tab_menu(self) -> None:
        title = self.active_title()
        for element in self.driver.find_css_all(".workspace-tab-menu__summary"):
            if self.driver.element_attribute(element, "aria-label") == (
                f"Session options for {title}"
            ):
                self.driver.click(element)
                return
        raise WebShellAcceptanceError("Agentic active tab menu was unavailable")

    def _wait_alert(self) -> None:
        def available() -> bool:
            try:
                return type(self.driver.alert_text()) is str
            except WebDriverProtocolError as exc:
                if exc.error_code == "no such alert":
                    return False
                raise

        self._wait(available, label="Agentic confirmation prompt")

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

    def __repr__(self) -> str:
        return "LiveActivityUi(agentic=<private>)"

    def wait_core_status(self) -> None:
        self._wait(
            lambda: any(
                self.agentic.driver.element_text(element).strip() == "Core"
                for element in self.agentic.driver.find_css_all(_CORE_STATUS_LABEL)
            ),
            label="Core live status",
        )

    def reconnect_current_stream(self) -> None:
        control = next(
            (
                element
                for element in self.agentic.driver.find_css_all(_HISTORY_CONTROLS)
                if self.agentic.driver.element_text(element).strip() == "Refresh"
            ),
            None,
        )
        if control is None or self._disabled(control):
            raise WebShellAcceptanceError("live-activity reconnect action was unavailable")
        self.agentic.driver.click(control)
        observed_busy = False

        def completed() -> bool:
            nonlocal observed_busy
            disabled = self._disabled(control)
            observed_busy = observed_busy or disabled
            return observed_busy and not disabled

        self._wait(completed, label="live-activity stream reconnect")

    def wait_provisional_exact(self, expected: str) -> None:
        _private_text(expected)
        self._wait(
            lambda: self._provisional_text() == expected,
            label="exact provisional model output",
        )

    def wait_evicted_unit_output(self, *, unit: str, original_count: int) -> int:
        _private_text(unit)
        if len(unit) != 1 or not 513 <= original_count <= 640:
            raise WebShellAcceptanceError("live-activity eviction expectation is invalid")
        observed_count = 0

        def observed() -> bool:
            nonlocal observed_count
            value = self._provisional_text()
            if value is None or not value or set(value) != {unit}:
                return False
            observed_count = len(value)
            return observed_count < original_count

        self._wait(observed, label="evicted provisional model output")
        return observed_count

    def wait_no_provisional_output(self) -> None:
        self._wait(
            lambda: self._provisional_text() is None,
            label="provisional model output removal",
        )

    def require_private_fragments_absent(self, fragments: Collection[str]) -> None:
        private = tuple(fragments)
        if not private or any(_invalid_private_fragment(value) for value in private):
            raise WebShellAcceptanceError("live-activity private-fragment probe is invalid")
        root = self.agentic.driver.find_css(_ACTIVE)
        visible = self.agentic.driver.element_text(root)
        if any(fragment in visible for fragment in private):
            raise WebShellAcceptanceError("transient provider material survived reconciliation")

    def _provisional_text(self) -> str | None:
        elements = self.agentic.driver.find_css_all(_LIVE_OUTPUT)
        if len(elements) > 1:
            raise WebShellAcceptanceError("live-activity provisional projection was ambiguous")
        if not elements:
            return None
        value = self.agentic.driver.element_text(elements[0])
        if not value:
            raise WebShellAcceptanceError("live-activity provisional projection was empty")
        return value

    def _wait(self, predicate: Callable[[], bool], *, label: str) -> None:
        deadline = time.monotonic() + _LIVE_ACTIVITY_WAIT_SECONDS
        while True:
            if predicate():
                return
            if time.monotonic() >= deadline:
                raise WebShellAcceptanceError(f"{label} timed out")
            time.sleep(POLL_SECONDS)

    def _disabled(self, element: WebDriverElement) -> bool:
        value = self.agentic.driver.element_property(element, "disabled")
        if type(value) is not bool:
            raise WebShellAcceptanceError("live-activity control state was invalid")
        return value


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
