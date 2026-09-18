"""Shared bounded product fixture for direct and independent accessibility probes."""

from __future__ import annotations

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases.agentic_ui import AgenticUi
from tools.web_shell_acceptance_phases.live_activity_ollama import (
    ScriptedOllama,
    happy_scenario,
)

ACCESSIBILITY_FIXTURE_SCENARIOS = tuple(f"accessibility_review_{index}" for index in range(9))
_GOAL_PREFIX = "Review exact keyboard and semantic navigation common subject"


def prepare_accessibility_semantic_fixture(
    ui: AgenticUi,
    peer: ScriptedOllama,
    *,
    model_id: str,
) -> tuple[str, ...]:
    """Create nine related sessions so complete targets exceed six decorations."""

    for scenario in ACCESSIBILITY_FIXTURE_SCENARIOS:
        peer.enqueue(happy_scenario(model_id=model_id, name=scenario))
    session_ids: list[str] = []
    for index, scenario in enumerate(ACCESSIBILITY_FIXTURE_SCENARIOS):
        session_id = ui.session_id() if index == 0 else ui.open_new_session()
        if index > 0:
            ui.wait_authority_active()
        _complete_turn(
            ui,
            peer,
            scenario=scenario,
            goal=f"{_GOAL_PREFIX} {index}",
        )
        session_ids.append(session_id)
    if ui.session_id() != session_ids[-1] or len(set(session_ids)) != len(
        ACCESSIBILITY_FIXTURE_SCENARIOS
    ):
        raise WebShellAcceptanceError("accessibility review session changed")
    return tuple(session_ids)


def _complete_turn(
    ui: AgenticUi,
    peer: ScriptedOllama,
    *,
    scenario: str,
    goal: str,
) -> None:
    if ui.transcript().states:
        raise WebShellAcceptanceError("accessibility review fixture session was not fresh")
    ui.set_goal(goal)
    previous = ui.submit()
    peer.wait_held(scenario)
    peer.release(scenario)
    peer.wait_completed(scenario)
    if ui.wait_terminal(previous_turn_count=previous) != "completed":
        raise WebShellAcceptanceError("accessibility review fixture turn did not complete")
    ui.latest_output()


__all__ = (
    "ACCESSIBILITY_FIXTURE_SCENARIOS",
    "prepare_accessibility_semantic_fixture",
)
