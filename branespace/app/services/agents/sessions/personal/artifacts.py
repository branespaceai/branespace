"""Private input and generated artifacts under selected conversation custody."""

import base64
from collections.abc import Sequence

from branespace.app.services.agents.sessions.contracts.dtos import AgentSessionArtifactContent
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _require_claimed_record,
    _require_current_claim,
)
from branespace.app.services.agents.sessions.personal.storage import (
    personal_operation,
    personal_turn_session,
)
from branespace.app.services.artifacts.graph import (
    require_artifact_relation,
    require_owned_artifact_version,
    require_owned_generated_artifact,
)
from branespace.app.services.artifacts.publication import (
    CORE_ARTIFACT_BRANE_TYPE,
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
    CORE_ARTIFACT_VERSION_BRANE_TYPE,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_authors_artifacts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnOutputArtifact,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.tools.currentness import (
    FunctionToolAttachmentFacts,
)
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


def require_attachments(service, context, attachments, *, record=None):
    require_private_attachments(
        service.app_home,
        context.session,
        context.principal_scope,
        attachments,
        record=record,
    )


def require_private_attachments(home, storage, principal_scope, attachments, *, record=None):
    objects = LocalObjectStore(root=home / "objects")
    try:
        for item in attachments:
            graph_sequence = require_owned_artifact_version(
                storage,
                principal_scope,
                artifact_id=item.artifact_id,
                version_id=item.artifact_version_id,
                content_object_id=item.content_object_id,
            )
            if record is not None:
                event = require_artifact_relation(
                    storage,
                    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
                    (
                        RelationParticipant("turn", RelationTargetType.BRANE, record.turn_id, 1),
                        RelationParticipant(
                            "artifact_version",
                            RelationTargetType.BRANE,
                            item.artifact_version_id,
                            2,
                        ),
                    ),
                )
                if (
                    graph_sequence >= event.sequence
                    or event.sequence >= record.accepted_event_sequence
                ):
                    raise ResourceAuthorityError("Attachment relation follows turn acceptance.")
            metadata = objects.inspect_metadata(ObjectId(item.content_object_id))
            if metadata.size_bytes != item.size_bytes:
                raise ObjectStoreIntegrityError("Artifact content size differs.")
    except ResourceAuthorityError, OSError, ObjectNotFoundError, ObjectStoreIntegrityError:
        if record is not None:
            raise AgentSessionUnavailable(
                "Accepted private attachment content is unavailable."
            ) from None
        raise AgentSessionConflict("Exact private attachment content is unavailable.") from None


def _read(objects, item):
    try:
        content = objects.get_bounded(ObjectId(item.content_object_id), max_bytes=item.size_bytes)
        if content is None or len(content) != item.size_bytes:
            raise ObjectStoreIntegrityError("Artifact content size differs.")
        return content
    except OSError, ObjectNotFoundError, ObjectStoreIntegrityError:
        raise AgentSessionUnavailable("Accepted attachment content is unavailable.") from None


def read_private_attachment_blocks(*, home, storage, principal_scope, record):
    """Read exact accepted material within the caller's current authority snapshot."""
    require_private_attachments(home, storage, principal_scope, record.attachments, record=record)
    objects = LocalObjectStore(root=home / "objects")
    return tuple(
        {
            "type": "artifact",
            "artifact_id": item.artifact_id,
            "artifact_version_id": item.artifact_version_id,
            "content_object_id": item.content_object_id,
            "display_name": item.display_name,
            "media_type": item.media_type,
            "size_bytes": item.size_bytes,
            "encoding": "base64",
            "data": base64.b64encode(_read(objects, item)).decode("ascii"),
        }
        for item in record.attachments
    )


def read_submitted_request_blocks(
    service, *, claimed, generation_id, authority_revalidator=None, include_cancellation=False
):
    from .projections import inspected_turn_text, require_session, submitted_text_in_snapshot

    _require_claimed_record(claimed, generation_id=generation_id)
    contextual = (
        claimed.execution_profile == AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
    )
    if contextual and not callable(authority_revalidator):
        raise AgentSessionUnavailable("Contextual input authority is unavailable.")
    if not contextual and not claimed.attachments:
        with personal_operation("Submitted contextual content could not be read."):
            selected = inspected_turn_text(
                service, claimed.conversation_id, claimed.turn_id, include_progress=False
            )
        if selected is not NotImplemented:
            facts, blocks = selected
            if (
                include_cancellation
                and facts.turn.state is AgentSessionTurnState.CANCELLATION_REQUESTED
            ):
                from branespace.app.services.agents.sessions.lifecycle.command_support import (
                    _require_current_generation,
                )

                _require_current_generation(
                    facts.turn, claimed=claimed, generation_id=generation_id
                )
                return (), True
            _require_current_claim(facts.turn, claimed=claimed, generation_id=generation_id)
            material = tuple({"type": "text", "text": text} for text in blocks[0])
            return (material, False) if include_cancellation else material
    with (
        personal_operation("Submitted contextual content could not be read."),
        personal_turn_session(service._execution, readonly=not contextual) as context,
    ):
        require_session(context, claimed.conversation_id, turn_id=claimed.turn_id)
        current = context.turns.require(claimed.turn_id)
        if (
            include_cancellation
            and current.conversation_id == claimed.conversation_id
            and current.state is AgentSessionTurnState.CANCELLATION_REQUESTED
        ):
            from branespace.app.services.agents.sessions.lifecycle.command_support import (
                _require_current_generation,
            )

            _require_current_generation(current, claimed=claimed, generation_id=generation_id)
            return (), True
        _require_current_claim(current, claimed=claimed, generation_id=generation_id)
        if current.conversation_id != claimed.conversation_id:
            raise AgentSessionConflict("Submitted content belongs to another conversation.")
        if contextual:
            authority_revalidator(context.session, context.scope)
            require_session(context, claimed.conversation_id, turn_id=claimed.turn_id)
            if context.turns.require(claimed.turn_id) != current:
                raise AgentSessionUnavailable(
                    "The durable personal turn changed before disclosure."
                )
        submitted, error = submitted_text_in_snapshot(service, context, current)
        if error is not None:
            raise AgentSessionUnavailable("Submitted contextual text is unavailable.")
        material = [{"type": "text", "text": text} for text in submitted]
        material.extend(
            read_private_attachment_blocks(
                home=service.app_home,
                storage=context.session,
                principal_scope=context.principal_scope,
                record=current,
            )
        )
        return (tuple(material), False) if include_cancellation else tuple(material)


def read_output_artifacts(context, record):
    if record.state is not AgentSessionTurnState.COMPLETED:
        return ()
    event = context.session.events.get_event(record.latest_event_id)
    artifacts = completion_artifact_facts(record, event)
    for artifact in artifacts:
        require_owned_generated_artifact(
            context.session,
            context.principal_scope,
            artifact=artifact,
            turn_id=record.turn_id,
            completion_sequence=event.sequence,
        )
    return artifacts


def completion_artifact_facts(record, event):
    """Decode completion metadata before its independently owned artifacts are released."""
    identities = {
        "turn_id": record.turn_id,
        "conversation_id": record.conversation_id,
        "output_message_id": record.output_message_id,
        "output_content_object_id": record.output_content_object_id,
        "agent_run_invocation_id": record.agent_run_invocation_id,
        "job_id": record.job_id,
        "run_id": record.run_id,
        "move_id": record.move_id,
    }
    if (
        event is None
        or event.event_type != AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE
        or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or event.sequence != record.latest_event_sequence
        or any(event.payload.get(key) != value for key, value in identities.items())
    ):
        raise AgentSessionUnavailable("Generated artifact completion proof is unavailable.")
    raw = event.payload.get("output_artifacts")
    if raw is None and not agent_run_execution_profile_authors_artifacts(record.execution_profile):
        return ()
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)) or len(raw) > 4:
        raise AgentSessionUnavailable("Generated artifact metadata is unavailable.")
    try:
        artifacts = tuple(AgentSessionTurnOutputArtifact(**dict(item)) for item in raw)
    except TypeError, ValueError, AgentSessionTurnValidationError:
        raise AgentSessionUnavailable("Generated artifact metadata is unavailable.") from None
    if (
        tuple(item.position for item in artifacts) != tuple(range(1, len(artifacts) + 1))
        or len({item.artifact_version_id for item in artifacts}) != len(artifacts)
        or sum(item.size_bytes for item in artifacts)
        > AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES
    ):
        raise AgentSessionUnavailable("Generated artifact bounds are unavailable.")
    return artifacts


def read_acquired_artifacts(service, context, record):
    from branespace.app.services.agents.sessions.projections.acquired_artifacts import (
        read_acquired_artifacts as read,
    )

    return read(
        storage=context.session,
        principal_scope=context.principal_scope,
        app_home=service.app_home,
        record=record,
    )


def _selected_item(service, context, record, artifact_version_id):
    item = next(
        (item for item in record.attachments if item.artifact_version_id == artifact_version_id),
        None,
    )
    if item is not None:
        require_attachments(service, context, (item,), record=record)
        return item
    item = next(
        (
            item
            for item in (
                *read_output_artifacts(context, record),
                *read_acquired_artifacts(service, context, record),
            )
            if item.artifact_version_id == artifact_version_id
        ),
        None,
    )
    if item is None:
        raise AgentSessionNotFound("Agent session artifact was not found.")
    return item


def _private_turn(service, context, session_id, turn_id):
    from .projections import inspect_turn, require_session

    session = require_session(context, session_id)
    if session.archived:
        raise AgentSessionNotFound("Agent session was not found.")
    record = inspect_turn(service, context, turn_id)
    if record is None or record.conversation_id != session_id:
        raise AgentSessionNotFound("Agent session turn was not found.")
    return record


def read_artifact_content(service, *, session_id, turn_id, artifact_version_id):
    from .projections import _uses_selected_view

    with personal_operation("Personal artifact could not be read."):
        with personal_turn_session(
            service._execution, readonly=True, profiles=service._execution.view_profiles
        ) as context:
            record = _private_turn(service, context, session_id, turn_id)
            if not _uses_selected_view(service, record):
                service._execution.require_legacy()
            item = _selected_item(service, context, record, artifact_version_id)
            history = context.session.history.require_current(context.session.admitted_history)
            principal = context.principal_scope
        content = _read(LocalObjectStore(root=service.app_home / "objects"), item)
        with personal_turn_session(
            service._execution, readonly=True, profiles=service._execution.view_profiles
        ) as context:
            context.session.history.require_current(history)
            current = _private_turn(service, context, session_id, turn_id)
            if (
                context.principal_scope != principal
                or current != record
                or _selected_item(service, context, current, artifact_version_id) != item
            ):
                raise AgentSessionUnavailable("Personal artifact authority changed.")
        return AgentSessionArtifactContent(
            session_id=session_id,
            turn_id=turn_id,
            artifact_id=item.artifact_id,
            artifact_version_id=item.artifact_version_id,
            content_object_id=item.content_object_id,
            display_name=item.display_name,
            media_type=item.media_type,
            content=content,
        )


def require_attachment_facts(facts, request):
    if type(facts) is not FunctionToolAttachmentFacts:
        raise ValueError("function_tool_currentness_attachment_invalid")
    item, principal = facts.attachment, request.expected_principal
    if facts.ownership is None or (
        facts.ownership.resource_id,
        facts.ownership.principal_id,
        facts.ownership.private_space_id,
    ) != (item.artifact_id, principal.principal_id, principal.private_space_id):
        raise ValueError("function_tool_currentness_attachment_invalid")
    creations = {event.id: event for event in facts.creation_events}
    relations = {relation.relation_type: relation for relation in facts.relations}
    events = {event.id: event for event in facts.relation_events}
    if (
        len(facts.creation_events) != 2
        or len(creations) != 2
        or len(facts.relations) != 3
        or len(relations) != 3
        or len(facts.relation_events) != 3
        or len(events) != 3
    ):
        raise ValueError("function_tool_currentness_attachment_invalid")
    sequences = []
    for brane, identifier, kind in (
        (facts.artifact, item.artifact_id, CORE_ARTIFACT_BRANE_TYPE),
        (facts.version, item.artifact_version_id, CORE_ARTIFACT_VERSION_BRANE_TYPE),
    ):
        if brane is None or brane.id != identifier:
            raise ValueError("function_tool_currentness_attachment_invalid")
        event = creations.get(brane.source_event_id)
        require_brane_fact(brane, event, brane_type=kind)
        sequences.append(event.sequence)
    selected = []
    for kind, participants in (
        (
            CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
            (
                RelationParticipant("artifact", RelationTargetType.BRANE, item.artifact_id, 1),
                RelationParticipant(
                    "version", RelationTargetType.BRANE, item.artifact_version_id, 2
                ),
            ),
        ),
        (
            CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                RelationParticipant(
                    "version", RelationTargetType.BRANE, item.artifact_version_id, 1
                ),
                RelationParticipant(
                    "content", RelationTargetType.OBJECT, item.content_object_id, 2
                ),
            ),
        ),
        (
            CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
            (
                RelationParticipant(
                    "turn", RelationTargetType.BRANE, request.expected_turn.turn_id, 1
                ),
                RelationParticipant(
                    "artifact_version", RelationTargetType.BRANE, item.artifact_version_id, 2
                ),
            ),
        ),
    ):
        relation = relations.get(kind)
        event = None if relation is None else events.get(relation.source_event_id)
        require_relation_fact(relation, event, relation_type=kind, participants=participants)
        selected.append(event.sequence)
    version, content, accepted = selected
    if (
        max(sequences) >= version
        or sequences[1] >= content
        or max(version, content) >= accepted
        or accepted >= request.expected_turn.accepted_event_sequence
    ):
        raise ValueError("function_tool_currentness_attachment_invalid")
