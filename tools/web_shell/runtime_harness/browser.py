"""Shared real-Safari observations for fixed Web Shell acceptance phases."""

from __future__ import annotations

import re
import secrets
import socket
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from tools.web_shell.acceptance.phase_contracts import AcceptanceContext
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_browser_support.web_shell_browser import (
    SafariWebDriver,
    WebDriverProtocolError,
    WebShellBrowserError,
)

BROWSER_STARTUP_SECONDS = 20.0
BROWSER_COMMAND_SECONDS = 8.0
BROWSER_CLEANUP_SECONDS = 5.0
UI_SETTLE_SECONDS = 15.0

_AUTHORITY_SELECTOR = "section[aria-labelledby=dogfood-title] .dogfood-summary .status-badge"
_DIGEST_PREFIX = "sha256:"
# The product workspace selects a durable session on its root route.
_SESSION_QUERY = re.compile(
    r"session=[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)


def webdriver_script(source: str) -> str:
    """Encode these fixed, semicolon-delimited probe programs as single-line W3C text."""
    return " ".join(
        line.strip()
        for line in source.splitlines()
        if line.strip() and not line.lstrip().startswith("//")
    )


_STORAGE_SCRIPT = webdriver_script(
    Path(__file__).with_name("binding_observation.js").read_text(encoding="utf-8")
)

_PREFLIGHT_SCRIPT = "".join(
    (
        "const done=arguments[arguments.length-1];",
        "(async()=>{const databases=await indexedDB.databases();",
        "const cacheNames=await caches.keys();",
        "const registrations=await navigator.serviceWorker.getRegistrations();",
        "return {databaseCount:databases.length,localCount:localStorage.length,",
        "sessionCount:sessionStorage.length,cookieEmpty:document.cookie==='',",
        "cacheCount:cacheNames.length,serviceWorkerCount:registrations.length};",
        "})().then(done,()=>done({failed:true}));",
    )
)

_URL_CUSTODY_SCRIPT = "".join(
    (
        "const [origin,path,sessionPattern]=arguments;",
        "const routeAdmitted=location.origin===origin&&location.pathname===path&&",
        "(location.search===''||(path==='/'&&",
        "new RegExp('^'+sessionPattern+'$').test(location.search.slice(1))));",
        "return {routeAdmitted,hashEmpty:location.hash==='',",
        "resourceFragmentFree:performance.getEntriesByType('resource').every(",
        "entry=>!entry.name.includes('#')&&!entry.name.includes('branespace_handoff')",
        "&&!entry.name.includes('branespace_presenter_handoff'))};",
    )
)

_CLEAR_STORAGE_SCRIPT = webdriver_script("""
const done = arguments[arguments.length - 1];
(async () => {
    const databases = await indexedDB.databases();
    const binding = "branespace-shell-browser-bindings-v2";
    if (databases.length > 1 || databases.some(db => db.name !== binding) ||
        localStorage.length || sessionStorage.length || document.cookie !== "" ||
        (await caches.keys()).length || (await navigator.serviceWorker.getRegistrations()).length) return false;
    if (databases.length) {
        await new Promise((resolve, reject) => {
            const request = indexedDB.deleteDatabase(binding);
            request.onsuccess = resolve;
            request.onerror = request.onblocked = () => reject(new Error("delete"));
        });
    }
    return true;
})().then(done, () => done(false));
""")

_MAKE_STORAGE_UNAVAILABLE_SCRIPT = "".join(
    (
        "const done=arguments[arguments.length-1];",
        "(async()=>{const observed=await new Promise((resolve,reject)=>{",
        "const request=indexedDB.open('branespace-shell-browser-bindings-v2',3);",
        "request.onupgradeneeded=()=>{};",
        "request.onsuccess=()=>{const database=request.result;",
        "const version=database.version;const stores=database.objectStoreNames.length;",
        "database.close();resolve({version,stores});};",
        "request.onerror=()=>reject(new Error('open'));",
        "request.onblocked=()=>reject(new Error('blocked'));});",
        "return observed.version===3&&observed.stores===0;})().then(done,()=>done(false));",
    )
)


@dataclass(frozen=True, slots=True, repr=False)
class StorageObservation:
    database_count: int
    named_database_count: int
    named_database_version: int | None
    store_count: int
    stores_exact: bool
    active_count: int
    pending_count: int
    hold_count: int
    record_exact: bool
    key_valid: bool
    binding_digest: str | None
    local_count: int
    session_count: int
    cookie_empty: bool
    cache_count: int
    service_worker_count: int

    def ancillary_storage_empty(self) -> bool:
        return (
            self.local_count
            == self.session_count
            == self.cache_count
            == self.service_worker_count
            == 0
            and self.cookie_empty
        )

    def require_no_binding_stores(self, *, unavailable_fixture: bool) -> None:
        expected = (1, 1, 3, 0) if unavailable_fixture else (0, 0, None, -1)
        if (
            (
                self.database_count,
                self.named_database_count,
                self.named_database_version,
                self.store_count,
            )
            != expected
            or self.stores_exact
            or (self.active_count, self.pending_count, self.hold_count) != (-1, -1, -1)
            or self.record_exact
            or self.key_valid
            or self.binding_digest is not None
            or not self.ancillary_storage_empty()
        ):
            if unavailable_fixture:
                raise WebShellAcceptanceError("Safari storage did not become genuinely unavailable")
            raise WebShellAcceptanceError("Safari origin cleanup found unrelated stored data")

    def require_only_allowed_binding(self, *, record_required: bool) -> None:
        structure = (
            self.database_count == self.named_database_count == 1
            and self.named_database_version == 2
            and self.store_count == 3
            and self.stores_exact
            and self.pending_count == self.hold_count == 0
            and self.active_count == int(record_required)
            and self.ancillary_storage_empty()
        )
        record = (
            self.record_exact and self.key_valid and _valid_digest(self.binding_digest)
            if record_required
            else not self.record_exact and not self.key_valid and self.binding_digest is None
        )
        if not structure or not record:
            raise WebShellAcceptanceError("Safari origin storage custody failed")


@dataclass(slots=True, repr=False)
class BrowserPhase:
    driver: SafariWebDriver
    session_id_sha256: str
    reduced_motion: bool
    _preflight_empty: bool = False
    _postcondition_empty: bool = False
    _unavailable_fixture: bool = False
    _binding_comparison_salt: str = field(default_factory=lambda: secrets.token_hex(32), repr=False)

    def __repr__(self) -> str:
        return "BrowserPhase(driver=<private>, session=<digest>)"

    def preflight_origin(self, origin: str) -> None:
        self._preflight_empty = False
        self._postcondition_empty = False
        self._unavailable_fixture = False
        self.driver.navigate(f"{origin}/missing.js?acceptance-preflight=1")
        value = self.driver.execute_async_script(
            _PREFLIGHT_SCRIPT,
            timeout_seconds=BROWSER_COMMAND_SECONDS,
        )
        observed = _mapping(value, label="Safari origin preflight")
        expected = {
            "databaseCount": 0,
            "localCount": 0,
            "sessionCount": 0,
            "cookieEmpty": True,
            "cacheCount": 0,
            "serviceWorkerCount": 0,
        }
        if observed != expected:
            raise WebShellAcceptanceError("Safari origin preflight was not empty")
        self._preflight_empty = True

    def storage(self) -> StorageObservation:
        value = self.driver.execute_async_script(
            _STORAGE_SCRIPT,
            arguments=(self._binding_comparison_salt,),
            timeout_seconds=BROWSER_COMMAND_SECONDS,
        )
        observed = _mapping(value, label="Safari origin storage")
        expected = {
            "databaseCount",
            "namedDatabaseCount",
            "namedDatabaseVersion",
            "storeCount",
            "storesExact",
            "activeCount",
            "pendingCount",
            "holdCount",
            "recordExact",
            "keyValid",
            "bindingDigest",
            "localCount",
            "sessionCount",
            "cookieEmpty",
            "cacheCount",
            "serviceWorkerCount",
        }
        if set(observed) != expected:
            raise WebShellAcceptanceError("Safari origin storage result was invalid")
        return StorageObservation(
            database_count=_integer(observed["databaseCount"]),
            named_database_count=_integer(observed["namedDatabaseCount"]),
            named_database_version=_optional_integer(observed["namedDatabaseVersion"]),
            store_count=_integer(observed["storeCount"], minimum=-1),
            stores_exact=_boolean(observed["storesExact"]),
            active_count=_integer(observed["activeCount"], minimum=-1),
            pending_count=_integer(observed["pendingCount"], minimum=-1),
            hold_count=_integer(observed["holdCount"], minimum=-1),
            record_exact=_boolean(observed["recordExact"]),
            key_valid=_boolean(observed["keyValid"]),
            binding_digest=_optional_digest(observed["bindingDigest"]),
            local_count=_integer(observed["localCount"]),
            session_count=_integer(observed["sessionCount"]),
            cookie_empty=_boolean(observed["cookieEmpty"]),
            cache_count=_integer(observed["cacheCount"]),
            service_worker_count=_integer(observed["serviceWorkerCount"]),
        )

    def require_storage_postcondition(self, *, record_required: bool) -> StorageObservation:
        observed = self.storage()
        observed.require_only_allowed_binding(record_required=record_required)
        return observed

    def make_storage_genuinely_unavailable(self) -> None:
        created = self.driver.execute_async_script(
            _MAKE_STORAGE_UNAVAILABLE_SCRIPT,
            timeout_seconds=BROWSER_COMMAND_SECONDS,
        )
        if created is not True:
            raise WebShellAcceptanceError("Safari storage-unavailability setup failed")
        self.require_storage_genuinely_unavailable()
        self._unavailable_fixture = True

    def require_storage_genuinely_unavailable(self) -> None:
        self.storage().require_no_binding_stores(unavailable_fixture=True)

    def clear_origin_storage(self) -> None:
        self._postcondition_empty = False
        observed = self.storage()
        if self._unavailable_fixture:
            observed.require_no_binding_stores(unavailable_fixture=True)
        elif observed.database_count:
            observed.require_only_allowed_binding(record_required=observed.active_count == 1)
        else:
            observed.require_no_binding_stores(unavailable_fixture=False)
        cleared = self.driver.execute_async_script(
            _CLEAR_STORAGE_SCRIPT,
            timeout_seconds=BROWSER_COMMAND_SECONDS,
        )
        if cleared is not True:
            raise WebShellAcceptanceError("Safari origin storage cleanup failed")
        observed = _mapping(
            self.driver.execute_async_script(
                _PREFLIGHT_SCRIPT,
                timeout_seconds=BROWSER_COMMAND_SECONDS,
            ),
            label="Safari origin cleanup",
        )
        if observed != {
            "databaseCount": 0,
            "localCount": 0,
            "sessionCount": 0,
            "cookieEmpty": True,
            "cacheCount": 0,
            "serviceWorkerCount": 0,
        }:
            raise WebShellAcceptanceError("Safari origin storage cleanup was incomplete")
        self._postcondition_empty = True
        self._unavailable_fixture = False

    def evidence(self) -> Mapping[str, object]:
        if not self._preflight_empty or not self._postcondition_empty:
            raise WebShellAcceptanceError("Safari phase storage custody is incomplete")
        return {
            "session_id_sha256": self.session_id_sha256,
            "fresh_w3c_session": True,
            "origin_storage_preflight_empty": True,
            "origin_cache_storage_preflight_empty": True,
            "origin_storage_postcondition_empty": True,
            "origin_cache_storage_postcondition_empty": True,
            "reduced_motion": self.reduced_motion,
        }


@contextmanager
def safari_phase(context: AcceptanceContext) -> Iterator[BrowserPhase]:
    port = _unused_loopback_port()
    try:
        with SafariWebDriver.launch(
            port=port,
            startup_timeout_seconds=BROWSER_STARTUP_SECONDS,
            command_timeout_seconds=BROWSER_COMMAND_SECONDS,
            cleanup_grace_seconds=BROWSER_CLEANUP_SECONDS,
        ) as driver:
            if driver.coordinates != context.safari:
                raise WebShellAcceptanceError("Safari runtime changed before phase execution")
            session = driver.create_session()
            digest = session.session_id_sha256
            if not _valid_digest(digest):
                raise WebShellAcceptanceError("Safari session identity digest is unavailable")
            reduced = driver.execute_script(
                "return window.matchMedia('(prefers-reduced-motion: reduce)').matches;"
            )
            if type(reduced) is not bool:
                raise WebShellAcceptanceError("Safari motion preference was invalid")
            yield BrowserPhase(
                driver=driver,
                session_id_sha256=digest,
                reduced_motion=reduced,
            )
    except WebShellAcceptanceError:
        raise
    except WebShellBrowserError as exc:
        raise WebShellAcceptanceError("stable Safari phase failed closed") from exc


def require_authority_state(browser: BrowserPhase, *, ready: bool) -> None:
    expected = "Ready" if ready else "No authority"
    deadline = time.monotonic() + UI_SETTLE_SECONDS
    while True:
        try:
            badge = "pass" if ready else "warn"
            element = browser.driver.find_css(f"{_AUTHORITY_SELECTOR}.status-badge--{badge}")
            if browser.driver.element_property(element, "textContent") == expected:
                return
        except WebDriverProtocolError as exc:
            if exc.error_code != "no such element":
                raise WebShellAcceptanceError("Safari authority projection failed") from exc
        if time.monotonic() >= deadline:
            raise WebShellAcceptanceError("Safari authority projection timed out")
        time.sleep(0.05)


def require_scrubbed_url(browser: BrowserPhase, *, origin: str, path: str = "/developer") -> None:
    current = browser.driver.current_url()
    parsed = urlsplit(current)
    if (
        f"{parsed.scheme}://{parsed.netloc}" != origin
        or parsed.path != path
        or (parsed.query and not (path == "/" and _SESSION_QUERY.fullmatch(parsed.query)))
        or parsed.fragment
    ):
        raise WebShellAcceptanceError("Safari retained trusted launch material in its URL")
    observed = _mapping(
        browser.driver.execute_script(
            _URL_CUSTODY_SCRIPT, arguments=(origin, path, _SESSION_QUERY.pattern)
        ),
        label="Safari URL custody",
    )
    if observed != {"routeAdmitted": True, "hashEmpty": True, "resourceFragmentFree": True}:
        raise WebShellAcceptanceError("Safari resource history retained launch material")


def _unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    if type(port) is not int or not 1 <= port <= 65_535:
        raise WebShellAcceptanceError("Safari WebDriver port reservation failed")
    return port


def _mapping(value: object, *, label: str) -> dict[str, object]:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise WebShellAcceptanceError(f"{label} was invalid")
    return value


def _integer(value: object, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise WebShellAcceptanceError("Safari storage count was invalid")
    return value


def _optional_integer(value: object) -> int | None:
    if value is None:
        return None
    return _integer(value)


def _boolean(value: object) -> bool:
    if type(value) is not bool:
        raise WebShellAcceptanceError("Safari storage state was invalid")
    return value


def _optional_digest(value: object) -> str | None:
    if value is None:
        return None
    if not _valid_digest(value):
        raise WebShellAcceptanceError("Safari storage digest was invalid")
    return value


def _valid_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith(_DIGEST_PREFIX)
        and all(character in "0123456789abcdef" for character in value[7:])
    )


__all__ = (
    "BrowserPhase",
    "StorageObservation",
    "require_authority_state",
    "require_scrubbed_url",
    "safari_phase",
)
