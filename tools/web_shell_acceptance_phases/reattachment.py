"""Real installed-product reload and reattachment acceptance phase."""

from __future__ import annotations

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
    ReattachmentProof,
    ResponseSecretCustody,
    post_reattachment_proof,
    require_reattachment_result,
)
from tools.web_shell_acceptance_phases.runtime import (
    InstalledWebShell,
    TrustedLaunch,
    installed_web_shell,
    installed_web_shell_workspace,
)
from tools.web_shell_acceptance_phases.source_conformance import (
    require_same_origin_generation_conformance,
    require_webcrypto_unavailable_conformance,
)

_BOOTSTRAP_PATHS_SCRIPT = "".join(
    (
        "return performance.getEntriesByType('resource').map(entry=>{",
        "try{return new URL(entry.name).pathname;}catch{return '';}}).filter(path=>",
        "path==='/api/v1/shell/authority-handoff'||",
        "path==='/api/v1/shell/presenter-sessions'||",
        "path==='/api/v1/shell/session-reattachments'||",
        "path==='/api/v1/shell/session-reattachments/proofs');",
    )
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
    shutdown_count = 0
    with safari_phase(context) as browser:
        _successful_rotation(context, browser)
        shutdown_count += 1
        negative_count = _proof_negatives(context, browser)
        shutdown_count += 1
        _genuine_storage_unavailability(context, browser)
        shutdown_count += 1
        _core_restart_requires_fresh_launch(context, browser)
        shutdown_count += 2
        session_evidence = browser.evidence()

    return phase_evidence(
        "reattachment",
        {
            "absolute_expiry_preserved": True,
            "core_restart_requires_fresh_launch": True,
            "genuine_storage_unavailable": True,
            "real_browser_negative_count": negative_count + 2,
            "rotation_count": 2,
            "shutdown_count": shutdown_count,
            "same_origin_generation_unit_sha256": generation_unit_digest,
            "source_unit_negative_count": 2,
            "webcrypto_unavailable_unit_sha256": webcrypto_unit_digest,
        },
        webdriver_sessions=(session_evidence,),
    )


def _successful_rotation(context: AcceptanceContext, browser: BrowserPhase) -> None:
    with installed_web_shell(context) as product:
        launch = product.launch
        with _visited_origin(browser, product):
            browser.driver.navigate(launch.url(path="/developer"))
            require_authority_state(browser, ready=True)
            require_scrubbed_url(browser, origin=launch.origin)
            before = browser.require_storage_postcondition(record_required=True)

            browser.driver.refresh()
            require_authority_state(browser, ready=True)
            require_scrubbed_url(browser, origin=launch.origin)
            _require_reload_request_shape(browser, expect_proof=True)
            after = browser.require_storage_postcondition(record_required=True)
            if (
                before.id_digest == after.id_digest
                or before.key_probe_digest == after.key_probe_digest
                or before.expiry_digest != after.expiry_digest
            ):
                raise WebShellAcceptanceError("Safari reattachment rotation was invalid")


def _proof_negatives(context: AcceptanceContext, browser: BrowserPhase) -> int:
    with installed_web_shell(context) as product:
        launch = product.launch
        with _visited_origin(browser, product):
            browser.driver.navigate(launch.url(path="/developer"))
            require_authority_state(browser, ready=True)
            require_scrubbed_url(browser, origin=launch.origin)
            browser.require_storage_postcondition(record_required=True)
            proof = browser.sign_reattachment_proof(expected_origin=launch.origin)

            wrong_origin = post_reattachment_proof(
                launch.origin,
                proof,
                request_origin="http://127.0.0.1:1",
            )
            _require_proof_rejection(wrong_origin, proof=proof)

            rotated = post_reattachment_proof(launch.origin, proof)
            rotated_custody = require_reattachment_result(
                rotated,
                expected_origin=launch.origin,
            )

            replay = post_reattachment_proof(launch.origin, proof)
            _require_proof_rejection(
                replay,
                proof=proof,
                response_secrets=rotated_custody,
            )
            proof = None

            browser.driver.refresh()
            require_authority_state(browser, ready=False)
            require_scrubbed_url(browser, origin=launch.origin)
            _require_reload_request_shape(browser, expect_proof=True)
            browser.require_storage_postcondition(record_required=False)
    return 3


def _genuine_storage_unavailability(
    context: AcceptanceContext,
    browser: BrowserPhase,
) -> None:
    with installed_web_shell(context) as product:
        launch = product.launch
        with _visited_origin(browser, product):
            browser.make_storage_genuinely_unavailable()
            browser.driver.navigate(launch.url(path="/developer"))
            require_authority_state(browser, ready=True)
            require_scrubbed_url(browser, origin=launch.origin)
            browser.require_storage_genuinely_unavailable()

            browser.driver.refresh()
            require_authority_state(browser, ready=False)
            require_scrubbed_url(browser, origin=launch.origin)
            _require_reload_request_shape(browser, expect_proof=False)
            browser.require_storage_genuinely_unavailable()


def _core_restart_requires_fresh_launch(
    context: AcceptanceContext,
    browser: BrowserPhase,
) -> None:
    with installed_web_shell_workspace(context) as workspace:
        with workspace.launch() as first, _visited_origin(browser, first):
            browser.driver.navigate(first.launch.url(path="/developer"))
            require_authority_state(browser, ready=True)
            require_scrubbed_url(browser, origin=first.launch.origin)
            browser.require_storage_postcondition(record_required=True)
        workspace.require_quiescent()

        with workspace.launch() as second, _visited_origin(browser, second):
            browser.driver.navigate(second.launch.plain_url(path="/developer"))
            require_authority_state(browser, ready=False)
            require_scrubbed_url(browser, origin=second.launch.origin)
            _require_reload_request_shape(browser, expect_proof=False)
            browser.require_storage_postcondition(record_required=False)

            browser.driver.navigate(second.launch.url(path="/developer"))
            require_authority_state(browser, ready=True)
            require_scrubbed_url(browser, origin=second.launch.origin)
            _require_initial_request_shape(browser)
            browser.require_storage_postcondition(record_required=True)
        workspace.require_quiescent()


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


def _require_reload_request_shape(browser: BrowserPhase, *, expect_proof: bool) -> None:
    value = browser.driver.execute_script(_BOOTSTRAP_PATHS_SCRIPT)
    expected = ["/api/v1/shell/session-reattachments/proofs"] if expect_proof else []
    if value != expected:
        raise WebShellAcceptanceError("Safari reload request shape was invalid")


def _require_initial_request_shape(browser: BrowserPhase) -> None:
    value = browser.driver.execute_script(_BOOTSTRAP_PATHS_SCRIPT)
    if value != [
        "/api/v1/shell/authority-handoff",
        "/api/v1/shell/presenter-sessions",
        "/api/v1/shell/session-reattachments",
    ]:
        raise WebShellAcceptanceError("Safari restart handoff order was invalid")


def _require_proof_rejection(
    response: HttpObservation,
    *,
    proof: ReattachmentProof,
    response_secrets: ResponseSecretCustody | None = None,
) -> None:
    response.require_no_store()
    if response.status != 401:
        raise WebShellAcceptanceError("installed Shell reattachment rejection was invalid")
    if proof.appears_in(response.body) or (
        response_secrets is not None and response_secrets.appears_in(response.body)
    ):
        raise WebShellAcceptanceError("installed Shell reattachment rejection disclosed material")


def _valid_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


__all__ = ("run",)
