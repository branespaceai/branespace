"""Direct real-Safari and independently signed accessibility acceptance row."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress

from tools.web_shell.acceptance.accessibility_fixture import (
    ACCESSIBILITY_FIXTURE_SCENARIOS,
    prepare_accessibility_semantic_fixture,
)
from tools.web_shell.acceptance.agentic_ui import AgenticUi
from tools.web_shell.acceptance.live_activity_ollama import (
    scripted_ollama,
)
from tools.web_shell.acceptance.onboarding_system_ui import ProductUi
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext, phase_evidence
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.first_stable_review import SCOPE_DIGEST, deferred_review
from tools.web_shell.accessibility.web_shell_accessibility_coordinates import (
    accessibility_review_coordinates,
)
from tools.web_shell.accessibility.web_shell_accessibility_probe import (
    run_fixed_accessibility_probe,
)
from tools.web_shell.accessibility.web_shell_accessibility_review import (
    CHECK_IDS,
    validate_signed_accessibility_owner_review_bytes,
)
from tools.web_shell.runtime_harness.browser import safari_phase
from tools.web_shell.runtime_harness.runtime import installed_web_shell_workspace


def run(context: AcceptanceContext) -> Mapping[str, object]:
    """Run the selected ordinary functional or fully reviewed accessibility profile."""

    captures = context.captures
    review = None
    if not deferred_review(context.lock, captures):
        coordinates = accessibility_review_coordinates(context)
        review = validate_signed_accessibility_owner_review_bytes(
            captures["accessibility_review"].contents,
            captures["accessibility_review_signature"].contents,
            expected_coordinates=coordinates,
        )
        if review.signature_sha256 != captures["accessibility_review_signature"].sha256:
            raise WebShellAcceptanceError("Web Shell accessibility signature changed")

    model_id, model_digest = _locked_inference_coordinate(context)
    with (
        scripted_ollama(
            model_id=model_id,
            model_digest=model_digest,
            model_lock=context.lock,
            semantic_turns=True,
        ) as peer,
        installed_web_shell_workspace(context) as workspace,
        safari_phase(context) as browser,
    ):
        profile = workspace.prepare_ollama_agentic_profile(
            scripted_ollama_base_url=peer.base_url,
        )
        if profile.model_id != model_id or profile.endpoint_kind != "scripted_loopback":
            raise WebShellAcceptanceError("accessibility installed profile was invalid")
        with workspace.launch() as product:
            product_ui = ProductUi(browser)
            product_ui.open(product.launch)
            try:
                ui = AgenticUi(browser)
                ui.wait_ready()
                ui.wait_session()
                ui.wait_authority_required()
                ui.authorize()
                if review is None and browser.reduced_motion is not False:
                    raise WebShellAcceptanceError(
                        "first stable accessibility requires ordinary Safari"
                    )
                session_ids = prepare_accessibility_semantic_fixture(ui, peer)
                motion_mode = "reduced_motion" if browser.reduced_motion else "ordinary_motion"
                direct_observations = (
                    run_fixed_accessibility_probe(browser, motion_mode=motion_mode)
                    if review is not None
                    else {}
                )
                direct_session = product_ui.finish_session()
            except BaseException:
                with suppress(BaseException):
                    browser.clear_origin_storage()
                raise
        provider = peer.observation()
        lifecycle = workspace.require_quiescent()
        if provider.completed_scenario_count != len(ACCESSIBILITY_FIXTURE_SCENARIOS):
            raise WebShellAcceptanceError("accessibility fixture provider count changed")

    if review is None:
        return phase_evidence(
            "accessibility",
            {
                "direct_completed_conversations": len(session_ids),
                "direct_final_answers_checked": len(session_ids),
                "ordinary_motion_observed": direct_session["reduced_motion"] is False,
                "independent_review_scope_sha256": SCOPE_DIGEST,
                "orphan_child_count": lifecycle.orphan_child_count,
                "orphan_listener_count": lifecycle.orphan_listener_count,
                "provider_scenario_count": provider.completed_scenario_count,
            },
            webdriver_sessions=(direct_session,),
        )
    signed_sessions = review.signed_review_sessions
    return phase_evidence(
        "accessibility",
        {
            **{f"direct_{name}_sha256": digest for name, digest in direct_observations.items()},
            "direct_probe_check_count": len(direct_observations),
            "direct_reduced_motion": direct_session["reduced_motion"],
            "independent_check_count": len(CHECK_IDS),
            "manual_review_passed": True,
            "orphan_child_count": lifecycle.orphan_child_count,
            "orphan_listener_count": lifecycle.orphan_listener_count,
            "provider_scenario_count": provider.completed_scenario_count,
            "review_probe_ordinary_sha256": review.probe_evidence_sha256[0],
            "review_probe_reduced_sha256": review.probe_evidence_sha256[1],
            "review_signature_sha256": review.signature_sha256,
            "reviewer_key_fingerprint": review.reviewer_key_fingerprint,
            "signed_probe_run_count": len(signed_sessions),
        },
        webdriver_sessions=(direct_session,),
        signed_review_sessions=signed_sessions,
    )


def _locked_inference_coordinate(context: AcceptanceContext) -> tuple[str, str]:
    models = context.lock.get("models")
    inference = models.get("inference") if type(models) is dict else None
    if type(inference) is not dict:
        raise WebShellAcceptanceError("accessibility locked inference model is unavailable")
    model_id = inference.get("model_id")
    digest = inference.get("manifest_sha256")
    if (
        type(model_id) is not str
        or not model_id
        or model_id != model_id.strip()
        or len(model_id.encode("utf-8")) > 255
        or type(digest) is not str
        or len(digest) != 71
        or not digest.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in digest[7:])
    ):
        raise WebShellAcceptanceError("accessibility locked inference model is invalid")
    return model_id, digest[7:]


__all__ = ("run",)
