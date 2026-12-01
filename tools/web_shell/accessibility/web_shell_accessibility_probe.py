#!/usr/bin/env python3
"""Run the fixed, content-free Web Shell accessibility probe in real Safari."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from tools.compatibility.compatibility_primitives import canonical_json_bytes  # noqa: E402
from tools.web_shell.acceptance.web_shell_acceptance_contract import (  # noqa: E402
    WebShellAcceptanceError,
)
from tools.web_shell.accessibility.web_shell_accessibility_probe_cli import (  # noqa: E402
    publish_probe_evidence,
    run_probe_cli,
)
from tools.web_shell.accessibility.web_shell_accessibility_review import (  # noqa: E402
    probe_evidence_bytes,
    require_accessibility_review_coordinates,
)
from tools.web_shell.runtime_harness.browser import (  # noqa: E402
    BROWSER_CLEANUP_SECONDS,
    BROWSER_COMMAND_SECONDS,
    BROWSER_STARTUP_SECONDS,
    BrowserPhase,
)
from tools.web_shell.spatial_probe.spatial_semantics_inventory import (  # noqa: E402
    SpatialTargetInventory,
    complete_related_identity_observation,
    sha256_digest,
)
from tools.web_shell.spatial_probe.spatial_semantics_observer import (  # noqa: E402
    SpatialResponseObserver,
)
from tools.web_shell_browser_support.web_shell_browser import (  # noqa: E402
    SafariWebDriver,
    WebDriverElement,
    WebDriverKey,
    WebDriverProtocolError,
    capture_safari_runtime_coordinates,
)

MOTION_MODES = ("ordinary_motion", "reduced_motion")
PROBE_WAIT_SECONDS = 20.0
PROBE_POLL_SECONDS = 0.05
MAX_KEYBOARD_STEPS = 128
MAX_TRUSTED_URL_BYTES = 8192

_ACTIVE = ".agentic-workspace:not([aria-hidden='true'])"
_READER = f"{_ACTIVE} .agentic-reader"
_COMPOSER = f"{_ACTIVE} .agentic-composer"
_RELATED = "details.spatial-alternative"
_RELATED_SUMMARY = f"{_RELATED} > .spatial-alternative__summary"
_RELATED_BUTTON = f"{_RELATED} .spatial-alternative__item"
_READER_TARGET = ".spatial-reader-semantic-card"
_MODE = ".spatial-control--primary"
_SYSTEM_MENU = "button[aria-label='Open System menu']"
_OPEN_MENU = ".system-menu__content[role='menu'][data-expanded]"
_SYSTEM_DIALOG = ".system-modal[role='dialog'][aria-modal='true'][data-expanded]"
_RESOURCE_CUSTODY_SCRIPT = "".join(
    (
        "return location.hash===''&&performance.getEntriesByType('resource').every(entry=>",
        "!entry.name.includes('#')&&!entry.name.includes('branespace_handoff')",
        "&&!entry.name.includes('branespace_presenter_handoff'));",
    )
)


class FixedAccessibilityProbe:
    """Keyboard and DOM assertions whose output retains only observation digests."""

    def __init__(self, browser: BrowserPhase, *, motion_mode: str) -> None:
        if motion_mode not in MOTION_MODES:
            raise WebShellAcceptanceError("Web Shell accessibility motion mode is invalid")
        self.browser = browser
        self.driver = browser.driver
        self.expected_reduced = motion_mode == "reduced_motion"

    def run(self) -> dict[str, str]:
        """Exercise the fixed page state without persisting content or raw identities."""

        observations: dict[str, str] = {}
        observations["motion_preference_observed"] = self._motion_preference()
        observations["primary_transcript_operable"] = self._primary_transcript()
        observer = SpatialResponseObserver(self.driver)
        observer.install()
        observer.configure("capture")
        observations["target_navigation"] = self._target_navigation()
        inventory = observer.wait_projection(expected_state="ready")
        if inventory is None:
            raise WebShellAcceptanceError("Web Shell accessibility target projection was empty")
        observations["related_target_identity_order"] = self._related_identity_order(inventory)
        observations["related_targets_operable"] = self._related_operability()
        observations["visible_focus"] = self._visible_focus()
        observations["live_status_region"] = self._live_status_region()
        observations["modal_focus_containment_restoration"] = self._modal_focus()
        if self.expected_reduced:
            observations["spatial_entry_blocked"] = self._spatial_entry_blocked()
            observations["acceleration_unavailable_linear_operation"] = (
                self._reduced_linear_operation()
            )
        else:
            observations["spatial_exit_restoration"] = self._spatial_exit_restoration()
            observations["acceleration_unavailable_linear_operation"] = (
                self._acceleration_loss_fallback()
            )
        return observations

    def _motion_preference(self) -> str:
        observed = self.driver.execute_script(
            "return window.matchMedia('(prefers-reduced-motion: reduce)').matches;"
        )
        if type(observed) is not bool or observed is not self.expected_reduced:
            raise WebShellAcceptanceError(
                "Safari accessibility probe used the wrong genuine motion setting"
            )
        if self.browser.reduced_motion is not observed:
            raise WebShellAcceptanceError("Safari motion observation changed")
        return _observation_digest({"reduced_motion": observed})

    def _primary_transcript(self) -> str:
        def capture() -> dict[str, object] | None:
            value = self.driver.execute_script(
                """
                const visible = element => {
                  if (!(element instanceof HTMLElement) || element.hidden || element.inert ||
                      element.getAttribute('aria-hidden') === 'true') return false;
                  const style = getComputedStyle(element);
                  const rect = element.getBoundingClientRect();
                  return style.display !== 'none' && style.visibility !== 'hidden' &&
                    Number(style.opacity) > 0 && rect.width > 0 && rect.height > 0;
                };
                const reader = document.querySelector(arguments[0]);
                const composer = document.querySelector(arguments[1]);
                const input = composer?.querySelector('textarea');
                return {
                  readerVisible: visible(reader),
                  composerVisible: visible(composer),
                  composerInputVisible: visible(input) && !input.disabled,
                  messageCount: reader?.querySelectorAll('[data-spatial-id]').length ?? 0,
                };
                """,
                arguments=(_READER, _COMPOSER),
            )
            return value if type(value) is dict else None

        observed = self._wait_value(capture, label="primary transcript")
        if (
            observed.get("readerVisible") is not True
            or observed.get("composerVisible") is not True
            or observed.get("composerInputVisible") is not True
            or type(observed.get("messageCount")) is not int
            or observed["messageCount"] < 2
        ):
            raise WebShellAcceptanceError(
                "Web Shell accessibility primary transcript is not operable"
            )
        return _observation_digest(observed)

    def _related_identity_order(self, inventory: SpatialTargetInventory) -> str:
        self._open_related_by_keyboard()

        def capture() -> dict[str, object] | None:
            value = self.driver.execute_script(
                """
                const identity = element => [
                  element.dataset.spatialBraneId ?? '',
                  element.dataset.spatialSessionId ?? '',
                  element.dataset.spatialTurnId ?? '',
                ];
                const related = [...document.querySelectorAll(arguments[0])].map(identity);
                const reader = [...document.querySelectorAll(arguments[1])].map(identity);
                if (related.length === 0) return null;
                return {related, reader};
                """,
                arguments=(_RELATED_BUTTON, _READER_TARGET),
            )
            return value if type(value) is dict else None

        observed = self._wait_value(capture, label="Related target identity parity")
        return _observation_digest(
            complete_related_identity_observation(
                inventory,
                related_value=observed.get("related"),
                reader_value=observed.get("reader"),
            )
        )

    def _related_operability(self) -> str:
        observed = self._mapping(
            self.driver.execute_script(
                """
                const visible = element => {
                  if (!(element instanceof HTMLElement) || element.hidden || element.inert ||
                      element.disabled || element.getAttribute('aria-hidden') === 'true') return false;
                  const style = getComputedStyle(element);
                  const rect = element.getBoundingClientRect();
                  return style.display !== 'none' && style.visibility !== 'hidden' &&
                    Number(style.opacity) > 0 && rect.width > 0 && rect.height > 0;
                };
                const details = document.querySelector(arguments[0]);
                const controls = [...document.querySelectorAll(arguments[1])];
                return {
                  detailsOpen: details?.open === true,
                  count: controls.length,
                  allNativeButtons: controls.every(item => item instanceof HTMLButtonElement),
                  allOperable: controls.every(item => visible(item) && item.tabIndex >= 0),
                  allNamed: controls.every(item => (item.getAttribute('aria-label') ?? '').length > 0),
                };
                """,
                arguments=(_RELATED, _RELATED_BUTTON),
            ),
            label="Related operability",
        )
        if (
            observed.get("detailsOpen") is not True
            or type(observed.get("count")) is not int
            or observed["count"] < 1
            or any(
                observed.get(name) is not True
                for name in ("allNativeButtons", "allOperable", "allNamed")
            )
        ):
            raise WebShellAcceptanceError(
                "Web Shell Related targets are not all visible native controls"
            )
        return _observation_digest(observed)

    def _visible_focus(self) -> str:
        first = self.driver.find_css_all(_RELATED_BUTTON)
        if not first:
            raise WebShellAcceptanceError("Web Shell Related focus target is unavailable")
        self._focus_element_by_keyboard(first[0])
        observed = self._mapping(
            self.driver.execute_script(
                """
                const active = document.activeElement;
                const style = active instanceof Element ? getComputedStyle(active) : null;
                return {
                  relatedFocused: active?.matches(arguments[0]) === true,
                  focusVisible: active?.matches(':focus-visible') === true,
                  indicatorVisible: style !== null && (
                    (style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0) ||
                    style.boxShadow !== 'none'
                  ),
                };
                """,
                arguments=(_RELATED_BUTTON,),
            ),
            label="visible focus",
        )
        if observed != {
            "relatedFocused": True,
            "focusVisible": True,
            "indicatorVisible": True,
        }:
            raise WebShellAcceptanceError(
                "Web Shell Related keyboard focus is not visibly indicated"
            )
        return _observation_digest(observed)

    def _live_status_region(self) -> str:
        observed = self._mapping(
            self.driver.execute_script(
                """
                const live = document.querySelector('.spatial-live');
                const status = document.querySelector('.spatial-status');
                return {
                  liveCount: document.querySelectorAll('.spatial-live[aria-live="polite"]').length,
                  liveAtomic: live?.getAttribute('aria-atomic') === 'true',
                  semanticState: status?.dataset.semanticState ?? '',
                  rendererState: status?.dataset.rendererState ?? '',
                };
                """
            ),
            label="live status region",
        )
        if (
            observed.get("liveCount") != 1
            or observed.get("liveAtomic") is not True
            or observed.get("semanticState")
            not in {
                "current",
                "refreshing",
                "degraded",
                "unavailable",
            }
            or observed.get("rendererState")
            not in {
                "checking",
                "ready",
                "unavailable",
                "lost",
            }
        ):
            raise WebShellAcceptanceError(
                "Web Shell accessibility status announcements are unavailable"
            )
        return _observation_digest(observed)

    def _modal_focus(self) -> str:
        opener = self.driver.find_css(_SYSTEM_MENU)
        self._focus_element_by_keyboard(opener)
        self.driver.press_key(WebDriverKey.ENTER)

        self._focus_menu_item_by_keyboard(menu_name="System options", item_name="Settings")
        self.driver.press_key(WebDriverKey.ARROW_RIGHT)
        self._focus_menu_item_by_keyboard(menu_name="Settings", item_name="All settings")
        self.driver.press_key(WebDriverKey.ENTER)
        self._wait(lambda: self._active_inside(_SYSTEM_DIALOG), label="System modal focus")
        tab_count = len(self.driver.find_css_all(f"{_SYSTEM_DIALOG} button"))
        if not 1 <= tab_count <= 64:
            raise WebShellAcceptanceError("Web Shell modal focus inventory is invalid")
        for _index in range(tab_count + 2):
            self.driver.press_key(WebDriverKey.TAB)
            if not self._active_inside(_SYSTEM_DIALOG):
                raise WebShellAcceptanceError("Web Shell modal focus escaped")
        self.driver.press_key(WebDriverKey.TAB, modifiers=(WebDriverKey.SHIFT,))
        if not self._active_inside(_SYSTEM_DIALOG):
            raise WebShellAcceptanceError("Web Shell reverse modal focus escaped")
        # A tooltip opened by a preceding Tab owns Escape until its exit animation ends.
        close = self.driver.find_css(f"{_SYSTEM_DIALOG} button[aria-label='Close system settings']")
        self._focus_element_by_keyboard(close)
        self._wait(
            lambda: not self._exists("[role='tooltip']:is([data-expanded],[data-closed])"),
            label="Settings tooltip dismissal",
        )
        self.driver.press_key(WebDriverKey.ESCAPE)
        self._wait(
            lambda: not self._exists(_SYSTEM_DIALOG),
            label="System modal dismissal",
        )
        self._wait(lambda: self.driver.active_element() == opener, label="modal focus restoration")
        return _observation_digest(
            {"forward_steps": tab_count + 2, "reverse_steps": 1, "systemFocus": True}
        )

    def _focus_menu_item_by_keyboard(self, *, menu_name: str, item_name: str) -> None:
        menu = f"{_OPEN_MENU}[aria-label='{menu_name}']"
        self._wait(lambda: self._active_inside(menu), label=f"{menu_name} menu focus")
        items = self.driver.find_css_all(f"{menu} [role='menuitem']")
        if not 1 <= len(items) <= MAX_KEYBOARD_STEPS:
            raise WebShellAcceptanceError("Web Shell keyboard menu inventory is invalid")
        targets = [item for item in items if self.driver.element_text(item).strip() == item_name]
        if len(targets) != 1:
            raise WebShellAcceptanceError("Web Shell keyboard menu action is unavailable")
        for _step in range(len(items) + 1):
            if self.driver.active_element() == targets[0]:
                return
            self.driver.press_key(WebDriverKey.ARROW_DOWN)
        raise WebShellAcceptanceError("Web Shell keyboard menu action was unreachable")

    def _spatial_exit_restoration(self) -> str:
        mode = self._available_mode_control()
        self._focus_element_by_keyboard(mode)
        self.driver.press_key(WebDriverKey.ENTER)
        self._wait(
            lambda: self.driver.element_attribute(mode, "aria-pressed") == "true",
            label="full Spatial entry",
        )
        hidden = self._linear_surface_state()
        if hidden != {"readerOperable": False, "composerOperable": False}:
            raise WebShellAcceptanceError("full Spatial did not hide the linear surface")
        self.driver.press_key(WebDriverKey.ESCAPE)
        self._wait(
            lambda: self.driver.element_attribute(mode, "aria-pressed") == "false",
            label="full Spatial exit",
        )
        restored = self._linear_surface_state()
        if restored != {"readerOperable": True, "composerOperable": True}:
            raise WebShellAcceptanceError("full Spatial exit did not restore linear operation")
        if self.driver.active_element() != mode:
            raise WebShellAcceptanceError("full Spatial exit did not restore prior focus")
        return _observation_digest({"entered": True, "exited": True, **restored})

    def _acceleration_loss_fallback(self) -> str:
        mode = self._available_mode_control()
        self._focus_element_by_keyboard(mode)
        self.driver.press_key(WebDriverKey.ENTER)
        self._wait(
            lambda: self.driver.element_attribute(mode, "aria-pressed") == "true",
            label="Spatial acceleration-loss setup",
        )
        lost = self.driver.execute_script(
            """
            let count = 0;
            for (const canvas of document.querySelectorAll('canvas')) {
              const context = canvas.getContext('webgl2') ?? canvas.getContext('webgl');
              const extension = context?.getExtension('WEBGL_lose_context');
              if (extension) { extension.loseContext(); count += 1; }
            }
            return count;
            """
        )
        if type(lost) is not int or lost < 1:
            raise WebShellAcceptanceError(
                "Safari acceleration loss could not be induced at the real renderer"
            )
        self._wait(
            lambda: (
                self.driver.element_attribute(mode, "aria-pressed") == "false"
                and self._linear_surface_state()
                == {"readerOperable": True, "composerOperable": True}
            ),
            label="acceleration-loss linear fallback",
        )
        self._related_operability()
        return _observation_digest({"lost_context_count": lost, **self._linear_surface_state()})

    def _spatial_entry_blocked(self) -> str:
        mode = self.driver.find_css(_MODE)
        observed = self._mapping(
            self.driver.execute_script(
                """
                const mode = document.querySelector(arguments[0]);
                return {
                  disabled: mode?.disabled === true,
                  pressedFalse: mode?.getAttribute('aria-pressed') === 'false',
                  labelNamesReducedMotion: (mode?.getAttribute('aria-label') ?? '')
                    .toLowerCase().includes('reduced motion'),
                };
                """,
                arguments=(_MODE,),
            ),
            label="reduced-motion Spatial admission",
        )
        if (
            observed
            != {
                "disabled": True,
                "pressedFalse": True,
                "labelNamesReducedMotion": True,
            }
            or self.driver.element_property(mode, "disabled") is not True
        ):
            raise WebShellAcceptanceError(
                "reduced motion did not force the linear Spatial presentation"
            )
        return _observation_digest(observed)

    def _reduced_linear_operation(self) -> str:
        observed = self._linear_surface_state()
        if observed != {"readerOperable": True, "composerOperable": True}:
            raise WebShellAcceptanceError("reduced-motion linear operation is unavailable")
        self._related_operability()
        return _observation_digest(observed)

    def _target_navigation(self) -> str:
        self._open_related_by_keyboard()
        targets = self.driver.find_css_all(_RELATED_BUTTON)
        if not targets:
            raise WebShellAcceptanceError("Web Shell semantic target is unavailable")
        target = targets[0]
        session_id = self.driver.element_attribute(target, "data-spatial-session-id")
        message_id = self.driver.element_attribute(target, "data-spatial-brane-id")
        turn_id = self.driver.element_attribute(target, "data-spatial-turn-id")
        if any(not _bounded_identity(value) for value in (session_id, message_id, turn_id)):
            raise WebShellAcceptanceError("Web Shell semantic target identity is invalid")
        assert session_id is not None and message_id is not None and turn_id is not None
        self._focus_element_by_keyboard(target)
        self.driver.press_key(WebDriverKey.ENTER)

        def reached() -> bool:
            parsed = urlsplit(self.driver.current_url())
            try:
                selected = parse_qs(parsed.query, strict_parsing=True).get("session")
            except ValueError:
                return False
            if selected != [session_id]:
                return False
            value = self.driver.execute_script(
                """
                const active = document.activeElement;
                return active?.dataset.spatialId === arguments[0] &&
                  active?.dataset.spatialTurnId === arguments[1];
                """,
                arguments=(message_id, turn_id),
            )
            return value is True

        self._wait(reached, label="exact semantic target navigation")
        return _observation_digest(
            {
                "session_id_sha256": _digest_text(session_id),
                "message_id_sha256": _digest_text(message_id),
                "turn_id_sha256": _digest_text(turn_id),
                "exact_target_focused": True,
            }
        )

    def _open_related_by_keyboard(self) -> None:
        summary = self._wait_value(
            lambda: self._optional(_RELATED_SUMMARY),
            label="Related summary",
        )
        self._focus_element_by_keyboard(summary)
        opened = self.driver.execute_script(
            "return document.querySelector(arguments[0])?.open === true;",
            arguments=(_RELATED,),
        )
        if opened is not True:
            self.driver.press_key(WebDriverKey.ENTER)
        self._wait(
            lambda: (
                self.driver.execute_script(
                    "return document.querySelector(arguments[0])?.open === true;",
                    arguments=(_RELATED,),
                )
                is True
            ),
            label="Related disclosure",
        )

    def _available_mode_control(self) -> WebDriverElement:
        mode = self._wait_value(lambda: self._optional(_MODE), label="Spatial mode control")
        self._wait(
            lambda: (
                self.driver.element_property(mode, "disabled") is False
                and self.driver.element_attribute(mode, "aria-pressed") == "false"
            ),
            label="available Spatial mode control",
        )
        return mode

    def _linear_surface_state(self) -> dict[str, object]:
        return self._mapping(
            self.driver.execute_script(
                """
                const operable = element => element instanceof HTMLElement &&
                  !element.hidden && !element.inert &&
                  element.getAttribute('aria-hidden') !== 'true';
                return {
                  readerOperable: operable(document.querySelector(arguments[0])),
                  composerOperable: operable(document.querySelector(arguments[1])),
                };
                """,
                arguments=(_READER, _COMPOSER),
            ),
            label="linear surface state",
        )

    def _focus_element_by_keyboard(self, target: WebDriverElement) -> None:
        for _step in range(MAX_KEYBOARD_STEPS):
            if self.driver.active_element() == target:
                return
            self.driver.press_key(WebDriverKey.TAB)
        raise WebShellAcceptanceError("Web Shell keyboard focus target was unreachable")

    def _active_inside(self, selector: str) -> bool:
        return (
            self.driver.execute_script(
                "return document.querySelector(arguments[0])?.contains(document.activeElement) === true;",
                arguments=(selector,),
            )
            is True
        )

    def _exists(self, selector: str) -> bool:
        return (
            self.driver.execute_script(
                "return document.querySelector(arguments[0]) !== null;",
                arguments=(selector,),
            )
            is True
        )

    def _optional(self, selector: str) -> WebDriverElement | None:
        try:
            return self.driver.find_css(selector)
        except WebDriverProtocolError as exc:
            if exc.error_code == "no such element":
                return None
            raise WebShellAcceptanceError("Safari accessibility DOM query failed") from exc

    def _wait(self, predicate: Callable[[], bool], *, label: str) -> None:
        deadline = time.monotonic() + PROBE_WAIT_SECONDS
        while True:
            if predicate():
                return
            if time.monotonic() >= deadline:
                raise WebShellAcceptanceError(f"Web Shell accessibility {label} timed out")
            time.sleep(PROBE_POLL_SECONDS)

    def _wait_value(self, supplier: Callable[[], object], *, label: str) -> object:
        found: object = None

        def available() -> bool:
            nonlocal found
            found = supplier()
            return found is not None

        self._wait(available, label=label)
        return found

    @staticmethod
    def _mapping(value: object, *, label: str) -> dict[str, object]:
        if type(value) is not dict or any(type(name) is not str for name in value):
            raise WebShellAcceptanceError(f"Web Shell accessibility {label} observation is invalid")
        return value


def run_fixed_accessibility_probe(browser: BrowserPhase, *, motion_mode: str) -> dict[str, str]:
    """Run the repository-owned checks against one already prepared product page."""

    return FixedAccessibilityProbe(browser, motion_mode=motion_mode).run()


def run_probe_from_trusted_url(
    *,
    trusted_url: str,
    coordinates: Mapping[str, str],
    motion_mode: str,
) -> bytes:
    """Launch one fresh Safari session and return canonical probe evidence."""

    expected = require_accessibility_review_coordinates(coordinates)
    origin, expected_session_id = _trusted_launch_coordinates(trusted_url)
    captured = capture_safari_runtime_coordinates(timeout_seconds=10.0)
    _require_safari_coordinates(captured, expected)
    with SafariWebDriver.launch(
        port=_unused_loopback_port(),
        startup_timeout_seconds=BROWSER_STARTUP_SECONDS,
        command_timeout_seconds=BROWSER_COMMAND_SECONDS,
        cleanup_grace_seconds=BROWSER_CLEANUP_SECONDS,
    ) as driver:
        if driver.coordinates != captured:
            raise WebShellAcceptanceError("Safari runtime changed before probe")
        session = driver.create_session()
        reduced = driver.execute_script(
            "return window.matchMedia('(prefers-reduced-motion: reduce)').matches;"
        )
        if type(reduced) is not bool:
            raise WebShellAcceptanceError("Safari motion preference is invalid")
        browser = BrowserPhase(
            driver=driver,
            session_id_sha256=session.session_id_sha256,
            reduced_motion=reduced,
        )
        browser.preflight_origin(origin)
        driver.navigate(trusted_url)
        try:
            _require_scrubbed_launch(
                browser,
                origin=origin,
                expected_session_id=expected_session_id,
            )
            observations = run_fixed_accessibility_probe(
                browser,
                motion_mode=motion_mode,
            )
        finally:
            browser.clear_origin_storage()
        session_evidence = browser.evidence()
    return probe_evidence_bytes(
        motion_mode=motion_mode,
        coordinates=expected,
        session=session_evidence,
        observation_digests=observations,
    )


def _require_safari_coordinates(value: object, expected: Mapping[str, str]) -> None:
    fields = {
        "safari_version": getattr(value, "safari_version", None),
        "safari_build": getattr(value, "safari_build", None),
        "safari_bundle_identifier": getattr(value, "safari_bundle_identifier", None),
        "safari_executable_sha256": getattr(value, "safari_executable_sha256", None),
        "safaridriver_version": getattr(value, "safaridriver_version", None),
        "safaridriver_binary_sha256": getattr(value, "safaridriver_binary_sha256", None),
        "safaridriver_version_output_sha256": getattr(
            value,
            "safaridriver_version_output_sha256",
            None,
        ),
        "safari_info_plist_sha256": getattr(value, "safari_info_plist_sha256", None),
    }
    if any(expected.get(name) != item for name, item in fields.items()):
        raise WebShellAcceptanceError("Safari differs from accessibility coordinates")


def _trusted_launch_coordinates(value: str) -> tuple[str, str]:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > MAX_TRUSTED_URL_BYTES
        or any(not 0x21 <= ord(character) <= 0x7E for character in value)
    ):
        raise WebShellAcceptanceError("Web Shell accessibility trusted launch is invalid")
    parsed = urlsplit(value)
    try:
        port = parsed.port
        query = parse_qs(parsed.query, strict_parsing=True)
    except ValueError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility trusted launch is invalid") from exc
    sessions = query.get("session")
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or parsed.netloc != f"127.0.0.1:{port}"
        or parsed.username is not None
        or parsed.password is not None
        or port is None
        or not 1 <= port <= 65_535
        or parsed.path != "/"
        or set(query) != {"session"}
        or sessions is None
        or len(sessions) != 1
        or not _bounded_identity(sessions[0])
        or not parsed.fragment
    ):
        raise WebShellAcceptanceError("Web Shell accessibility trusted launch is invalid")
    return f"http://127.0.0.1:{port}", sessions[0]


def _require_scrubbed_launch(
    browser: BrowserPhase,
    *,
    origin: str,
    expected_session_id: str,
) -> None:
    deadline = time.monotonic() + PROBE_WAIT_SECONDS
    while True:
        current = urlsplit(browser.driver.current_url())
        try:
            query = parse_qs(current.query, strict_parsing=True)
        except ValueError:
            query = {}
        if (
            f"{current.scheme}://{current.netloc}" == origin
            and current.path == "/"
            and query == {"session": [expected_session_id]}
            and not current.fragment
            and browser.driver.execute_script(_RESOURCE_CUSTODY_SCRIPT) is True
        ):
            return
        if time.monotonic() >= deadline:
            raise WebShellAcceptanceError("Web Shell accessibility launch URL custody failed")
        time.sleep(PROBE_POLL_SECONDS)


def _unused_loopback_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    if type(port) is not int or not 1 <= port <= 65_535:
        raise WebShellAcceptanceError("Safari WebDriver port reservation failed")
    return port


def _bounded_identity(value: object) -> bool:
    return (
        type(value) is str
        and 1 <= len(value) <= 255
        and value == value.strip()
        and "\0" not in value
        and "\r" not in value
        and "\n" not in value
    )


def _observation_digest(value: Mapping[str, object]) -> str:
    return sha256_digest(canonical_json_bytes(dict(value)))


def _digest_text(value: str) -> str:
    return sha256_digest(value.encode("utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    return run_probe_cli(
        argv,
        probe_runner=run_probe_from_trusted_url,
        motion_modes=MOTION_MODES,
        maximum_trusted_url_bytes=MAX_TRUSTED_URL_BYTES,
    )


__all__ = (
    "FixedAccessibilityProbe",
    "MOTION_MODES",
    "main",
    "publish_probe_evidence",
    "run_fixed_accessibility_probe",
    "run_probe_from_trusted_url",
)


if __name__ == "__main__":
    raise SystemExit(main())
