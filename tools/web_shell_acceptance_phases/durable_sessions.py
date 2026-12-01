"""Durable Agentic-session acceptance phase."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Mapping

from tools.web_shell.acceptance.agentic_ui import AgenticUi, Transcript
from tools.web_shell.acceptance.onboarding_system_ui import ProductUi
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext, phase_evidence
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import safari_phase
from tools.web_shell.runtime_harness.runtime import installed_web_shell_workspace


def _exercise_durable_sessions(
    ui: AgenticUi,
    *,
    hard_restart: Callable[[str], AgenticUi],
) -> dict[str, object]:
    """Exercise every effect through the public Shell and retain no content."""

    ui.wait_ready()
    session_id = ui.wait_session()
    ui.wait_authority_required()
    ui.authorize()

    ui.set_goal(
        "Complete this durable-session acceptance turn and return a short response. "
        f"Fixture {secrets.token_hex(16)}."
    )
    first_count = ui.submit()
    if ui.wait_latest_state({"completed"}, previous_turn_count=first_count) != "completed":
        raise WebShellAcceptanceError("durable Agentic completion was not observed")
    original = ui.transcript()
    _require_completed_transcript(original, turns=first_count + 1)

    ui.navigate_away_and_back()
    if ui.transcript() != original:
        raise WebShellAcceptanceError("Agentic navigation changed durable transcript")
    ui.refresh()
    ui.wait_session(session_id)
    if ui.transcript() != original:
        raise WebShellAcceptanceError("Agentic reload changed durable transcript")

    title = "Acceptance durable session"
    ui.rename_active(title)
    ui.archive_active(title)
    ui.restore_archived(title, session_id=session_id)
    ui.wait_latest_state({"completed"}, previous_turn_count=first_count)
    if ui.wait_session() != session_id or ui.transcript() != original:
        raise WebShellAcceptanceError("Agentic archive restoration changed session truth")
    ui.close_active(title)
    ui.refresh()
    ui.wait_session(session_id)
    if ui.active_title() != title or ui.transcript() != original:
        raise WebShellAcceptanceError("Agentic tab close changed durable session truth")

    ui.install_lost_turn_response_fault()
    ui.set_goal(
        f"Complete this response-loss acceptance turn once. Fixture {secrets.token_hex(16)}."
    )
    ambiguous_count = ui.submit()
    if (
        ui.wait_latest_state({"completed"}, previous_turn_count=ambiguous_count) != "completed"
        or ui.turn_mutation_count() != 1
    ):
        raise WebShellAcceptanceError("Agentic ambiguous acceptance did not reconcile once")
    reconciled = ui.transcript()
    if len(reconciled.states) != ambiguous_count + 1:
        raise WebShellAcceptanceError("Agentic ambiguity changed the accepted turn count")
    ui.refresh()
    ui.wait_session(session_id)
    if ui.transcript() != reconciled:
        raise WebShellAcceptanceError("Agentic ambiguity reconciliation was not durable")

    ui.set_goal(
        "Use the local computer to run the single command pwd and report its result. "
        "Request the computer operation now so I can review it. "
        f"Fixture {secrets.token_hex(16)}."
    )
    cancellation_count = ui.submit()
    ui.wait_latest_state({"running"}, previous_turn_count=cancellation_count)
    ui.reload_running_turn_at_computer_review(session_id)
    ui.wait_latest_state({"running"}, previous_turn_count=cancellation_count)
    ui.stop_active_turn()
    if ui.wait_terminal(previous_turn_count=cancellation_count) != "cancelled":
        raise WebShellAcceptanceError("Agentic cancellation did not settle as cancelled")

    ui.resume_empty_queue(after="cancelled")
    before_restart = ui.transcript()
    ui.set_goal(
        f"Remain active long enough for hard-restart acceptance. Fixture {secrets.token_hex(16)}."
    )
    restart_count = ui.submit()
    ui.wait_latest_state({"running"}, previous_turn_count=restart_count)
    restarted = hard_restart(session_id)
    restarted.wait_ready()
    restarted.wait_session(session_id)
    if (
        restarted.wait_latest_state(
            {"outcome_unknown"},
            previous_turn_count=restart_count,
        )
        != "outcome_unknown"
    ):
        raise WebShellAcceptanceError("hard Core restart did not preserve uncertainty")
    after_restart = restarted.transcript()
    if (
        after_restart.user[:-1] != before_restart.user
        or after_restart.assistant[:-1] != before_restart.assistant
        or after_restart.states[:-1] != before_restart.states
    ):
        raise WebShellAcceptanceError("hard Core restart changed earlier session truth")
    restarted.refresh()
    restarted.wait_session(session_id)
    if restarted.transcript() != after_restart:
        raise WebShellAcceptanceError("hard Core restart redispatched uncertain work")

    return {
        "ambiguous_mutation_attempt_count": 1,
        "ambiguous_redispatch_count": 0,
        "archive_restore_preserved": True,
        "cancellation_terminal_visible": True,
        "completed_terminal_visible": True,
        "hard_restart_outcome_unknown_visible": True,
        "hard_restart_redispatch_count": 0,
        "navigation_preserved": True,
        "reload_reattached": True,
        "rename_preserved": True,
        "tab_close_was_not_archive": True,
        "terminal_text_restored_exactly": True,
    }


def _require_completed_transcript(transcript: Transcript, *, turns: int) -> None:
    if (
        len(transcript.user) != turns
        or len(transcript.assistant) != turns
        or transcript.states != ("completed",) * turns
        or not transcript.user[-1].strip()
        or not transcript.assistant[-1].strip()
    ):
        raise WebShellAcceptanceError("durable Agentic transcript was incomplete")


def run(context: AcceptanceContext) -> Mapping[str, object]:
    with installed_web_shell_workspace(context) as workspace:
        workspace.prepare_ollama_agentic_profile()
        with safari_phase(context) as browser:
            product = workspace.launch()
            product_ui = ProductUi(browser)
            core_loss_orphans = 0
            try:
                product_ui.open(product.launch)
                ui = AgenticUi(browser)

                def hard_restart(_session_id: str) -> AgenticUi:
                    nonlocal core_loss_orphans, product, product_ui
                    product_ui.finish_session()
                    loss = product.force_core_loss()
                    core_loss_orphans = loss.orphan_child_count + loss.orphan_listener_count
                    workspace.require_quiescent()
                    product = workspace.launch()
                    product_ui = ProductUi(browser)
                    product_ui.open(product.launch)
                    return AgenticUi(browser)

                observations = _exercise_durable_sessions(
                    ui,
                    hard_restart=hard_restart,
                )
                session_evidence = product_ui.finish_session()
            finally:
                product.close()
        cleanup = workspace.require_quiescent()

    return phase_evidence(
        "durable_sessions",
        {
            **observations,
            "core_loss_orphan_count": core_loss_orphans,
            "fresh_product_process_count": 2,
            "orphan_child_count": cleanup.orphan_child_count,
            "orphan_listener_count": cleanup.orphan_listener_count,
        },
        webdriver_sessions=[session_evidence],
    )


__all__ = ("run",)
