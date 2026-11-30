"""Acquire one local transcript view, including its message graph, bytes and Context progress."""

from collections import defaultdict
from sys import modules

from branespace.data_layer.common.agent_custody.context_journal import progress_reads
from branespace.data_layer.common.agent_custody.currentness.invocation_private import (
    decode_private_ownership,
)
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.agent_custody.turns.personal_reads import (
    PersonalTurnReadAdapter,
    _parts,
)
from branespace.data_layer.common.agent_custody.turns.private_owner import (
    private_session_readers_current,
)
from branespace.data_layer.common.transactions.admission import (
    read_history_pin,
    require_physical_schema,
)
from branespace.data_layer.common.transactions.canonical_commands import current_message_content
from branespace.data_layer.common.transactions.fact_readers import (
    closed_components,
    closed_fact_session,
    fixed_fact_program,
)
from branespace.data_layer.common.transactions.phase import require_observation
from branespace.data_layer.common.transactions.query_parts import admitted_records
from branespace.kernel.domain.agents.sessions.personal_turns import (
    require_local_scope,
    require_profiles,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord, validate_uuid
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.domain.substrate.objects import (
    MAX_CONTENT_BATCH_ITEM_BYTES,
    ObjectId,
    verified_structured_content,
)
from branespace.kernel.ports.agents.personal_turns import PersonalTurnViewFacts

_NODE = ("id", "brane_type", "source_event_id", "created_at")
_EDGE = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_MEMBER = ("position", "role", "target_type", "target_id")
_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_SESSION = tuple(AgentSessionRecord.__dataclass_fields__)

# These are the only graph families required by the ordinary local transcript.
_RELATIONS = (
    "core.conversation.has_turn",
    "core.conversation.has_message",
    "core.message.has_content_object",
    "core.conversation.turn.submitted_message",
    "core.conversation.turn.generated_message",
)


def _bounded(native, query, count):
    if native.dialect == "sqlserver":
        return query.replace("SELECT ", f"SELECT TOP ({count}) ", 1)
    return query + (
        f" FETCH FIRST {count} ROWS ONLY" if native.dialect == "oracle" else f" LIMIT {count}"
    )


def _view_parts(native, metadata_select):
    table, bind = native.table, native.bind
    ids = ("conversation_id", "turn_id", "submitted_message_id", "output_message_id")
    nodes = " UNION ".join(
        f"SELECT {name} AS id FROM ctx_turn WHERE {name} IS NOT NULL" for name in ids
    )
    anchors = " UNION ".join(
        f"SELECT {name} AS id FROM ctx_turn WHERE {name} IS NOT NULL" for name in ids[1:]
    )
    kinds = ",".join(bind(f"view_relation_{i}") for i in range(len(_RELATIONS)))
    members = table("relation_participants")
    relations = table("relations")
    join = "CROSS JOIN" if native.dialect == "sqlite" else "JOIN"
    hits = (
        f"SELECT r.id FROM view_anchors a {join} {members} p ON p.target_type='brane' AND p.target_id=a.id "
        f"{join} {relations} r ON r.id=p.relation_id WHERE r.relation_type IN ({kinds}) GROUP BY r.id"
    )
    starts = (
        f"SELECT e.id,{native.identity('operation_id')} AS operation_id,"
        f"ROW_NUMBER() OVER (ORDER BY e.sequence DESC) AS ordinal FROM {table('events')} e "
        f"WHERE e.event_type={bind('view_start_kind')} "
        f"AND ({native.match('parent_operation_id', value=bind('ctx_turn_id'))}) "
        "ORDER BY e.sequence DESC"
    )
    bodies = " UNION ALL ".join(
        f"SELECT {i} AS ordinal,{side}_message_id AS message_id,{side}_content_object_id AS object_id "
        f"FROM ctx_turn WHERE {side}_message_id IS NOT NULL AND conversation_id={bind('view_conversation')} "
        "AND command_origin='local.http' AND EXISTS (SELECT 1 FROM view_metadata)"
        for i, side in enumerate(("submitted", "output"), 1)
    )
    length = {
        "sqlite": "length(CAST(o.payload_text AS BLOB))",
        "postgresql": "octet_length(o.payload_text)",
        "mysql": "OCTET_LENGTH(o.payload_text)",
        "sqlserver": "DATALENGTH(o.payload_text)",
        "oracle": "DBMS_LOB.GETLENGTH(o.payload_text)",
    }[native.dialect]
    maximum = MAX_CONTENT_BATCH_ITEM_BYTES
    # DATALENGTH counts UTF-16 bytes on SQL Server. The original decoder
    # still checks the actual UTF-8 size and content-addressed identity.
    physical = maximum * (2 if native.dialect == "sqlserver" else 1)
    ctes = [
        "view_metadata AS (" + metadata_select + f" AND b.id={bind('view_conversation')})",
        "view_nodes AS (" + nodes + ")",
        "view_anchors AS (" + anchors + ")",
        "view_edges AS (" + _bounded(native, hits, 17) + ")",
        "view_starts AS (" + _bounded(native, starts, 2) + ")",
        "view_bodies AS (" + bodies + ")",
    ]
    # MySQL's unsigned window rank otherwise widens every key in the UNION
    # to DECIMAL, including the integer ordinals of the identity witnesses.
    start_ordinal = "CAST(ordinal AS SIGNED)" if native.dialect == "mysql" else "ordinal"
    keys = [
        "SELECT 'view_metadata' AS record_role,conversation_id AS record_key,0 AS record_position FROM view_metadata",
        "SELECT 'view_node' AS record_role,id AS record_key,0 AS record_position FROM view_nodes",
        f"SELECT 'view_edge' AS record_role,r.id AS record_key,COALESCE(p.position,0) AS record_position "
        f"FROM view_edges r LEFT JOIN {members} p ON p.relation_id=r.id AND p.position<=17",
        f"SELECT 'view_start' AS record_role,id AS record_key,{start_ordinal} AS record_position FROM view_starts",
        "SELECT 'view_body' AS record_role,message_id AS record_key,ordinal AS record_position FROM view_bodies",
    ]
    fields = [
        *(f"vm.{name} AS view_meta_{name}" for name in _SESSION),
        *(f"vn.{name} AS view_node_{name}" for name in _NODE),
        *(f"vr.{name} AS view_edge_{name}" for name in _EDGE),
        *(f"vp.{name} AS view_member_{name}" for name in _MEMBER),
        f"(SELECT COUNT(*) FROM {members} all_members WHERE all_members.relation_id=vr.id) AS view_member_count",
        *(f"ve.{name} AS view_start_{name}" for name in _EVENT),
        "vb.object_id AS view_object",
        "o.object_id AS view_found",
        "o.size_bytes AS view_size",
        f"CASE WHEN o.size_bytes BETWEEN 0 AND {maximum} AND {length}<={physical} THEN o.payload_text END AS view_text",
    ]
    joins = [
        "LEFT JOIN view_metadata vm ON k.record_role='view_metadata' AND vm.conversation_id=k.record_key",
        f"LEFT JOIN {table('branes')} vn ON k.record_role='view_node' AND vn.id=k.record_key",
        f"LEFT JOIN {relations} vr ON k.record_role='view_edge' AND vr.id=k.record_key",
        f"LEFT JOIN {members} vp ON vp.relation_id=vr.id AND vp.position=k.record_position",
        f"LEFT JOIN {table('events')} ve ON k.record_role='view_start' AND ve.id=k.record_key",
        "LEFT JOIN view_bodies vb ON k.record_role='view_body' AND vb.ordinal=k.record_position",
        f"LEFT JOIN {table('structured_content_references')} ref ON ref.brane_id=vb.message_id "
        f"AND ref.object_id=vb.object_id AND ref.schema_id={bind('view_schema')}",
        f"LEFT JOIN {table('structured_content_objects')} o ON o.object_id=ref.object_id",
    ]
    return ctes, keys, fields, joins


def _fields(row, prefix, names):
    return {name: row[prefix + name] for name in names}


def _resources(groups):
    if any(row["view_node_id"] != row["record_key"] for row in groups["view_node"]):
        return NotImplemented
    nodes = tuple(Brane(**_fields(row, "view_node_", _NODE)) for row in groups["view_node"])
    edges = defaultdict(list)
    for row in groups["view_edge"]:
        edges[row["record_key"]].append(row)
    if len(edges) > 16:
        return NotImplemented
    links = []
    for related in edges.values():
        header = related[0]
        if (
            header["view_member_count"] != len(related)
            or not 1 <= len(related) <= 16
            or any(row["view_member_position"] is None for row in related)
        ):
            return NotImplemented
        members = tuple(
            RelationParticipant(**_fields(row, "view_member_", _MEMBER))
            for row in sorted(related, key=lambda item: item["record_position"])
        )
        links.append(Relation(**_fields(header, "view_edge_", _EDGE), participants=members))
    bodies = []
    for row in sorted(groups["view_body"], key=lambda item: item["record_position"]):
        if row["view_object"] != row["view_found"] or row["view_text"] is None:
            return NotImplemented
        key = ObjectId(row["view_object"])
        content = verified_structured_content(key, row["view_size"], row["view_text"])
        bodies.append((row["record_key"], key.value, content))
    return nodes, tuple(links), tuple(bodies)


def acquire_turn_view(
    provider,
    history,
    conversation_id,
    turn_id,
    profiles,
    *,
    dialect,
    graph_adapter,
    include_progress=True,
):
    from branespace.kernel.domain.substrate.branes import BraneValidationError
    from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

    history = read_history_pin(provider.expected_history, history)
    require_profiles(profiles)
    conversation_id = validate_uuid("conversation_id", conversation_id)
    turn_id = validate_uuid("turn_id", turn_id)
    if history.transition_event_id is not None:
        return NotImplemented
    components = closed_components(provider, dialect)
    if not fixed_fact_program(components):
        return NotImplemented
    with closed_fact_session(provider, history, components) as session:
        personal = session.personal_turns
        reader = personal._read_adapter
        metadata = modules.get(type(session.conversations).__module__)
        configuration = (
            vars(metadata).get("_PRIVATE_SESSION_READERS") if metadata is not None else None
        )
        if (
            type(reader) is not PersonalTurnReadAdapter
            or not reader._inventory_program(personal, history)
            or configuration is None
            or not private_session_readers_current(session.conversations, configuration)
            or not current_message_content(session, session.structured_content, dialect=dialect)
            or progress_reads._eligible(
                session,
                dialect,
                history,
                progress_reads._IMPLEMENTATIONS,
                selected_adapter=graph_adapter,
            )
            is None
        ):
            return NotImplemented
        selector = getattr(
            metadata,
            {"sqlite": "_PRIVATE_SESSION_SELECT", "postgresql": "_PRIVATE_SELECT"}.get(
                dialect, "SELECT_PRIVATE_SESSION"
            ),
        )
        native = _Native(dialect)
        parameters = {f"view_relation_{i}": kind for i, kind in enumerate(_RELATIONS)}
        parameters.update(
            view_conversation=conversation_id,
            view_start_kind=CONTEXT_OPERATION_STARTED,
            view_schema=MESSAGE_CONTENT_SCHEMA_ID,
        )
        parts = (
            components.identity_parts(),
            *_parts(
                turn_id,
                None,
                dialect=dialect,
                ownership_columns=reader.ownership._FACT_COLUMNS,
                include_ownership=True,
                new_conversation=conversation_id,
            ),
            (*_view_parts(native, selector), parameters),
        )
        if include_progress:
            parts += progress_reads._parts(
                None,
                conversation_id,
                dialect,
                reader.ownership._FACT_COLUMNS,
                None,
                publication=False,
                turn_lookup=True,
            )

        rows = admitted_records(
            components,
            read=lambda sql, values: components.read(session._connection, sql, values),
            history=history,
            parts=parts,
            maximum_rows=4096,
            independent_owners=True,
        )
        groups = defaultdict(list)
        for row in rows:
            groups[row["record_role"]].append(row)

        def group(prefix):
            return tuple(
                row for role, items in groups.items() if role.startswith(prefix) for row in items
            )

        admission = components.storage_decode(
            group("storage_"),
            expected_identity=history.identity,
            expected_revision=session._expected_revision,
            expected_history=history,
            cursor=None,
        )
        require_observation(
            admission,
            identity=history.identity,
            revision=session._expected_revision,
            history=history,
        )
        require_physical_schema(session._connection, admission)
        identity = components.identity_decode(group("identity_"))
        if identity is None or len(groups["view_metadata"]) != 1 or len(groups["ctx_turn"]) != 1:
            return NotImplemented
        (projected,) = groups["ctx_turn"]
        if (
            projected["ctx_turn_command_origin"] != "local.http"
            or projected["ctx_turn_conversation_id"] != conversation_id
            or groups["ptr_attachment"]
            or len(groups["view_start"]) > 1
        ):
            return NotImplemented
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        require_local_scope(identity, principal)
        owner = decode_private_ownership(
            rows, principal, reader=session.ownership, columns=reader.ownership._FACT_COLUMNS
        )
        if owner is None:
            return NotImplemented
        conversation = session.conversations._session_record(
            _fields(groups["view_metadata"][0], "view_meta_", _SESSION)
        )
        record = reader._decode(personal, rows, principal, history, owner)
        personal._require_selected(record, profiles)
        if record.turn_id != turn_id or conversation.conversation_id != record.conversation_id:
            return NotImplemented
        try:
            resources = _resources(groups)
        except BraneValidationError, ObjectStoreIntegrityError:
            return NotImplemented
        if resources is NotImplemented:
            return NotImplemented
        decode = event_decoder(dialect)
        latest = max(groups["ctx_lifecycle"], key=lambda item: item["record_position"])
        event = decode(_fields(latest, "ctx_event_", _EVENT))
        started, status = None, ()
        if include_progress and groups["view_start"]:
            started = decode(_fields(groups["view_start"][0], "view_start_", _EVENT))
            operation_id = started.payload.get("operation_id")
            if type(operation_id) is not str or operation_id == conversation_id:
                return NotImplemented
            status = progress_reads.decode_progress_events(
                session, principal, conversation_id, operation_id, graph_adapter, rows
            )
            if status is NotImplemented or len(status) > 100:
                return NotImplemented
        return PersonalTurnViewFacts(
            record, conversation, principal, *resources, event, started, status
        )
