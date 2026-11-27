"""Database content and physical artifact references in one native snapshot."""

import json
from contextlib import closing

from branespace.data_layer.common.agent_custody.context_currentness.backup import (
    capture_context_content_relations,
)
from branespace.data_layer.common.tool_results.content import capture_tool_result_relations
from branespace.data_layer.sqlserver.agents.scheduling.backup import (
    capture_schedule_object_relations,
)
from branespace.data_layer.sqlserver.database.statements import iter_rows
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.extensions.domain_record_objects import (
    capture_record_object_relations,
)
from branespace.data_layer.sqlserver.governance.identity.local_identity import (
    SQLServerLocalIdentityStore,
)
from branespace.data_layer.sqlserver.governance.identity.ownership import (
    SQLServerResourceOwnershipStore,
)
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.content import SQLServerStructuredContentStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryCommand, command_kind
from branespace.kernel.domain.agents.inputs.routing import RoutingCommand
from branespace.kernel.domain.agents.inputs.tools import FunctionToolCommand
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    CAPTURE_EVENT,
    input_relation_id,
    require_input_change,
    require_managed_input_record,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    MANAGED_INPUT_CONTENT_SCHEMA_ID,
    PERSONAL_INPUT_CONTENT_SCHEMA_ID,
    PendingInput,
    PendingInputConflict,
    require_personal_input_change,
)
from branespace.kernel.domain.agents.sessions.steering_input_content import SteeringInputCommand
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)

MAX_OBJECT_REFERENCES = 10000
_MESSAGE_CONTENT = "core.message.has_content_object"
_INPUT_CONTENT = "core.conversation.pending_input.content"
_ARTIFACT_VERSION = "core.artifact.has_version"
_ARTIFACT_CONTENT = "core.artifact.has_content_object"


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
        or (relation.relation_type != relation_type)
        or (relation.schema_version != 1)
        or (relation.weight != 1.0)
        or (
            relation.participants
            != (
                _participant("input", record.input_id, RelationTargetType.BRANE, 1),
                _participant(target_role, target, target_type, 2),
            )
        )
    ):
        raise CoreStorageUnavailable("Backup input relation contradicts its canonical facts.")


def _input_schema(connection, transactions, record, event, owner):
    if event.actor_id == owner.principal_id:
        return MANAGED_INPUT_CONTENT_SCHEMA_ID
    if event.actor_id != "local.node.operator":
        raise CoreStorageUnavailable("Backup input content belongs to another authority.")
    # The local actor label alone does not prove private ownership. Require its
    # canonical identity and exclude any conflicting managed capture lineage.
    try:
        identity = SQLServerLocalIdentityStore(connection, transactions=transactions).read()
    except ValueError:
        raise CoreStorageUnavailable("Backup local input identity is unavailable.") from None
    if identity is None or (identity.principal_id, identity.private_space_id) != (
        owner.principal_id,
        owner.private_space_id,
    ):
        raise CoreStorageUnavailable("Backup input content differs from the local owner.")
    origin = native_row(
        connection,
        "SELECT input_id FROM managed_pending_input_origins WHERE input_id=%(1)s",
        (record.input_id,),
    )
    if origin is None:
        origin = native_row(
            connection,
            "SELECT TOP (1) 1 AS found FROM events WHERE event_type=%(1)s "
            "AND JSON_VALUE(payload_json,'$.input_id') "
            "COLLATE Latin1_General_100_BIN2_UTF8=%(2)s",
            (CAPTURE_EVENT, record.input_id),
        )
    if origin is not None:
        raise CoreStorageUnavailable("Backup local input has conflicting managed lineage.")
    return PERSONAL_INPUT_CONTENT_SCHEMA_ID


def _require_input_revisions(snapshot, admitted, owners, schemas):
    """Every body-changing canonical revision requires its exact retained relation."""
    connection = snapshot._connection
    live = native_rows(
        connection,
        "SELECT id FROM branes WHERE brane_type=%(1)s ORDER BY id OFFSET 0 ROWS FETCH NEXT %(2)s ROWS ONLY",
        (INPUT_BRANE, MAX_OBJECT_REFERENCES + 1),
    )
    if len(live) > MAX_OBJECT_REFERENCES:
        raise CoreStorageUnavailable("Backup exceeds its live-input reference bound.")
    previous, required = ({}, set())
    with closing(
        iter_rows(
            connection,
            (
                "SELECT e.* FROM events e JOIN branes b ON b.id=CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$',N'input_id',N'1,2,3"
                "') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$',N'input_id',N'1,2,3') "
                "COLLATE Latin1_General_100_BIN2_UTF8) END WHERE e.event_type=%(1)s AND "
                "b.brane_type=%(2)s ORDER BY e.sequence"
            ),
            (INPUT_EVENT, INPUT_BRANE),
        )
    ) as cursor:
        for row in cursor:
            snapshot.require_active()
            event = _event(row)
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
            if prior is None or record.command_object_id != prior.command_object_id:
                required.add((record.input_id, event.id))
                if len(required) > MAX_OBJECT_REFERENCES:
                    raise CoreStorageUnavailable(
                        "Backup input revision references exceed its bound."
                    )
            previous[record.input_id] = record
    if {row["id"] for row in live} != set(previous) or required != admitted:
        raise CoreStorageUnavailable("Backup historical input content graph is incomplete.")


def _artifact_related(connection, relations, events, kind, role, identity):
    rows = native_rows(
        connection,
        "SELECT TOP (2) r.id FROM relations r JOIN relation_participants p ON p.relation_id=r.id "
        "WHERE r.relation_type=%(1)s AND p.role=%(2)s AND p.target_type='brane' AND p.target_id=%(3)s",
        (kind, role, identity),
    )
    if len(rows) != 1:
        raise CoreStorageUnavailable("Backup artifact graph is missing or ambiguous.")
    relation = relations.get_relation(rows[0]["id"])
    if relation is None:
        raise CoreStorageUnavailable("Backup artifact relation is unavailable.")
    event = events.get_event(relation.source_event_id)
    return relation, event


def _capture_artifact_object_relations(snapshot, *, branes, events, relations, ownership, limit):
    """Return content-relation ID -> (independently owned artifact, physical digest).

    An artifact is its own private resource and can outlive a conversation that
    used it. Conversation deletion does not fabricate artifact deletion authority.
    No path comes from a plugin or an event payload: object IDs remain SHA-256.
    """
    connection = snapshot._connection
    versions = native_rows(
        connection,
        "SELECT id FROM branes WHERE brane_type='core.artifact.version' "
        "ORDER BY id OFFSET 0 ROWS FETCH NEXT %(1)s ROWS ONLY",
        (limit + 1,),
    )
    if len(versions) > limit:
        raise CoreStorageUnavailable("Backup artifact inventory exceeds its reference bound.")
    result, owners, admitted_versions = {}, set(), set()
    for row in versions:
        snapshot.require_active()
        version = branes.get_brane(row["id"])
        created = None if version is None else events.get_event(version.source_event_id)
        require_brane_fact(version, created, brane_type="core.artifact.version")
        parent, parent_event = _artifact_related(
            connection, relations, events, _ARTIFACT_VERSION, "version", version.id
        )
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
        content, content_event = _artifact_related(
            connection, relations, events, _ARTIFACT_CONTENT, "version", version.id
        )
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
        if artifact_id not in owners:
            owned = native_row(
                connection,
                "SELECT * FROM resource_ownerships WHERE resource_id=%(1)s",
                (artifact_id,),
            )
            if owned is None:
                raise CoreStorageUnavailable("Backup artifact has no private owner.")
            owner = ResourceOwnership(**dict(owned))
            ownership.require_private_scope(
                PrincipalScope(owner.principal_id, owner.private_space_id)
            )
            ownership._require_ownership_fact(owner)
            owners.add(artifact_id)
        if content.id in result:
            raise CoreStorageUnavailable("Backup artifact content graph is ambiguous.")
        result[content.id] = (artifact_id, object_id)
        admitted_versions.add((version.id, artifact_id, object_id))
    # Captured command metadata must not smuggle an unattested physical object.
    for row in native_rows(
        connection,
        "SELECT artifact_version_id,artifact_id,content_object_id FROM captured_artifact_versions",
    ):
        snapshot.require_active()
        if (
            tuple(row[key] for key in ("artifact_version_id", "artifact_id", "content_object_id"))
            not in admitted_versions
        ):
            raise CoreStorageUnavailable("Backup captured attachment has no canonical artifact.")
    snapshot.require_active()
    return result


def capture_object_roster(snapshot) -> tuple[tuple[str, str], ...]:
    """Return (private resource, content digest), never a general filesystem inventory.

    Every object relation is accounted for or backup is unavailable. Canonical
    private ownership is verified even for excluded resources; the application
    excludes their sole-reference bodies before copying any object bytes.
    """
    snapshot.require_active()
    connection = snapshot._connection
    transactions = snapshot._transactions
    branes = SQLServerBraneStore(connection, transactions)
    events = SQLServerEventStore(connection, transactions)
    relations = SQLServerRelationStore(connection, transactions)
    ownership = SQLServerResourceOwnershipStore(connection, transactions)
    content_store = SQLServerStructuredContentStore(
        connection, transactions, require_readable=snapshot.require_active
    )
    record_objects = capture_record_object_relations(
        snapshot,
        branes=branes,
        events=events,
        relations=relations,
        ownership=ownership,
        content_store=content_store,
        limit=MAX_OBJECT_REFERENCES,
    )
    schedule_objects = capture_schedule_object_relations(
        snapshot,
        transactions=transactions,
        content_store=content_store,
        ownership=ownership,
        limit=MAX_OBJECT_REFERENCES,
    )
    artifact_objects = _capture_artifact_object_relations(
        snapshot,
        branes=branes,
        events=events,
        relations=relations,
        ownership=ownership,
        limit=MAX_OBJECT_REFERENCES,
    )
    retained_content = capture_tool_result_relations(
        snapshot,
        result_ids=tuple(
            row["id"]
            for row in native_rows(
                connection,
                "SELECT id FROM branes WHERE brane_type='core.plugin_view_result.v1' ORDER BY id "
                "OFFSET 0 ROWS FETCH NEXT %(1)s ROWS ONLY",
                (MAX_OBJECT_REFERENCES + 1,),
            )
        ),
        branes=branes,
        events=events,
        relations=relations,
        ownership=ownership,
        content_store=content_store,
        load_owner=lambda identity: native_row(
            connection, "SELECT * FROM resource_ownerships WHERE resource_id=%(1)s", (identity,)
        ),
        limit=MAX_OBJECT_REFERENCES,
    )
    retained_content.update(
        capture_context_content_relations(
            snapshot,
            dialect="sqlserver",
            ownership=ownership,
            relations=relations,
            events=events,
            content_store=content_store,
            limit=MAX_OBJECT_REFERENCES,
        )
    )
    rows = native_rows(
        connection,
        (
            "SELECT DISTINCT relation_id FROM relation_participants WHERE "
            "target_type='object' ORDER BY relation_id OFFSET 0 ROWS FETCH NEXT %(1)s ROWS "
            "ONLY"
        ),
        (MAX_OBJECT_REFERENCES + 1,),
    )
    if len(rows) > MAX_OBJECT_REFERENCES:
        raise CoreStorageUnavailable("Backup exceeds its qualified object-reference limit.")
    roster, owners, messages, input_receipts = (set(), {}, set(), set())
    admitted_content, input_schemas = set(), {}
    seen_record_relations, seen_artifact_relations, seen_schedule_relations = set(), set(), set()
    for row in rows:
        snapshot.require_active()
        if row["relation_id"] in retained_content:
            retained_content.remove(row["relation_id"])
            continue
        if row["relation_id"] in artifact_objects:
            seen_artifact_relations.add(row["relation_id"])
            roster.add(artifact_objects[row["relation_id"]])
            continue
        if row["relation_id"] in schedule_objects:
            seen_schedule_relations.add(row["relation_id"])
            continue
        if row["relation_id"] in record_objects:
            seen_record_relations.add(row["relation_id"])
            # Exact structured bytes are already part of the database archive.
            # Their verified relation must not make the physical-file copier run.
            continue
        relation = relations.get_relation(row["relation_id"])
        if relation is None or relation.relation_type not in {_MESSAGE_CONTENT, _INPUT_CONTENT}:
            raise CoreStorageUnavailable(
                "Backup contains an unsupported object-reference contract."
            )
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
        event = events.get_event(relation.source_event_id)
        if relation.relation_type == _MESSAGE_CONTENT:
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
            if message.id in messages:
                raise CoreStorageUnavailable("Backup message content ownership is ambiguous.")
            messages.add(message.id)
            parent_rows = native_rows(
                connection,
                (
                    "SELECT TOP (2) r.id FROM relations r JOIN relation_participants m ON "
                    "m.relation_id=r.id WHERE r.relation_type='core.conversation.has_messag"
                    "e' AND m.role='message' AND m.position=2 AND m.target_type='brane' "
                    "AND m.target_id=%(1)s "
                ),
                (message.id,),
            )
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
        else:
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
            if (
                record.input_id != parent.target_id
                or record.command_object_id != object_id
                or input_brane is None
                or (input_brane.brane_type != INPUT_BRANE)
                or (first is None)
                or (first.source != INPUT_SOURCE)
                or (first.event_type != INPUT_EVENT)
                or (first.payload.get("input_id") != record.input_id)
                or (first.payload.get("session_id") != record.session_id)
                or (first.payload.get("revision") != 1)
                or (first.sequence > event.sequence)
                or (first.actor_id != event.actor_id)
            ):
                raise CoreStorageUnavailable("Backup input content provenance is invalid.")
            initial = PendingInput(**dict(first.payload))
            if (
                initial.revision != 1
                or initial.state != "pending"
                or (initial.turn_id is not None)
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
            input_receipts.add((record.input_id, event.id))
            conversation_id = record.session_id
        if conversation_id not in owners:
            owner_row = native_row(
                connection,
                "SELECT * FROM resource_ownerships WHERE resource_id=%(1)s",
                (conversation_id,),
            )
            if owner_row is None:
                raise CoreStorageUnavailable("Backup content has no private owner.")
            owner = ResourceOwnership(**dict(owner_row))
            ownership.require_private_scope(
                PrincipalScope(owner.principal_id, owner.private_space_id)
            )
            ownership._require_ownership_fact(owner)
            conversation = branes.get_brane(conversation_id)
            if conversation is None or conversation.brane_type != "core.conversation":
                raise CoreStorageUnavailable(
                    "Backup content is outside the qualified conversation profile."
                )
            owners[conversation_id] = owner
        if relation.relation_type == _INPUT_CONTENT:
            schema = _input_schema(connection, transactions, record, event, owners[conversation_id])
            if input_schemas.setdefault(record.input_id, schema) != schema:
                raise CoreStorageUnavailable("Backup input changes its ownership contract.")
            if (
                record.mode == "steer"
                and native_row(
                    connection,
                    "SELECT 1 AS found FROM conversation_agent_turns WHERE turn_id=%(1)s AND conversation_id=%(2)s",
                    (record.target_turn_id, conversation_id),
                )
                is None
            ):
                raise CoreStorageUnavailable("Backup steering target is outside its conversation.")
        if relation.relation_type == _MESSAGE_CONTENT:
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
                raise CoreStorageUnavailable(
                    "Backup message database content is unavailable."
                ) from None
        else:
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
                raise CoreStorageUnavailable(
                    "Backup input database content is unavailable."
                ) from None
        admitted_content.add((conversation_id, object_id))
    if retained_content:
        raise CoreStorageUnavailable("Backup retained content graph is incomplete.")
    if seen_artifact_relations != set(artifact_objects):
        raise CoreStorageUnavailable("Backup artifact content relation is unavailable.")
    if seen_schedule_relations != schedule_objects:
        raise CoreStorageUnavailable("Backup schedule content relation is unavailable.")
    if seen_record_relations != set(record_objects):
        raise CoreStorageUnavailable("Backup record content relation is unavailable.")
    live_messages = native_rows(
        connection,
        "SELECT id FROM branes WHERE brane_type='core.message' ORDER BY id OFFSET 0 ROWS FETCH NEXT %(1)s ROWS ONLY",
        (MAX_OBJECT_REFERENCES + 1,),
    )
    if (
        len(live_messages) > MAX_OBJECT_REFERENCES
        or {row["id"] for row in live_messages} != messages
    ):
        raise CoreStorageUnavailable("Backup live message is missing its canonical content graph.")
    _require_input_revisions(snapshot, input_receipts, owners, input_schemas)
    required = native_rows(
        connection,
        (
            "SELECT conversation_id,submitted_content_object_id AS object_id FROM "
            "conversation_agent_turns UNION SELECT conversation_id,output_content_object_id"
            " FROM conversation_agent_turns WHERE output_content_object_id IS NOT NULL "
            "UNION SELECT session_id,command_object_id FROM conversation_pending_inputs "
            "ORDER BY 1,2 OFFSET 0 ROWS FETCH NEXT %(1)s ROWS ONLY"
        ),
        (MAX_OBJECT_REFERENCES + 1,),
    )
    if len(required) > MAX_OBJECT_REFERENCES or any(
        (row["conversation_id"], ObjectId(row["object_id"]).value) not in admitted_content
        for row in required
    ):
        raise CoreStorageUnavailable(
            "Backup content projection lacks its canonical object relation."
        )
    snapshot.require_active()
    return tuple(sorted(roster))
