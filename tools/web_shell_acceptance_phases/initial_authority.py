"""Real installed-product initial browser-authority acceptance phase."""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases.browser import (
    BrowserPhase,
    require_authority_state,
    require_scrubbed_url,
    safari_phase,
)
from tools.web_shell_acceptance_phases.contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell_acceptance_phases.http import (
    HttpObservation,
    ResponseSecretCustody,
    post_command_handoff,
    redeem_command_handoff,
    redeem_presenter_handoff,
    require_presenter_session,
)
from tools.web_shell_acceptance_phases.runtime import (
    InstalledWebShell,
    TrustedLaunch,
    installed_web_shell,
)

_HANDOFF_EXPIRY_SECONDS = 301.0
_BOOTSTRAP_PATHS_SCRIPT = "".join(
    (
        "return performance.getEntriesByType('resource').map(entry=>{",
        "try{return new URL(entry.name).pathname;}catch{return '';}}).filter(path=>",
        "path==='/api/v1/shell/authority-handoff'||",
        "path==='/api/v1/shell/presenter-sessions'||",
        "path==='/api/v1/shell/session-reattachments');",
    )
)


def run(context: AcceptanceContext) -> Mapping[str, object]:
    shutdown_count = 0
    with safari_phase(context) as browser:
        with installed_web_shell(context) as expiring:
            expiry_deadline = time.monotonic() + _HANDOFF_EXPIRY_SECONDS

            fragment_count = _browser_fragment_cases(context, browser)
            shutdown_count += 1
            no_store_count = _direct_redemption_cases(context)
            shutdown_count += 1
            _wrong_generation_case(context, browser)
            shutdown_count += 2

            _wait_for_expiry(expiry_deadline, expiring)
            with _visited_origin(browser, expiring):
                browser.driver.navigate(expiring.launch.url(path="/developer"))
                require_authority_state(browser, ready=False)
                require_scrubbed_url(browser, origin=expiring.launch.origin)
            shutdown_count += 1
        session_evidence = browser.evidence()

    return phase_evidence(
        "initial_authority",
        {
            "browser_redemption": True,
            "expired_handoff_rejected": True,
            "fragment_rejection_count": fragment_count,
            "handoff_replay_rejected": True,
            "no_store_redemption_count": no_store_count,
            "shutdown_count": shutdown_count,
            "storage_custody": True,
            "wrong_generation_rejected": True,
            "wrong_origin_rejected": True,
        },
        webdriver_sessions=(session_evidence,),
    )


def _browser_fragment_cases(context: AcceptanceContext, browser: BrowserPhase) -> int:
    with installed_web_shell(context) as product:
        launch = product.launch
        invalid_fragments = (
            f"branespace_handoff={launch.command_handoff}",
            "&".join(
                (
                    f"branespace_handoff={launch.command_handoff}",
                    f"branespace_handoff={launch.command_handoff}",
                    f"branespace_presenter_handoff={launch.presenter_handoff}",
                )
            ),
            "&".join(
                (
                    "branespace_handoff=not-canonical",
                    f"branespace_presenter_handoff={launch.presenter_handoff}",
                )
            ),
            "&".join(
                (
                    f"branespace_handoff={launch.command_handoff}",
                    f"branespace_presenter_handoff={launch.command_handoff}",
                )
            ),
        )
        with _visited_origin(browser, product):
            for fragment in invalid_fragments:
                browser.driver.navigate(f"{launch.plain_url(path='/developer')}#{fragment}")
                require_authority_state(browser, ready=False)
                require_scrubbed_url(browser, origin=launch.origin)

            browser.driver.navigate(launch.url(path="/developer"))
            require_authority_state(browser, ready=True)
            require_scrubbed_url(browser, origin=launch.origin)
            _require_bootstrap_order(browser)
            browser.require_storage_postcondition(record_required=True)

            browser.driver.navigate(launch.url(path="/developer"))
            require_authority_state(browser, ready=False)
            require_scrubbed_url(browser, origin=launch.origin)
            browser.require_storage_postcondition(record_required=True)
    return len(invalid_fragments)


def _direct_redemption_cases(context: AcceptanceContext) -> int:
    with installed_web_shell(context) as product:
        launch = product.launch
        authority = redeem_command_handoff(launch)
        sensitive = (
            launch.command_handoff,
            launch.presenter_handoff,
            authority.raw(),
        )

        wrong_origin = redeem_presenter_handoff(
            launch,
            authority,
            origin="http://127.0.0.1:1",
        )
        _require_rejection(wrong_origin, expected_status=401, sensitive=sensitive)

        presenter = redeem_presenter_handoff(launch, authority)
        presenter_custody = require_presenter_session(
            presenter,
            expected_origin=launch.origin,
        )

        presenter_replay = redeem_presenter_handoff(launch, authority)
        _require_rejection(
            presenter_replay,
            expected_status=401,
            sensitive=sensitive,
            response_secrets=presenter_custody,
        )
        command_replay = post_command_handoff(launch)
        _require_rejection(
            command_replay,
            expected_status=410,
            sensitive=sensitive,
            response_secrets=presenter_custody,
        )
    return 4


def _wrong_generation_case(context: AcceptanceContext, browser: BrowserPhase) -> None:
    with installed_web_shell(context) as first:
        foreign_fragment = first.launch.fragment()
    with (
        installed_web_shell(context) as second,
        _visited_origin(browser, second),
    ):
        target = f"{second.launch.plain_url(path='/developer')}#{foreign_fragment}"
        foreign_fragment = ""
        browser.driver.navigate(target)
        target = ""
        require_authority_state(browser, ready=False)
        require_scrubbed_url(browser, origin=second.launch.origin)


@contextmanager
def _visited_origin(
    browser: BrowserPhase,
    product: InstalledWebShell,
) -> Iterator[TrustedLaunch]:
    browser.preflight_origin(product.launch.origin)
    try:
        yield product.launch
    finally:
        browser.clear_origin_storage()


def _require_bootstrap_order(browser: BrowserPhase) -> None:
    value = browser.driver.execute_script(_BOOTSTRAP_PATHS_SCRIPT)
    expected = [
        "/api/v1/shell/authority-handoff",
        "/api/v1/shell/presenter-sessions",
        "/api/v1/shell/session-reattachments",
    ]
    if value != expected:
        raise WebShellAcceptanceError("Safari bootstrap request order was invalid")


def _require_rejection(
    response: HttpObservation,
    *,
    expected_status: int,
    sensitive: tuple[str, ...],
    response_secrets: ResponseSecretCustody | None = None,
) -> None:
    response.require_no_store()
    if response.status != expected_status:
        raise WebShellAcceptanceError("installed authority rejection was invalid")
    if any(value.encode("ascii") in response.body for value in sensitive) or (
        response_secrets is not None and response_secrets.appears_in(response.body)
    ):
        raise WebShellAcceptanceError("installed authority rejection disclosed material")


def _wait_for_expiry(deadline: float, product: InstalledWebShell) -> None:
    while True:
        product.require_running()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(15.0, remaining))


__all__ = ("run",)
