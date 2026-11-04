"""Fixed canonical commands sharing one selected-storage writer."""

from contextlib import closing, contextmanager
from importlib import import_module
from itertools import islice
from uuid import uuid4

from branespace.data_layer.transactions.phase import repository_write
from branespace.kernel.domain.extensions.runtime import (
    require_non_empty,
    validate_job_state,
    validate_move_state_value,
    validate_payload,
    validate_run_state_value,
)
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    BraneValidationError,
    Relation,
    RelationDraft,
    RelationParticipant,
    relation_brane_target_ids,
    relation_participants_payload,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_weight,
)
from branespace.kernel.domain.substrate.events import validate_optional_actor_id
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.runtime.service import RuntimeService


class ObservedRuntimeCommands:
    """Keep domain rules in RuntimeService and SQL ownership in the adapter.

    No provider or application callback runs inside a command. Detach caller
    mappings before entering the fixed write boundary; prior unowned mutations
    and failures are never acknowledged by a later successful command.
    """

    def __init__(self, *, runtime, events, transactions):
        self._transactions = transactions
        self._runtime, self._events = runtime, events
        self._service = RuntimeService(runtime=runtime, events=events, transactions=transactions)

    def _require_participants(self):
        for participant in (self._runtime, self._events):
            if (
                participant._connection is not self._transactions._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError("Runtime command participants belong to another owner.")

    def create_job_in_current_transaction(self, *, scope, job_type, payload, actor_id):
        job_type = str.__str__(require_non_empty("job_type", job_type))
        payload = to_json_compatible(payload)
        validate_payload(payload)
        actor_id = validate_optional_actor_id(actor_id)
        actor_id = None if actor_id is None else str.__str__(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_job_in_current_transaction(
                scope=scope, job_type=job_type, payload=payload, actor_id=actor_id
            )

    def transition_job_in_current_transaction(self, *, scope, job_id, state, actor_id):
        job_id = str.__str__(require_non_empty("job_id", job_id))
        state = validate_job_state(state)
        actor_id = validate_optional_actor_id(actor_id)
        actor_id = None if actor_id is None else str.__str__(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.transition_job_in_current_transaction(
                scope=scope, job_id=job_id, state=state, actor_id=actor_id
            )

    def create_run_in_current_transaction(self, *, scope, job_id, actor_id):
        job_id = str.__str__(require_non_empty("job_id", job_id))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_run_in_current_transaction(
                scope=scope, job_id=job_id, actor_id=actor_id,
            )

    def transition_run_in_current_transaction(self, *, scope, run_id, state, actor_id):
        run_id = str.__str__(require_non_empty("run_id", run_id))
        state, actor_id = validate_run_state_value(state), _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.transition_run_in_current_transaction(
                scope=scope, run_id=run_id, state=state, actor_id=actor_id,
            )

    def create_move_in_current_transaction(self, *, scope, run_id, move_type, payload, actor_id):
        run_id = str.__str__(require_non_empty("run_id", run_id))
        move_type = str.__str__(require_non_empty("move_type", move_type))
        payload = to_json_compatible(payload)
        validate_payload(payload)
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_move_in_current_transaction(
                scope=scope, run_id=run_id, move_type=move_type, payload=payload, actor_id=actor_id,
            )

    def transition_move_in_current_transaction(self, *, scope, move_id, state, actor_id):
        move_id = str.__str__(require_non_empty("move_id", move_id))
        state, actor_id = validate_move_state_value(state), _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.transition_move_in_current_transaction(
                scope=scope, move_id=move_id, state=state, actor_id=actor_id,
            )


class ObservedBraneCommands:
    """Canonical graph writes sharing kernel validation and one selected writer."""

    def __init__(self, *, branes, relations, events, transactions, dialect):
        if dialect not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}:
            raise ValueError("Canonical graph adapter is unavailable.")
        self._dialect = dialect
        self._transactions = transactions
        self._branes, self._relations, self._events = branes, relations, events
        self._service = BraneRegistryService(
            branes=branes, relations=relations, events=events, transactions=transactions,
        )

    def _require_participants(self):
        for participant in (self._branes, self._relations, self._events):
            if (participant._connection is not self._transactions._connection
                    or getattr(participant, "_transactions", self._transactions) is not self._transactions):
                raise TransactionScopeError("Graph command participants belong to another owner.")

    def create_brane_in_current_transaction(self, *, scope, brane_type, actor_id):
        brane_type = str.__str__(require_non_empty("brane_type", brane_type))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_brane_in_current_transaction(
                scope=scope, brane_type=brane_type, actor_id=actor_id,
            )

    def create_relation_in_current_transaction(
        self, *, scope, relation_type, participants, actor_id, weight=1.0, schema_version=1,
    ):
        relation_type = str.__str__(require_non_empty("relation_type", relation_type))
        participants = tuple(participants)
        validate_relation_participants(participants)
        participants = tuple(_participant(item) for item in participants)
        validate_relation_participants(participants)
        weight = validate_relation_weight(weight)
        schema_version = int.__int__(validate_relation_schema_version(schema_version))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_relation_in_current_transaction(
                scope=scope, relation_type=relation_type, participants=participants,
                actor_id=actor_id, weight=weight, schema_version=schema_version,
            )

    def get_brane(self, brane_id):
        self._require_participants()
        return self._service.get_brane(brane_id)

    def create_relations_in_current_transaction(self, *, scope, relations, actor_id):
        # Materialize and validate caller values before the fixed native command.
        drafts = tuple(islice(relations, 101))
        if len(drafts) > 100 or any(type(item) is not RelationDraft for item in drafts):
            raise BraneValidationError("Relation set is invalid or exceeds its bound.")
        captured, remaining = [], 1000
        for item in drafts:
            participants = tuple(islice(item.participants, remaining + 1))
            if len(participants) > remaining:
                raise BraneValidationError("Relation participant set exceeds its bound.")
            remaining -= len(participants)
            captured.append(
                RelationDraft(
                    str.__str__(item.relation_type),
                    tuple(_participant(p) for p in participants),
                    validate_relation_weight(item.weight),
                    int.__int__(validate_relation_schema_version(item.schema_version)),
                )
            )
        drafts = tuple(captured)
        actor_id = _actor_id(actor_id)
        self._require_participants()
        self._transactions.require_active(scope)
        if not drafts:
            return ()
        phase = self._transactions._storage_phase
        try:
            with repository_write(self, scope), _relation_set_savepoint(self):
                return _create_relation_set(self, drafts, actor_id)
        except BaseException:
            # A caught failure may not turn a partial/rolled-back command into
            # acknowledged phase writes. The enclosing admitted writer aborts.
            if phase is not None:
                phase.close()
            raise


@contextmanager
def _relation_set_savepoint(owner):
    connection, dialect = owner._transactions._connection, owner._dialect
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.substrate.relations.store import rollback_savepoint

        name = "canonical_relation_set"
        connection.execute("SAVEPOINT " + name).close()
        try:
            yield
        except BaseException:
            rollback_savepoint(connection, name)
            raise
        else:
            connection.execute("RELEASE SAVEPOINT " + name).close()
    elif dialect == "postgresql":
        with connection.transaction():
            yield
    else:
        with owner._transactions.savepoint():
            yield


def _graph_rows(owner, query, parameters):
    connection, dialect = owner._transactions._connection, owner._dialect
    if dialect in {"sqlite", "postgresql"}:
        with closing(connection.execute(query, parameters)) as cursor:
            return tuple(dict(row) for row in cursor)
    return import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
        connection,
        query,
        parameters,
    )


def _graph_bind(owner, name):
    return ":" + name if owner._dialect in {"sqlite", "oracle"} else "%(" + name + ")s"


def _graph_table(owner, name):
    return f"[__core__].[{name}]" if owner._dialect == "sqlserver" else name


def _graph_insert(owner, table, columns, values):
    """Only fixed projection tables/columns chosen by this adapter call here."""
    connection, dialect = owner._transactions._connection, owner._dialect
    for offset in range(0, len(values), 100):
        batch = values[offset : offset + 100]
        parameters, groups = {}, []
        for index, row in enumerate(batch):
            keys = tuple(f"r{index}_{column}" for column in columns)
            parameters.update(zip(keys, row, strict=True))
            groups.append("(" + ",".join(_graph_bind(owner, key) for key in keys) + ")")
        prefix = "INSERT INTO " + _graph_table(owner, table) + " (" + ",".join(columns) + ") "
        if dialect == "sqlserver":
            rows = _graph_rows(
                owner,
                "DECLARE @written TABLE (id nvarchar(512)); "
                + prefix
                + "OUTPUT INSERTED."
                + columns[0]
                + " INTO @written VALUES "
                + ",".join(groups)
                + "; SELECT COUNT(*) AS affected FROM @written",
                parameters,
            )
            affected = rows[0]["affected"] if len(rows) == 1 else None
        else:
            query = prefix + (
                " UNION ALL ".join("SELECT " + group[1:-1] + " FROM dual" for group in groups)
                if dialect == "oracle"
                else "VALUES " + ",".join(groups)
            )
            if dialect in {"sqlite", "postgresql"}:
                with closing(connection.execute(query, parameters)) as cursor:
                    affected = cursor.rowcount
            else:
                native = import_module(f"branespace.data_layer.{dialect}.database.statements")
                affected = native.execute(connection, query, parameters)
        if affected != len(batch):
            raise TransactionScopeError("Canonical graph projection has an incomplete row set.")


def _create_relation_set(owner, drafts, actor_id):
    targets = tuple(
        sorted(
            {
                target_id
                for draft in drafts
                for target_id in relation_brane_target_ids(draft.participants)
            }
        )
    )
    for offset in range(0, len(targets), 100):
        selected = targets[offset : offset + 100]
        parameters = {f"id{i}": value for i, value in enumerate(selected)}
        rows = _graph_rows(
            owner,
            "SELECT id FROM "
            + _graph_table(owner, "branes")
            + " WHERE id IN ("
            + ",".join(_graph_bind(owner, key) for key in parameters)
            + ")",
            parameters,
        )
        if {row["id"] for row in rows} != set(selected):
            raise BraneValidationError("Canonical relation endpoint is unavailable.")
    created = []
    for draft in drafts:
        identity = str(uuid4())
        event = owner._events.append(
            event_type=RELATION_CREATED_EVENT_TYPE,
            source=RELATION_EVENT_SOURCE,
            actor_id=actor_id,
            payload={
                "relation_id": identity,
                "relation_type": draft.relation_type,
                "weight": draft.weight,
                "schema_version": draft.schema_version,
                "participants": relation_participants_payload(draft.participants),
            },
        )
        created.append((identity, event.id, draft))
    _graph_insert(
        owner,
        "relations",
        ("id", "relation_type", "source_event_id", "weight", "schema_version"),
        tuple(
            (key, draft.relation_type, event_id, draft.weight, draft.schema_version)
            for key, event_id, draft in created
        ),
    )
    _graph_insert(
        owner,
        "relation_participants",
        ("relation_id", "position", "role", "target_type", "target_id"),
        tuple(
            (key, p.position, p.role, p.target_type.value, p.target_id)
            for key, _, draft in created
            for p in draft.participants
        ),
    )
    parameters = {f"id{i}": row[0] for i, row in enumerate(created)}
    selected = ",".join(_graph_bind(owner, key) for key in parameters)
    if owner._dialect == "sqlite":
        with closing(
            owner._transactions._connection.execute(
                "INSERT INTO relation_adjacency (anchor_target_type,anchor_target_id,relation_type,"
                "source_event_sequence,relation_id,peer_role,peer_target_type,peer_target_id,"
                "relation_created_at,source_event_id) "
                "SELECT a.target_type,a.target_id,r.relation_type,e.sequence,r.id,b.role,"
                "b.target_type,b.target_id,r.created_at,e.id FROM relations r "
                "JOIN events e ON e.id=r.source_event_id "
                "JOIN relation_participants a ON a.relation_id=r.id "
                "JOIN relation_participants b ON b.relation_id=r.id AND b.position<>a.position "
                "WHERE r.id IN (" + selected + ")",
                parameters,
            )
        ) as cursor:
            if cursor.rowcount != sum(
                len(d.participants) * (len(d.participants) - 1) for d in drafts
            ):
                raise TransactionScopeError("Canonical graph adjacency is incomplete.")
    records = _graph_rows(
        owner,
        "SELECT id,relation_type,source_event_id,created_at,weight,schema_version FROM "
        + _graph_table(owner, "relations")
        + " WHERE id IN ("
        + selected
        + ")",
        parameters,
    )
    found = {row["id"]: row for row in records}
    if len(records) != len(created) or set(found) != set(parameters.values()):
        raise TransactionScopeError("Canonical relation result is incomplete.")
    result = []
    for identity, event_id, draft in created:
        record = found[identity]
        if (
            record["relation_type"],
            record["source_event_id"],
            record["weight"],
            record["schema_version"],
        ) != (draft.relation_type, event_id, draft.weight, draft.schema_version):
            raise TransactionScopeError("Canonical relation result differs from its command.")
        result.append(Relation(**record, participants=draft.participants))
    return tuple(result)


def _actor_id(value):
    value = validate_optional_actor_id(value)
    return None if value is None else str.__str__(value)


def _participant(item):
    captured = RelationParticipant(
        str.__str__(item.role), item.target_type, str.__str__(item.target_id), item.position,
    )
    return RelationParticipant(captured.role, captured.target_type, captured.target_id,
                               int.__int__(captured.position))
