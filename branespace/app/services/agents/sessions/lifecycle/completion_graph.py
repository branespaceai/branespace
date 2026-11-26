"""Session completion graph writes inside the caller-owned transaction."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Any

from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_turn_message,
    record_message_graph_with_links,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionUnavailable,
)
from branespace.app.services.artifacts.publication import (
    record_artifact_graph_in_current_transaction,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactDraft,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_AGENT_RUN_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnOutputArtifact,
    turn_event_payload,
)
from branespace.kernel.domain.substrate.branes import (
    RelationDraft,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.objects import (
    StoredObject,
)
from branespace.kernel.ports.substrate.branes import BraneCommands
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership


def _attachment_event_payload(
    attachment: AgentSessionTurnAttachment,
) -> Mapping[str, Any]:
    return {
        "position": attachment.position,
        "artifact_id": attachment.artifact_id,
        "artifact_version_id": attachment.artifact_version_id,
        "content_object_id": attachment.content_object_id,
        "display_name": attachment.display_name,
        "media_type": attachment.media_type,
        "size_bytes": attachment.size_bytes,
    }


def _record_output_artifact_graphs(
    *,
    registry: BraneCommands,
    scope,
    turn_id: str,
    drafts: tuple[AgentRunArtifactDraft, ...],
    stored_objects: tuple[StoredObject, ...],
    actor_id: str | None,
    ownership=None,
    principal_scope=None,
) -> tuple[AgentSessionTurnOutputArtifact, ...]:
    if len(drafts) != len(stored_objects):
        raise AgentSessionUnavailable("Agent Run artifact output custody is incomplete.")
    if drafts and (ownership is None or principal_scope is None):
        raise AgentSessionUnavailable("Artifact output ownership is unavailable.")
    published: list[AgentSessionTurnOutputArtifact] = []
    for draft, stored_object in zip(drafts, stored_objects, strict=True):
        graph = record_artifact_graph_in_current_transaction(
            registry=registry,
            scope=scope,
            stored_object=stored_object,
            actor_id=actor_id,
        )
        record_resource_ownership(
            registry=registry,
            ownership=ownership,
            transaction_scope=scope,
            principal_scope=principal_scope,
            resource_id=graph.artifact.id,
            actor_id=actor_id,
        )
        _create_relation(
            registry,
            scope,
            relation_type=CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
            participants=(
                _participant("turn", RelationTargetType.BRANE, turn_id, 1),
                _participant("artifact", RelationTargetType.BRANE, graph.artifact.id, 2),
                _participant("version", RelationTargetType.BRANE, graph.version.id, 3),
            ),
            actor_id=actor_id,
        )
        published.append(
            AgentSessionTurnOutputArtifact(
                position=draft.position,
                artifact_id=graph.artifact.id,
                artifact_version_id=graph.version.id,
                content_object_id=stored_object.object_id.value,
                display_name=draft.display_name,
                media_type=draft.media_type,
                size_bytes=stored_object.size_bytes,
            )
        )
    return tuple(published)


def _output_artifact_event_payload(
    artifact: AgentSessionTurnOutputArtifact,
) -> Mapping[str, Any]:
    return {
        "position": artifact.position,
        "artifact_id": artifact.artifact_id,
        "artifact_version_id": artifact.artifact_version_id,
        "content_object_id": artifact.content_object_id,
        "display_name": artifact.display_name,
        "media_type": artifact.media_type,
        "size_bytes": artifact.size_bytes,
    }


def _record_turn_execution_relation(
    *,
    registry: BraneCommands,
    scope,
    turn_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    actor_id: str | None,
) -> None:
    _create_relation(
        registry,
        scope,
        relation_type=CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
        actor_id=actor_id,
        participants=(
            _participant("turn", RelationTargetType.BRANE, turn_id, 1),
            _participant("job", RelationTargetType.JOB, job_id, 2),
            _participant("run", RelationTargetType.RUN, run_id, 3),
            _participant("move", RelationTargetType.MOVE, move_id, 4),
        ),
    )


def completion_event_fields(
    message_id,
    content_id,
    artifacts,
    *,
    current,
    actor_id,
    invocation_id,
    job_id,
    run_id,
    move_id,
    terminal_id=None,
    input_ids=(),
):
    return dict(
        event_type=AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
        actor_id=actor_id,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=turn_event_payload(
            dict(
                turn_id=current.turn_id,
                conversation_id=current.conversation_id,
                output_message_id=message_id,
                output_content_object_id=content_id,
                agent_run_invocation_id=invocation_id,
                job_id=job_id,
                run_id=run_id,
                move_id=move_id,
                model_invocation_terminal_event_id=terminal_id,
                model_input_message_ids=list(input_ids),
                previous_revision=current.revision,
                output_artifacts=[_output_artifact_event_payload(item) for item in artifacts],
            )
        ),
    )


def publish_completed_turn_message(
    *,
    turns,
    registry,
    content_store,
    events,
    scope,
    current,
    content,
    fields_for_message,
    timestamp,
    reason,
    job_id,
    run_id,
    move_id,
    preceding_input=None,
    construction_provenance=None,
):
    method = (
        "publish_turn_message"
        if construction_provenance is None
        else "publish_constructed_turn_message"
    )
    publish = getattr(type(turns), method, None)
    if publish is None:
        return NotImplemented
    links = partial(
        _execution_relation_drafts,
        turn_id=current.turn_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
    )
    message = prepare_turn_message(
        current.conversation_id,
        content,
        links,
        preceding_input=preceding_input,
    )
    fields = fields_for_message(message.message_id, content.object_id.value, ())
    return publish(
        turns,
        scope=scope,
        registry=registry,
        content_store=content_store,
        events=events,
        message=message,
        fields=fields,
        previous=current,
        timestamp=timestamp,
        reason=reason,
        **(
            {}
            if construction_provenance is None
            else {"construction_provenance": construction_provenance}
        ),
    )


def record_completed_message_graph(
    *,
    registry,
    scope,
    conversation_id,
    turn_id,
    content,
    content_store,
    job_id,
    run_id,
    move_id,
    actor_id,
    drafts,
    stored_objects,
    ownership,
    principal_scope,
    preceding_input=None,
):
    if len(drafts) != len(stored_objects):
        raise AgentSessionUnavailable("Agent Run artifact output custody is incomplete.")
    links = partial(
        _execution_relation_drafts, turn_id=turn_id, job_id=job_id, run_id=run_id, move_id=move_id
    )
    output, _ = record_message_graph_with_links(
        registry=registry,
        scope=scope,
        conversation_id=conversation_id,
        content=content,
        content_store=content_store,
        actor_id=actor_id,
        links_for_message=None if drafts else links,
        planned_links=True,
        preceding_input=preceding_input,
    )
    if not drafts:
        return output, ()
    # Artifact events precede execution links in the canonical turn history.
    artifacts = _record_output_artifact_graphs(
        registry=registry,
        scope=scope,
        turn_id=turn_id,
        drafts=drafts,
        stored_objects=stored_objects,
        actor_id=actor_id,
        ownership=ownership,
        principal_scope=principal_scope,
    )
    registry.create_relations_in_current_transaction(
        scope=scope,
        actor_id=actor_id,
        relations=links(output.message_id),
    )
    return output, artifacts


def _execution_relation_drafts(output_message_id, *, turn_id, job_id, run_id, move_id):
    return (
        RelationDraft(
            CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
            (
                _participant("turn", RelationTargetType.BRANE, turn_id, 1),
                _participant("message", RelationTargetType.BRANE, output_message_id, 2),
            ),
        ),
        RelationDraft(
            CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
            (
                _participant("turn", RelationTargetType.BRANE, turn_id, 1),
                _participant("job", RelationTargetType.JOB, job_id, 2),
                _participant("run", RelationTargetType.RUN, run_id, 3),
                _participant("move", RelationTargetType.MOVE, move_id, 4),
            ),
        ),
        RelationDraft(
            CORE_MESSAGE_GENERATED_BY_AGENT_RUN_RELATION_TYPE,
            (
                _participant("message", RelationTargetType.BRANE, output_message_id, 1),
                _participant("job", RelationTargetType.JOB, job_id, 2),
                _participant("run", RelationTargetType.RUN, run_id, 3),
                _participant("move", RelationTargetType.MOVE, move_id, 4),
            ),
        ),
    )


def _create_relation(
    registry: BraneCommands,
    scope,
    *,
    relation_type: str,
    participants: tuple[RelationParticipant, ...],
    actor_id: str | None,
):
    return registry.create_relation_in_current_transaction(
        scope=scope,
        relation_type=relation_type,
        participants=participants,
        actor_id=actor_id,
    )


def _participant(
    role: str,
    target_type: RelationTargetType,
    target_id: str,
    position: int,
) -> RelationParticipant:
    return RelationParticipant(
        role=role,
        target_type=target_type,
        target_id=target_id,
        position=position,
    )
