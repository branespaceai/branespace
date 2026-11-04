"""Bounded native graph projection shared by canonical commands and replay owners.

Canonical event creation and endpoint policy stay in the kernel service. This
module only persists an already-owned relation set inside one atomic fragment.
"""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from importlib import import_module

from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    Relation,
    RelationDraft,
    RelationParticipant,
)
from branespace.kernel.ports.substrate.relations import RelationProjection
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@dataclass(frozen=True)
class RelationProjectionWriter:
    connection: object
    transactions: object
    dialect: str


def create_relation_projections(store, projections, *, dialect):
    if type(projections) is not tuple or len(projections) > 100:
        raise BraneValidationError("Relation projection set exceeds its bound.")
    captured = []
    for item in projections:
        if type(item) is not RelationProjection:
            raise BraneValidationError("Relation projection requires exact typed input.")
        item.__post_init__()
        draft = item.draft
        participants = tuple(RelationParticipant(p.role, p.target_type, p.target_id, p.position)
                             for p in draft.participants)
        captured.append((str.__str__(item.relation_id), str.__str__(item.source_event_id),
                         RelationDraft(draft.relation_type, participants, draft.weight,
                                       draft.schema_version)))
    created = tuple(captured)
    if len({row[0] for row in created}) != len(created):
        raise BraneValidationError("Relation projection identities are repeated.")
    transactions = None if dialect == "sqlite" else store._transactions
    if transactions is not None:
        transactions.require_writable(store._connection)
    if not created:
        return ()
    owner = RelationProjectionWriter(store._connection, transactions, dialect)
    with relation_set_savepoint(owner):
        return project_relations(owner, created)


@contextmanager
def relation_set_savepoint(owner):
    connection, dialect = owner.connection, owner.dialect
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
        with owner.transactions.savepoint():
            yield


def _graph_rows(owner, query, parameters):
    connection, dialect = owner.connection, owner.dialect
    if dialect in {"sqlite", "postgresql"}:
        with closing(connection.execute(query, parameters)) as cursor:
            return tuple(dict(row) for row in cursor)
    return import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
        connection,
        query,
        parameters,
    )


def _graph_bind(owner, name):
    return ":" + name if owner.dialect in {"sqlite", "oracle"} else "%(" + name + ")s"


def _graph_table(owner, name):
    return f"[__core__].[{name}]" if owner.dialect == "sqlserver" else name


def _graph_insert(owner, table, columns, values):
    """Only fixed projection tables/columns chosen by this adapter call here."""
    connection, dialect = owner.connection, owner.dialect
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


def project_relations(owner, created):
    drafts = tuple(row[2] for row in created)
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
    if owner.dialect == "sqlite":
        with closing(
            owner.connection.execute(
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
