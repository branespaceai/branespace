"""Shared bounded product fixture for direct and independent accessibility probes."""

from __future__ import annotations

from tools.web_shell.acceptance.agentic_ui import AgenticUi
from tools.web_shell.acceptance.live_activity_ollama import ScriptedOllama
from tools.web_shell.acceptance.semantic_ollama import SemanticScenario
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError

ACCESSIBILITY_FIXTURE_SCENARIOS = tuple(f"accessibility_review_{index}" for index in range(9))
_GOAL_PREFIX = "Review exact keyboard and semantic navigation common subject"


def prepare_accessibility_semantic_fixture(
    ui: AgenticUi,
    peer: ScriptedOllama,
) -> tuple[str, ...]:
    """Create nine related sessions so complete targets exceed six decorations."""

    scenarios = tuple(
        SemanticScenario(scenario, f"{_GOAL_PREFIX} {index}")
        for index, scenario in enumerate(ACCESSIBILITY_FIXTURE_SCENARIOS)
    )
    for scenario in scenarios:
        peer.enqueue(scenario)
    session_ids: list[str] = []
    for index, scenario in enumerate(scenarios):
        session_id = ui.session_id() if index == 0 else ui.open_new_session()
        if index > 0:
            ui.wait_authority_active()
        complete_semantic_turn(ui, peer, scenario, require_fresh=True)
        session_ids.append(session_id)
    if ui.session_id() != session_ids[-1] or len(set(session_ids)) != len(
        ACCESSIBILITY_FIXTURE_SCENARIOS
    ):
        raise WebShellAcceptanceError("accessibility review session changed")
    return tuple(session_ids)


def complete_semantic_turn(
    ui: AgenticUi,
    peer: ScriptedOllama,
    scenario: SemanticScenario,
    *,
    require_fresh: bool = True,
) -> None:
    before = len(ui.transcript().states)
    if require_fresh and before:
        raise WebShellAcceptanceError("accessibility review fixture session was not fresh")
    ui.set_goal(scenario.goal)
    previous = ui.submit()
    if previous != before or ui.wait_terminal(previous_turn_count=previous) != "completed":
        raise WebShellAcceptanceError("accessibility review fixture turn did not complete")
    peer.wait_completed(scenario.name)
    if ui.latest_output() != scenario.output:
        raise WebShellAcceptanceError("semantic fixture final answer did not match its turn")


__all__ = (
    "ACCESSIBILITY_FIXTURE_SCENARIOS",
    "complete_semantic_turn",
    "prepare_accessibility_semantic_fixture",
)
