"""Content-free observations of installed Shell browser binding operations."""

from __future__ import annotations

from collections.abc import Sequence

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import BrowserPhase, webdriver_script

PAIRING_REQUESTS = (
    "handoff",
    "presenter",
    "registration-challenges",
    "registrations",
    "renewal-challenges",
    "renewals",
)
RENEWAL_REQUESTS = ("renewal-challenges", "renewals")

# Return endpoint classes, never ResourceTiming URLs containing binding identifiers.
_REQUESTS_SCRIPT = webdriver_script(r"""
const ops = [];
const direct = new Map([
    ["/api/v1/shell/authority-handoff", "handoff"],
    ["/api/v1/shell/presenter-sessions", "presenter"],
    ["/api/v2/shell/browser-bindings/registration-challenges", "registration-challenges"],
    ["/api/v2/shell/browser-bindings/registrations", "registrations"],
]);
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
for (const entry of performance.getEntriesByType("resource")) {
    const url = new URL(entry.name);
    const path = url.pathname;
    const match = /^\/api\/v2\/shell\/browser-bindings\/([^/]+)\/(renewal-challenges|renewals)$/.exec(path);
    const renewal = match && uuid.test(match[1]) ? match[2] : null;
    if (direct.has(path) || renewal || path.startsWith("/api/v2/shell/browser-bindings/") ||
        path.startsWith("/api/v1/shell/session-reattachments")) {
        ops.push(url.origin === location.origin && !url.search && !url.hash
            ? direct.get(path) ?? renewal ?? "unexpected" : "unexpected");
    }
}
return ops;
""")


def require_requests(browser: BrowserPhase, expected: Sequence[str]) -> None:
    if browser.driver.execute_script(_REQUESTS_SCRIPT) != list(expected):
        raise WebShellAcceptanceError("Safari browser-binding request order was invalid")
