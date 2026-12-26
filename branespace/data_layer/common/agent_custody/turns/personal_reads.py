"""One canonical personal-turn acquisition shared by all selected adapters.

The native personal reader still owns admission and policy. This fixed program
joins its projection, lifecycle, attachments and ownership before their pure
validation; no individual getter repeats the acquisition. Custom participants
and restored histories keep their original dispatch.
"""

from importlib import import_module
from sys import modules as loaded_modules
from types import FunctionType

from branespace.data_layer.common.agent_custody.context_currentness.parts import (
    EVENT_FIELDS,
    _personal_parts,
)
from branespace.data_layer.common.agent_custody.currentness.invocation_private import (
    decode_private_ownership,
    private_ownership_parts,
)
from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.agent_custody.turns.private_owner import require_turn_ownership
from branespace.data_layer.common.agent_custody.turns.records import (
    SELECTION_FIELDS,
    TURN_FIELDS,
)
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.agents.sessions.personal_turns import (
    TURN_EVENT_TYPES,
    require_local_scope,
    require_turn_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_ATTACHMENT_FIELDS = tuple(AgentSessionTurnAttachment.__dataclass_fields__)
# Projection1 + lifecycle9 + attachment9 + ownership1/graph4 + witness1.
_MAXIMUM_ROWS = 25
_HISTORY_BATCH_SIZE = 256


def inspect_local_turn(personal, turn_id, *, principal_scope, allowed_profiles, scope):
    """Use the canonical personal read itself to identify local status lookups."""
    adapter = personal._read_adapter
    if type(adapter) is not PersonalTurnReadAdapter:
        return NotImplemented
    with personal._snapshot(principal_scope, allowed_profiles, scope) as current:
        record = adapter.acquire(
            personal,
            turn_id,
            principal_scope,
            current,
            before_sequence=None,
            ownership=None,
            local_inspection=True,
        )
        if record is NotImplemented or record is None:
            return record
        return personal._require_selected(record, allowed_profiles)


def read_personal_turn_set(
    personal, turn_ids, *, conversation_id, principal_scope, allowed_profiles, scope=None
):
    """Exact selected history in one caller-owned observation; no retained proof."""
    if type(turn_ids) is not tuple or len(turn_ids) > 101:
        raise AgentSessionTurnValidationError("Personal turn set exceeds its bound.")
    identities = tuple(dict.fromkeys(validate_uuid("turn_id", identity) for identity in turn_ids))
    conversation_id = validate_uuid("conversation_id", conversation_id)
    with personal._snapshot(principal_scope, allowed_profiles, scope) as current:
        ownership = personal._ownership.get_owned(conversation_id, principal_scope)
        if ownership is None:
            raise AgentSessionTurnValidationError("Conversation is outside the private scope.")
        records = (
            personal._read_adapter.acquire_inventory(
                personal,
                identities,
                principal_scope,
                current,
                ownership,
            )
            if type(personal._read_adapter) is PersonalTurnReadAdapter
            else NotImplemented
        )
        if records is NotImplemented:
            records = tuple(
                personal._read_inventory_record(identity, principal_scope, current, ownership)
                for identity in identities
            )
        result = {}
        for identity, record in zip(identities, records, strict=True):
            if record is not None:
                personal._require_selected(record, allowed_profiles)
                if record.turn_id != identity or record.conversation_id != conversation_id:
                    raise AgentSessionTurnValidationError(
                        "Personal turn set contradicts its owner."
                    )
            result[identity] = record
        return tuple(result[identity] for identity in turn_ids)


def _inventory_rows(connection, identities, *, dialect, page=None):
    """One set of projections, bounded lifecycle facts and attachment witnesses."""
    native = _Native(dialect)
    bind = native.bind
    dual = " FROM dual" if dialect == "oracle" else ""
    if page is None:
        parameters = {f"ptr_id_{i}": value for i, value in enumerate(identities)}
        requested = [
            "requested AS ("
            + " UNION ALL ".join(f"SELECT {bind(name)} AS turn_id{dual}" for name in parameters)
            + ")"
        ]
        bound, order = len(identities), ""
    else:
        from branespace.data_layer.common.agent_custody.turns.candidates import (
            conversation_inventory_parts,
        )

        ctes, selection, parameters = conversation_inventory_parts(
            **page, dialect=dialect, include_sequence=True
        )
        requested = [*ctes, "requested AS (" + selection + ")"]
        bound = page["limit"]
        order = " ORDER BY q.accepted_sequence " + ("DESC" if page["terminal"] else "ASC")
    ctes, statement = inventory_query(native, requested, parameters)
    records = _read(
        connection,
        "WITH " + ",".join(ctes) + " " + statement + order,
        parameters,
        dialect=dialect,
        bound=bound,
    )
    if page is not None:
        identities = tuple(validate_uuid("turn_id", row["inventory_turn_id"]) for row in records)
    return inventory_records(records, identities)


def inventory_query(native, requested, parameters):
    """Select each requested turn, its ordered lifecycle and its attachment evidence."""
    from branespace.data_layer.common.agent_custody.graph_sets.rowsets import (
        oracle_packed_array,
        packed_rows,
    )

    dialect, bind, table = native.dialect, native.bind, native.table
    cohort = "history_transition_id" if dialect == "sqlite" else "history_id"
    fields = (*TURN_FIELDS, *SELECTION_FIELDS, cohort)
    kinds = {f"ptr_kind_{i}": kind for i, kind in enumerate(TURN_EVENT_TYPES)}
    parameters.update(kinds)
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    hint = (
        "/*+ LEADING(q e) USE_NL(e) INDEX(e events_correlation_turn_id) */ "
        if dialect == "oracle"
        else ""
    )
    extent = (
        ",MIN(e.sequence) OVER (PARTITION BY q.turn_id) AS first_sequence,"
        "MAX(e.sequence) OVER (PARTITION BY q.turn_id) AS last_sequence"
        if dialect == "oracle"
        else ""
    )
    lifecycle = (
        "lifecycle AS (SELECT " + hint + "q.turn_id AS selected_turn_id,e.*,ROW_NUMBER() OVER "
        "(PARTITION BY q.turn_id ORDER BY e.sequence) AS ordinal" + extent + " FROM requested q "
        f"{join} {table('events')} e ON (" + native.match("turn_id", value="q.turn_id") + ") "
        "WHERE e.event_type IN (" + ",".join(bind(name) for name in kinds) + "))"
    )
    attachment_fields = (*_ATTACHMENT_FIELDS, "relation_id", "egress_confirmed")
    attachments = (
        "attachments AS (SELECT a.*,ROW_NUMBER() OVER (PARTITION BY a.turn_id "
        f"ORDER BY a.position) AS ordinal FROM {table('conversation_agent_turn_attachments')} a "
        "JOIN requested q ON q.turn_id=a.turn_id)"
    )
    event_fields = tuple((name, "e." + name) for name in (*EVENT_FIELDS, "ordinal"))
    packed_attachments = tuple((name, "a." + name) for name in (*attachment_fields, "ordinal"))
    ctes, joins, hint = [*requested, lifecycle, attachments], "", ""
    if dialect == "oracle":
        # Correlated packing and MIN/MAX reopened the complete lifecycle set
        # for each requested turn. Aggregate each set once; the full extents
        # still include any overflow facts beyond the nine-row denial witness.
        ctes.extend(
            (
                "lifecycle_packed AS (SELECT e.selected_turn_id,MIN(e.first_sequence) AS first_sequence,"
                "MAX(e.last_sequence) AS last_sequence,"
                + oracle_packed_array(event_fields)
                + " AS lifecycle_rows FROM lifecycle e WHERE e.ordinal<=9 GROUP BY e.selected_turn_id)",
                "attachments_packed AS (SELECT a.turn_id,"
                + oracle_packed_array(packed_attachments)
                + " AS attachment_rows FROM attachments a WHERE a.ordinal<=9 GROUP BY a.turn_id)",
            )
        )
        event_rows, attachment_rows = "l.lifecycle_rows", "a.attachment_rows"
        first_sequence, last_sequence = "l.first_sequence", "l.last_sequence"
        joins = (
            " LEFT JOIN lifecycle_packed l ON l.selected_turn_id=q.turn_id"
            " LEFT JOIN attachments_packed a ON a.turn_id=q.turn_id"
        )
        hint = "/*+ LEADING(q t l a) USE_NL(t) INDEX(t (turn_id)) */ "
    else:
        event_rows = packed_rows(
            event_fields,
            "lifecycle e",
            "e.selected_turn_id=q.turn_id AND e.ordinal<=9",
            dialect=dialect,
        )
        attachment_rows = packed_rows(
            packed_attachments,
            "attachments a",
            "a.turn_id=q.turn_id AND a.ordinal<=9",
            dialect=dialect,
        )
        first_sequence = (
            "(SELECT MIN(sequence) FROM lifecycle l WHERE l.selected_turn_id=q.turn_id)"
        )
        last_sequence = "(SELECT MAX(sequence) FROM lifecycle l WHERE l.selected_turn_id=q.turn_id)"
    query = (
        "SELECT "
        + hint
        + "q.turn_id AS inventory_turn_id,"
        + ",".join(f"t.{name} AS ctx_turn_{name}" for name in fields)
        + ","
        + event_rows
        + " AS lifecycle_rows,"
        + attachment_rows
        + " AS attachment_rows,"
        + f"CASE WHEN EXISTS (SELECT 1 FROM {table('core_history_deletion_exclusions')}) "
        + f"OR EXISTS (SELECT 1 FROM {table('events')} WHERE event_type={bind('ptr_exclusion_kind')}) "
        + "THEN 1 ELSE 0 END AS ptr_exclusions,"
        + f"CASE WHEN EXISTS (SELECT 1 FROM {table('relation_participants')} p "
        + f"JOIN {table('relations')} r ON r.id=p.relation_id "
        + "WHERE p.target_type='brane' AND p.target_id=q.turn_id "
        + f"AND r.relation_type={bind('ptr_attachment_kind')}) THEN 1 ELSE 0 END AS ptr_attachment_graph,"
        + f"CASE WHEN EXISTS (SELECT 1 FROM {table('events')} h "
        + "WHERE h.event_type='kernel.storage.history_transitioned.v1' "
        + f"AND h.sequence>{first_sequence} AND h.sequence<={last_sequence}) "
        + "THEN 1 ELSE 0 END AS ptr_transition FROM requested q "
        + f"LEFT JOIN {table('conversation_agent_turns')} t ON t.turn_id=q.turn_id"
        + joins
    )
    parameters.update(
        ptr_exclusion_kind=RESTORED_DELETION_EVENT,
        ptr_attachment_kind=CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    )
    return ctes, query


def inventory_records(records, identities):
    from branespace.data_layer.common.agent_custody.graph_sets.rowsets import unpack

    attachment_fields = (*_ATTACHMENT_FIELDS, "relation_id", "egress_confirmed")
    if (
        len(records) != len(identities)
        or {r["inventory_turn_id"] for r in records} != set(identities)
        or (len(set(identities)) != len(identities))
    ):
        raise TransactionScopeError("Personal inventory differs from its selectors.")
    selected = {}
    for record in records:
        rows = []
        if record["ctx_turn_turn_id"] is not None:
            rows.append(record | {"record_role": "ctx_turn"})
        rows.extend(
            {
                "record_role": "ctx_lifecycle",
                "record_position": row["ordinal"],
                **{"ctx_event_" + name: row[name] for name in EVENT_FIELDS},
            }
            for row in unpack(record["lifecycle_rows"])
        )
        rows.extend(
            {
                "record_role": "ptr_attachment",
                "record_position": row["ordinal"],
                **{"ptr_attachment_" + name: row[name] for name in attachment_fields},
            }
            for row in unpack(record["attachment_rows"])
        )
        rows.append(
            {
                "record_role": "ptr_witness",
                **{
                    name: record[name]
                    for name in ("ptr_exclusions", "ptr_transition", "ptr_attachment_graph")
                },
            }
        )
        selected[record["inventory_turn_id"]] = tuple(rows)
    return tuple(selected[identity] for identity in identities)


def observe_queue_turn(store, conversation, row):
    """Supply the registered getter with the turn already read beside its private owner."""
    if not store._input_reads.eligible(store):
        return
    personal = store._personal_turns
    reader = getattr(personal, "_read_adapter", None)
    current = store._require()
    if (
        type(reader) is not PersonalTurnReadAdapter
        or not reader._share_records(personal)
        or not reader._inventory_program(personal, current)
    ):
        return
    principal = store._principal_scope
    ownership = store._ownership.get_owned(conversation.conversation_id, principal)
    if ownership is None:
        raise AgentSessionTurnValidationError("Conversation is outside the private scope.")
    observe_private_turn(personal, principal, current, ownership, conversation.latest_turn_id, row)


def observe_private_turn(personal, principal, current, ownership, identity, row, *, notice=None):
    from branespace.data_layer.common.transactions.admission_rows import (
        phase_record_observations,
        read_observed_record,
    )

    reader = personal._read_adapter
    phase = personal._transactions._storage_phase
    if (
        phase is None
        or phase_record_observations(phase) is None
        or type(reader) is not PersonalTurnReadAdapter
        or not reader._inventory_program(personal, current)
        or not reader._share_records(personal)
    ):
        return
    (facts,) = inventory_records((row,), (identity,))
    key = (identity, principal, current, None)

    def related(record):
        if record is None or record is NotImplemented:
            return {}
        additional = {(*key, ownership, False): record}
        if record.command_origin != "remote.channel":
            additional[(*key, None, True)] = record
        return additional

    record = read_observed_record(
        personal,
        participant="personal_turns",
        key=(*key, None, False),
        read=lambda: reader._decode(personal, facts, principal, current, ownership),
        related=related,
    )
    if (
        notice is not None
        and type(record) is AgentSessionTurnRecord
        and record.turn_id == identity
        and not record.attachments
        and record.command_origin == "local.http"
        and record.conversation_id == ownership.resource_id
    ):
        latest = [
            item
            for item in facts
            if item["record_role"] == "ctx_lifecycle"
            and item["ctx_event_id"] == record.latest_event_id
        ]
        if len(latest) == 1:
            event = event_decoder(reader.dialect)(
                {name: latest[0]["ctx_event_" + name] for name in EVENT_FIELDS}
            )
            notice.append((record, event))


def read_history_page(
    personal, conversation_id, before_sequence, limit, principal, profiles, current
):
    from branespace.data_layer.common.transactions.phase import read_observed_record

    def key(cursor):
        return "history_before", conversation_id, cursor, limit, principal, profiles

    def complete_suffix(records):
        adapter = personal._read_adapter
        if (
            records
            and len(records) < limit
            and type(adapter) is PersonalTurnReadAdapter
            and adapter._share_records(personal)
            and adapter._inventory_program(personal, current)
            and getattr(adapter.acquire_page, "__func__", None) is _PAGE_ACQUIRE
            and _inventory_rows is _INVENTORY_ROWS
        ):
            return {key(records[-1].accepted_event_sequence): ()}
        return {}

    return read_observed_record(
        personal,
        participant="personal_turns",
        key=key(before_sequence),
        read=lambda: personal._inventory(
            conversation_id,
            principal,
            current,
            after_sequence=None,
            before_sequence=before_sequence,
            limit=limit,
            terminal=True,
        ),
        related=complete_suffix,
    )


def read_complete_history(
    personal, *, conversation_id, before_sequence, principal_scope, allowed_profiles, scope=None
):
    """Read every eligible turn for a model context under one ownership check.

    The context consumer always needs the whole prefix. A native batch closes its
    cursor before validating attachments, which can require another native read.
    The public keyset page API keeps its own limit and independent validation.
    """
    adapter = personal._read_adapter
    if type(adapter) is not PersonalTurnReadAdapter or _inventory_rows is not _INVENTORY_ROWS:
        return NotImplemented
    validate_uuid("conversation_id", conversation_id)
    if before_sequence is not None and (
        type(before_sequence) is not int or not 1 <= before_sequence < 2**63
    ):
        raise AgentSessionTurnValidationError("Personal turn inventory cursor is invalid.")
    with personal._snapshot(principal_scope, allowed_profiles, scope) as current:
        if (
            not adapter._inventory_program(personal, current)
            or getattr(adapter.acquire_page, "__func__", None) is not _PAGE_ACQUIRE
        ):
            return NotImplemented
        ownership = personal._ownership.get_owned(conversation_id, principal_scope)
        if ownership is None:
            raise AgentSessionTurnValidationError("Conversation is outside the private scope.")
        cursor, records = before_sequence, []
        while True:
            page = adapter.acquire_page(
                personal,
                principal_scope,
                current,
                ownership,
                conversation_id=conversation_id,
                after_sequence=None,
                before_sequence=cursor,
                limit=_HISTORY_BATCH_SIZE,
                terminal=True,
            )
            if page is NotImplemented:
                return NotImplemented
            for record in page:
                if (
                    record is None
                    or record.conversation_id != conversation_id
                    or record.state not in {"completed", "failed", "cancelled"}
                    or cursor is not None
                    and record.accepted_event_sequence >= cursor
                ):
                    raise AgentSessionTurnValidationError(
                        "Personal turn inventory contradicts canonical facts."
                    )
                cursor = record.accepted_event_sequence
            records.extend(page)
            if len(page) < _HISTORY_BATCH_SIZE:
                return tuple(records)


def _parts(
    turn_id,
    before_sequence,
    *,
    dialect,
    ownership_columns,
    include_ownership,
    new_conversation=None,
):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    personal = _personal_parts(turn_id, native=native)
    if before_sequence is not None:
        personal[0][1] = personal[0][1].replace(
            "WHERE e.event_type",
            f"WHERE e.sequence<{bind('ptr_before')} AND e.event_type",
        )
        personal[4]["ptr_before"] = before_sequence
    parts = [personal]
    if include_ownership:
        for ctes, keys, fields, joins, parameters in private_ownership_parts(
            new_conversation,
            dialect=dialect,
            ownership_columns=ownership_columns,
        ):
            # The turn's stored conversation selector locates ownership; it is
            # checked against canonical lifecycle facts before release.
            if new_conversation is None:
                ctes = [
                    sql.replace(
                        bind("iv_private_conversation"), "(SELECT conversation_id FROM ctx_turn)"
                    )
                    for sql in ctes
                ]
                parameters.pop("iv_private_conversation", None)
            parts.append((ctes, keys, fields, joins, parameters))
    ordinal = "CAST(ordinal AS SIGNED)" if dialect == "mysql" else "ordinal"
    parts.append(
        (
            [
                "ptr_attachments AS (SELECT a.*,ROW_NUMBER() OVER (ORDER BY position) AS ordinal "
                f"FROM {table('conversation_agent_turn_attachments')} a WHERE turn_id={bind('ctx_turn_id')})"
            ],
            [
                "SELECT 'ptr_attachment' AS record_role,turn_id AS record_key,"
                f"{ordinal} AS record_position FROM ptr_attachments WHERE ordinal<=9"
            ],
            [
                f"pa.{name} AS ptr_attachment_{name}"
                for name in (*_ATTACHMENT_FIELDS, "relation_id", "egress_confirmed")
            ],
            [
                "LEFT JOIN ptr_attachments pa ON k.record_role='ptr_attachment' "
                "AND pa.turn_id=k.record_key AND pa.ordinal=k.record_position"
            ],
            {},
        )
    )
    history_lower_bound = (
        "AND e.sequence>(SELECT MIN(sequence) FROM ctx_lifecycle) "
        if new_conversation is None
        else ""
    )
    flags = (
        f"CASE WHEN EXISTS (SELECT 1 FROM {table('core_history_deletion_exclusions')}) "
        f"OR EXISTS (SELECT 1 FROM {table('events')} WHERE event_type={bind('ptr_exclusion_kind')}) "
        "THEN 1 ELSE 0 END AS ptr_exclusions",
        f"CASE WHEN EXISTS (SELECT 1 FROM {table('events')} e "
        "WHERE e.event_type='kernel.storage.history_transitioned.v1' "
        f"{history_lower_bound}"
        "AND e.sequence<=(SELECT MAX(sequence) FROM ctx_lifecycle)) THEN 1 ELSE 0 END AS ptr_transition",
        f"CASE WHEN EXISTS (SELECT 1 FROM {table('relation_participants')} p "
        f"JOIN {table('relations')} r ON r.id=p.relation_id "
        f"WHERE p.target_type='brane' AND p.target_id={bind('ctx_turn_id')} "
        f"AND r.relation_type={bind('ptr_attachment_kind')}) THEN 1 ELSE 0 END AS ptr_attachment_graph",
    )
    dual = " FROM dual" if dialect == "oracle" else ""
    parts.append(
        (
            ["ptr_witness AS (SELECT " + ",".join(flags) + dual + ")"],
            ["SELECT 'ptr_witness' AS record_role,'1' AS record_key,0 AS record_position" + dual],
            [
                "pw.ptr_exclusions AS ptr_exclusions",
                "pw.ptr_transition AS ptr_transition",
                "pw.ptr_attachment_graph AS ptr_attachment_graph",
            ],
            ["LEFT JOIN ptr_witness pw ON k.record_role='ptr_witness'"],
            {
                "ptr_attachment_kind": CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
                "ptr_exclusion_kind": RESTORED_DELETION_EVENT,
            },
        )
    )
    return parts


class PersonalTurnReadAdapter:
    def __init__(self, dialect, *classes):
        self.dialect = dialect
        self.readers = graph_reader_implementations(*classes)
        self.ownership = loaded_modules[classes[3].__module__]
        self.personal = loaded_modules[classes[0].__module__]
        from branespace.data_layer.common.agent_custody.turns import (
            personal_operations,
            store_operations,
        )
        from branespace.data_layer.common.transactions.query_parts import (
            ownership as ownership_facts,
        )

        modules = {loaded_modules[cls.__module__] for cls in classes}
        modules.update((personal_operations, store_operations, ownership_facts))
        root = f"branespace.data_layer.{dialect}."
        self.attachments = None
        if dialect == "sqlite":
            modules.add(import_module(root + "agents.conversation_turns.cohorts"))
        else:
            self.attachments = import_module(root + "agents.conversations.attachments")
            modules.add(self.attachments)
            if dialect != "postgresql":
                modules.add(import_module(root + "agents.conversations.personal_queries"))
        self.functions = tuple(
            (module, name, value)
            for module in modules
            for name, value in vars(module).items()
            if type(value) is FunctionType
        )

    def _current_readers(self, personal, current):
        owners = (
            personal,
            personal._turns,
            personal._identities,
            personal._ownership,
            personal._history,
        )
        connection, transactions = personal._connection, personal._transactions
        if (
            type(current) is not CoreHistoryAdmission
            or current.transition_event_id is not None
            or current.history_id != current.identity.history_id
            or personal._expected_history is not None
            and personal._expected_history != current
            or not native_readers_match(owners, self.readers, connection)
            or any(getattr(module, name) is not value for module, name, value in self.functions)
        ):
            return False
        if any(
            getattr(owner, "_transactions", transactions) is not transactions for owner in owners
        ):
            raise TransactionScopeError(
                "Personal turn participants belong to another native owner."
            )
        return True

    def require_new_acceptance(self, personal, record, principal, current):
        """Check the new event and its owner's actual graph before the turn projection exists."""
        if (
            type(record) is not AgentSessionTurnRecord
            or record.attachments
            or not self._current_readers(personal, current)
        ):
            return False
        identity = validate_uuid("turn_id", record.turn_id)
        parts = _parts(
            identity,
            None,
            dialect=self.dialect,
            ownership_columns=self.ownership._FACT_COLUMNS,
            include_ownership=True,
            new_conversation=record.conversation_id,
        )
        sql, parameters = statement(parts, dialect=self.dialect, maximum_rows=_MAXIMUM_ROWS)
        records = _read(
            personal._connection, sql, parameters, dialect=self.dialect, bound=_MAXIMUM_ROWS + 1
        )
        witness = tuple(r for r in records if r["record_role"] == "ptr_witness")
        if (
            len(records) > _MAXIMUM_ROWS
            or len(witness) != 1
            or any(
                witness[0][key] != 0
                for key in ("ptr_transition", "ptr_exclusions", "ptr_attachment_graph")
            )
            or any(r["record_role"] in ("ctx_turn", "ptr_attachment") for r in records)
        ):
            return False
        events = tuple(
            event_decoder(self.dialect)({key: row["ctx_event_" + key] for key in EVENT_FIELDS})
            for row in sorted(
                (r for r in records if r["record_role"] == "ctx_lifecycle"),
                key=lambda r: r["record_position"],
            )
        )
        if require_turn_facts(record, events) is not None:
            return False
        owned = decode_private_ownership(
            records, principal, reader=personal._ownership, columns=self.ownership._FACT_COLUMNS
        )
        require_turn_ownership(record, principal, owned)
        return True

    def acquire(
        self,
        personal,
        turn_id,
        principal,
        current,
        *,
        before_sequence,
        ownership,
        local_inspection=False,
    ):
        if not self._current_readers(personal, current):
            return NotImplemented
        connection = personal._connection
        identity = validate_uuid("turn_id", turn_id)

        def read():
            sql, parameters = statement(
                _parts(
                    identity,
                    before_sequence,
                    dialect=self.dialect,
                    ownership_columns=self.ownership._FACT_COLUMNS,
                    include_ownership=ownership is None,
                ),
                dialect=self.dialect,
                maximum_rows=_MAXIMUM_ROWS,
            )
            records = _read(connection, sql, parameters, dialect=self.dialect, bound=_MAXIMUM_ROWS)
            if local_inspection and any(
                row["record_role"] == "ctx_turn"
                and row["ctx_turn_command_origin"] == "remote.channel"
                for row in records
            ):
                return NotImplemented
            return self._decode(personal, records, principal, current, ownership)

        if not self._share_records(personal):
            return read()
        from branespace.data_layer.common.transactions.admission_rows import read_observed_record

        return read_observed_record(
            personal,
            participant="personal_turns",
            key=(identity, principal, current, before_sequence, ownership, local_inspection),
            read=read,
        )

    def _share_records(self, personal):
        from branespace.data_layer.common.transactions.observations import (
            fixed_writer_reads_excluded,
        )
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        phase = getattr(personal._transactions, "_storage_phase", None)
        return (
            type(phase) is StorageObservationPhase
            and phase.session.personal_turns is personal
            and (phase.scope is None or fixed_writer_reads_excluded(phase.session))
            and getattr(self._decode, "__func__", None) is _SCALAR_DECODE
        )

    def acquire_inventory(self, personal, identities, principal, current, ownership):
        """Compose only the original native inventory, with its acquired owner."""
        if not self._inventory_program(personal, current):
            return NotImplemented
        if type(identities) is not tuple or not 0 <= len(identities) <= 101:
            raise AgentSessionTurnValidationError("Personal inventory selectors are invalid.")
        identities = tuple(validate_uuid("turn_id", value) for value in identities)
        if len(set(identities)) != len(identities):
            raise AgentSessionTurnValidationError("Personal inventory contains duplicate turns.")

        def read(keys):
            if not keys:
                return ()
            requested = tuple(key[0] for key in keys)
            from branespace.data_layer.common.agent_custody.context_journal.answer_history import (
                observed_inventory,
            )

            facts = (
                observed_inventory(personal, requested) if self._share_records(personal) else None
            )
            if facts is None:
                facts = _inventory_rows(personal._connection, requested, dialect=self.dialect)
            return tuple(
                self._decode(personal, rows, principal, current, ownership) for rows in facts
            )

        keys = tuple(
            (identity, principal, current, None, ownership, False) for identity in identities
        )
        if not self._share_records(personal):
            return read(keys)
        from branespace.data_layer.common.transactions.admission_rows import read_observed_set

        return read_observed_set(personal, participant="personal_turns", keys=keys, read=read)

    def _inventory_program(self, personal, current):
        return (
            type(self) is PersonalTurnReadAdapter
            and getattr(self.acquire, "__func__", None) is _SCALAR_ACQUIRE
            and getattr(self._decode, "__func__", None) is _SCALAR_DECODE
            and self._current_readers(personal, current)
        )

    def acquire_page(self, personal, principal, current, ownership, **page):
        """Select every candidate and its complete bounded evidence in the caller's snapshot."""
        if not self._inventory_program(personal, current):
            return NotImplemented
        facts = _inventory_rows(personal._connection, (), dialect=self.dialect, page=page)
        return tuple(self._decode(personal, rows, principal, current, ownership) for rows in facts)

    def _decode(self, personal, records, principal, current, ownership):
        def rows(role):
            return tuple(row for row in records if row["record_role"] == role)

        projected, lifecycle = rows("ctx_turn"), rows("ctx_lifecycle")
        if not projected and not lifecycle:
            return None
        if len(projected) != 1 or not lifecycle:
            raise AgentSessionTurnValidationError(
                "Canonical personal turn projection is unavailable."
            )
        witness = rows("ptr_witness")
        if len(witness) != 1 or any(
            type(witness[0][field]) is not int or witness[0][field] not in (0, 1)
            for field in ("ptr_exclusions", "ptr_transition", "ptr_attachment_graph")
        ):
            raise TransactionScopeError("Personal turn native witness is malformed.")
        if witness[0]["ptr_exclusions"]:
            raise CoreStorageUnavailable("Permanent exclusion has no admitted history transition.")
        attachment_rows = sorted(rows("ptr_attachment"), key=lambda row: row["record_position"])
        if self.dialect != "sqlite" and any(
            type(row["ptr_attachment_egress_confirmed"]) is not int
            or row["ptr_attachment_egress_confirmed"] != 1
            for row in attachment_rows
        ):
            raise AgentSessionTurnValidationError(
                "Accepted turn attachment projection is unavailable."
            )
        attachments = tuple(
            AgentSessionTurnAttachment(
                **{name: row["ptr_attachment_" + name] for name in _ATTACHMENT_FIELDS}
            )
            for row in attachment_rows
        )
        row = projected[0]
        record = AgentSessionTurnRecord(
            **{name: row["ctx_turn_" + name] for name in TURN_FIELDS},
            selection=AgentSessionTurnSelection(
                **{name: row["ctx_turn_" + name] for name in SELECTION_FIELDS}
            ),
            attachments=attachments,
            attachment_egress_confirmed=bool(attachments),
        )
        events = tuple(
            event_decoder(self.dialect)({name: item["ctx_event_" + name] for name in EVENT_FIELDS})
            for item in sorted(lifecycle, key=lambda item: item["record_position"])
        )
        managed = require_turn_facts(record, events)
        owner = (
            principal
            if managed is None
            else PrincipalScope(managed.principal_id, managed.private_space_id)
        )
        if owner != principal:
            # Inventory validates managed candidates before filtering profiles.
            # The caller's local-identity proof does not cover a managed owner.
            personal._ownership.require_private_scope(owner)
        if ownership is None:
            ownership = decode_private_ownership(
                records, owner, reader=personal._ownership, columns=self.ownership._FACT_COLUMNS
            )
        require_turn_ownership(record, owner, ownership)
        cohort = "history_transition_id" if self.dialect == "sqlite" else "history_id"
        expected = current.transition_event_id if self.dialect == "sqlite" else current.history_id
        if (
            witness[0]["ptr_transition"]
            or row["ctx_turn_" + cohort] != expected
            or managed is not None
            and (managed.store_id, managed.history_id)
            != (current.identity.store_id, current.history_id)
        ):
            raise AgentSessionTurnValidationError("Turn belongs to another store or history.")
        if self.attachments is not None:
            if attachments:
                # Preserve the native attachment owner's exact relation and
                # source checks; its projection was already acquired above.
                self.attachments.require_attachment_facts(
                    personal._connection,
                    personal._transactions,
                    record,
                    tuple(item["ptr_attachment_relation_id"] for item in attachment_rows),
                )
            elif witness[0]["ptr_attachment_graph"]:
                raise AgentSessionTurnValidationError(
                    "Accepted turn attachment projection is unavailable."
                )
        return record


def acknowledge_personal_write(personal, result, principal, current):
    """Validate the new canonical turn in its original writer, never a later read."""
    adapter = personal._read_adapter
    if type(adapter) is PersonalTurnReadAdapter and type(result) is AgentSessionTurnRecord:
        observed = adapter.acquire(
            personal,
            result.turn_id,
            principal,
            current,
            before_sequence=None,
            ownership=None,
        )
        if observed is not NotImplemented:
            # The writer may have changed canonical facts since _snapshot.
            # Its earlier operator check cannot authorize this new receipt.
            require_local_scope(personal._identities.read(), principal)
            if type(observed) is not AgentSessionTurnRecord or observed != result:
                raise AgentSessionTurnValidationError(
                    "Personal turn write has no exact canonical receipt."
                )
            return result
    return personal._validate(result, personal._facts(result.turn_id), principal, current)


_SCALAR_ACQUIRE = PersonalTurnReadAdapter.acquire
_SCALAR_DECODE = PersonalTurnReadAdapter._decode

_PAGE_ACQUIRE = PersonalTurnReadAdapter.acquire_page
_INVENTORY_ROWS = _inventory_rows
