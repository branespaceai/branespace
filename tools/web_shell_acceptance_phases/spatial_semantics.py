"""Installed-product Spatial semantics acceptance in stable Safari."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress

from tools.web_shell.acceptance.accessibility_fixture import complete_semantic_turn
from tools.web_shell.acceptance.agentic_ui import AgenticUi
from tools.web_shell.acceptance.live_activity_ollama import (
    ScriptedOllama,
    scripted_ollama,
)
from tools.web_shell.acceptance.onboarding_system_ui import ProductUi, close_system, open_system
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext, phase_evidence
from tools.web_shell.acceptance.semantic_ollama import SemanticScenario
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.first_stable_review import SCOPE_DIGEST, deferred_review
from tools.web_shell.accessibility.web_shell_accessibility_coordinates import (
    accessibility_review_coordinates,
)
from tools.web_shell.accessibility.web_shell_accessibility_review import (
    ValidatedAccessibilityReview,
    validate_signed_accessibility_owner_review_bytes,
)
from tools.web_shell.runtime_harness.browser import BrowserPhase, require_scrubbed_url, safari_phase
from tools.web_shell.runtime_harness.runtime import InstalledWebShell, installed_web_shell_workspace
from tools.web_shell.spatial_probe.conversation_permissions import authorize_conversation_relevance
from tools.web_shell.spatial_probe.spatial_semantics_probe import SpatialSemanticsProbe
from tools.web_shell_browser_support.web_shell_browser import SafariWebDriver

_SPATIAL_PLUGIN_ID = "ai.branespace.relevance.local_vector"
_SCENARIO_NAMES = (
    "spatial_empty",
    "spatial_candidate_one",
    "spatial_candidate_two",
    "spatial_candidate_three",
    "spatial_full_inventory",
    "spatial_degraded",
    "spatial_recovered",
    "spatial_malformed",
)
_GOAL_PREFIX = "Exact spatial semantic navigation common durable subject"


def run(context: AcceptanceContext) -> Mapping[str, object]:
    """Run functional Spatial in ordinary Safari, with the selected review evidence."""

    captures = context.captures
    scoped = deferred_review(context.lock, captures)
    if scoped:
        reduced_observations = {"independent_review_scope_sha256": SCOPE_DIGEST}
    else:
        coordinates = accessibility_review_coordinates(context)
        review = validate_signed_accessibility_owner_review_bytes(
            captures["accessibility_review"].contents,
            captures["accessibility_review_signature"].contents,
            expected_coordinates=coordinates,
        )
        if review.signature_sha256 != captures["accessibility_review_signature"].sha256:
            raise WebShellAcceptanceError("Spatial accessibility signature changed")
        reduced_observations = _reduced_review_observations(review)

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
        if browser.reduced_motion:
            raise WebShellAcceptanceError(
                "Spatial direct Safari coverage requires genuine ordinary motion"
            )
        profile = workspace.prepare_ollama_agentic_profile(
            scripted_ollama_base_url=peer.base_url,
        )
        if profile.model_id != model_id or profile.endpoint_kind != "scripted_loopback":
            raise WebShellAcceptanceError("Spatial installed profile was invalid")
        for index, scenario in enumerate(_SCENARIO_NAMES):
            peer.enqueue(SemanticScenario(scenario, f"{_GOAL_PREFIX} {index}"))

        first_session: Mapping[str, object]
        with workspace.launch() as product:
            product_ui = ProductUi(browser)
            product_ui.open(product.launch)
            try:
                direct_observations, seeded_sessions = (
                    _exercise_current_spatial_product(browser, peer, first_stable_ordinary=True)
                    if scoped
                    else _exercise_current_spatial_product(browser, peer)
                )
                _disable_spatial_provider(product_ui, product)
            finally:
                first_session = _finish_before_cold_launch(product_ui, product)
        first_cleanup = workspace.require_quiescent()

        with workspace.launch() as product:
            product_ui = ProductUi(browser)
            product_ui.open(product.launch)
            try:
                provider_loss_sha256, provider_loss_query_count = _cold_provider_loss(
                    browser, product_ui, seeded_sessions
                )
            finally:
                final_session = product_ui.finish_session()
        second_cleanup = workspace.require_quiescent()
        provider = peer.observation()

    if (
        first_session.get("session_id_sha256") != final_session.get("session_id_sha256")
        or first_session.get("reduced_motion") is not False
        or final_session.get("reduced_motion") is not False
    ):
        raise WebShellAcceptanceError("Spatial row did not retain one ordinary Safari session")

    return phase_evidence(
        "spatial_semantics",
        {
            **direct_observations,
            **reduced_observations,
            "fresh_installed_launch_count": 2,
            "orphan_child_count": (
                first_cleanup.orphan_child_count + second_cleanup.orphan_child_count
            ),
            "orphan_listener_count": (
                first_cleanup.orphan_listener_count + second_cleanup.orphan_listener_count
            ),
            "provider_loss_no_fabrication_sha256": provider_loss_sha256,
            "provider_loss_query_count": provider_loss_query_count,
            "provider_scenario_count": provider.completed_scenario_count,
        },
        webdriver_sessions=(final_session,),
    )


def _finish_before_cold_launch(ui: ProductUi, product: InstalledWebShell) -> Mapping[str, object]:
    # A running Shell document can reopen its binding database after deletion.
    before = ui.browser.require_storage_postcondition(record_required=True)
    ui.driver.navigate(product.launch.plain_url(path="/missing.js"))
    require_scrubbed_url(ui.browser, origin=product.launch.origin, path="/missing.js")
    if ui.browser.require_storage_postcondition(record_required=True) != before:
        raise WebShellAcceptanceError("Spatial browser binding changed before origin cleanup")
    return ui.finish_session()


def _prepare_desktop_reader_window(driver: SafariWebDriver) -> None:
    def viewport_width() -> int:
        width = driver.execute_script("return window.innerWidth;")
        if type(width) is not int or width <= 0:
            raise WebShellAcceptanceError("Safari did not report a valid viewport width")
        return width

    # The desktop Related reader first appears at 1040 CSS pixels.
    if viewport_width() < 1040:
        driver.set_window_size(width=1440, height=900)
        if viewport_width() < 1040:
            raise WebShellAcceptanceError(
                "Spatial desktop reader requires a 1040 CSS pixel viewport"
            )


def _cold_provider_loss(
    browser: BrowserPhase, product_ui: ProductUi, seeded_sessions: set[str]
) -> tuple[str, int]:
    ui = AgenticUi(browser)
    ui.wait_ready()
    current = ui.wait_session()
    if current not in seeded_sessions:
        raise WebShellAcceptanceError("Cold Spatial workspace did not restore a populated session")
    tab = product_ui.wait_element(".workspace-tab-list [role=tab][aria-selected=false]")
    probe = SpatialSemanticsProbe(browser)
    probe.observe_provider_loss(current)
    # A restored, inactive tab mounts its own workspace when the user selects it.
    ui.driver.click(tab)
    selected = ui.wait_session()
    if selected == current or selected not in seeded_sessions:
        raise WebShellAcceptanceError("Cold Spatial selection did not restore a seeded session")
    ui.wait_ready()
    product_ui.wait_control(
        ".workspace-pane:not([hidden]) .agentic-composer textarea:not([readonly])"
    )
    if "completed" not in ui.transcript().states:
        raise WebShellAcceptanceError("Spatial provider-loss session was not populated")
    return probe.provider_unavailable_after_restart(selected)


def _exercise_current_spatial_product(
    browser: BrowserPhase,
    peer: ScriptedOllama,
    *,
    first_stable_ordinary: bool = False,
) -> tuple[dict[str, object], set[str]]:
    _prepare_desktop_reader_window(browser.driver)
    ui = AgenticUi(browser)
    ui.wait_ready()
    seeded_sessions = {ui.wait_session()}
    ui.wait_authority_required()
    ui.authorize()
    probe = SpatialSemanticsProbe(browser, first_stable_ordinary=first_stable_ordinary)
    probe.install_observer()

    probe.configure_observer("capture")
    _complete_turn(ui, peer, scenario=_SCENARIO_NAMES[0], suffix=0)
    authorize_conversation_relevance(ProductUi(browser), embedding_model=peer.embedding_model_id)
    if probe.wait_projection(expected_state="empty") is not None:
        raise WebShellAcceptanceError("Spatial empty projection exposed targets")
    empty_sha256 = probe.require_no_fabrication(projection_state="current")

    for index, scenario in enumerate(_SCENARIO_NAMES[1:4], start=1):
        seeded_sessions.add(ui.open_new_session())
        ui.wait_authority_active()
        probe.configure_observer("capture")
        _complete_turn(ui, peer, scenario=scenario, suffix=index)
        candidate_inventory = probe.wait_projection(expected_state="ready")
        if candidate_inventory is None:
            raise WebShellAcceptanceError("Spatial candidate projection was empty")
        probe.wait_state("current")

    seeded_sessions.add(ui.open_new_session())
    ui.wait_authority_active()
    probe.configure_observer("capture")
    _complete_turn(ui, peer, scenario=_SCENARIO_NAMES[4], suffix=4)
    inventory = probe.wait_projection(expected_state="ready")
    if inventory is None:
        raise WebShellAcceptanceError("Spatial complete projection was empty")
    observations = probe.require_current_linear(inventory)
    observations.update(probe.require_full_exit_and_acceleration_loss(inventory))

    probe.configure_observer("hold_reject")
    _complete_turn(ui, peer, scenario=_SCENARIO_NAMES[5], suffix=5)
    probe.wait_held_projection()
    refreshing_sha256 = probe.require_stale_inventory(inventory, state="refreshing")
    probe.release_held_projection()
    degraded_sha256 = probe.require_stale_inventory(inventory, state="degraded")
    degraded_no_retry_sha256 = probe.require_no_retry(expected_count=1)

    probe.configure_observer("capture")
    _complete_turn(ui, peer, scenario=_SCENARIO_NAMES[6], suffix=6)
    recovered = probe.wait_projection(expected_state="ready")
    if recovered is None:
        raise WebShellAcceptanceError("Spatial recovery projection was empty")
    probe.require_current_inventory(recovered)
    navigation_sha256 = probe.navigate_exact_target(recovered)

    seeded_sessions.add(ui.open_new_session())
    ui.wait_authority_active()
    probe.configure_observer("malformed")
    _complete_turn(ui, peer, scenario=_SCENARIO_NAMES[7], suffix=7)
    malformed_source = probe.wait_projection(expected_state="ready")
    if malformed_source is None:
        raise WebShellAcceptanceError("Spatial malformed fixture source was empty")
    malformed_sha256 = probe.require_no_fabrication(projection_state="unavailable")
    malformed_no_retry_sha256 = probe.require_no_retry(expected_count=1)

    observations.update(
        {
            "degraded_no_retry_sha256": degraded_no_retry_sha256,
            "degraded_state_sha256": degraded_sha256,
            "empty_no_fabrication_sha256": empty_sha256,
            "exact_target_navigation_sha256": navigation_sha256,
            "malformed_no_fabrication_sha256": malformed_sha256,
            "malformed_no_retry_sha256": malformed_no_retry_sha256,
            "recovered_target_inventory_sha256": recovered.sha256,
            "refreshing_state_sha256": refreshing_sha256,
        }
    )
    return observations, seeded_sessions


def _complete_turn(
    ui: AgenticUi,
    peer: ScriptedOllama,
    *,
    scenario: str,
    suffix: int,
) -> None:
    complete_semantic_turn(
        ui,
        peer,
        SemanticScenario(scenario, f"{_GOAL_PREFIX} {suffix}"),
        require_fresh=suffix not in (5, 6),
    )


def _disable_spatial_provider(ui: ProductUi, product: InstalledWebShell) -> None:
    open_system(ui)
    panel = "#system-panel-plugins:not([hidden])"
    dialog = ".br-dialog-window.plugin-detail-dialog"
    table = f'{dialog} table[aria-label="Technical details"]'
    try:
        ui.click("#system-tab-plugins")
        ui.wait_element(panel)
        search = ui.wait_element(f'{panel} input[type="search"]')
        ui.driver.click(search)
        ui.driver.send_keys(search, _SPATIAL_PLUGIN_ID)
        ui.click(f'{panel} button.plugin-card__open[data-plugin-id="{_SPATIAL_PLUGIN_ID}"]')
        ui.driver.click(ui.wait_control(f"{dialog} button", text="Technical details"))
        ui.wait_element(table)

        def technical_state() -> object:
            return ui.driver.execute_script(
                """const rows = document.querySelectorAll(arguments[0] + ' tr');
                const facts = {};
                for (const row of rows) {
                  const key = row.querySelector('th')?.textContent?.trim();
                  if (!key || Object.hasOwn(facts, key)) return null;
                  facts[key] = row.querySelector('td')?.textContent?.trim();
                }
                return [facts['Plugin ID'], facts.Installed, facts.Enabled, facts.Runtime];""",
                arguments=(table,),
            )

        if technical_state() != [_SPATIAL_PLUGIN_ID, "Yes", "Yes", "Loaded"]:
            raise WebShellAcceptanceError("Selected Spatial vector provider was not running")
        path = f"/api/v1/plugins/{_SPATIAL_PLUGIN_ID}/disable"
        ui.configure_fetch_observer(
            method="POST",
            path=path,
            ambiguous_after_response=False,
            managed_plugin_id=_SPATIAL_PLUGIN_ID,
        )
        with product.expected_runtime_rollover():
            ui.driver.click(ui.wait_control(f"{dialog} button", text="Disable"))
            ui.require_managed_plugin_change(path)
        ui.wait_control(f"{dialog} button", text="Enable")
        if technical_state() != [_SPATIAL_PLUGIN_ID, "Yes", "No", "Not loaded"]:
            raise WebShellAcceptanceError("Selected Spatial vector provider was not disabled")
        ui.click(f'{dialog} button[aria-label="Close plugin details"]')
        ui.wait_hidden(dialog)
    finally:
        with suppress(BaseException):
            close_system(ui)


def _reduced_review_observations(
    review: ValidatedAccessibilityReview,
) -> dict[str, str]:
    sessions = tuple(review.signed_review_sessions)
    reduced_sessions = [session for session in sessions if session.get("reduced_motion") is True]
    value = review.value
    runs = value.get("probe_runs") if type(value) is dict else None
    reduced = runs.get("reduced_motion") if type(runs) is dict else None
    transcript = reduced.get("transcript") if type(reduced) is dict else None
    required = (
        "motion_preference_observed",
        "primary_transcript_operable",
        "related_target_identity_order",
        "related_targets_operable",
        "spatial_entry_blocked",
        "acceleration_unavailable_linear_operation",
        "target_navigation",
    )
    if (
        len(sessions) != 2
        or len(reduced_sessions) != 1
        or type(reduced) is not dict
        or type(transcript) is not dict
        or any(type(transcript.get(name)) is not dict for name in required)
    ):
        raise WebShellAcceptanceError("Spatial signed reduced-motion review is incomplete")
    reduced_session = reduced_sessions[0]
    session_digest = reduced_session.get("session_id_sha256")
    transcript_digest = reduced.get("transcript_sha256")
    probe_digest = reduced.get("evidence_sha256")
    if (
        session_digest != review.signed_review_sessions[1].get("session_id_sha256")
        or probe_digest != review.probe_evidence_sha256[1]
        or not all(
            _valid_digest(item) for item in (session_digest, transcript_digest, probe_digest)
        )
    ):
        raise WebShellAcceptanceError("Spatial signed reduced-motion binding changed")
    observations = {
        "signed_reduced_motion_probe_sha256": probe_digest,
        "signed_reduced_motion_session_sha256": session_digest,
        "signed_reduced_motion_transcript_sha256": transcript_digest,
        "signed_review_signature_sha256": review.signature_sha256,
        "signed_reviewer_key_fingerprint": review.reviewer_key_fingerprint,
    }
    for name in required:
        digest = transcript[name].get("observation_sha256")
        if not _valid_digest(digest):
            raise WebShellAcceptanceError("Spatial signed reduced-motion check changed")
        observations[f"signed_reduced_{name}_sha256"] = digest
    return observations


def _locked_inference_coordinate(context: AcceptanceContext) -> tuple[str, str]:
    models = context.lock.get("models")
    inference = models.get("inference") if type(models) is dict else None
    if type(inference) is not dict:
        raise WebShellAcceptanceError("Spatial locked inference model is unavailable")
    model_id = inference.get("model_id")
    digest = inference.get("manifest_sha256")
    if (
        type(model_id) is not str
        or not model_id
        or model_id != model_id.strip()
        or len(model_id.encode("utf-8")) > 255
        or not _valid_digest(digest)
    ):
        raise WebShellAcceptanceError("Spatial locked inference model is invalid")
    return model_id, digest[7:]


def _valid_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
        and any(character != "0" for character in value[7:])
    )


__all__ = ("run",)
