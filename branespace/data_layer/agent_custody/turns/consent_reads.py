"""Fresh pre-content turn facts inside an existing selected storage owner.

The ordinary turn decoder runs first. Private inventory and submitted sources
then share fixed reads, preserving the original graph decoders and all later
content, Context, grant and release boundaries. No fact survives this call.
"""

from importlib import import_module
from sys import modules
from threading import get_ident
from types import FunctionType

from branespace.data_layer.agent_custody.currentness.invocation_private import (
    decode_private_ownership,
    private_inventory_part,
    private_ownership_parts,
)
from branespace.data_layer.agent_custody.currentness.parents import _read
from branespace.data_layer.agent_custody.graph_sets import read as relation_reads
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.data_layer.agent_custody.turns.private_owner import require_turn_ownership
from branespace.data_layer.transactions.observations import (
    detached,
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.transactions.phase import owned_storage_phase
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.agents.sessions.personal_turns import (
    require_local_scope,
    require_profiles,
    require_turn_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    PrincipalScope,
)
from branespace.kernel.domain.substrate.branes import Brane, RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnConsentFacts
from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_BRANE = ("id", "brane_type", "source_event_id", "created_at")
_RELATION = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_PARTICIPANT = ("role", "target_type", "target_id", "position")
_MESSAGE_CONTENT = "core.message.has_content_object"
_CONVERSATION_MESSAGE = "core.conversation.has_message"
# Identity16 (overflow), ownership1/graph4, inventory1, branes2, cohort/witness1.
_PRIVATE_BOUND = 25
_OWNER_NAMES = (
    "function_tool_turns", "turns", "local_identity", "sequential_challenges",
    "personal_turns", "history", "ownership", "branes", "events", "relations",
)


def _original_readers(owners, readers, connection):
    for owner, (cls, methods) in zip(owners, readers, strict=True):
        if type(owner) is not cls or cls.__getattribute__ is not object.__getattribute__:
            return False
        fields = object.__getattribute__(owner, "__dict__")
        if any(cls.__dict__.get(name) is not original or name in fields
               for name, original in methods):
            return False
    return native_readers_match(owners, readers, connection)


class ConsentReadAdapter:
    """Immutable code configuration for this finite native composition."""

    def __init__(self, session_class, transaction_class, graph, personal, branes, events, relations):
        self.dialect, self.graph, self.personal = graph.dialect, graph, personal
        classes = (session_class, transaction_class, *(cls for cls, _ in graph.readers),
                   branes, events, relations)
        self.readers = graph_reader_implementations(*classes)
        self.personal_class = type(personal)
        self.personal_state = tuple(vars(personal).items())
        self.personal_methods = graph_reader_implementations(type(personal))[0][1]
        dependencies = {modules[cls.__module__] for cls in classes}
        dependencies.update(module for module, _, _ in graph.functions)
        dependencies.update(module for module, _, _ in personal.functions)
        dependencies.update((modules[__name__], relation_reads))
        if self.dialect not in ("sqlite", "postgresql"):
            dependencies.add(import_module(f"branespace.data_layer.{self.dialect}.database.statements"))
        for suffix in ("function_reads", "personal_reads", "private_owner", "candidates"):
            dependencies.add(import_module("branespace.data_layer.agent_custody.turns." + suffix))
        self.functions = tuple(
            (module, name, value) for module in dependencies
            for name, value in vars(module).items() if type(value) is FunctionType
        )
        self.events = modules[events.__module__]
        self.relations = modules[relations.__module__]
        self.branes = modules[branes.__module__]

    def _owners(self, session):
        fields = object.__getattribute__(session, "__dict__")
        return (session, fields["transactions"], *(fields[name] for name in _OWNER_NAMES))

    def eligible(self, session, store):
        if type(session) is not self.readers[0][0]:
            return False
        owners = self._owners(session)
        connection = object.__getattribute__(session, "_connection")
        if not _original_readers(owners, self.readers, connection):
            return False
        if any(getattr(module, name) is not value for module, name, value in self.functions):
            return False
        personal = owners[6]
        if (personal._read_adapter is not self.personal or type(self.personal) is not self.personal_class
                or self.personal_class.__getattribute__ is not object.__getattribute__):
            return False
        configuration = object.__getattribute__(self.personal, "__dict__")
        if (set(configuration) != {name for name, _ in self.personal_state}
                or any(configuration.get(name) is not value for name, value in self.personal_state)
                or any(type(self.personal).__dict__.get(name) is not value
                       for name, value in self.personal_methods)):
            return False
        transactions, history = owners[1], session._expected_history
        if (type(history) is not CoreHistoryAdmission or history.transition_event_id is not None
                or history.history_id != history.identity.history_id
                or transactions._scope is None and transactions._storage_phase is None):
            return False
        if session.function_tool_turns is not store:
            raise TransactionScopeError("Turn facts belong to another selected owner.")
        if any(getattr(owner, "_transactions", transactions) is not transactions for owner in owners[2:]):
            raise TransactionScopeError("Turn facts contain a foreign storage participant.")
        if any(getattr(personal, name) is not expected for name, expected in (
            ("_turns", session.turns), ("_identities", session.local_identity),
            ("_ownership", session.ownership), ("_history", session.history),
        )):
            return False
        if (personal._expected_history != history
                or getattr(session.history, "_expected_store_id", history.identity.store_id)
                != history.identity.store_id):
            raise TransactionScopeError("Turn facts have another admitted history.")
        return self.dialect == "sqlite" or not any(
            getattr(store, name) is not expected for name, expected in (
                ("_turns", session.turns), ("_events", session.events), ("_branes", session.branes),
                ("_relations", session.relations), ("_challenges", session.sequential_challenges),
            )
        )

    def read(self, session, store, turn_id):
        if not self.eligible(session, store):
            return NotImplemented
        turn_id = validate_uuid("turn_id", turn_id)
        transactions, connection = session.transactions, session._connection
        scope, history, revision = transactions._scope, session._expected_history, session._expected_revision
        phase = owned_storage_phase(transactions, scope)
        if phase is not None and phase.session is not session:
            raise TransactionScopeError("Turn facts require their exact observation phase.")
        session.require_participants(scope)
        checkpoint = (phase.read_checkpoint(scope) if phase is not None
                      else transactions.phase_checkpoint(scope))
        thread = get_ident()
        result = self._acquire(session, store, turn_id, history)
        session.require_participants(scope)
        if (get_ident() != thread or session.transactions is not transactions
                or session._connection is not connection or transactions._scope is not scope
                or transactions._storage_phase is not phase or session._expected_history is not history
                or session._expected_revision is not revision or not self.eligible(session, store)):
            raise TransactionScopeError("Turn facts changed their selected owner.")
        if phase is None:
            transactions.require_phase_unchanged(scope, checkpoint)
        else:
            phase.require_read_unchanged(scope, checkpoint)
        return detached(result)

    def _acquire(self, session, store, turn_id, history):
        rows = store.by_id(turn_id)
        if rows is None:
            return None
        turn = rows.turn
        require_profiles((turn.execution_profile,))
        validate_uuid("conversation_id", turn.conversation_id)
        if type(turn.accepted_event_sequence) is not int or not 1 <= turn.accepted_event_sequence < 2**63:
            raise AgentSessionTurnValidationError("Personal turn inventory cursor is invalid.")
        parts = (
            self.graph.identity.current_identity_query_parts(),
            *private_ownership_parts(turn.conversation_id, dialect=self.dialect,
                                     ownership_columns=self.graph.ownership._FACT_COLUMNS),
            private_inventory_part(turn.conversation_id, dialect=self.dialect,
                                   after_sequence=turn.accepted_event_sequence - 1),
            _brane_part(turn, dialect=self.dialect),
            _witness_part(rows, dialect=self.dialect),
        )
        query, parameters = statement(parts, dialect=self.dialect, maximum_rows=_PRIVATE_BOUND)
        records = _read(session._connection, query, parameters, dialect=self.dialect, bound=_PRIVATE_BOUND)
        identity = self.graph.identity.decode_current_identity_records(
            tuple(row for row in records if row["record_role"].startswith("identity_")),
        )
        if identity is None:
            raise LocalIdentityUnavailable("Personal identity is unavailable.")
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        require_local_scope(identity, principal)
        ownership = decode_private_ownership(
            records, principal, reader=session.ownership, columns=self.graph.ownership._FACT_COLUMNS,
        )
        if ownership is None:
            raise AgentSessionTurnValidationError("Conversation is outside the private scope.")
        private = _private_turns(session, rows, records, principal, history, ownership, self.dialect)
        branes, events = self._branes(records)
        relations, relation_events = self._relations(session._connection, turn)
        return FunctionToolTurnConsentFacts(
            rows, identity, history, ownership, private, branes, events, relations, relation_events,
        )

    def _event(self, row):
        if row["id"] is None:
            return None
        decoder = self.events.event_from_row if self.dialect == "sqlite" else self.events._event
        return decoder(row)

    def _branes(self, records):
        result, events = [None, None], [None, None]
        for row in records:
            if row["record_role"] != "consent_brane":
                continue
            index = row["record_position"]
            if type(index) is not int or not 0 <= index < 2 or result[index] is not None:
                raise TransactionScopeError("Submitted brane facts are ambiguous.")
            fields = {name: row["consent_brane_" + name] for name in _BRANE}
            if self.dialect == "sqlite":
                result[index] = self.branes.brane_from_row(fields)
            elif self.dialect == "postgresql":
                result[index] = self.branes._brane(fields)
            else:
                result[index] = Brane(**fields)
            events[index] = self._event({name: row["consent_creation_" + name] for name in _EVENT})
        return tuple(result), tuple(events)

    def _relations(self, connection, turn):
        selectors = _submitted_selectors(turn)
        ctes, parameters = relation_reads.relation_selection_parts(selectors, self.dialect)
        query = (
            "WITH " + ",".join(ctes) + " SELECT s.selector_index,s.ordinal,"
            + ",".join("r." + name for name in _RELATION) + ","
            + ",".join("p." + name for name in _PARTICIPANT) + ","
            + ",".join("e." + name + " AS consent_event_" + name for name in _EVENT)
            + " FROM rel_set_selected s JOIN relations r ON r.id=s.id "
            "LEFT JOIN relation_participants p ON p.relation_id=r.id "
            "LEFT JOIN events e ON e.id=r.source_event_id "
            "ORDER BY s.selector_index,s.ordinal,p.position"
        )
        records = relation_reads._rows(connection, query, parameters, self.dialect)
        groups, positions = relation_reads._group(records, 3)
        decoder = self.relations.relation_from_rows if self.dialect == "sqlite" else self.relations._relation
        results = tuple(tuple(decoder(*groups[index, ordinal]) for ordinal in ordinals)
                        for index, ordinals in enumerate(positions))
        events = []
        for index in (1, 2):
            selected = next((row for row in records if row["selector_index"] == index), None)
            events.append(None if selected is None else self._event({
                name: selected["consent_event_" + name] for name in _EVENT
            }))
        return results, tuple(events)


def _brane_part(turn, *, dialect):
    native = _Native(dialect)
    parameters = {"consent_conversation": turn.conversation_id, "consent_message": turn.submitted_message_id}
    selected = " UNION ALL ".join(
        f"SELECT {index} AS slot,b.* FROM {native.table('branes')} b "
        f"WHERE b.id={native.bind(name)}"
        for index, name in enumerate(parameters)
    )
    return (
        ["consent_branes AS (" + selected + ")"],
        ["SELECT 'consent_brane' AS record_role,id AS record_key,slot AS record_position FROM consent_branes"],
        [f"cb.{name} AS consent_brane_{name}" for name in _BRANE]
        + [f"ce.{name} AS consent_creation_{name}" for name in _EVENT],
        ["LEFT JOIN consent_branes cb ON k.record_role='consent_brane' AND cb.slot=k.record_position",
         f"LEFT JOIN {native.table('events')} ce ON ce.id=cb.source_event_id"],
        parameters,
    )


def _witness_part(rows, *, dialect):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    cohort = "history_transition_id" if dialect == "sqlite" else "history_id"
    query = (
        f"SELECT t.{cohort} AS cohort,CASE WHEN EXISTS (SELECT 1 FROM {table('events')} "
        "WHERE event_type='kernel.storage.history_transitioned.v1' "
        f"AND sequence>{bind('consent_first')} AND sequence<={bind('consent_last')}) "
        "THEN 1 ELSE 0 END AS transition_seen,"
        f"CASE WHEN EXISTS (SELECT 1 FROM {table('core_history_deletion_exclusions')}) "
        f"OR EXISTS (SELECT 1 FROM {table('events')} WHERE event_type={bind('consent_exclusion')}) "
        "THEN 1 ELSE 0 END AS excluded "
        f"FROM {table('conversation_agent_turns')} t WHERE t.turn_id={bind('consent_turn')}"
    )
    return (
        ["consent_witness AS (" + query + ")"],
        ["SELECT 'consent_witness' AS record_role,'1' AS record_key,0 AS record_position FROM consent_witness"],
        ["cw." + name + " AS consent_" + name for name in ("cohort", "transition_seen", "excluded")],
        ["LEFT JOIN consent_witness cw ON k.record_role='consent_witness'"],
        {"consent_turn": rows.turn.turn_id, "consent_first": rows.lifecycle[0].sequence,
         "consent_last": rows.lifecycle[-1].sequence, "consent_exclusion": RESTORED_DELETION_EVENT},
    )


def _private_turns(session, rows, records, principal, history, ownership, dialect):
    witness = tuple(row for row in records if row["record_role"] == "consent_witness")
    if len(witness) != 1 or any(type(witness[0][name]) is not int or witness[0][name] not in (0, 1)
                              for name in ("consent_transition_seen", "consent_excluded")):
        raise TransactionScopeError("Private turn witness is malformed.")
    if witness[0]["consent_excluded"]:
        raise CoreStorageUnavailable("Permanent exclusion has no admitted history transition.")
    candidates = tuple(row["iv_private_turn_id"] for row in records if row["record_role"] == "iv_private_candidate")
    if len(candidates) > 1:
        raise TransactionScopeError("Private turn inventory is ambiguous.")
    result = []
    for candidate in candidates:
        if candidate != rows.turn.turn_id:
            record = session.personal_turns._read_inventory_record(candidate, principal, history, ownership)
        else:
            record = rows.turn
            managed = require_turn_facts(record, rows.lifecycle)
            owner = principal if managed is None else PrincipalScope(managed.principal_id, managed.private_space_id)
            if owner != principal:
                session.ownership.require_private_scope(owner)
            require_turn_ownership(record, owner, ownership)
            expected = history.transition_event_id if dialect == "sqlite" else history.history_id
            if (witness[0]["consent_transition_seen"] or witness[0]["consent_cohort"] != expected
                    or managed is not None and (managed.store_id, managed.history_id)
                    != (history.identity.store_id, history.history_id)):
                raise AgentSessionTurnValidationError("Turn belongs to another store or history.")
        if (record is None or record.conversation_id != rows.turn.conversation_id
                or record.accepted_event_sequence <= rows.turn.accepted_event_sequence - 1):
            raise AgentSessionTurnValidationError("Personal turn inventory contradicts canonical facts.")
        result.append(record)
    return tuple(result)


def _submitted_selectors(turn):
    def members(*values):
        return tuple(RelationParticipant(role=role, target_type=target, target_id=identity, position=index)
                     for index, (role, target, identity) in enumerate(values, 1))

    return (
        RelationTargetWindow(RelationTargetType.BRANE.value, turn.submitted_message_id, (_MESSAGE_CONTENT,), 2),
        RelationMatch(_CONVERSATION_MESSAGE, members(
            ("conversation", RelationTargetType.BRANE, turn.conversation_id),
            ("message", RelationTargetType.BRANE, turn.submitted_message_id),
        )),
        RelationMatch(_MESSAGE_CONTENT, members(
            ("message", RelationTargetType.BRANE, turn.submitted_message_id),
            ("content", RelationTargetType.OBJECT, turn.submitted_content_object_id),
        )),
    )


def read_turn_consent(store, turn_id, *, caller_session):
    selected = object.__getattribute__(store, "_consent_reader")
    if selected is None:
        return NotImplemented
    session, adapter = selected
    if session is not caller_session:
        return NotImplemented
    if type(adapter) is not ConsentReadAdapter:
        return NotImplemented
    return adapter.read(session, store, turn_id)
