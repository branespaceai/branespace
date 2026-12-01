"""Shared real-Safari observations for fixed Web Shell acceptance phases."""

from __future__ import annotations

import re
import socket
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

from tools.web_shell.acceptance.phase_contracts import AcceptanceContext
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.http import ReattachmentProof
from tools.web_shell_browser_support.web_shell_browser import (
    SafariWebDriver,
    WebDriverProtocolError,
    WebShellBrowserError,
)

BROWSER_STARTUP_SECONDS = 20.0
BROWSER_COMMAND_SECONDS = 8.0
BROWSER_CLEANUP_SECONDS = 5.0
UI_SETTLE_SECONDS = 15.0

_AUTHORITY_SELECTOR = ".dogfood-summary .status-badge"
_DIGEST_PREFIX = "sha256:"
# The product workspace selects a durable session on its root route.
_SESSION_QUERY = re.compile(
    r"session=[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)

_STORAGE_SCRIPT = "".join(
    (
        "const done=arguments[arguments.length-1];",
        "(async()=>{",
        "const hex=async value=>{const bytes=new TextEncoder().encode(value);",
        "const digest=await crypto.subtle.digest('SHA-256',bytes);",
        "return 'sha256:'+Array.from(new Uint8Array(digest),",
        "item=>item.toString(16).padStart(2,'0')).join('');};",
        "const databases=await indexedDB.databases();",
        "const cacheNames=await caches.keys();",
        "const registrations=await navigator.serviceWorker.getRegistrations();",
        "const named=databases.filter(item=>item.name==='branespace.trusted-shell.v1');",
        "let record=null;let storeCount=-1;",
        "if(named.length===1&&named[0].version===1){",
        "record=await new Promise((resolve,reject)=>{",
        "const request=indexedDB.open('branespace.trusted-shell.v1',1);",
        "request.onerror=()=>reject(new Error('open'));",
        "request.onsuccess=()=>{const database=request.result;",
        "storeCount=database.objectStoreNames.length;",
        "if(!database.objectStoreNames.contains('session-reattachment')){",
        "database.close();resolve(null);return;}",
        "const transaction=database.transaction('session-reattachment','readonly');",
        "const get=transaction.objectStore('session-reattachment').get('active');",
        "transaction.oncomplete=()=>{database.close();resolve(get.result??null);};",
        "transaction.onabort=()=>reject(new Error('abort'));",
        "get.onerror=()=>reject(new Error('get'));",
        "};});}",
        "let exact=false;let keyValid=false;let idDigest=null;",
        "let issuedDigest=null;let expiryDigest=null;let keyProbeDigest=null;",
        "if(record!==null&&typeof record==='object'){",
        "exact=Object.keys(record).sort().join(',')===",
        "'expiresAt,issuedAt,reattachmentId,reattachmentKey,shellOrigin,slot'",
        "&&record.slot==='active'&&record.shellOrigin===location.origin;",
        "const key=record.reattachmentKey;const algorithm=key?.algorithm;",
        "keyValid=key?.type==='secret'&&key.extractable===false",
        "&&key.usages?.length===1&&key.usages[0]==='sign'",
        "&&algorithm?.name==='HMAC'&&algorithm?.hash?.name==='SHA-256';",
        "if(exact&&keyValid){idDigest=await hex(record.reattachmentId);",
        "issuedDigest=await hex(record.issuedAt);expiryDigest=await hex(record.expiresAt);",
        "const signature=await crypto.subtle.sign('HMAC',key,",
        "new TextEncoder().encode('branespace.acceptance.key-rotation.v1'));",
        "keyProbeDigest='sha256:'+Array.from(new Uint8Array(signature),",
        "item=>item.toString(16).padStart(2,'0')).join('');}}",
        "return {databaseCount:databases.length,namedDatabaseCount:named.length,",
        "namedDatabaseVersion:named[0]?.version??null,storeCount,recordPresent:record!==null,",
        "recordExact:exact,keyValid,idDigest,issuedDigest,expiryDigest,keyProbeDigest,",
        "localCount:localStorage.length,sessionCount:sessionStorage.length,",
        "cookieEmpty:document.cookie==='',cacheCount:cacheNames.length,",
        "serviceWorkerCount:registrations.length};",
        "})().then(done,()=>done({failed:true}));",
    )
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

_CLEAR_STORAGE_SCRIPT = "".join(
    (
        "const done=arguments[arguments.length-1];",
        "(async()=>{localStorage.clear();sessionStorage.clear();",
        "for(const name of await caches.keys()){await caches.delete(name);}",
        "for(const registration of await navigator.serviceWorker.getRegistrations()){",
        "await registration.unregister();}",
        "await new Promise((resolve,reject)=>{",
        "const request=indexedDB.deleteDatabase('branespace.trusted-shell.v1');",
        "request.onsuccess=()=>resolve(null);request.onerror=()=>reject(new Error('delete'));",
        "request.onblocked=()=>reject(new Error('blocked'));});",
        "return true;})().then(done,()=>done(false));",
    )
)

_SIGN_REATTACHMENT_PROOF_SCRIPT = "".join(
    (
        "const done=arguments[arguments.length-1];",
        "(async()=>{const record=await new Promise((resolve,reject)=>{",
        "const request=indexedDB.open('branespace.trusted-shell.v1',1);",
        "request.onerror=()=>reject(new Error('open'));",
        "request.onsuccess=()=>{const database=request.result;",
        "if(!database.objectStoreNames.contains('session-reattachment')){",
        "database.close();reject(new Error('store'));return;}",
        "const transaction=database.transaction('session-reattachment','readonly');",
        "const get=transaction.objectStore('session-reattachment').get('active');",
        "transaction.oncomplete=()=>{database.close();resolve(get.result??null);};",
        "transaction.onabort=()=>reject(new Error('abort'));",
        "get.onerror=()=>reject(new Error('get'));};});",
        "if(record===null||record.shellOrigin!==location.origin){throw new Error('record');}",
        "const bytes=crypto.getRandomValues(new Uint8Array(32));let binary='';",
        "for(const byte of bytes){binary+=String.fromCharCode(byte);}bytes.fill(0);",
        "const nonce=btoa(binary).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');",
        "const issuedEpoch=Math.floor(Date.now()/1000)*1000;",
        "const timestamp=value=>new Date(value).toISOString().replace('.000Z','Z');",
        "const unsigned={schema_id:'shell.session_reattachment_proof.v1',schema_version:1,",
        "reattachment_id:record.reattachmentId,shell_origin:location.origin,nonce,",
        "issued_at:timestamp(issuedEpoch),expires_at:timestamp(issuedEpoch+30000)};",
        "const ordered={};for(const key of Object.keys(unsigned).sort()){ordered[key]=unsigned[key];}",
        "const signature=await crypto.subtle.sign('HMAC',record.reattachmentKey,",
        "new TextEncoder().encode(JSON.stringify(ordered)));",
        "const mac='hmac-sha256:'+Array.from(new Uint8Array(signature),",
        "item=>item.toString(16).padStart(2,'0')).join('');",
        "return {...unsigned,mac};})().then(done,()=>done({failed:true}));",
    )
)

_MAKE_STORAGE_UNAVAILABLE_SCRIPT = "".join(
    (
        "const done=arguments[arguments.length-1];",
        "(async()=>{await new Promise((resolve,reject)=>{",
        "const request=indexedDB.open('branespace.trusted-shell.v1',2);",
        "request.onupgradeneeded=()=>{};",
        "request.onsuccess=()=>{const database=request.result;",
        "const version=database.version;const stores=database.objectStoreNames.length;",
        "database.close();resolve({version,stores});};",
        "request.onerror=()=>reject(new Error('open'));",
        "request.onblocked=()=>reject(new Error('blocked'));});",
        "return true;})().then(done,()=>done(false));",
    )
)


@dataclass(frozen=True, slots=True)
class StorageObservation:
    database_count: int
    named_database_count: int
    named_database_version: int | None
    store_count: int
    record_present: bool
    record_exact: bool
    key_valid: bool
    id_digest: str | None
    issued_digest: str | None
    expiry_digest: str | None
    key_probe_digest: str | None
    local_count: int
    session_count: int
    cookie_empty: bool
    cache_count: int
    service_worker_count: int

    def require_only_allowed_reattachment(self, *, record_required: bool) -> None:
        common = (
            self.database_count == 1
            and self.named_database_count == 1
            and self.named_database_version == 1
            and self.store_count == 1
            and self.local_count == 0
            and self.session_count == 0
            and self.cookie_empty
            and self.cache_count == 0
            and self.service_worker_count == 0
        )
        record = (
            self.record_present
            and self.record_exact
            and self.key_valid
            and all(
                _valid_digest(value)
                for value in (
                    self.id_digest,
                    self.issued_digest,
                    self.expiry_digest,
                    self.key_probe_digest,
                )
            )
        )
        if not common or record != record_required:
            raise WebShellAcceptanceError("Safari origin storage custody failed")


@dataclass(slots=True, repr=False)
class BrowserPhase:
    driver: SafariWebDriver
    session_id_sha256: str
    reduced_motion: bool
    _preflight_empty: bool = False
    _postcondition_empty: bool = False

    def __repr__(self) -> str:
        return "BrowserPhase(driver=<private>, session=<digest>)"

    def preflight_origin(self, origin: str) -> None:
        self._preflight_empty = False
        self._postcondition_empty = False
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
            timeout_seconds=BROWSER_COMMAND_SECONDS,
        )
        observed = _mapping(value, label="Safari origin storage")
        expected = {
            "databaseCount",
            "namedDatabaseCount",
            "namedDatabaseVersion",
            "storeCount",
            "recordPresent",
            "recordExact",
            "keyValid",
            "idDigest",
            "issuedDigest",
            "expiryDigest",
            "keyProbeDigest",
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
            record_present=_boolean(observed["recordPresent"]),
            record_exact=_boolean(observed["recordExact"]),
            key_valid=_boolean(observed["keyValid"]),
            id_digest=_optional_digest(observed["idDigest"]),
            issued_digest=_optional_digest(observed["issuedDigest"]),
            expiry_digest=_optional_digest(observed["expiryDigest"]),
            key_probe_digest=_optional_digest(observed["keyProbeDigest"]),
            local_count=_integer(observed["localCount"]),
            session_count=_integer(observed["sessionCount"]),
            cookie_empty=_boolean(observed["cookieEmpty"]),
            cache_count=_integer(observed["cacheCount"]),
            service_worker_count=_integer(observed["serviceWorkerCount"]),
        )

    def require_storage_postcondition(self, *, record_required: bool) -> StorageObservation:
        observed = self.storage()
        observed.require_only_allowed_reattachment(record_required=record_required)
        return observed

    def sign_reattachment_proof(self, *, expected_origin: str) -> ReattachmentProof:
        value = self.driver.execute_async_script(
            _SIGN_REATTACHMENT_PROOF_SCRIPT,
            timeout_seconds=BROWSER_COMMAND_SECONDS,
        )
        return ReattachmentProof.parse(value, expected_origin=expected_origin)

    def make_storage_genuinely_unavailable(self) -> None:
        created = self.driver.execute_async_script(
            _MAKE_STORAGE_UNAVAILABLE_SCRIPT,
            timeout_seconds=BROWSER_COMMAND_SECONDS,
        )
        if created is not True:
            raise WebShellAcceptanceError("Safari storage-unavailability setup failed")
        self.require_storage_genuinely_unavailable()

    def require_storage_genuinely_unavailable(self) -> None:
        observed = self.storage()
        if (
            observed.database_count != 1
            or observed.named_database_count != 1
            or observed.named_database_version != 2
            or observed.store_count != -1
            or observed.record_present
            or observed.local_count != 0
            or observed.session_count != 0
            or not observed.cookie_empty
            or observed.cache_count != 0
            or observed.service_worker_count != 0
        ):
            raise WebShellAcceptanceError("Safari storage did not become genuinely unavailable")

    def clear_origin_storage(self) -> None:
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
            element = browser.driver.find_css(_AUTHORITY_SELECTOR)
            if browser.driver.element_text(element) == expected:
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
