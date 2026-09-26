"""Exact, content-free evidence for the optional computer artifact read role."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_EVENT_SOURCE,
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
    ComputerArtifactAcquisitionIntent,
    ComputerArtifactAcquisitionTerminal,
    acquisition_relation_participants,
)

from .fact_contracts import (
    SequentialMoveFactEvidence,
    SequentialTerminalIntegrityError,
    SequentialTerminalIntegrityRelations,
    _require_no_relation,
    _require_relation,
)


def require_acquisition_facts(
    facts: SequentialMoveFactEvidence,
    *,
    by_id: Mapping[str, Event],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
    move_metadata: Mapping[str, Any],
    expected_job_id: str,
) -> None:
    if any(
        value is not None
        for value in (
            facts.selection_event_id,
            facts.started_event_id,
            facts.trace_event_id,
            facts.computer_operation,
            facts.computer_reservation_identity,
        )
    ):
        raise SequentialTerminalIntegrityError("artifact acquisition fact shape is invalid.")
    intent = by_id.get(facts.intent_event_id)
    try:
        payload = ComputerArtifactAcquisitionIntent(intent.payload).payload
    except Exception as exc:
        raise SequentialTerminalIntegrityError("artifact acquisition intent is invalid.") from exc
    if (
        type(intent) is not Event
        or intent.event_type != ACQUISITION_INTENT_EVENT_TYPE
        or intent.source != ACQUISITION_EVENT_SOURCE
        or intent.actor_id != metadata["agent_provider_plugin_id"]
        or payload["job_id"] != expected_job_id
        or payload["run_id"] != facts.move.run_id
        or payload["move_id"] != facts.move.id
        or any(payload[key] != value for key, value in move_metadata.items() if key != "schema_id")
    ):
        raise SequentialTerminalIntegrityError("artifact acquisition intent lineage is invalid.")
    terminal = None if facts.terminal_event_id is None else by_id.get(facts.terminal_event_id)
    if terminal is not None:
        try:
            outcome = ComputerArtifactAcquisitionTerminal(terminal.payload).payload
        except Exception as exc:
            raise SequentialTerminalIntegrityError(
                "artifact acquisition terminal is invalid."
            ) from exc
        common = (
            "invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "operation_id",
            "execution_profile",
            "binding_digest",
            "source_binding_digest",
            "request_commitment",
            "read_approval_id",
        )
        if (
            terminal.event_type != ACQUISITION_TERMINAL_EVENT_TYPE
            or terminal.source != ACQUISITION_EVENT_SOURCE
            or terminal.actor_id != intent.actor_id
            or outcome["intent_event_id"] != intent.id
            or any(outcome[key] != payload[key] for key in common)
            or terminal.sequence <= intent.sequence
            or (
                outcome["content_size_bytes"] is not None
                and outcome["content_size_bytes"] > payload["requested_max_bytes"]
            )
        ):
            raise SequentialTerminalIntegrityError(
                "artifact acquisition terminal lineage is invalid."
            )
    if facts.move.state is MoveState.COMPLETED and terminal is not None:
        _require_relation(
            relations,
            facts,
            ACQUISITION_RELATION_TYPE,
            acquisition_relation_participants(
                move_id=facts.move.id, intent_event_id=intent.id, terminal_event_id=terminal.id
            ),
        )
    elif facts.move.state is MoveState.RUNNING and terminal is None:
        _require_no_relation(relations, facts, ACQUISITION_RELATION_TYPE)
    else:
        raise SequentialTerminalIntegrityError("artifact acquisition settlement is unproven.")


def require_acquisition_fact_inventory(
    events: tuple[Event, ...],
    *,
    evidence: tuple[SequentialMoveFactEvidence, ...],
    invocation_id: str,
) -> None:
    expected = {
        event_id
        for facts in evidence
        if facts.move.move_type == COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE
        for event_id in (facts.intent_event_id, facts.terminal_event_id)
        if event_id is not None
    }
    actual = {
        event.id
        for event in events
        if event.event_type in {ACQUISITION_INTENT_EVENT_TYPE, ACQUISITION_TERMINAL_EVENT_TYPE}
        and event.payload.get("invocation_id") == invocation_id
    }
    if actual != expected:
        raise SequentialTerminalIntegrityError("artifact acquisition fact inventory is invalid.")
