"""Absolute-deadline, secret-safe W3C WebDriver protocol client."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import count
from pathlib import Path
from typing import Final

from tools.web_shell_browser_support import transport as _transport
from tools.web_shell_browser_support.runtime import (
    MAX_COMMAND_TIMEOUT_SECONDS,
    WebShellBrowserError,
    valid_coordinate,
    validated_port,
    validated_timeout,
)

ELEMENT_KEY: Final = "element-6066-11e4-a52e-4f735466cecf"
MAX_RESPONSE_BYTES: Final = _transport.MAX_RESPONSE_BYTES
_MAX_REQUEST_BYTES: Final = _transport.MAX_REQUEST_BYTES
_MAX_TEXT_BYTES: Final = 512 * 1024
_MAX_IDENTIFIER_BYTES: Final = 256
_MAX_ELEMENT_RESULTS: Final = 4096
_MAX_VALUE_DEPTH: Final = 64
_MAX_VALUE_NODES: Final = 16_384
# Two clients can each have a live first session in the same process.
_SESSION_GENERATIONS: Final = count(1)

# Preserve the existing internal test seams while the transport has its own
# cohesive module.  These remain private and are never caller-authored routes.
_HttpExchange = _transport._HttpExchange
_NoRedirectHandler = _transport._NoRedirectHandler
_WorkerError = _transport._WorkerError
_canonical_json = _transport._canonical_json
_decode_worker_request = _transport._decode_worker_request
_run_http_exchange = _transport._run_http_exchange
_strict_json = _transport._strict_json
_urllib_exchange = _transport._urllib_exchange
run_http_worker = _transport.run_http_worker
_SAFE_PROTOCOL_ERRORS: Final = frozenset(
    {
        "element click intercepted",
        "element not interactable",
        "invalid argument",
        "invalid element state",
        "invalid selector",
        "invalid session id",
        "javascript error",
        "no such alert",
        "no such element",
        "script timeout",
        "session not created",
        "stale element reference",
        "timeout",
        "unexpected alert open",
        "unknown command",
        "unknown error",
        "unsupported operation",
    }
)


class WebDriverProtocolError(WebShellBrowserError):
    """A W3C failure exposing only one allow-listed protocol code."""

    def __init__(self, *, operation: str, error_code: str) -> None:
        self.operation = operation
        self.error_code = error_code if error_code in _SAFE_PROTOCOL_ERRORS else "unknown"
        super().__init__(
            f"WebDriver {self.operation} failed with protocol error {self.error_code!r}"
        )


class WebDriverUnavailable(WebShellBrowserError):
    pass


@dataclass(frozen=True, slots=True)
class WebDriverSession:
    """Non-secret browser coordinates returned for the active session."""

    browser_name: str
    browser_version: str
    platform_name: str
    session_id_sha256: str

    def __post_init__(self) -> None:
        if not _valid_sha256_digest(self.session_id_sha256):
            raise WebShellBrowserError("WebDriver session identity digest is invalid")


@dataclass(frozen=True, slots=True, repr=False)
class WebDriverElement:
    """An opaque element handle bound to one live client session."""

    _identifier: str
    _generation: int


@dataclass(frozen=True, slots=True)
class FirefoxSelection:
    """One explicit Linux Firefox binary and its independently captured product."""

    binary: Path
    version: str
    build: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.binary, Path)
            or not self.binary.is_absolute()
            or ".." in self.binary.parts
            or not valid_coordinate(self.version)
            or re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", self.version) is None
            or type(self.build) is not str
            or len(self.build) != 14
            or not self.build.isascii()
            or not self.build.isdecimal()
        ):
            raise WebShellBrowserError("Firefox selection is invalid")


class WebDriverKey(StrEnum):
    """The bounded W3C key set used by keyboard-only qualification."""

    TAB = "\ue004"
    ENTER = "\ue007"
    SHIFT = "\ue008"
    CONTROL = "\ue009"
    ALT = "\ue00a"
    ESCAPE = "\ue00c"
    SPACE = "\ue00d"
    PAGE_UP = "\ue00e"
    PAGE_DOWN = "\ue00f"
    END = "\ue010"
    HOME = "\ue011"
    ARROW_LEFT = "\ue012"
    ARROW_UP = "\ue013"
    ARROW_RIGHT = "\ue014"
    ARROW_DOWN = "\ue015"
    META = "\ue03d"


_KEY_MODIFIERS: Final = frozenset(
    {WebDriverKey.SHIFT, WebDriverKey.CONTROL, WebDriverKey.ALT, WebDriverKey.META}
)


class WebDriverClient:
    """A narrow W3C client whose HTTP commands run under absolute deadlines."""

    def __init__(
        self,
        *,
        port: int,
        expected_safari_version: str | None = None,
        firefox: FirefoxSelection | None = None,
        timeout_seconds: float = 5.0,
        maximum_response_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        self._port = validated_port(port)
        if expected_safari_version is not None and firefox is None:
            names, version = ("safari", "Safari"), expected_safari_version
            platforms = ("mac", "macos", "macOS")
            capabilities = {"browserName": "safari"}
        elif expected_safari_version is None and isinstance(firefox, FirefoxSelection):
            names, version, platforms = ("firefox",), firefox.version, ("linux",)
            capabilities = {
                "browserName": "firefox",
                "moz:firefoxOptions": {
                    "binary": str(firefox.binary),
                    "args": ["-headless"],
                },
            }
        else:
            raise WebShellBrowserError("one explicit Safari or Linux Firefox selection is required")
        if not valid_coordinate(version):
            raise WebShellBrowserError("expected browser version is invalid")
        self._expected_browser_names = names
        self._expected_browser_version = version
        self._expected_firefox_build = firefox.build if firefox is not None else None
        self._expected_platforms = platforms
        self._requested_capabilities = capabilities
        self._timeout_seconds = validated_timeout(
            timeout_seconds,
            maximum=MAX_COMMAND_TIMEOUT_SECONDS,
            label="WebDriver command",
        )
        if (
            type(maximum_response_bytes) is not int
            or not 0 < maximum_response_bytes <= MAX_RESPONSE_BYTES
        ):
            raise WebShellBrowserError("WebDriver response bound is invalid")
        self._maximum_response_bytes = maximum_response_bytes
        self._session_id: str | None = None
        self._session_id_sha256: str | None = None
        self._session_generation = 0
        self._poisoned = False

    @property
    def session_active(self) -> bool:
        return self._session_id is not None

    @property
    def command_timeout_seconds(self) -> float:
        return self._timeout_seconds

    def status(self, *, timeout_seconds: float | None = None) -> bool:
        value = self._request(
            "status",
            method="GET",
            path="/status",
            timeout_seconds=timeout_seconds,
            unavailable_is_transient=True,
        )
        if not isinstance(value, dict) or type(value.get("ready")) is not bool:
            raise WebShellBrowserError("WebDriver status response is malformed")
        return value["ready"]

    def create_session(self) -> WebDriverSession:
        if self._session_id is not None:
            raise WebShellBrowserError("WebDriver session is already active")
        if self._poisoned:
            raise WebShellBrowserError("WebDriver session creation has an ambiguous outcome")
        value = self._request(
            "session creation",
            method="POST",
            path="/session",
            payload={
                "capabilities": {
                    "alwaysMatch": self._requested_capabilities,
                    "firstMatch": [{}],
                }
            },
            poison_on_failure=True,
        )
        if not isinstance(value, dict):
            self._poisoned = True
            raise WebShellBrowserError("WebDriver session response is malformed")
        try:
            session_id = _required_identifier(value.get("sessionId"), label="session")
        except WebShellBrowserError:
            self._poisoned = True
            raise
        session_id_sha256 = _session_digest(session_id)
        self._session_id = session_id
        self._session_id_sha256 = session_id_sha256
        self._session_generation = next(_SESSION_GENERATIONS)
        capabilities = value.get("capabilities")
        if not isinstance(capabilities, dict):
            self._poisoned = True
            raise WebShellBrowserError("WebDriver session capabilities are malformed")
        browser_name = capabilities.get("browserName")
        browser_version = capabilities.get("browserVersion")
        platform_name = capabilities.get("platformName")
        if (
            browser_name not in self._expected_browser_names
            or browser_version != self._expected_browser_version
            or platform_name not in self._expected_platforms
            or (
                self._expected_firefox_build is not None
                and capabilities.get("moz:buildID") != self._expected_firefox_build
            )
        ):
            self._poisoned = True
            raise WebShellBrowserError(
                "WebDriver session capabilities do not match the selected browser"
            )
        self._poisoned = False
        milliseconds = max(1, int(self._timeout_seconds * 1000))
        result = self._request(
            "timeout configuration",
            method="POST",
            path=f"/session/{session_id}/timeouts",
            payload={"implicit": 0, "pageLoad": milliseconds, "script": milliseconds},
            poison_on_failure=True,
        )
        if result is not None:
            self._poisoned = True
            raise WebShellBrowserError("WebDriver timeout configuration response is malformed")
        return WebDriverSession(
            browser_name=browser_name,
            browser_version=browser_version,
            platform_name=platform_name,
            session_id_sha256=session_id_sha256,
        )

    def navigate(self, url: str) -> None:
        session_id = self._require_session()
        _validate_navigation_url(url)
        result = self._request(
            "navigation",
            method="POST",
            path=f"/session/{session_id}/url",
            payload={"url": url},
            poison_on_failure=True,
        )
        if result is not None:
            self._poisoned = True
            raise WebShellBrowserError("WebDriver navigation response is malformed")

    def current_url(self) -> str:
        session_id = self._require_session()
        value = self._request(
            "current URL query",
            method="GET",
            path=f"/session/{session_id}/url",
        )
        try:
            safe_url = _validate_current_url(value)
        except WebShellBrowserError:
            raise WebShellBrowserError("WebDriver current URL response is malformed") from None
        return safe_url

    def set_window_size(self, *, width: int, height: int) -> None:
        session_id = self._require_session()
        if any(type(size) is not int or not 1 <= size < 2**31 for size in (width, height)):
            raise WebShellBrowserError("WebDriver window size is invalid")
        rectangle = self._request(
            "window size",
            method="POST",
            path=f"/session/{session_id}/window/rect",
            payload={"width": width, "height": height},
            poison_on_failure=True,
        )
        if not isinstance(rectangle, dict) or not all(
            type(rectangle.get(key)) in (int, float) and lower <= rectangle[key] < 2**31
            for key, lower in (("x", -(2**31)), ("y", -(2**31)), ("width", 1), ("height", 1))
        ):
            self._poisoned = True
            raise WebShellBrowserError("WebDriver returned a malformed window rectangle")

    def refresh(self) -> None:
        session_id = self._require_session()
        result = self._request(
            "refresh",
            method="POST",
            path=f"/session/{session_id}/refresh",
            payload={},
            poison_on_failure=True,
        )
        self._require_effect_null(result, operation="refresh")

    def find_css(self, selector: str) -> WebDriverElement:
        session_id = self._require_session()
        _validate_bounded_text(selector, label="CSS selector")
        value = self._request(
            "element query",
            method="POST",
            path=f"/session/{session_id}/element",
            payload={"using": "css selector", "value": selector},
        )
        return self._element_from_value(value, operation="element query")

    def find_css_all(self, selector: str) -> tuple[WebDriverElement, ...]:
        session_id = self._require_session()
        _validate_bounded_text(selector, label="CSS selector")
        value = self._request(
            "element collection query",
            method="POST",
            path=f"/session/{session_id}/elements",
            payload={"using": "css selector", "value": selector},
        )
        if not isinstance(value, list) or len(value) > _MAX_ELEMENT_RESULTS:
            raise WebShellBrowserError("WebDriver element collection response is malformed")
        return tuple(
            self._element_from_value(item, operation="element collection query") for item in value
        )

    def click(self, element: WebDriverElement) -> None:
        session_id = self._require_session()
        element_id = self._element_identifier(element)
        result = self._request(
            "element click",
            method="POST",
            path=f"/session/{session_id}/element/{element_id}/click",
            payload={},
            poison_on_failure=True,
        )
        if result is not None:
            self._poisoned = True
            raise WebShellBrowserError("WebDriver element click response is malformed")

    def element_text(self, element: WebDriverElement) -> str:
        value = self._element_read(element, suffix="text", operation="element text query")
        return _validate_response_text(value, label="element text")

    def element_attribute(self, element: WebDriverElement, name: str) -> str | None:
        safe_name = _validate_path_name(name, label="attribute name")
        value = self._element_read(
            element,
            suffix=f"attribute/{safe_name}",
            operation="element attribute query",
        )
        if value is None:
            return None
        return _validate_response_text(value, label="element attribute")

    def element_property(self, element: WebDriverElement, name: str) -> object:
        safe_name = _validate_path_name(name, label="property name")
        return self._decode_remote_value(
            self._element_read(
                element,
                suffix=f"property/{safe_name}",
                operation="element property query",
            ),
            operation="element property query",
        )

    def active_element(self) -> WebDriverElement:
        session_id = self._require_session()
        value = self._request(
            "active element query",
            method="GET",
            path=f"/session/{session_id}/element/active",
        )
        return self._element_from_value(value, operation="active element query")

    def send_keys(self, element: WebDriverElement, text: str) -> None:
        session_id = self._require_session()
        element_id = self._element_identifier(element)
        safe_text = _validate_bounded_text(text, label="key input")
        result = self._request(
            "element key input",
            method="POST",
            path=f"/session/{session_id}/element/{element_id}/value",
            payload={"text": safe_text},
            poison_on_failure=True,
        )
        self._require_effect_null(result, operation="element key input")

    def press_key(
        self,
        key: WebDriverKey,
        *,
        modifiers: Sequence[WebDriverKey] = (),
    ) -> None:
        session_id = self._require_session()
        safe_key, safe_modifiers = _validated_key_chord(key, modifiers)
        actions = [
            *({"type": "keyDown", "value": value} for value in safe_modifiers),
            {"type": "keyDown", "value": safe_key},
            {"type": "keyUp", "value": safe_key},
            *({"type": "keyUp", "value": value} for value in reversed(safe_modifiers)),
        ]
        result = self._request(
            "keyboard action",
            method="POST",
            path=f"/session/{session_id}/actions",
            payload={"actions": [{"type": "key", "id": "keyboard", "actions": actions}]},
            poison_on_failure=True,
        )
        self._require_effect_null(result, operation="keyboard action")

    def execute_script(self, script: str, *, arguments: Sequence[object] = ()) -> object:
        session_id = self._require_session()
        _validate_bounded_text(script, label="script", allowed_controls="\t\r\n")
        return self._decode_remote_value(
            self._request(
                "script execution",
                method="POST",
                path=f"/session/{session_id}/execute/sync",
                payload={"script": script, "args": self._script_arguments(arguments)},
                poison_on_failure=True,
            ),
            operation="script execution",
            poison_on_failure=True,
        )

    def execute_async_script(
        self,
        script: str,
        *,
        arguments: Sequence[object] = (),
        timeout_seconds: float | None = None,
    ) -> object:
        session_id = self._require_session()
        _validate_bounded_text(script, label="script", allowed_controls="\t\r\n")
        return self._decode_remote_value(
            self._request(
                "asynchronous script execution",
                method="POST",
                path=f"/session/{session_id}/execute/async",
                payload={"script": script, "args": self._script_arguments(arguments)},
                timeout_seconds=timeout_seconds,
                poison_on_failure=True,
            ),
            operation="asynchronous script execution",
            poison_on_failure=True,
        )

    def alert_text(self) -> str:
        session_id = self._require_session()
        value = self._request(
            "alert text query",
            method="GET",
            path=f"/session/{session_id}/alert/text",
        )
        return _validate_response_text(value, label="alert text")

    def accept_alert(self) -> None:
        self._alert_effect("alert acceptance", suffix="accept")

    def dismiss_alert(self) -> None:
        self._alert_effect("alert dismissal", suffix="dismiss")

    def set_alert_text(self, text: str) -> None:
        session_id = self._require_session()
        safe_text = _validate_bounded_text(text, label="alert input", allow_empty=True)
        result = self._request(
            "alert text input",
            method="POST",
            path=f"/session/{session_id}/alert/text",
            payload={"text": safe_text},
            poison_on_failure=True,
        )
        self._require_effect_null(result, operation="alert text input")

    def close_session(self) -> None:
        session_id = self._session_id
        if session_id is None:
            return
        self._session_id = None
        self._session_id_sha256 = None
        self._poisoned = False
        result = self._request(
            "session deletion",
            method="DELETE",
            path=f"/session/{session_id}",
        )
        _require_null_result(result, operation="session deletion")

    def _require_session(self) -> str:
        if self._session_id is None:
            raise WebShellBrowserError("WebDriver session is not active")
        if self._poisoned:
            raise WebShellBrowserError("WebDriver session is unusable after an ambiguous failure")
        return self._session_id

    def _element_identifier(self, element: WebDriverElement) -> str:
        if (
            not isinstance(element, WebDriverElement)
            or element._generation != self._session_generation
        ):
            raise WebShellBrowserError("WebDriver element does not belong to the active session")
        return _required_identifier(element._identifier, label="element")

    def _element_from_value(self, value: object, *, operation: str) -> WebDriverElement:
        if not isinstance(value, dict):
            raise WebShellBrowserError(f"WebDriver {operation} response is malformed")
        return WebDriverElement(
            _identifier=_required_identifier(value.get(ELEMENT_KEY), label="element"),
            _generation=self._session_generation,
        )

    def _script_arguments(self, arguments: Sequence[object]) -> list[object]:
        if isinstance(arguments, (str, bytes, bytearray)) or not isinstance(arguments, Sequence):
            raise WebShellBrowserError("WebDriver script arguments are invalid")
        remaining_nodes = _MAX_VALUE_NODES - 1

        def encode(value: object, depth: int) -> object:
            nonlocal remaining_nodes
            if depth > _MAX_VALUE_DEPTH or remaining_nodes <= 0:
                raise WebShellBrowserError("WebDriver script arguments exceed their bound")
            remaining_nodes -= 1
            if isinstance(value, WebDriverElement):
                return {ELEMENT_KEY: self._element_identifier(value)}
            if isinstance(value, dict):
                if ELEMENT_KEY in value:
                    raise WebShellBrowserError("WebDriver script arguments contain a raw element")
                return {key: encode(item, depth + 1) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [encode(item, depth + 1) for item in value]
            return value

        return [encode(item, 1) for item in arguments]

    def _element_read(
        self,
        element: WebDriverElement,
        *,
        suffix: str,
        operation: str,
    ) -> object:
        session_id = self._require_session()
        element_id = self._element_identifier(element)
        return self._request(
            operation,
            method="GET",
            path=f"/session/{session_id}/element/{element_id}/{suffix}",
        )

    def _decode_remote_value(
        self,
        value: object,
        *,
        operation: str,
        poison_on_failure: bool = False,
    ) -> object:
        try:
            return _decode_remote_value(
                value,
                generation=self._session_generation,
                depth=0,
                remaining_nodes=[_MAX_VALUE_NODES],
            )
        except WebShellBrowserError:
            if poison_on_failure:
                self._poisoned = True
            raise WebShellBrowserError(f"WebDriver {operation} response is malformed") from None

    def _alert_effect(self, operation: str, *, suffix: str) -> None:
        session_id = self._require_session()
        result = self._request(
            operation,
            method="POST",
            path=f"/session/{session_id}/alert/{suffix}",
            payload={},
            poison_on_failure=True,
        )
        self._require_effect_null(result, operation=operation)

    def _require_effect_null(self, value: object, *, operation: str) -> None:
        if value is not None:
            self._poisoned = True
            raise WebShellBrowserError(f"WebDriver {operation} response is malformed")

    def _request(
        self,
        operation: str,
        *,
        method: str,
        path: str,
        payload: Mapping[str, object] | None = None,
        timeout_seconds: float | None = None,
        unavailable_is_transient: bool = False,
        poison_on_failure: bool = False,
    ) -> object:
        if not path.startswith("/") or "?" in path or "#" in path:
            raise WebShellBrowserError("WebDriver command path is invalid")
        timeout = self._timeout_seconds
        if timeout_seconds is not None:
            timeout = validated_timeout(
                timeout_seconds,
                maximum=MAX_COMMAND_TIMEOUT_SECONDS,
                label="WebDriver command",
            )
        body: bytes | None = None
        if payload is not None:
            try:
                body = _canonical_json(payload)
            except TypeError, ValueError, OverflowError, RecursionError, UnicodeError:
                raise WebShellBrowserError("WebDriver request payload is invalid") from None
            if len(body) > _MAX_REQUEST_BYTES:
                raise WebShellBrowserError("WebDriver request payload exceeds its bound")
        try:
            exchange = _run_http_exchange(
                port=self._port,
                method=method,
                path=path,
                body=body,
                timeout_seconds=timeout,
                maximum_response_bytes=self._maximum_response_bytes,
            )
        except BaseException as exc:
            if poison_on_failure:
                self._poisoned = True
            if not isinstance(exc, Exception):
                raise
            if (
                isinstance(exc, WebShellBrowserError)
                and str(exc) == _transport.HTTP_PROCESS_ACQUISITION_UNKNOWN
            ):
                raise WebShellBrowserError(_transport.HTTP_PROCESS_ACQUISITION_UNKNOWN) from None
            error_type = WebDriverUnavailable if unavailable_is_transient else WebShellBrowserError
            raise error_type(f"WebDriver {operation} transport failed") from None
        if exchange.content_type != "application/json":
            if poison_on_failure:
                self._poisoned = True
            raise WebShellBrowserError(f"WebDriver {operation} response is not JSON")
        try:
            parsed = _strict_json(exchange.body)
        except _WorkerError:
            if poison_on_failure:
                self._poisoned = True
            raise WebShellBrowserError(f"WebDriver {operation} response is malformed") from None
        if not isinstance(parsed, dict) or "value" not in parsed:
            if poison_on_failure:
                self._poisoned = True
            raise WebShellBrowserError(f"WebDriver {operation} response is malformed")
        value = parsed["value"]
        if isinstance(value, dict) and "error" in value:
            code = value.get("error")
            if poison_on_failure:
                self._poisoned = True
            raise WebDriverProtocolError(
                operation=operation,
                error_code=code if isinstance(code, str) else "unknown",
            )
        if not 200 <= exchange.status < 300:
            if poison_on_failure:
                self._poisoned = True
            raise WebShellBrowserError(f"WebDriver {operation} returned an HTTP error")
        return value


def _validate_navigation_url(url: str) -> None:
    import urllib.parse

    safe_url = _validate_bounded_text(url, label="navigation URL")
    try:
        parsed = urllib.parse.urlsplit(safe_url)
        port = parsed.port
    except ValueError:
        raise WebShellBrowserError("WebDriver navigation URL is invalid") from None
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "::1"}
        or port is None
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise WebShellBrowserError("WebDriver navigation URL must be numeric loopback HTTP")


def _validate_current_url(value: object) -> str:
    safe_url = _validate_bounded_text(value, label="current URL")
    if safe_url != "about:blank":
        _validate_navigation_url(safe_url)
    return safe_url


def _validate_bounded_text(
    value: object,
    *,
    label: str,
    allow_empty: bool = False,
    allowed_controls: str = "",
) -> str:
    if not isinstance(value, str) or (not value and not allow_empty):
        raise WebShellBrowserError(f"{label} is invalid")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise WebShellBrowserError(f"{label} is invalid") from None
    if len(encoded) > _MAX_TEXT_BYTES or any(
        ord(character) < 0x20 and character not in allowed_controls for character in value
    ):
        raise WebShellBrowserError(f"{label} is invalid")
    return value


def _validate_response_text(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise WebShellBrowserError(f"WebDriver {label} response is malformed")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise WebShellBrowserError(f"WebDriver {label} response is malformed") from None
    if len(encoded) > _MAX_TEXT_BYTES:
        raise WebShellBrowserError(f"WebDriver {label} response is malformed")
    return value


def _validate_path_name(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise WebShellBrowserError(f"WebDriver {label} is invalid")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise WebShellBrowserError(f"WebDriver {label} is invalid") from None
    if len(encoded) > _MAX_IDENTIFIER_BYTES or not all(
        character.isascii() and (character.isalnum() or character in "-._:") for character in value
    ):
        raise WebShellBrowserError(f"WebDriver {label} is invalid")
    return value


def _validated_key_chord(
    key: WebDriverKey,
    modifiers: Sequence[WebDriverKey],
) -> tuple[WebDriverKey, tuple[WebDriverKey, ...]]:
    if not isinstance(key, WebDriverKey) or isinstance(modifiers, (str, bytes, bytearray)):
        raise WebShellBrowserError("WebDriver keyboard action is invalid")
    safe_modifiers = tuple(modifiers)
    if (
        len(safe_modifiers) > len(_KEY_MODIFIERS)
        or any(
            not isinstance(modifier, WebDriverKey) or modifier not in _KEY_MODIFIERS
            for modifier in safe_modifiers
        )
        or len(set(safe_modifiers)) != len(safe_modifiers)
        or key in safe_modifiers
    ):
        raise WebShellBrowserError("WebDriver keyboard action is invalid")
    return key, safe_modifiers


def _decode_remote_value(
    value: object,
    *,
    generation: int,
    depth: int,
    remaining_nodes: list[int],
) -> object:
    if depth > _MAX_VALUE_DEPTH or remaining_nodes[0] <= 0:
        raise WebShellBrowserError("WebDriver remote value exceeds its bound")
    remaining_nodes[0] -= 1
    if isinstance(value, dict):
        if ELEMENT_KEY in value:
            if set(value) != {ELEMENT_KEY}:
                raise WebShellBrowserError("WebDriver remote element value is malformed")
            return WebDriverElement(
                _identifier=_required_identifier(value[ELEMENT_KEY], label="element"),
                _generation=generation,
            )
        result: dict[str, object] = {}
        for key, item in value.items():
            safe_key = _validate_response_text(key, label="remote value key")
            result[safe_key] = _decode_remote_value(
                item,
                generation=generation,
                depth=depth + 1,
                remaining_nodes=remaining_nodes,
            )
        return result
    if isinstance(value, list):
        return [
            _decode_remote_value(
                item,
                generation=generation,
                depth=depth + 1,
                remaining_nodes=remaining_nodes,
            )
            for item in value
        ]
    if isinstance(value, str):
        return _validate_response_text(value, label="remote value")
    if value is None or type(value) in {bool, int, float}:
        return value
    raise WebShellBrowserError("WebDriver remote value is malformed")


def _required_identifier(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise WebShellBrowserError(f"WebDriver {label} identifier is malformed")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise WebShellBrowserError(f"WebDriver {label} identifier is malformed") from None
    if len(encoded) > _MAX_IDENTIFIER_BYTES:
        raise WebShellBrowserError(f"WebDriver {label} identifier is malformed")
    if not all(
        character.isascii() and (character.isalnum() or character in "-._") for character in value
    ):
        raise WebShellBrowserError(f"WebDriver {label} identifier is malformed")
    return value


def _session_digest(session_id: str) -> str:
    return f"sha256:{hashlib.sha256(session_id.encode('ascii')).hexdigest()}"


def _valid_sha256_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


def _require_null_result(value: object, *, operation: str) -> None:
    if value is not None:
        raise WebShellBrowserError(f"WebDriver {operation} response is malformed")
