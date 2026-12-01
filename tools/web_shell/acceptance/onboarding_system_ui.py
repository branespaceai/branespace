"""Typed product-UI driver used only by the Onboarding and System rows."""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from tools.web_shell.acceptance.onboarding_system_fixture import ControlledRegistry
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import (
    BrowserPhase,
    require_scrubbed_url,
)
from tools.web_shell.runtime_harness.runtime import TrustedLaunch
from tools.web_shell.runtime_harness.runtime_setup import locked_ollama_selection
from tools.web_shell_browser_support.web_shell_browser import (
    WebDriverElement,
    WebDriverProtocolError,
)

UI_WAIT_SECONDS = 18.0
_POLL_SECONDS = 0.05
_PLUGIN_ID = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_REVISION = re.compile(r"(?:rev_[0-9a-f]{32}|[A-Za-z0-9._:-]{1,255})")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SYSTEM_SETTINGS_MENU = ".system-menu__content[role='menu'][aria-label='Settings'][data-expanded]"
_SYSTEM_OPTIONS = ".system-menu__content[role='menu'][aria-label='System options'][data-expanded]"
_SYSTEM_DIALOG = ".system-modal[role='dialog'][data-expanded]"
_WIZARD = '.onboarding[role="dialog"][data-expanded]'
_CLOSE_CONFIRMATION = '.onboarding__close-confirmation[role="alertdialog"][data-expanded]'
_REGISTRY_PANEL = ".registry-manager--onboarding"

_VISIBLE_ELEMENT_SCRIPT = "".join(
    (
        "const matches=Array.from(document.querySelectorAll(arguments[0]));",
        "return matches.find(item=>!item.hidden&&!item.closest('[hidden]')",
        "&&getComputedStyle(item).display!=='none'",
        "&&getComputedStyle(item).visibility!=='hidden')??null;",
    )
)
_POINTER_CENTER_SCRIPT = "".join(
    (
        "const el=arguments[0],r=el.getClientRects()[0];",
        "if(!r||!el.isConnected||el.closest('[inert]')||getComputedStyle(el).pointerEvents==='none')"
        "return false;",
        "const left=Math.max(0,r.left),right=Math.min(innerWidth,r.right),",
        "top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom);",
        "if(left>=right||top>=bottom)return false;",
        "const hit=document.elementFromPoint(Math.floor((left+right)/2),Math.floor((top+bottom)/2));",
        "return hit!==null&&el.contains(hit);",
    )
)
_TEXT_BUTTON_SCRIPT = "".join(
    (
        "const root=document.querySelector(arguments[0]);if(!root)return null;",
        "const normalize=value=>(value??'').replace(/\\s+/gu,' ').trim();",
        "return Array.from(root.querySelectorAll('button')).find(item=>",
        "!item.disabled&&!item.hidden&&!item.closest('[hidden]')",
        "&&normalize(item.textContent)===arguments[1])??null;",
    )
)
_TEXT_PREFIX_BUTTON_SCRIPT = "".join(
    (
        "const root=document.querySelector(arguments[0]);if(!root)return null;",
        "const normalize=value=>(value??'').replace(/\\s+/gu,' ').trim();",
        "return Array.from(root.querySelectorAll('button')).find(item=>",
        "!item.disabled&&!item.hidden&&!item.closest('[hidden]')",
        "&&normalize(item.textContent).startsWith(arguments[1]))??null;",
    )
)
_SET_VALUE_SCRIPT = "".join(
    (
        "const item=arguments[0],value=arguments[1];",
        "if(!(item instanceof HTMLInputElement||item instanceof HTMLTextAreaElement))return false;",
        "const prototype=item instanceof HTMLTextAreaElement",
        "?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;",
        "const setter=Object.getOwnPropertyDescriptor(prototype,'value')?.set;",
        "if(!setter)return false;setter.call(item,value);",
        "item.dispatchEvent(new InputEvent('input',{bubbles:true,data:value}));",
        "return item.value===value;",
    )
)
_SET_SELECT_SCRIPT = "".join(
    (
        "const item=arguments[0],value=arguments[1];",
        "if(!(item instanceof HTMLSelectElement)||",
        "!Array.from(item.options).some(option=>option.value===value))return false;",
        "item.value=value;item.dispatchEvent(new Event('change',{bubbles:true}));",
        "return item.value===value;",
    )
)
_SECRET_ABSENT_SCRIPT = "".join(
    (
        "const marker=arguments[0];",
        "const values=[document.documentElement.textContent??'',document.cookie,",
        "...Array.from(document.querySelectorAll('input,textarea'),item=>item.value),",
        "...Object.keys(localStorage),...Object.values(localStorage),",
        "...Object.keys(sessionStorage),...Object.values(sessionStorage),",
        "...performance.getEntriesByType('resource').map(item=>item.name)];",
        "return values.every(value=>typeof value==='string'&&!value.includes(marker));",
    )
)
_FETCH_OBSERVER_SCRIPT = "".join(
    (
        "const method=arguments[0],path=arguments[1],ambiguous=arguments[2],plugin=arguments[3];",
        "const previous=window.__branespaceAcceptanceFetch;",
        "const original=previous?.original??window.fetch.bind(window);",
        "const state={original,method,path,count:0,ambiguous,triggered:false};",
        "window.__branespaceAcceptanceFetch=state;",
        "window.fetch=async function(input,init){",
        "const request=input instanceof Request?input:null;",
        "const target=new URL(request?.url??String(input),location.href);",
        "const actual=String(init?.method??request?.method??'GET').toUpperCase();",
        "const matched=actual===state.method&&target.pathname===state.path;",
        "if(matched)state.count+=1;",
        "const response=await original(input,init);",
        "if(matched&&plugin&&target.origin===location.origin&&response.status===200){",
        "const result=await response.clone().json().catch(()=>null);",
        "const changed=result?.changed===true&&",
        "((path.endsWith('/enable')&&result.state==='enabled'&&result.enabled===true)||",
        "(path.endsWith('/disable')&&result.state==='disabled'&&result.enabled===false));",
        "const activated=path.endsWith('/activate')&&result?.activated===true&&",
        "result.already_activated===false&&result.event_appended===true&&result.failure_code===null;",
        "state.managedChange=result?.plugin_id===plugin&&",
        "result.runtime_reconciliation==='managed_reconnect'&&(changed||activated);}",
        "if(matched&&state.ambiguous&&!state.triggered){",
        "state.triggered=true;throw new TypeError('transport outcome is ambiguous');}",
        "return response;};return true;",
    )
)
_FETCH_COUNT_SCRIPT = "".join(
    (
        "const state=window.__branespaceAcceptanceFetch;",
        "if(!state||state.method!==arguments[0]||state.path!==arguments[1])return -1;",
        "return state.count;",
    )
)
_REGISTRY_FIELD_SCRIPT = "".join(
    (
        "const table=document.querySelector('.registry-subdialog table[aria-label=\"Registry source details\"]');",
        "if(!table)return null;for(const term of table.querySelectorAll('th[scope=row]')){",
        "if(term.textContent?.trim()===arguments[0])",
        "return term.parentElement?.querySelector('td')?.textContent?.trim()??null;}",
        "return null;",
    )
)
_DEFINITION_FIELD_SCRIPT = "".join(
    (
        "const root=document.querySelector(arguments[0]);if(!root)return null;",
        "for(const row of root.querySelectorAll('table[aria-label=\"Technical details\"] tr')){",
        "if(row.querySelector('th')?.textContent?.trim()===arguments[1])",
        "return row.querySelector('td')?.textContent?.trim()??null;}",
        "return null;",
    )
)
_VISIBLE_BUTTON_FRAGMENT_COUNT_SCRIPT = "".join(
    (
        "const root=document.querySelector(arguments[0]);if(!root)return -1;",
        "const fragment=arguments[1].toLocaleLowerCase();",
        "return Array.from(root.querySelectorAll('button')).filter(item=>",
        "!item.hidden&&!item.closest('[hidden]')",
        "&&(item.textContent??'').toLocaleLowerCase().includes(fragment)).length;",
    )
)


@dataclass(frozen=True, slots=True)
class OnboardingSelection:
    inference_model_present: bool
    embedding_model_present: bool
    unsupported_embedding_provider_blocked: bool


@dataclass(frozen=True, slots=True)
class LifecycleMetrics:
    discovered: int
    installed: int
    activated: int
    runtime_loaded: int


class ProductUi:
    """One genuine installed-product projection controlled through W3C Safari."""

    def __init__(self, browser: BrowserPhase) -> None:
        self.browser = browser
        self.driver = browser.driver

    def __repr__(self) -> str:
        return "ProductUi(browser=<private>)"

    def open(self, launch: TrustedLaunch) -> None:
        self.browser.preflight_origin(launch.origin)
        self.driver.navigate(launch.url())
        self.wait_element("[data-shell-surface-host]")
        require_scrubbed_url(self.browser, origin=launch.origin, path="/")

    def finish_session(self) -> Mapping[str, object]:
        self.browser.require_storage_postcondition(record_required=True)
        self.browser.clear_origin_storage()
        return self.browser.evidence()

    def wait_element(self, selector: str) -> WebDriverElement:
        return self._wait(
            lambda: self._visible_element(selector),
            label="installed product element",
        )

    def element(self, selector: str) -> WebDriverElement:
        found = self._visible_element(selector)
        if found is None:
            raise WebShellAcceptanceError("installed product element was unavailable")
        return found

    def click(self, selector: str) -> None:
        element = self._wait(
            lambda: self._enabled_element(selector),
            label="installed product control",
        )
        self.driver.click(element)

    def click_when_unobscured(self, selector: str) -> None:
        def pointer_target() -> WebDriverElement | None:
            element = self._enabled_element(selector)
            if element is None:
                return None
            reached = self.driver.execute_script(_POINTER_CENTER_SCRIPT, arguments=(element,))
            return element if reached is True else None

        element = self._wait(pointer_target, label="unobscured installed product control")
        self.driver.click(element)

    def wait_control(
        self,
        selector: str,
        *,
        text: str | None = None,
        matches: Callable[[WebDriverElement], bool] | None = None,
    ) -> WebDriverElement:
        def enabled() -> WebDriverElement | None:
            items = [
                item
                for item in self.driver.find_css_all(selector)
                if (text is None or self.driver.element_text(item).strip() == text)
                and (matches is None or matches(item))
            ]
            if len(items) > 1:
                raise WebShellAcceptanceError("Shell UI control was ambiguous")
            if not items:
                return None
            item = items[0]
            if (
                self.driver.element_property(item, "hidden") is True
                or self.driver.element_property(item, "disabled") is True
                or self.driver.element_attribute(item, "aria-disabled") == "true"
            ):
                return None
            return item

        return self._wait(enabled, label="Shell UI control")

    def open_settings_menu(self) -> None:
        self.driver.click(self.wait_control("button[aria-label='Open System menu']"))
        self.driver.click(
            self.wait_control(f"{_SYSTEM_OPTIONS} [role='menuitem']", text="Settings")
        )

    def click_text(self, label: str, *, root: str = "body") -> None:
        button = self._wait(
            lambda: self._text_button(root, label),
            label="installed product action",
        )
        self.driver.click(button)

    def click_text_prefix(self, label: str, *, root: str = "body") -> None:
        button = self._wait(
            lambda: self._text_prefix_button(root, label),
            label="installed product action",
        )
        self.driver.click(button)

    def set_value(self, selector: str, value: str) -> None:
        if type(value) is not str or len(value.encode("utf-8")) > 65_536:
            raise WebShellAcceptanceError("installed product input was invalid")
        element = self.wait_element(selector)
        changed = self.driver.execute_script(
            _SET_VALUE_SCRIPT,
            arguments=(element, value),
        )
        if changed is not True or self.value(selector) != value:
            raise WebShellAcceptanceError("installed product input did not update")

    def set_select(self, selector: str, value: str) -> None:
        element = self.wait_element(selector)
        changed = self.driver.execute_script(
            _SET_SELECT_SCRIPT,
            arguments=(element, value),
        )
        if changed is not True:
            raise WebShellAcceptanceError("installed product selection did not update")

    def value(self, selector: str) -> str:
        value = self.driver.element_property(self.wait_element(selector), "value")
        if type(value) is not str:
            raise WebShellAcceptanceError("installed product value was invalid")
        return value

    def text(self, selector: str) -> str:
        value = self.driver.element_text(self.wait_element(selector))
        if type(value) is not str:
            raise WebShellAcceptanceError("installed product text was invalid")
        return value

    def count(self, selector: str) -> int:
        value = len(self.driver.find_css_all(selector))
        if value < 0:
            raise WebShellAcceptanceError("installed product count was invalid")
        return value

    def wait_count_at_least(self, selector: str, minimum: int) -> int:
        if type(minimum) is not int or minimum < 0:
            raise WebShellAcceptanceError("installed product count bound was invalid")
        return self._wait(
            lambda: value if (value := self.count(selector)) >= minimum else None,
            label="installed product count",
        )

    def wait_text(self, selector: str, expected: str) -> str:
        return self._wait(
            lambda: value if expected in (value := self._optional_text(selector)) else None,
            label="installed product projection",
        )

    def wait_value(self, selector: str) -> str:
        return self._wait(
            lambda: value if (value := self._optional_value(selector)) else None,
            label="installed product selection",
        )

    def wait_hidden(self, selector: str) -> None:
        self._wait(
            lambda: True if self._visible_element(selector) is None else None,
            label="installed product dialog closure",
        )

    def wait_attribute(
        self,
        selector: str,
        name: str,
        accepted: frozenset[str],
    ) -> str:
        return self._wait(
            lambda: (
                value if (value := self._optional_attribute(selector, name)) in accepted else None
            ),
            label="installed product state",
        )

    def require_disabled(self, selector: str, *, disabled: bool) -> bool:
        value = self.driver.element_property(self.wait_element(selector), "disabled")
        if value is not disabled:
            raise WebShellAcceptanceError("installed product provider admission changed")
        return value is True

    def configure_fetch_observer(
        self,
        *,
        method: str,
        path: str,
        ambiguous_after_response: bool,
        managed_plugin_id: str | None = None,
    ) -> None:
        if (
            method not in {"GET", "POST", "PUT", "DELETE"}
            or not path.startswith("/api/")
            or "?" in path
            or "#" in path
            or (
                managed_plugin_id is not None
                and (
                    method != "POST"
                    or ambiguous_after_response
                    or path
                    not in {
                        f"/api/v1/plugins/{managed_plugin_id}/enable",
                        f"/api/v1/plugins/{managed_plugin_id}/disable",
                        f"/api/v1/plugins/{managed_plugin_id}/activate",
                    }
                )
            )
        ):
            raise WebShellAcceptanceError("installed product request observer was invalid")
        installed = self.driver.execute_script(
            _FETCH_OBSERVER_SCRIPT,
            arguments=(method, path, ambiguous_after_response, managed_plugin_id),
        )
        if installed is not True:
            raise WebShellAcceptanceError("installed product request observer failed")

    def require_managed_plugin_change(self, path: str) -> None:
        script = (
            "const s=window.__branespaceAcceptanceFetch;"
            "return s?.method==='POST'&&s.path===arguments[0]&&s.count===1&&s.managedChange===true;"
        )
        self._wait(
            lambda: True if self.driver.execute_script(script, arguments=(path,)) is True else None,
            label="managed plugin lifecycle response",
        )

    def request_count(self, *, method: str, path: str) -> int:
        value = self.driver.execute_script(
            _FETCH_COUNT_SCRIPT,
            arguments=(method, path),
        )
        if type(value) is not int or value < 0:
            raise WebShellAcceptanceError("installed product request count was invalid")
        return value

    def require_secret_absent(self, marker: str) -> None:
        if type(marker) is not str or not 16 <= len(marker) <= 256:
            raise WebShellAcceptanceError("secret marker was invalid")
        result = self.driver.execute_script(_SECRET_ABSENT_SCRIPT, arguments=(marker,))
        if result is not True:
            raise WebShellAcceptanceError("onboarding secret remained in the browser view")

    def registry_field(self, label: str) -> str:
        value = self.driver.execute_script(_REGISTRY_FIELD_SCRIPT, arguments=(label,))
        if type(value) is not str or not value:
            raise WebShellAcceptanceError("registry source field was unavailable")
        return value

    def definition_field(self, root: str, label: str) -> str:
        value = self._wait(
            lambda: self._optional_definition_field(root, label),
            label="installed product definition field",
        )
        if type(value) is not str or not value:
            raise WebShellAcceptanceError("installed product definition field was unavailable")
        return value

    def wait_definition_field(self, root: str, label: str, expected: str) -> str:
        return self._wait(
            lambda: (
                value
                if (value := self._optional_definition_field(root, label)) == expected
                else None
            ),
            label="installed product definition field",
        )

    def registry_source_id(self) -> str:
        rows = self.driver.find_css_all(".registry-inventory tbody tr")
        values = tuple(
            self.driver.element_attribute(row, "data-registry-source-id") for row in rows
        )
        if (
            len(values) != 1
            or type(values[0]) is not str
            or re.fullmatch(r"registry_source_[0-9a-f]{32}", values[0]) is None
        ):
            raise WebShellAcceptanceError("registry source identity was unavailable")
        return values[0]

    def visible_button_fragment_count(self, root: str, fragment: str) -> int:
        value = self.driver.execute_script(
            _VISIBLE_BUTTON_FRAGMENT_COUNT_SCRIPT,
            arguments=(root, fragment),
        )
        if type(value) is not int or value < 0:
            raise WebShellAcceptanceError("installed product action count was invalid")
        return value

    def open_plugin(self, plugin_id: str) -> None:
        if _PLUGIN_ID.fullmatch(plugin_id) is None:
            raise WebShellAcceptanceError("plugin identity was invalid")
        element = self.wait_control(f'#plugin-catalog-results button[data-plugin-id="{plugin_id}"]')
        label = self.driver.element_attribute(element, "aria-label")
        if not isinstance(label, str) or not label.startswith("Open details for "):
            raise WebShellAcceptanceError("plugin lifecycle card identity was unavailable")
        self.driver.click(element)
        self.wait_control(
            ".plugin-detail-dialog[data-expanded] .br-dialog-window__title",
            text=label.removeprefix("Open details for "),
        )

    def registry_revision(self) -> str:
        value = self.registry_field("Revision")
        if _REVISION.fullmatch(value) is None:
            raise WebShellAcceptanceError("registry revision was invalid")
        return value

    def require_identity_digest(self, selector: str) -> None:
        if _DIGEST.search(self.text(selector)) is None:
            raise WebShellAcceptanceError("registry identity digest was unavailable")

    def lifecycle_metrics(self) -> LifecycleMetrics:
        matches: list[tuple[str, int]] = []
        for element in self.driver.find_css_all("#system-panel-overview .system-overview-stat"):
            label = self.driver.element_attribute(element, "aria-label")
            match = re.fullmatch(r"(Discovered|Installed|Activated|Running): (\d+)", label or "")
            if match is not None:
                matches.append((match.group(1), int(match.group(2))))
        values = dict(matches)
        expected = {"Discovered", "Installed", "Activated", "Running"}
        if (
            len(matches) != len(expected)
            or set(values) != expected
            or any(value < 1 for value in values.values())
        ):
            raise WebShellAcceptanceError("System lifecycle metrics were incomplete")
        return LifecycleMetrics(
            discovered=values["Discovered"],
            installed=values["Installed"],
            activated=values["Activated"],
            runtime_loaded=values["Running"],
        )

    def _visible_element(self, selector: str) -> WebDriverElement | None:
        try:
            value = self.driver.execute_script(
                _VISIBLE_ELEMENT_SCRIPT,
                arguments=(selector,),
            )
        except WebDriverProtocolError as exc:
            raise WebShellAcceptanceError("installed product selector failed") from exc
        if value is None:
            return None
        if not isinstance(value, WebDriverElement):
            raise WebShellAcceptanceError("installed product element result was invalid")
        return value

    def _text_button(self, root: str, label: str) -> WebDriverElement | None:
        value = self.driver.execute_script(
            _TEXT_BUTTON_SCRIPT,
            arguments=(root, label),
        )
        if value is None:
            return None
        if not isinstance(value, WebDriverElement):
            raise WebShellAcceptanceError("installed product action result was invalid")
        return value

    def _text_prefix_button(self, root: str, label: str) -> WebDriverElement | None:
        value = self.driver.execute_script(
            _TEXT_PREFIX_BUTTON_SCRIPT,
            arguments=(root, label),
        )
        if value is None:
            return None
        if not isinstance(value, WebDriverElement):
            raise WebShellAcceptanceError("installed product action result was invalid")
        return value

    def _optional_definition_field(self, root: str, label: str) -> str | None:
        value = self.driver.execute_script(
            _DEFINITION_FIELD_SCRIPT,
            arguments=(root, label),
        )
        if value is None:
            return None
        if type(value) is not str or not value:
            raise WebShellAcceptanceError("installed product definition field was invalid")
        return value

    def _optional_text(self, selector: str) -> str:
        element = self._visible_element(selector)
        return "" if element is None else self.driver.element_text(element)

    def _optional_value(self, selector: str) -> str:
        element = self._visible_element(selector)
        if element is None:
            return ""
        value = self.driver.element_property(element, "value")
        if type(value) is not str:
            raise WebShellAcceptanceError("installed product value was invalid")
        return value

    def _enabled_element(self, selector: str) -> WebDriverElement | None:
        element = self._visible_element(selector)
        if element is None:
            return None
        return None if self.driver.element_property(element, "disabled") is True else element

    def _optional_attribute(self, selector: str, name: str) -> str | None:
        element = self._visible_element(selector)
        return None if element is None else self.driver.element_attribute(element, name)

    @staticmethod
    def _wait(factory, *, label: str):
        deadline = time.monotonic() + UI_WAIT_SECONDS
        while True:
            try:
                value = factory()
            except WebDriverProtocolError as exc:
                if exc.error_code not in {"no such element", "stale element reference"}:
                    raise WebShellAcceptanceError(f"{label} failed") from exc
                value = None
            if value is not None:
                return value
            if time.monotonic() >= deadline:
                raise WebShellAcceptanceError(f"{label} timed out")
            time.sleep(_POLL_SECONDS)


def open_system(ui: ProductUi, *, menu_item: str = "All settings") -> None:
    ui.open_settings_menu()
    ui.driver.click(ui.wait_control(f"{SYSTEM_SETTINGS_MENU} [role='menuitem']", text=menu_item))
    ui.wait_control(f"{_SYSTEM_DIALOG} .br-dialog-window__title", text="Branespace Settings")
    ui.wait_element(f"{_SYSTEM_DIALOG} .system-surface")


def close_system(ui: ProductUi) -> None:
    ui.driver.click(ui.wait_control(f"{_SYSTEM_DIALOG} button[aria-label='Close system settings']"))
    ui.wait_hidden(_SYSTEM_DIALOG)


def open_onboarding(ui: ProductUi) -> None:
    ui.open_settings_menu()
    ui.driver.click(
        ui.wait_control(f"{SYSTEM_SETTINGS_MENU} [role='menuitem']", text="Onboarding Wizard")
    )
    ui.wait_element(".onboarding[role='dialog'][data-expanded]")


def _close_wizard(ui: ProductUi) -> None:
    ui.click(f'{_WIZARD} button[aria-label="Close"]')
    ui.click_text("Close setup", root=_CLOSE_CONFIRMATION)
    ui.wait_hidden(_WIZARD)


def _continue_locally(ui: ProductUi, registry: ControlledRegistry) -> None:
    ui.wait_element(_WIZARD)
    ui.click_text("Continue with local plugin sources only", root=_REGISTRY_PANEL)
    ui.wait_text(_REGISTRY_PANEL, "does not contact a registry")
    registry.require_counts(discovery=0, catalog=0)
    ui.click_text("Next: Inference", root=_WIZARD)
    ui.wait_element("#onboarding-step-inference")


def exercise_registry_probe(ui: ProductUi, registry: ControlledRegistry) -> None:
    """Prove mount is local and one explicit probe reaches only controlled Core I/O."""

    ui.wait_element(f"{_WIZARD} {_REGISTRY_PANEL}")
    registry.require_counts(discovery=0, catalog=0)
    ui.click('input[name="registry-kind-onboarding"][value="custom"]')
    ui.set_value(f'{_REGISTRY_PANEL} input[type="url"]', registry.origin)
    ui.click(f'{_REGISTRY_PANEL} .registry-custom-fields input[type="checkbox"]')
    registry.require_counts(discovery=0, catalog=0)
    ui.click_text("Next: Inference", root=_WIZARD)
    proof = ui.wait_text(".registry-proof", registry.registry_id)
    if "Anonymous catalog" not in proof or "yes" not in proof:
        raise WebShellAcceptanceError("registry anonymous identity proof was incomplete")
    ui.require_identity_digest(".registry-proof")
    ui.wait_text(f"{_WIZARD} .onboarding__footer", "Confirm registry & continue")
    registry.require_counts(discovery=1, catalog=0)
    _close_wizard(ui)


def _provider_input(role: str, provider: str) -> str:
    return f'input[name="{role}-providers"][value="{provider}"]'


def _set_provider(ui: ProductUi, role: str, provider: str, *, checked: bool) -> None:
    choice = _provider_input(role, provider)
    selector = f"{_WIZARD} {choice}"
    current = ui.driver.element_property(ui.wait_element(selector), "checked")
    if type(current) is not bool:
        raise WebShellAcceptanceError("onboarding provider state was unavailable")
    if current != checked:
        ui.click(f"{_WIZARD} tbody:has({choice}) .br-checkbox__control")
    if ui.driver.element_property(ui.wait_element(selector), "checked") is not checked:
        raise WebShellAcceptanceError("onboarding provider selection did not update")


def _local_model(ui: ProductUi, role: str, expected: str) -> None:
    _set_provider(ui, role, "ollama", checked=True)
    if role == "inference":
        _set_provider(ui, role, "openai", checked=False)
    if ui.count(f'{_WIZARD} input[name="{role}-providers"]:checked') != 1:
        raise WebShellAcceptanceError("onboarding had an additional selected provider")
    ui.wait_element(f'{_WIZARD} input[name="{role}-default"][value="ollama"]:checked')
    group = f'{_WIZARD} [role="group"][aria-label="Ollama {role} options"]'
    fetch = f'{group} button[aria-label="Fetch {role} models from Ollama"]'
    trigger = f'{group} button[aria-label="Show {role} models"]'
    field = f'{group} input[role="combobox"]'
    ui.click(fetch)
    ui.wait_attribute(fetch, "aria-busy", frozenset({"false"}))
    ui.click(trigger)
    enabled_option = '[role="option"]:not([aria-disabled="true"]):not([data-disabled])'
    option = ui.wait_control(
        f'{_WIZARD} [role="listbox"] {enabled_option}',
        matches=lambda item: ui.driver.element_attribute(item, "data-key") == expected,
    )
    selected = ui.driver.element_attribute(option, "aria-selected")
    if selected == "false":
        ui.driver.click(option)
    elif selected == "true":
        # Fetch can select the role's only available model. Clicking that option clears it.
        ui.click(trigger)
    else:
        raise WebShellAcceptanceError("onboarding model option selection was unavailable")
    ui.wait_attribute(field, "aria-expanded", frozenset({"false"}))
    if ui.wait_value(field) != expected:
        raise WebShellAcceptanceError("onboarding selected a different model")


def _review_defaults(ui: ProductUi, inference: str, embedding: str) -> None:
    table = f'{_WIZARD} table[aria-label="Default models"]'
    if ui.count(f"{table} tr") != 2:
        raise WebShellAcceptanceError("onboarding did not review both defaults")
    for index, (role, model) in enumerate((("inference", inference), ("embedding", embedding)), 1):
        row = f"{table} tbody tr:nth-child({index})"
        if (
            ui.text(f"{row} th") != f"Default {role} model"
            or ui.text(f"{row} .onboarding__review-provider") != "Ollama"
            or ui.text(f"{row} code") != f"({model})"
            or ui.text(f"{row} .onboarding__review-path") != "Local path"
        ):
            raise WebShellAcceptanceError("onboarding reviewed a different role or model")


def configure_local_onboarding(
    ui: ProductUi,
    registry: ControlledRegistry,
    *,
    lock: Mapping[str, object],
    exercise_secret_redisplay: bool,
) -> OnboardingSelection:
    """Save two independently selected local model defaults without authorizing model use."""

    inference, embedding, _base_url = locked_ollama_selection(lock)
    registry.require_counts(discovery=0, catalog=0)
    _continue_locally(ui, registry)
    ui.wait_control(f"{_WIZARD} {_provider_input('inference', 'ollama')}")
    for provider in ("openai", "ollama", "anthropic", "google"):
        ui.require_disabled(f"{_WIZARD} {_provider_input('inference', provider)}", disabled=False)
    _local_model(ui, "inference", inference)

    ui.click_text("Next: Embeddings", root=_WIZARD)
    # Preparing the selected connection temporarily disables every provider on this step.
    ui.wait_control(f"{_WIZARD} {_provider_input('embedding', 'ollama')}")
    ui.require_disabled(f"{_WIZARD} {_provider_input('embedding', 'ollama')}", disabled=False)
    blocked = ui.require_disabled(
        f"{_WIZARD} {_provider_input('embedding', 'anthropic')}", disabled=True
    )
    _local_model(ui, "embedding", embedding)
    ui.click_text("Next: Review", root=_WIZARD)
    _review_defaults(ui, inference, embedding)
    ui.click_text("Save and review permissions", root=_WIZARD)
    ui.wait_text("#onboarding-step-permissions", "Review permissions")
    ui.click_text("Finish later", root=".permission-review__footer")
    ui.wait_hidden(_WIZARD)

    open_onboarding(ui)
    # This action is available only for Core's configured, ready, restart-free projection.
    ui.wait_text(f"{_WIZARD} .onboarding__footer", "Review setup permissions")
    _continue_locally(ui, registry)
    for role, expected in (("inference", inference), ("embedding", embedding)):
        ui.wait_element(f'{_WIZARD} input[name="{role}-default"][value="ollama"]:checked')
        field = f'{_WIZARD} [aria-label="Ollama {role} options"] input[role="combobox"]'
        if ui.wait_value(field) != expected:
            raise WebShellAcceptanceError("onboarding redisplayed a different saved model")
        if role == "inference":
            ui.click_text("Next: Embeddings", root=_WIZARD)
    if exercise_secret_redisplay:
        ui.click_text("Back", root=_WIZARD)
        _exercise_secret_redisplay(ui, registry)
    else:
        _close_wizard(ui)
    registry.require_counts(discovery=0, catalog=0)
    return OnboardingSelection(
        inference_model_present=True,
        embedding_model_present=True,
        unsupported_embedding_provider_blocked=blocked,
    )


def _exercise_secret_redisplay(ui: ProductUi, registry: ControlledRegistry) -> None:
    marker = secrets.token_urlsafe(24)
    password = f'{_WIZARD} [aria-label="OpenAI inference options"] input[type="password"]'
    _set_provider(ui, "inference", "openai", checked=True)
    ui.set_value(password, marker)
    ui.click(f'{_WIZARD} button[aria-label="Close"]')
    ui.click_text("Continue setup", root=_CLOSE_CONFIRMATION)
    if ui.value(password) != marker:
        raise WebShellAcceptanceError("canceling closure lost the unsaved secret draft")
    _close_wizard(ui)

    open_onboarding(ui)
    _continue_locally(ui, registry)
    _set_provider(ui, "inference", "openai", checked=True)
    if ui.value(password) != "":
        raise WebShellAcceptanceError("onboarding redisplayed a secret draft")
    ui.require_secret_absent(marker)
    _close_wizard(ui)


__all__ = (
    "LifecycleMetrics",
    "OnboardingSelection",
    "ProductUi",
    "close_system",
    "configure_local_onboarding",
    "exercise_registry_probe",
    "open_onboarding",
    "open_system",
)
