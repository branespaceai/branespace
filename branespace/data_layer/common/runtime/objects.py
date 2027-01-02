"""Canonical content and provenance checks for native backup object rosters."""

import json
import uuid
from contextlib import closing

from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryCommand, command_kind
from branespace.kernel.domain.agents.inputs.routing import RoutingCommand
from branespace.kernel.domain.agents.inputs.tools import FunctionToolCommand
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    input_relation_id,
    require_input_change,
    require_managed_input_record,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    PERSONAL_INPUT_CONTENT_SCHEMA_ID,
    PendingInput,
    PendingInputConflict,
    require_personal_input_change,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    AgentSessionTurnAttachment,
)
from branespace.kernel.domain.agents.sessions.steering_input_content import SteeringInputCommand
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.operational_failures import (
    OPERATIONAL_FAILURE_BRANE_TYPE,
    OPERATIONAL_FAILURE_EVENT_TYPES,
    OPERATIONAL_FAILURE_SOURCE,
    FailureEvidence,
)
from branespace.kernel.domain.substrate.storage import (
    BackupCapacityExceeded,
    CoreStorageUnavailable,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)
from branespace.kernel.services.status.operational import failure_from_event

_ACQUIRED_ARTIFACT = "core.conversation.turn.acquired_artifact_version"
_FAILURE_EVIDENCE = "core.operational_failure.evidence"
_ARTIFACT_VERSION = "core.artifact.has_version"
_ARTIFACT_CONTENT = "core.artifact.has_content_object"
_INPUT_CONTENT = "core.conversation.pending_input.content"
_MESSAGE_CONTENT = "core.message.has_content_object"


def _participant(role, target, kind, position):
    return RelationParticipant(role, kind, target, position)


def _require_input_relation(
    relation, record, identity_role, target_role, target_type, target, event
):
    relation_type = (
        _INPUT_CONTENT
        if target_type is RelationTargetType.OBJECT
        else "core.conversation.pending_input." + identity_role
    )
    if (
        relation is None
        or relation.id != input_relation_id(record.input_id, identity_role)
        or relation.source_event_id != event.id
        or relation.relation_type != relation_type
        or relation.schema_version != 1
        or relation.weight != 1.0
        or relation.participants
        != (
            _participant("input", record.input_id, RelationTargetType.BRANE, 1),
            _participant(target_role, target, target_type, 2),
        )
    ):
        raise CoreStorageUnavailable("Backup input relation contradicts its canonical facts.")


def _require_input_provenance(record, parent, object_id, input_brane, first, event):
    if (
        record.input_id != parent.target_id
        or record.command_object_id != object_id
        or input_brane is None
        or input_brane.brane_type != INPUT_BRANE
        or first is None
        or first.source != INPUT_SOURCE
        or first.event_type != INPUT_EVENT
        or first.payload.get("input_id") != record.input_id
        or first.payload.get("session_id") != record.session_id
        or first.payload.get("revision") != 1
        or first.sequence > event.sequence
        or first.actor_id != event.actor_id
    ):
        raise CoreStorageUnavailable("Backup input content provenance is invalid.")
    initial = PendingInput(**dict(first.payload))
    if (
        initial.revision != 1
        or initial.state != "pending"
        or initial.turn_id is not None
        or any(
            getattr(initial, field) != getattr(record, field)
            for field in (
                "input_id",
                "session_id",
                "mode",
                "request_digest",
                "target_turn_id",
            )
        )
    ):
        raise CoreStorageUnavailable("Backup input immutable provenance differs.")


def _checked_input_revision(event, previous, owners, schemas):
    record = PendingInput(**dict(event.payload))
    owner = owners.get(record.session_id)
    if (
        event.source != INPUT_SOURCE
        or owner is None
        or event.actor_id
        != (
            "local.node.operator"
            if schemas.get(record.input_id) == PERSONAL_INPUT_CONTENT_SCHEMA_ID
            else owner.principal_id
        )
    ):
        raise CoreStorageUnavailable("Backup input revision has inconsistent authority.")
    prior = previous.get(record.input_id)
    try:
        if schemas.get(record.input_id) == PERSONAL_INPUT_CONTENT_SCHEMA_ID:
            require_personal_input_change(record, prior)
        elif prior is None:
            require_managed_input_record(record)
            if record.revision != 1 or record.state != "pending":
                raise PendingInputConflict("Invalid initial managed input.")
        else:
            require_input_change(record, prior)
    except PendingInputConflict:
        raise CoreStorageUnavailable("Backup input revision history is invalid.") from None
    return record, prior


def _require_message_content(content_store, message, object_id) -> None:
    try:
        raw = content_store.read(
            brane_id=message.id,
            schema_id=MESSAGE_CONTENT_SCHEMA_ID,
            object_id=ObjectId(object_id),
            max_bytes=2**31 - 1,
        )
        if raw is None:
            raise ValueError
        message_content_payload_from_bytes(raw)
    except OSError, ValueError:
        raise CoreStorageUnavailable("Backup message database content is unavailable.") from None


def _require_input_content(content_store, record, schema, object_id) -> None:
    try:
        raw = content_store.read(
            brane_id=record.input_id,
            schema_id=schema,
            object_id=ObjectId(object_id),
            max_bytes=2_000_000,
        )
        if raw is None:
            raise ValueError
        if schema == PERSONAL_INPUT_CONTENT_SCHEMA_ID:
            if record.mode == "steer":
                SteeringInputCommand.from_bytes(raw)
            else:
                kind = command_kind(json.loads(raw))
                parser = {
                    "ordinary_text": OrdinaryCommand,
                    "ordinary": OrdinaryCommand,
                    "function_tools": FunctionToolCommand,
                    "routing": RoutingCommand,
                }[kind]
                parser.from_bytes(raw)
    except OSError, ValueError:
        raise CoreStorageUnavailable("Backup input database content is unavailable.") from None


def _collect_failure_link(relation, pending):
    # Evidence labels are never addresses in the physical object store.
    failure, evidence = relation.participants
    target = evidence.target_id
    identity = uuid.uuid5(uuid.NAMESPACE_URL, f"{relation.source_event_id}:object:{target}")
    if (
        relation.id != str(identity)
        or relation.weight != 1.0
        or relation.schema_version != 1
        or relation.participants
        != (
            _participant("failure", failure.target_id, RelationTargetType.BRANE, 1),
            _participant("evidence", target, RelationTargetType.OBJECT, 2),
        )
    ):
        raise ValueError
    pending.setdefault(failure.target_id, set()).add((relation.source_event_id, target))


def _require_failure_history(snapshot, pending, *, branes, events):
    """Check only affected episodes, in one ordered pass through the status facts."""
    current, after = {}, 0
    while pending:
        snapshot.require_active()
        page = events.list_events_by_type(
            event_types=OPERATIONAL_FAILURE_EVENT_TYPES, after_sequence=after, limit=100
        )
        if not page:
            if any(pending.values()):
                raise ValueError
            pending.clear()
            return
        for event in page:
            if event.sequence <= after:
                raise ValueError
            after = event.sequence
            failure_id = event.payload.get("failure_id")
            if failure_id not in pending or event.source != OPERATIONAL_FAILURE_SOURCE:
                continue
            if event.actor_id is not None or type(event.payload["schema_version"]) is not int:
                raise ValueError
            previous = current.get(failure_id)
            if previous is None:
                if failure_id in current:
                    raise ValueError  # A resolved episode cannot resume.
                brane = branes.get_brane(failure_id)
                if (
                    brane is None
                    or brane.id != failure_id
                    or brane.brane_type != OPERATIONAL_FAILURE_BRANE_TYPE
                    or brane.source_event_id != event.id
                ):
                    raise ValueError
            failure = failure_from_event(event, previous)
            proof = tuple(FailureEvidence(**item) for item in event.payload["evidence"])
            for item in failure.evidence + proof:
                if item.target_type is RelationTargetType.OBJECT:
                    pending[failure_id].discard((event.id, item.target_id))
            # Later revisions can drop all object labels. Keep just the latest
            # state per linked episode, or a marker once the episode resolves.
            current[failure_id] = failure if failure.active else None


def _require_acquisition_origin(
    turn_id, artifact_id, created, acquired, *, branes, events, relations
):
    # Compare historical ownership facts. Live access can be unavailable after a
    # restore carries a permanent conversation deletion forward.
    def link_to(identity, kind):
        (link,) = relations.list_relations_for_target_by_types(
            target_type="brane", target_id=identity, relation_types=(kind,), limit=2
        )
        fact = events.get_event(link.source_event_id)
        if fact is None or fact.sequence >= acquired.sequence:
            raise ValueError
        return link, fact

    parent, event = link_to(turn_id, "core.conversation.has_turn")
    conversation_id = parent.participants[0].target_id
    require_relation_fact(
        parent,
        event,
        relation_type="core.conversation.has_turn",
        participants=(
            _participant("conversation", conversation_id, RelationTargetType.BRANE, 1),
            _participant("turn", turn_id, RelationTargetType.BRANE, 2),
        ),
    )
    conversation = branes.get_brane(conversation_id)
    origin = None if conversation is None else events.get_event(conversation.source_event_id)
    require_brane_fact(conversation, origin, brane_type="core.conversation")
    if max(created.sequence, origin.sequence) >= event.sequence:
        raise ValueError
    # The artifact graph has already proved its unique private owner.
    owned, _ = link_to(artifact_id, RESOURCE_OWNERSHIP_RELATION_TYPE)
    other, fact = link_to(conversation_id, RESOURCE_OWNERSHIP_RELATION_TYPE)
    require_relation_fact(
        other,
        fact,
        relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
        participants=(
            _participant("resource", conversation_id, RelationTargetType.BRANE, 1),
            *owned.participants[1:],
        ),
    )


def _require_acquired_artifact(relation, event, *, branes, events, relations, artifact_objects):
    # The writer appends acquisition immediately after relation creation in one
    # transaction. Read the next committed row, allowing gaps in sequence numbers.
    rows = events.read_results_after(after_sequence=event.sequence, limit=1)
    acquired = rows[0].event if rows else None
    if (
        acquired is None
        or acquired.sequence <= event.sequence
        or acquired.event_type != "kernel.conversation.turn.artifact_acquired"
        or acquired.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or acquired.actor_id is None
        or acquired.actor_id != event.actor_id
        or acquired.actor_id != acquired.payload["actor_id"]
        or type(acquired.payload["schema_version"]) is not int
        or acquired.payload["schema_version"] != 1
    ):
        raise ValueError
    turn_id = acquired.payload["turn_id"]
    metadata = acquired.payload["artifact"]
    require_correlation_id(metadata["acquisition_operation_id"])
    require_digest(metadata["source_binding_digest"])
    artifact = AgentSessionTurnAttachment(
        **{key: metadata[key] for key in AgentSessionTurnAttachment.__dataclass_fields__}
    )
    version_id = artifact.artifact_version_id
    require_relation_fact(
        relation,
        event,
        relation_type=_ACQUIRED_ARTIFACT,
        participants=(
            _participant("turn", turn_id, RelationTargetType.BRANE, 1),
            _participant("artifact", artifact.artifact_id, RelationTargetType.BRANE, 2),
            _participant("version", version_id, RelationTargetType.BRANE, 3),
            _participant("content", artifact.content_object_id, RelationTargetType.OBJECT, 4),
        ),
    )
    turn = branes.get_brane(turn_id)
    created = None if turn is None else events.get_event(turn.source_event_id)
    require_brane_fact(turn, created, brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE)
    links = relations.list_relations_for_target_by_types(
        target_type="brane",
        target_id=version_id,
        relation_types=(_ARTIFACT_VERSION, _ARTIFACT_CONTENT),
        limit=3,
    )
    by_type = {link.relation_type: link for link in links}
    parent = by_type.get(_ARTIFACT_VERSION)
    content = by_type.get(_ARTIFACT_CONTENT)
    if (
        metadata["relation_id"] != relation.id
        or turn.id != turn_id
        or created.sequence >= event.sequence
        or len(links) != 2
        or parent is None
        or parent.participants[1].target_id != version_id
        or content is None
        or content.participants[0].target_id != version_id
        or artifact_objects.get(content.id) != (artifact.artifact_id, artifact.content_object_id)
    ):
        raise ValueError
    for link in links:
        fact = events.get_event(link.source_event_id)
        if fact is None or fact.id != link.source_event_id or fact.sequence >= event.sequence:
            raise ValueError
    _require_acquisition_origin(
        turn_id,
        artifact.artifact_id,
        created,
        event,
        branes=branes,
        events=events,
        relations=relations,
    )


def _content_reference(relation):
    if relation is None or relation.relation_type not in {_MESSAGE_CONTENT, _INPUT_CONTENT}:
        raise CoreStorageUnavailable("Backup contains an unsupported object-reference contract.")
    participants = relation.participants
    if len(participants) != 2:
        raise CoreStorageUnavailable("Backup content relation is invalid.")
    parent, content = participants
    if (
        content.role != "content"
        or content.target_type is not RelationTargetType.OBJECT
        or content.position != 2
    ):
        raise CoreStorageUnavailable("Backup content reference is invalid.")
    object_id = ObjectId(content.target_id).value
    return parent, content, object_id


def _checked_message(relation, parent, content, event, *, branes, events):
    if (
        parent.role != "message"
        or parent.target_type is not RelationTargetType.BRANE
        or parent.position != 1
    ):
        raise CoreStorageUnavailable("Backup message reference is invalid.")
    message = branes.get_brane(parent.target_id)
    require_brane_fact(
        message,
        None if message is None else events.get_event(message.source_event_id),
        brane_type="core.message",
    )
    require_relation_fact(
        relation, event, relation_type=_MESSAGE_CONTENT, participants=(parent, content)
    )
    return message


def _message_conversation(parent_rows, message, *, relations, events):
    if len(parent_rows) != 1:
        raise CoreStorageUnavailable("Backup message private context is ambiguous.")
    parent_relation = relations.get_relation(parent_rows[0]["id"])
    if parent_relation is None or len(parent_relation.participants) != 2:
        raise CoreStorageUnavailable("Backup conversation relation is invalid.")
    conversation_id = parent_relation.participants[0].target_id
    require_relation_fact(
        parent_relation,
        events.get_event(parent_relation.source_event_id),
        relation_type="core.conversation.has_message",
        participants=(
            _participant("conversation", conversation_id, RelationTargetType.BRANE, 1),
            _participant("message", message.id, RelationTargetType.BRANE, 2),
        ),
    )
    return conversation_id


def _checked_input(
    relation, parent, object_id, event, *, branes, events, relations
) -> PendingInput:
    if (
        parent.role != "input"
        or parent.target_type is not RelationTargetType.BRANE
        or parent.position != 1
    ):
        raise CoreStorageUnavailable("Backup input reference is invalid.")
    if event is None or event.source != INPUT_SOURCE or event.event_type != INPUT_EVENT:
        raise CoreStorageUnavailable("Backup input content has no canonical source.")
    record = PendingInput(**dict(event.payload))
    input_brane = branes.get_brane(record.input_id)
    first = None if input_brane is None else events.get_event(input_brane.source_event_id)
    _require_input_provenance(record, parent, object_id, input_brane, first, event)
    _require_input_relation(
        relation,
        record,
        "content:" + str(record.revision),
        "content",
        RelationTargetType.OBJECT,
        object_id,
        event,
    )
    _require_input_relation(
        relations.get_relation(input_relation_id(record.input_id, "conversation")),
        record,
        "conversation",
        "conversation",
        RelationTargetType.BRANE,
        record.session_id,
        first,
    )
    return record


def _conversation_owner(owner_row, conversation_id, *, branes, ownership) -> ResourceOwnership:
    if owner_row is None:
        raise CoreStorageUnavailable("Backup content has no private owner.")
    owner = ResourceOwnership(**dict(owner_row))
    ownership.require_private_scope(PrincipalScope(owner.principal_id, owner.private_space_id))
    ownership._require_ownership_fact(owner)
    conversation = branes.get_brane(conversation_id)
    if conversation is None or conversation.brane_type != "core.conversation":
        raise CoreStorageUnavailable(
            "Backup content is outside the qualified conversation profile."
        )
    return owner


def _artifact_relation(rows, relations, events):
    if len(rows) != 1:
        raise CoreStorageUnavailable("Backup artifact graph is missing or ambiguous.")
    relation = relations.get_relation(rows[0]["id"])
    if relation is None:
        raise CoreStorageUnavailable("Backup artifact relation is unavailable.")
    event = events.get_event(relation.source_event_id)
    return relation, event


def _artifact_parent(parent, parent_event, version, *, branes, events):
    if len(parent.participants) != 2:
        raise CoreStorageUnavailable("Backup artifact version parent is invalid.")
    artifact_id = parent.participants[0].target_id
    require_relation_fact(
        parent,
        parent_event,
        relation_type=_ARTIFACT_VERSION,
        participants=(
            RelationParticipant("artifact", RelationTargetType.BRANE, artifact_id, 1),
            RelationParticipant("version", RelationTargetType.BRANE, version.id, 2),
        ),
    )
    artifact = branes.get_brane(artifact_id)
    root_fact = None if artifact is None else events.get_event(artifact.source_event_id)
    require_brane_fact(artifact, root_fact, brane_type="core.artifact")
    return artifact_id, root_fact


def _artifact_object_id(content, content_event, version, *, created, root_fact, parent_event):
    if len(content.participants) != 2:
        raise CoreStorageUnavailable("Backup artifact content is invalid.")
    object_id = ObjectId(content.participants[1].target_id).value
    require_relation_fact(
        content,
        content_event,
        relation_type=_ARTIFACT_CONTENT,
        participants=(
            RelationParticipant("version", RelationTargetType.BRANE, version.id, 1),
            RelationParticipant("content", RelationTargetType.OBJECT, object_id, 2),
        ),
    )
    if (
        max(root_fact.sequence, created.sequence) >= parent_event.sequence
        or created.sequence >= content_event.sequence
    ):
        raise CoreStorageUnavailable(
            "Backup artifact relations precede their canonical identities."
        )
    return object_id


def _require_artifact_owner(owned, ownership) -> None:
    if owned is None:
        raise CoreStorageUnavailable("Backup artifact has no private owner.")
    owner = ResourceOwnership(**dict(owned))
    ownership.require_private_scope(PrincipalScope(owner.principal_id, owner.private_space_id))
    ownership._require_ownership_fact(owner)


_RELATION_PAGE_SIZE = 1024


def _object_relation_ids(snapshot, *, dialect, limit, native_rows=None):
    """Read only bounded pages in this snapshot before opening nested driver cursors."""
    bind = ":after_id" if dialect in ("sqlite", "oracle") else "%(after_id)s"
    size = ":page_size" if dialect in ("sqlite", "oracle") else "%(page_size)s"
    end = {
        "oracle": f"FETCH FIRST {size} ROWS ONLY",
        "sqlserver": f"OFFSET 0 ROWS FETCH NEXT {size} ROWS ONLY",
    }.get(dialect, f"LIMIT {size}")
    table = (
        "[__core__].[relation_participants]" if dialect == "sqlserver" else "relation_participants"
    )
    query = f"SELECT DISTINCT relation_id FROM {table} WHERE target_type='object'"
    remaining, after = set(), None
    while True:
        snapshot.require_active()
        parameters = {"page_size": min(_RELATION_PAGE_SIZE, limit - len(remaining) + 1)}
        statement = query
        if after is not None:
            statement += f" AND relation_id > {bind}"
            parameters["after_id"] = after
        statement += f" ORDER BY relation_id {end}"
        if native_rows is None:
            with closing(snapshot._connection.execute(statement, parameters)) as cursor:
                page = cursor.fetchall()
        else:
            page = native_rows(snapshot._connection, statement, parameters)
        if len(remaining) + len(page) > limit:
            raise BackupCapacityExceeded("Backup exceeds its supported object-reference limit.")
        for row in page:
            after = row["relation_id"]
            if type(after) is not str or not after or after in remaining:
                raise CoreStorageUnavailable("Backup object relation identity is invalid.")
            remaining.add(after)
        if len(page) < parameters["page_size"]:
            return remaining


def _iter_content_relations(
    snapshot,
    remaining,
    *,
    branes,
    events,
    relations,
    retained_content,
    artifact_objects,
    schedule_objects,
    record_objects,
):
    """Account for each verified link exactly once before checking the remaining graph."""
    for verified in (retained_content, artifact_objects, schedule_objects, record_objects):
        if not remaining.issuperset(verified):
            raise CoreStorageUnavailable("Backup content relation is missing or ambiguous.")
        remaining.difference_update(verified)
    pending = {}
    try:
        for identity in sorted(remaining):
            snapshot.require_active()
            relation = relations.get_relation(identity)
            if relation is None or relation.id != identity:
                raise ValueError
            if relation.relation_type == _FAILURE_EVIDENCE:
                _collect_failure_link(relation, pending)
            elif relation.relation_type == _ACQUIRED_ARTIFACT:
                event = events.get_event(relation.source_event_id)
                if event is None or event.id != relation.source_event_id:
                    raise ValueError
                _require_acquired_artifact(
                    relation,
                    event,
                    branes=branes,
                    events=events,
                    relations=relations,
                    artifact_objects=artifact_objects,
                )
            else:
                yield relation
        _require_failure_history(snapshot, pending, branes=branes, events=events)
    except EventReadError, TypeError, KeyError, ValueError, IndexError:
        raise CoreStorageUnavailable("Backup object link provenance is invalid.") from None
