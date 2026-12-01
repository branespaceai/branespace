"""Real-Safari DOM probe for installed-product Spatial semantics."""

from __future__ import annotations

import time
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import BrowserPhase
from tools.web_shell.spatial_probe.spatial_semantics_inventory import (
    SpatialTargetInventory,
    identity_inventory,
    is_ordered_identity_subset,
    sha256_digest,
)
from tools.web_shell.spatial_probe.spatial_semantics_observer import (
    SPATIAL_OBSERVER_SCRIPTS,
    SpatialResponseObserver,
)
from tools.web_shell_browser_support.web_shell_browser import (
    WebDriverElement,
    WebDriverKey,
    WebDriverProtocolError,
)

_ACTIVE = ".agentic-workspace:not([aria-hidden='true'])"
_ROOT = f"{_ACTIVE} .spatial-enhancement"
_READER = f"{_ACTIVE} .agentic-reader"
_COMPOSER = f"{_ACTIVE} .agentic-composer"
_MODE = f"{_ROOT} .spatial-control--primary"
_RELATED = f"{_ROOT} details.spatial-alternative"
_RELATED_SUMMARY = f"{_RELATED} > .spatial-alternative__summary"
_RELATED_BUTTON = f"{_RELATED} .spatial-alternative__item"
_READER_TARGET = f"{_ROOT} article.spatial-reader-semantic-card[data-spatial-brane-id]"
_READER_OPEN = f"{_READER_TARGET}:not([hidden]) .spatial-reader-semantic-card__open"
_SLIDER = f"{_ROOT} [role=slider][aria-valuemin='-1'][aria-valuemax='1']"
_MORE = f"{_ROOT} .spatial-reader-semantic-more[data-action='reveal']:not([hidden])"
_WAIT_SECONDS = 20.0
_POLL_SECONDS = 0.05
_MAX_KEYBOARD_STEPS = 256
_MIN_COMPLETE_TARGETS = 7
_DOM_SNAPSHOT_SCRIPT = r"""
const visible = element => {
  if (!(element instanceof HTMLElement) || element.hidden || element.inert ||
      element.getAttribute('aria-hidden') === 'true' ||
      element.closest('[hidden], [inert], [aria-hidden="true"]')) return false;
  const style = getComputedStyle(element);
  const rect = element.getBoundingClientRect();
  return style.display !== 'none' && style.visibility !== 'hidden' &&
    Number(style.opacity) > 0 && rect.width > 0 && rect.height > 0;
};
const operable = element => element instanceof HTMLElement && !element.hidden &&
  !element.inert && element.getAttribute('aria-hidden') !== 'true' && visible(element);
const identity = element => [
  element.dataset.spatialBraneId ?? '', element.dataset.spatialSessionId ?? '',
  element.dataset.spatialTurnId ?? '',
];
const root = document.querySelector(arguments[0]);
const reader = document.querySelector(arguments[1]);
const composer = document.querySelector(arguments[2]);
const mode = document.querySelector(arguments[3]);
const details = document.querySelector(arguments[4]);
const full = root?.classList.contains('spatial-enhancement--full') === true;
const readerTargets = [...document.querySelectorAll(arguments[6])];
const related = full ? [...document.querySelectorAll(arguments[5])] : readerTargets;
const buttons = full ? related : related.map(card => card.querySelector('.spatial-reader-semantic-card__open'));
const titleSelector = full ? 'span' : '.spatial-reader-semantic-card__title';
const summaries = related.map(item => item.querySelector(titleSelector)?.textContent?.trim() ?? '');
const displayed = el => el instanceof HTMLElement && !el.hidden &&
  !el.closest('[hidden], [aria-hidden=true]') && el.getBoundingClientRect().width > 0 &&
  el.getBoundingClientRect().height > 0;
return {
  rootPresent: root instanceof HTMLElement,
  projectionState: root?.dataset.semanticProjectionState ?? '',
  fullSpatial: root?.classList.contains('spatial-enhancement--full') === true,
  readerOperable: operable(reader),
  composerOperable: operable(composer) && visible(composer?.querySelector('textarea')) &&
    !composer?.querySelector('textarea')?.disabled,
  modePressed: mode?.getAttribute('aria-pressed') ?? '',
  modeDisabled: mode?.disabled === true,
  detailsHidden: details?.hidden === true,
  detailsVisible: visible(details),
  detailsOpen: details?.open === true,
  related: related.map(identity),
  readerTargets: readerTargets.map(identity),
  visibleReaderTargetCount: readerTargets.filter(displayed).length,
  allNativeButtons: buttons.every(item => item instanceof HTMLButtonElement),
  allRelatedVisible: buttons.every(displayed),
  allRelatedEnabled: buttons.every(item => item && !item.disabled && item.tabIndex >= 0 && !item.closest('[inert]')),
  allRelatedDisabled: buttons.every(item => item && (item.disabled || !!item.closest('[inert]'))),
  allRelatedNamed: related.every(item => {
    const name = (item.getAttribute('aria-label') ?? '').trim();
    return name.length > 0 && name.length <= 512;
  }),
  allRelatedSummariesBounded: summaries.every(value => value.length > 0 && value.length <= 280),
  semanticIdentityElementCount:
    root?.querySelectorAll('[data-spatial-brane-id]').length ?? -1,
};
"""

_FOCUS_VISIBLE_SCRIPT = r"""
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
"""

_LOSE_ACCELERATION_SCRIPT = r"""
let count = 0;
for (const canvas of document.querySelectorAll(arguments[0])) {
  const device = canvas.getContext('webgpu')?.getConfiguration?.()?.device;
  if (device) {
    device.destroy();
    count += 1;
    continue;
  }
  const context = canvas.getContext('webgl2') ?? canvas.getContext('webgl');
  const extension = context?.getExtension('WEBGL_lose_context');
  if (extension !== null && extension !== undefined) {
    extension.loseContext();
    count += 1;
  }
}
return count;
"""

_EXACT_TARGET_FOCUS_SCRIPT = r"""
const active = document.activeElement;
return active?.dataset.spatialId === arguments[0] &&
  active?.dataset.spatialTurnId === arguments[1];
"""

_EXACT_TARGET_HIGHLIGHT_SCRIPT = r"""
const scope = document.querySelectorAll(
  '.workspace-pane:not([hidden]) .agentic-session-message--semantic-target'
);
return scope.length === 1 && scope[0].dataset.spatialId === arguments[0] &&
  scope[0].dataset.spatialTurnId === arguments[1];
"""

SPATIAL_BROWSER_SCRIPTS = (
    *SPATIAL_OBSERVER_SCRIPTS,
    _DOM_SNAPSHOT_SCRIPT,
    _FOCUS_VISIBLE_SCRIPT,
    _LOSE_ACCELERATION_SCRIPT,
    _EXACT_TARGET_FOCUS_SCRIPT,
    _EXACT_TARGET_HIGHLIGHT_SCRIPT,
)


class SpatialSemanticsProbe:
    """Bounded real-DOM checks retaining no transcript or canonical identity."""

    def __init__(self, browser: BrowserPhase, *, first_stable_ordinary: bool = False) -> None:
        if browser.reduced_motion:
            raise WebShellAcceptanceError(
                "Spatial direct Safari coverage requires genuine ordinary motion"
            )
        self.browser = browser
        self._ordinary_pointer = first_stable_ordinary
        self.driver = browser.driver
        self._response_observer = SpatialResponseObserver(self.driver)

    def install_observer(self) -> None:
        self._response_observer.install()

    def configure_observer(self, mode: str) -> None:
        self._response_observer.configure(mode)

    def wait_projection(self, *, expected_state: str) -> SpatialTargetInventory | None:
        return self._response_observer.wait_projection(expected_state=expected_state)

    def wait_held_projection(self) -> None:
        self._response_observer.wait_held_projection()

    def release_held_projection(self) -> None:
        self._response_observer.release_held_projection()

    def require_no_retry(self, *, expected_count: int) -> str:
        return self._response_observer.require_no_retry(expected_count=expected_count)

    def wait_state(self, state: str) -> None:
        if state not in {"current", "refreshing", "degraded", "unavailable"}:
            raise WebShellAcceptanceError("Spatial expected state is invalid")
        self._wait(
            lambda: (
                self.driver.execute_script(
                    "return document.querySelector(arguments[0])?.dataset.semanticProjectionState;",
                    arguments=(_ROOT,),
                )
                == state
            ),
            label=f"{state} projection state",
        )

    def require_no_fabrication(self, *, projection_state: str) -> str:
        self.wait_state(projection_state)
        observed = self._dom_snapshot()
        if (
            observed.get("projectionState") != projection_state
            or observed.get("fullSpatial") is not False
            or observed.get("readerOperable") is not True
            or observed.get("composerOperable") is not True
            or observed.get("related") != []
            or observed.get("readerTargets") != []
            or observed.get("semanticIdentityElementCount") != 0
        ):
            raise WebShellAcceptanceError("Spatial unavailable projection fabricated targets")
        return sha256_digest(
            canonical_json_bytes(
                {
                    "projection_state": projection_state,
                    "semantic_target_count": 0,
                    "linear_operable": True,
                }
            )
        )

    def require_current_linear(self, inventory: SpatialTargetInventory) -> dict[str, object]:
        if len(inventory.identities) < _MIN_COMPLETE_TARGETS:
            raise WebShellAcceptanceError(
                "Spatial fixture did not exceed the reader-decoration bound"
            )
        self.wait_state("current")
        observed = self._require_inventory(
            inventory,
            state="current",
            full=False,
            navigation_enabled=True,
        )
        targets = self.driver.find_css_all(_READER_OPEN)
        if not targets:
            raise WebShellAcceptanceError("Spatial Related target is unavailable")
        if not self._ordinary_pointer:
            self._focus_by_keyboard(targets[0])
            focus = self._mapping(
                self.driver.execute_script(
                    _FOCUS_VISIBLE_SCRIPT,
                    arguments=(_READER_OPEN,),
                ),
                label="Related focus",
            )
            if focus != {
                "relatedFocused": True,
                "focusVisible": True,
                "indicatorVisible": True,
            }:
                raise WebShellAcceptanceError("Spatial Related focus indicator is unavailable")
        return {
            "ordinary_target_count": len(inventory.identities),
            "ordinary_target_inventory_sha256": inventory.sha256,
            "default_linear_parity_sha256": sha256_digest(
                canonical_json_bytes(
                    {
                        "inventory_sha256": inventory.sha256,
                        "target_count": len(inventory.identities),
                        "visible_reader_decoration_count": observed["visibleReaderTargetCount"],
                        **({} if self._ordinary_pointer else {"focus_visible": True}),
                    }
                )
            ),
        }

    def require_current_inventory(self, inventory: SpatialTargetInventory) -> None:
        """Require a recovered current projection before exact target navigation."""

        self.wait_state("current")
        self._require_inventory(
            inventory,
            state="current",
            full=False,
            navigation_enabled=True,
        )

    def require_full_exit_and_acceleration_loss(
        self,
        inventory: SpatialTargetInventory,
    ) -> dict[str, str | int]:
        mode = self._available_mode()
        self._activate(mode)
        self._wait(
            lambda: self.driver.element_attribute(mode, "aria-pressed") == "true",
            label="full Spatial entry",
        )
        full = self._require_inventory(
            inventory,
            state="current",
            full=True,
            navigation_enabled=True,
        )
        if full.get("readerOperable") is not False or full.get("composerOperable") is not False:
            raise WebShellAcceptanceError("Full Spatial did not suspend the linear surface")
        if self._ordinary_pointer:
            self.driver.click(mode)
        else:
            self.driver.press_key(WebDriverKey.ESCAPE)
        self._wait(
            lambda: self.driver.element_attribute(mode, "aria-pressed") == "false",
            label="bounded Spatial exit",
        )
        restored = self._require_inventory(
            inventory,
            state="current",
            full=False,
            navigation_enabled=True,
        )
        if (
            restored.get("readerOperable") is not True
            or restored.get("composerOperable") is not True
            or (not self._ordinary_pointer and self.driver.active_element() != mode)
        ):
            raise WebShellAcceptanceError(
                "Spatial exit did not restore its required native controls"
            )

        self._activate(mode)
        self._wait(
            lambda: self.driver.element_attribute(mode, "aria-pressed") == "true",
            label="acceleration-loss setup",
        )
        lost = self.driver.execute_script(
            _LOSE_ACCELERATION_SCRIPT,
            arguments=(f"{_ROOT} canvas.spatial-three-canvas",),
        )
        if type(lost) is not int or lost < 1:
            raise WebShellAcceptanceError(
                "Spatial real renderer acceleration loss could not be induced"
            )
        self._wait(
            lambda: self._acceleration_fallback_complete(),
            label="acceleration-loss linear fallback",
        )
        fallback = self._require_inventory(
            inventory,
            state="current",
            full=False,
            navigation_enabled=True,
        )
        if (
            fallback.get("readerOperable") is not True
            or fallback.get("composerOperable") is not True
        ):
            raise WebShellAcceptanceError("Acceleration loss did not restore linear operation")
        return {
            "full_spatial_parity_sha256": sha256_digest(
                canonical_json_bytes({"inventory_sha256": inventory.sha256, "full_spatial": True})
            ),
            "bounded_exit_restoration_sha256": sha256_digest(
                canonical_json_bytes(
                    {
                        "inventory_sha256": inventory.sha256,
                        "reader_operable": True,
                        "composer_operable": True,
                        **({} if self._ordinary_pointer else {"focus_restored": True}),
                    }
                )
            ),
            "real_acceleration_loss_count": lost,
            "acceleration_loss_fallback_sha256": sha256_digest(
                canonical_json_bytes(
                    {
                        "inventory_sha256": inventory.sha256,
                        "lost_context_count": lost,
                        "linear_operable": True,
                    }
                )
            ),
        }

    def require_stale_inventory(
        self,
        inventory: SpatialTargetInventory,
        *,
        state: str,
    ) -> str:
        if state not in {"refreshing", "degraded"}:
            raise WebShellAcceptanceError("Spatial stale state is invalid")
        observed: dict[str, object] = {}

        def saw_stale_state() -> bool:
            nonlocal observed
            observed = self._dom_snapshot()
            return observed.get("projectionState") == state

        # A later browser command can see the next frame after the stale view has gone.
        self._wait(saw_stale_state, label=f"{state} projection state")
        self._validate_inventory(
            inventory, observed, state=state, full=False, navigation_enabled=False
        )
        if (
            observed.get("readerOperable") is not True
            or observed.get("composerOperable") is not True
        ):
            raise WebShellAcceptanceError("Spatial stale state disabled the linear surface")
        return sha256_digest(
            canonical_json_bytes(
                {
                    "state": state,
                    "inventory_sha256": inventory.sha256,
                    "navigation_enabled": False,
                }
            )
        )

    def navigate_exact_target(self, inventory: SpatialTargetInventory) -> str:
        self._reveal_reader(inventory)
        cards = self.driver.find_css_all(f"{_READER_TARGET}:not([hidden])")
        targets = self.driver.find_css_all(_READER_OPEN)
        if len(cards) != len(targets) or len(targets) != len(inventory.identities):
            raise WebShellAcceptanceError("Spatial navigation inventory changed")
        target = targets[0]
        message_id, session_id, turn_id = inventory.identities[0]
        if (
            self.driver.element_attribute(cards[0], "data-spatial-brane-id") != message_id
            or self.driver.element_attribute(cards[0], "data-spatial-session-id") != session_id
            or self.driver.element_attribute(cards[0], "data-spatial-turn-id") != turn_id
        ):
            raise WebShellAcceptanceError("Spatial navigation target changed")
        self._activate(target)

        def reached() -> bool:
            parsed = urlsplit(self.driver.current_url())
            try:
                selected = parse_qs(parsed.query, strict_parsing=True).get("session")
            except ValueError:
                return False
            return (
                selected == [session_id]
                and self.driver.execute_script(
                    _EXACT_TARGET_HIGHLIGHT_SCRIPT
                    if self._ordinary_pointer
                    else _EXACT_TARGET_FOCUS_SCRIPT,
                    arguments=(message_id, turn_id),
                )
                is True
            )

        self._wait(reached, label="exact Spatial target navigation")
        return sha256_digest(
            canonical_json_bytes(
                {
                    "message_id_sha256": sha256_digest(message_id.encode("utf-8")),
                    "session_id_sha256": sha256_digest(session_id.encode("utf-8")),
                    "turn_id_sha256": sha256_digest(turn_id.encode("utf-8")),
                    (
                        "exact_target_highlighted"
                        if self._ordinary_pointer
                        else "exact_target_focused"
                    ): True,
                }
            )
        )

    def observe_provider_loss(self, initially_selected: str) -> None:
        self._response_observer.observe_provider_loss(initially_selected)

    def provider_unavailable_after_restart(self, selected_session: str) -> tuple[str, int]:
        count = self._response_observer.require_provider_unavailable(selected_session)
        no_fabrication = self.require_no_fabrication(projection_state="unavailable")
        return no_fabrication, count

    def _require_inventory(
        self,
        inventory: SpatialTargetInventory,
        *,
        state: str,
        full: bool,
        navigation_enabled: bool,
    ) -> dict[str, object]:
        if full:
            self._open_related()
        elif navigation_enabled:
            self._reveal_reader(inventory)
        observed = self._dom_snapshot()
        self._validate_inventory(
            inventory, observed, state=state, full=full, navigation_enabled=navigation_enabled
        )
        return observed

    @staticmethod
    def _validate_inventory(
        inventory: SpatialTargetInventory,
        observed: dict[str, object],
        *,
        state: str,
        full: bool,
        navigation_enabled: bool,
    ) -> None:
        related = identity_inventory(observed.get("related"))
        reader = identity_inventory(observed.get("readerTargets"))
        visible_count = observed.get("visibleReaderTargetCount")
        if (
            observed.get("rootPresent") is not True
            or observed.get("projectionState") != state
            or observed.get("fullSpatial") is not full
            or related != inventory.identities
            or not is_ordered_identity_subset(reader, inventory.identities)
            or (
                full
                and (
                    observed.get("detailsHidden") is not False
                    or observed.get("detailsVisible") is not True
                    or observed.get("detailsOpen") is not True
                )
            )
            or observed.get("allNativeButtons") is not True
            or observed.get("allRelatedVisible") is not True
            or observed.get("allRelatedEnabled" if navigation_enabled else "allRelatedDisabled")
            is not True
            or observed.get("allRelatedNamed") is not True
            or observed.get("allRelatedSummariesBounded") is not True
            or type(visible_count) is not int
            or not 0 <= visible_count <= len(reader)
        ):
            raise WebShellAcceptanceError(
                "Spatial Related targets differ from the complete validated inventory"
            )

    def _reveal_reader(self, inventory: SpatialTargetInventory) -> None:
        slider = self._wait_value(lambda: self._optional(_SLIDER), label="reader relevance filter")
        if self.driver.element_attribute(slider, "aria-valuenow") != "-1":
            self.driver.click(slider)
            self.driver.press_key(WebDriverKey.HOME)
            self._wait(
                lambda: self.driver.element_attribute(slider, "aria-valuenow") == "-1",
                label="complete reader relevance range",
            )
        expected = len(inventory.identities)
        for _ in range(expected):

            def next_step() -> object:
                view = self._dom_snapshot()
                if view.get("visibleReaderTargetCount") == expected:
                    return True
                return self._optional(_MORE)

            action = self._wait_value(next_step, label="loaded reader targets")
            if action is True:
                return
            self.driver.click(action)
        self._wait(
            lambda: self._dom_snapshot().get("visibleReaderTargetCount") == expected,
            label="complete visible reader targets",
        )

    def _open_related(self) -> None:
        summary = self._wait_value(
            lambda: self._optional(_RELATED_SUMMARY),
            label="Related summary",
        )
        opened = self.driver.execute_script(
            "return document.querySelector(arguments[0])?.open === true;",
            arguments=(_RELATED,),
        )
        if opened is not True:
            self._activate(summary)
        elif not self._ordinary_pointer:
            self._focus_by_keyboard(summary)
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

    def _activate(self, element: WebDriverElement) -> None:
        if self._ordinary_pointer:
            self.driver.click(element)
        else:
            self._focus_by_keyboard(element)
            self.driver.press_key(WebDriverKey.ENTER)

    def _available_mode(self) -> WebDriverElement:
        mode = self._wait_value(lambda: self._optional(_MODE), label="Spatial mode")
        self._wait(
            lambda: (
                self.driver.element_property(mode, "disabled") is False
                and self.driver.element_attribute(mode, "aria-pressed") == "false"
            ),
            label="available Spatial mode",
        )
        return mode

    def _focus_by_keyboard(self, target: WebDriverElement) -> None:
        for _step in range(_MAX_KEYBOARD_STEPS):
            if self.driver.active_element() == target:
                return
            self.driver.press_key(WebDriverKey.TAB)
        raise WebShellAcceptanceError("Spatial keyboard target was unreachable")

    def _acceleration_fallback_complete(self) -> bool:
        observed = self._dom_snapshot()
        return (
            observed.get("fullSpatial") is False
            and observed.get("modePressed") == "false"
            and observed.get("modeDisabled") is True
            and observed.get("readerOperable") is True
            and observed.get("composerOperable") is True
        )

    def _dom_snapshot(self) -> dict[str, object]:
        return self._mapping(
            self.driver.execute_script(
                _DOM_SNAPSHOT_SCRIPT,
                arguments=(
                    _ROOT,
                    _READER,
                    _COMPOSER,
                    _MODE,
                    _RELATED,
                    _RELATED_BUTTON,
                    _READER_TARGET,
                ),
            ),
            label="Spatial DOM",
        )

    def _optional(self, selector: str) -> WebDriverElement | None:
        try:
            return self.driver.find_css(selector)
        except WebDriverProtocolError as exc:
            if exc.error_code == "no such element":
                return None
            raise WebShellAcceptanceError("Spatial DOM query failed") from exc

    def _wait(self, predicate: Callable[[], bool], *, label: str) -> None:
        deadline = time.monotonic() + _WAIT_SECONDS
        while True:
            if predicate():
                return
            if time.monotonic() >= deadline:
                raise WebShellAcceptanceError(f"Spatial {label} timed out")
            time.sleep(_POLL_SECONDS)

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
            raise WebShellAcceptanceError(f"{label} observation is invalid")
        return value


__all__ = (
    "SPATIAL_BROWSER_SCRIPTS",
    "SpatialSemanticsProbe",
    "SpatialTargetInventory",
)
