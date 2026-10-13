"""Inspect canonical acquired snapshots without selecting them for another turn."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.runs.sequential.execution.terminal.acquisition_integrity import (
    require_acquisition_facts,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_contracts import (
    SequentialMoveFactEvidence,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.tools.execution.artifact_custody import (
    ACQUIRED_ARTIFACT_RELATION,
    ARTIFACT_ACQUIRED_EVENT,
    AcquiredRunArtifact,
    RunArtifactCustodyIdentity,
)
from branespace.app.services.artifacts.graph import require_owned_artifact_version
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.models.model_inference_contextual import (
    MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES,
    MAX_CONTEXTUAL_ARTIFACTS,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
    ComputerArtifactAcquisitionTerminal,
    validate_acquisition_move_metadata,
)
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)

_UNAVAILABLE = "Acquired file metadata could not be verified."
ACQUIRED_ARTIFACT_PROFILES = (
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)


def read_acquired_artifacts(
    *,
    app_home: Path,
    record: AgentSessionTurnRecord,
    storage,
    principal_scope,
) -> tuple[AgentSessionTurnAttachment, ...]:
    """Return only exact committed snapshots, independent of final Run success."""
    if record.execution_profile not in ACQUIRED_ARTIFACT_PROFILES:
        return ()
    if record.job_id is None or record.run_id is None:
        return ()
    try:
        storage.ownership.require_private_scope(principal_scope)
    except Exception:
        raise AgentSessionUnavailable(_UNAVAILABLE) from None
    events, relations, runtime = storage.events, storage.relations, storage.runtime
    facts = events.list_events_for_run_by_type(
        run_id=record.run_id, event_type=ARTIFACT_ACQUIRED_EVENT, limit=MAX_CONTEXTUAL_ARTIFACTS + 1
    )
    if len(facts) > MAX_CONTEXTUAL_ARTIFACTS:
        raise AgentSessionUnavailable(_UNAVAILABLE)
    acquired = []
    operations: set[str] = set()
    versions: set[str] = set()
    try:
        for event in facts:
            payload = dict(event.payload)
            artifact = AcquiredRunArtifact(**payload.pop("artifact"), acquisition_event_id=event.id)
            schema_version = payload.pop("schema_version")
            if type(schema_version) is not int or schema_version != 1:
                raise ValueError
            identity = RunArtifactCustodyIdentity(**payload)
            if (
                (identity.turn_id, identity.job_id, identity.run_id, identity.actor_id)
                != (
                    record.turn_id,
                    record.job_id,
                    record.run_id,
                    record.selection.agent_provider_plugin_id,
                )
                or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
                or event.actor_id != identity.actor_id
                or event.sequence <= record.accepted_event_sequence
                or artifact.position != len(record.attachments) + len(acquired) + 1
                or artifact.acquisition_operation_id in operations
                or artifact.artifact_version_id in versions
            ):
                raise ValueError
            _require_snapshot_receipt(events, relations, runtime, record, event, identity, artifact)
            relation = relations.get_relation(artifact.relation_id)
            relation_event = (
                None if relation is None else events.get_event(relation.source_event_id)
            )
            require_relation_fact(
                relation,
                relation_event,
                relation_type=ACQUIRED_ARTIFACT_RELATION,
                participants=_participants(record.turn_id, artifact),
            )
            turn = storage.branes.get_brane(record.turn_id)
            turn_event = None if turn is None else events.get_event(turn.source_event_id)
            require_brane_fact(turn, turn_event, brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE)
            graph_sequence = require_owned_artifact_version(
                storage,
                principal_scope,
                artifact_id=artifact.artifact_id,
                version_id=artifact.artifact_version_id,
                content_object_id=artifact.content_object_id,
            )
            if (
                not max(graph_sequence, turn_event.sequence)
                < relation_event.sequence
                < event.sequence
            ):
                raise ValueError
            attachment = artifact.attachment()
            stored = LocalObjectStore(root=app_home / "objects").inspect_metadata(
                ObjectId(attachment.content_object_id)
            )
            if stored.size_bytes != attachment.size_bytes:
                raise ValueError
            acquired.append(attachment)
            operations.add(artifact.acquisition_operation_id)
            versions.add(artifact.artifact_version_id)
        if (
            sum(item.size_bytes for item in (*record.attachments, *acquired))
            > MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES
        ):
            raise ValueError
        if len(record.attachments) + len(acquired) > MAX_CONTEXTUAL_ARTIFACTS:
            raise ValueError
    except Exception as exc:
        raise AgentSessionUnavailable(_UNAVAILABLE) from exc
    return tuple(acquired)


def _require_snapshot_receipt(
    events, relations, runtime, record, acquired_event, identity, artifact
):
    terminals = events.list_events_for_run_by_type(
        run_id=record.run_id,
        event_type=ACQUISITION_TERMINAL_EVENT_TYPE,
        operation_id=artifact.acquisition_operation_id,
        limit=2,
    )
    if len(terminals) != 1:
        raise ValueError
    terminal = terminals[0]
    receipt = ComputerArtifactAcquisitionTerminal(terminal.payload).payload
    if (
        receipt["state"] != "acquired"
        or receipt["content_commitment"] != "sha256:" + artifact.content_object_id
        or receipt["content_size_bytes"] != artifact.size_bytes
        or receipt["source_binding_digest"] != artifact.source_binding_digest
        or receipt["binding_digest"] != identity.binding_digest
        or receipt["job_id"] != record.job_id
        or terminal.sequence >= acquired_event.sequence
    ):
        raise ValueError
    intent = events.get_event(receipt["intent_event_id"])
    move = runtime.get_move(receipt["move_id"])
    if (
        intent is None
        or move is None
        or move.state is not MoveState.COMPLETED
        or move.move_type != COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE
    ):
        raise ValueError
    metadata = validate_acquisition_move_metadata(move.payload)
    if metadata["binding_digest"] != identity.binding_digest:
        raise ValueError
    linked = relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=move.id,
        relation_types=(ACQUISITION_RELATION_TYPE,),
        limit=2,
    )
    if len(linked) != 1:
        raise ValueError
    require_acquisition_facts(
        SequentialMoveFactEvidence(
            move=move,
            selection_event_id=None,
            intent_event_id=intent.id,
            started_event_id=None,
            terminal_event_id=terminal.id,
            trace_event_id=None,
            relation_id=linked[0].id,
        ),
        by_id={intent.id: intent, terminal.id: terminal},
        relations=relations,
        metadata={"agent_provider_plugin_id": identity.actor_id},
        move_metadata=metadata,
        expected_job_id=record.job_id,
    )


def _participants(turn_id, artifact):
    return tuple(
        RelationParticipant(role=role, target_type=kind, target_id=value, position=index)
        for index, (role, kind, value) in enumerate(
            (
                ("turn", RelationTargetType.BRANE, turn_id),
                ("artifact", RelationTargetType.BRANE, artifact.artifact_id),
                ("version", RelationTargetType.BRANE, artifact.artifact_version_id),
                ("content", RelationTargetType.OBJECT, artifact.content_object_id),
            ),
            1,
        )
    )
