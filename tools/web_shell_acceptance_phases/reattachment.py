"""Real installed-product reload and reattachment acceptance phase."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path

from tools.web_shell.acceptance.phase_contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.first_stable_review import matches_release_contract
from tools.web_shell.runtime_harness.binding_requests import (
    PAIRING_REQUESTS,
    RENEWAL_REQUESTS,
    require_requests,
)
from tools.web_shell.runtime_harness.browser import (
    BROWSER_COMMAND_SECONDS,
    BrowserPhase,
    require_authority_state,
    require_scrubbed_url,
    safari_phase,
    webdriver_script,
)
from tools.web_shell.runtime_harness.http import HttpObservation, request
from tools.web_shell.runtime_harness.installed_binding_check import (
    require_installed_binding_denials,
)
from tools.web_shell.runtime_harness.runtime import (
    InstalledWebShell,
    TrustedLaunch,
    installed_web_shell,
    installed_web_shell_workspace,
)
from tools.web_shell.runtime_harness.source_conformance import (
    require_same_origin_generation_conformance,
    require_webcrypto_unavailable_conformance,
)


def run(context: AcceptanceContext) -> Mapping[str, object]:
    webcrypto_unit_digest = require_webcrypto_unavailable_conformance(context)
    generation_unit_digest = require_same_origin_generation_conformance(context)
    if (
        not _valid_digest(webcrypto_unit_digest)
        or not _valid_digest(generation_unit_digest)
        or webcrypto_unit_digest == generation_unit_digest
    ):
        raise WebShellAcceptanceError("reattachment source-unit conformance digest was invalid")
    first_stable = matches_release_contract(
        context.lock, context.captures["integration_contract"].sha256
    )
    if first_stable:
        endpoint_observations = require_installed_binding_denials(context)
    else:
        endpoint_observations = {
            "consumed_challenge_rejected": True,
            "invalid_proof_rejected": True,
        }
    with safari_phase(context) as browser:
        _ordinary_reload_and_key_loss(context, browser)
        _proof_negatives(context, browser, browser_proofs=not first_stable)
        _genuine_storage_unavailability(context, browser)
        _same_home_restart(context, browser)
        session_evidence = browser.evidence()

    return phase_evidence(
        "reattachment",
        {
            "binding_preserved_on_reload": True,
            "binding_preserved_on_same_home_restart": True,
            **endpoint_observations,
            "wrong_origin_rejected": True,
            "lost_key_requires_pairing": True,
            "unavailable_storage_blocks_pairing_and_renewal": True,
            "legacy_generation_close_unit_sha256": generation_unit_digest,
            "legacy_webcrypto_unavailable_unit_sha256": webcrypto_unit_digest,
            "source_unit_negative_count": 2,
            "shutdown_count": 5,
        },
        webdriver_sessions=(session_evidence,),
    )


def _ordinary_reload_and_key_loss(context: AcceptanceContext, browser: BrowserPhase) -> None:
    with installed_web_shell(context) as product, _visited_origin(browser, product) as launch:
        _open_paired(browser, launch)
        before = browser.require_storage_postcondition(record_required=True)
        browser.driver.refresh()
        _require_renewed(browser, launch, before.binding_digest)

        browser.clear_origin_storage()
        browser.driver.refresh()
        require_authority_state(browser, ready=False)
        require_scrubbed_url(browser, origin=launch.origin)
        require_requests(browser, ())
        browser.require_storage_postcondition(record_required=False)


def _proof_negatives(
    context: AcceptanceContext, browser: BrowserPhase, *, browser_proofs: bool = True
) -> None:
    with installed_web_shell(context) as product, _visited_origin(browser, product) as launch:
        _open_paired(browser, launch)
        browser.require_storage_postcondition(record_required=True)
        wrong_origin = request(
            launch.origin,
            "POST",
            "/api/v2/shell/browser-bindings/registration-challenges",
            body=b"{}",
            headers={"Origin": "http://127.0.0.1:1", "Content-Type": "application/json"},
        )
        _require_wrong_origin(wrong_origin)
        if not browser_proofs:
            return
        refusal_script = (
            Path(__file__).parents[1] / "web_shell/runtime_harness/binding_refusal.js"
        ).read_text(encoding="utf-8")
        refused = browser.driver.execute_async_script(
            webdriver_script(refusal_script),
            timeout_seconds=BROWSER_COMMAND_SECONDS,
        )
        if refused is not True:
            raise WebShellAcceptanceError("installed browser-binding proof refusal failed")


def _require_wrong_origin(response: HttpObservation) -> None:
    response.require_no_store()
    body = response.json_object()
    if (
        response.status != 403
        or body.get("retryable") is not False
        or body
        != {
            "schema": "shell.browser_binding.error.v2",
            "version": 2,
            "code": "origin_mismatch",
            "message": "The trusted Shell origin is required.",
            "retryable": False,
        }
    ):
        raise WebShellAcceptanceError("installed browser-binding origin refusal was invalid")


def _genuine_storage_unavailability(context: AcceptanceContext, browser: BrowserPhase) -> None:
    with installed_web_shell(context) as product, _visited_origin(browser, product) as launch:
        browser.make_storage_genuinely_unavailable()
        browser.driver.navigate(launch.url(path="/developer"))
        require_authority_state(browser, ready=False)
        require_scrubbed_url(browser, origin=launch.origin)
        require_requests(browser, ("handoff", "presenter"))
        browser.require_storage_genuinely_unavailable()
        browser.driver.refresh()
        require_authority_state(browser, ready=False)
        require_scrubbed_url(browser, origin=launch.origin)
        require_requests(browser, ())
        browser.require_storage_genuinely_unavailable()


def _same_home_restart(context: AcceptanceContext, browser: BrowserPhase) -> None:
    with installed_web_shell_workspace(context) as workspace, ExitStack() as cleanup:
        with workspace.launch() as first:
            origin = first.launch.origin
            browser.preflight_origin(origin)
            cleanup.callback(browser.clear_origin_storage)
            _open_paired(browser, first.launch)
            before = browser.require_storage_postcondition(record_required=True)
            # Leave the application document before shutdown, preserving the origin's binding.
            browser.driver.navigate(first.launch.plain_url(path="/missing.js"))
        workspace.require_quiescent()
        with workspace.launch() as second:
            if second.launch.origin != origin:
                raise WebShellAcceptanceError(
                    "installed Shell changed its stable origin on restart"
                )
            browser.driver.navigate(second.launch.plain_url(path="/developer"))
            _require_renewed(browser, second.launch, before.binding_digest)
            cleanup.close()
        workspace.require_quiescent()


def _open_paired(browser: BrowserPhase, launch: TrustedLaunch) -> None:
    browser.driver.navigate(launch.url(path="/developer"))
    require_authority_state(browser, ready=True)
    require_scrubbed_url(browser, origin=launch.origin)
    require_requests(browser, PAIRING_REQUESTS)


def _require_renewed(browser: BrowserPhase, launch: TrustedLaunch, before: str | None) -> None:
    require_authority_state(browser, ready=True)
    require_scrubbed_url(browser, origin=launch.origin)
    require_requests(browser, RENEWAL_REQUESTS)
    after = browser.require_storage_postcondition(record_required=True)
    if not _valid_digest(before) or after.binding_digest != before:
        raise WebShellAcceptanceError("installed browser binding changed during renewal")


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


def _valid_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


__all__ = ("run",)
