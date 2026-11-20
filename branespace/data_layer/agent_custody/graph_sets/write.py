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


def _value_rows(owner, name, columns, rows):
    parameters, groups = {}, []
    for index, row in enumerate(rows):
        keys = tuple(f"{name}{index}_{column}" for column in columns)
        parameters.update(zip(keys, row, strict=True))
        groups.append("(" + ",".join(_graph_bind(owner, key) for key in keys) + ")")
    values = (" UNION ALL ".join("SELECT " + group[1:-1] + " FROM dual" for group in groups)
              if owner.dialect == "oracle" else "VALUES " + ",".join(groups))
    return values, parameters


def _graph_insert(owner, table, columns, values):
    """Only fixed projection tables/columns chosen by this adapter call here."""
    connection, dialect = owner.connection, owner.dialect
    for offset in range(0, len(values), 100):
        batch = values[offset : offset + 100]
        source, parameters = _value_rows(owner, "r", columns, batch)
        prefix = "INSERT INTO " + _graph_table(owner, table) + " (" + ",".join(columns) + ") "
        if dialect == "sqlserver":
            rows = _graph_rows(
                owner,
                "DECLARE @written TABLE (id nvarchar(512)); "
                + prefix
                + "OUTPUT INSERTED."
                + columns[0]
                + " INTO @written "
                + source
                + "; SELECT COUNT(*) AS affected FROM @written",
                parameters,
            )
            affected = rows[0]["affected"] if len(rows) == 1 else None
        else:
            query = prefix + source
            if dialect in {"sqlite", "postgresql"}:
                with closing(connection.execute(query, parameters)) as cursor:
                    affected = cursor.rowcount
            else:
                native = import_module(f"branespace.data_layer.{dialect}.database.statements")
                affected = native.execute(connection, query, parameters)
        if affected != len(batch):
            raise TransactionScopeError("Canonical graph projection has an incomplete row set.")


def insert_participants(owner, relation_id, participants):
    _graph_insert(owner, "relation_participants", ("relation_id", "position", "role", "target_type", "target_id"),
        tuple((relation_id, p.position, p.role, p.target_type.value, p.target_id) for p in participants))


def _project_headers_and_participants(owner, created, *, return_created=False):
    headers = tuple((key, draft.relation_type, event_id, draft.weight, draft.schema_version)
                    for key, event_id, draft in created)
    members = tuple((key, p.position, p.role, p.target_type.value, p.target_id)
                    for key, _, draft in created for p in draft.participants)
    parts = (("relations", ("id", "relation_type", "source_event_id", "weight", "schema_version"), headers),
             ("relation_participants", ("relation_id", "position", "role", "target_type", "target_id"), members))
    if owner.dialect not in {"oracle", "sqlserver"} or len(members) > 100:
        for table, columns, values in parts:
            _graph_insert(owner, table, columns, values)
        if return_created:
            receipt = _graph_rows(owner, "SELECT created_at FROM " + _graph_table(owner, "relations") + " WHERE id="
                                  + _graph_bind(owner, "id"), {"id": headers[0][0]})
            if len(receipt) != 1:
                raise TransactionScopeError("Canonical relation creation has no unique receipt.")
            return receipt[0]["created_at"]
        return None
    statements, parameters = [], {}
    for key, (table, columns, values) in zip(("h", "p"), parts, strict=True):
        source, binds = _value_rows(owner, key, columns, values)
        insert = "INSERT INTO " + _graph_table(owner, table) + " (" + ",".join(columns) + ") "
        if owner.dialect == "sqlserver":
            insert += "OUTPUT INSERTED." + columns[0] + (",INSERTED.created_at" if key == "h" else "")
            insert += " INTO @" + key + " "
        elif return_created and key == "h":
            source = "VALUES (" + ",".join(_graph_bind(owner, "h0_" + c) for c in columns) + ")"
            source += " RETURNING created_at INTO :created"
        statements.append(insert + source)
        parameters.update(binds)
    header, member = statements
    if owner.dialect == "oracle":
        # Both tables and their triggers run in order inside the calling writer.
        with owner.connection.cursor() as cursor:
            nh, np = cursor.var(int), cursor.var(int)
            receipt = cursor.var(str, size=64) if return_created else None
            if receipt is not None:
                parameters["created"] = receipt
            cursor.execute("BEGIN " + header + "; :nh := SQL%ROWCOUNT; " + member
                           + "; :np := SQL%ROWCOUNT; END;", dict(parameters, nh=nh, np=np))
            counts = nh.getvalue(), np.getvalue()
            created_at = None if receipt is None else receipt.getvalue()
    else:
        sql = ("DECLARE @h TABLE(id nvarchar(512),created_at nvarchar(24)); DECLARE @p TABLE(id nvarchar(512)); "
               + header + "; " + member + "; SELECT (SELECT COUNT(*) FROM @h) AS headers,"
               "(SELECT COUNT(*) FROM @p) AS members,(SELECT MIN(created_at) FROM @h) AS created_at")
        result = _graph_rows(owner, sql, parameters)
        counts = (result[0]["headers"], result[0]["members"]) if len(result) == 1 else None
        created_at = result[0]["created_at"] if counts is not None and return_created else None
    if counts != (len(headers), len(members)):
        raise TransactionScopeError("Canonical graph projection has an incomplete row set.")
    return created_at


def create_native_relation(store, parameters, participants, *, dialect):
    """One native submission for the header, ordered participants and generated timestamp."""
    owner = RelationProjectionWriter(store._connection, store._transactions, dialect)
    draft = RelationDraft(parameters["relation_type"], participants, parameters["weight"], parameters["schema_version"])
    with owner.transactions.savepoint():
        created_at = _project_headers_and_participants(
            owner, ((parameters["id"], parameters["event_id"], draft),), return_created=True,
        )
        if type(created_at) is not str or not created_at:
            raise TransactionScopeError("Canonical graph creation has no native timestamp.")
        return Relation(id=parameters["id"], relation_type=draft.relation_type, source_event_id=parameters["event_id"],
                        created_at=created_at, weight=draft.weight, schema_version=draft.schema_version,
                        participants=participants)


def project_relations(owner, created, *, source_fields=()):
    drafts = tuple(row[2] for row in created)
    _project_headers_and_participants(owner, created)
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
    fields = "r.id,r.relation_type,r.source_event_id,r.created_at,r.weight,r.schema_version"
    tables = _graph_table(owner, "relations") + " r"
    if source_fields:
        fields += (",e.sequence AS event_sequence,e.event_type,e.actor_id,e.source,"
                   "e.payload_json,e.created_at AS event_created_at")
        tables += " JOIN " + _graph_table(owner, "events") + " e ON e.id=r.source_event_id"
    records = _graph_rows(
        owner, f"SELECT {fields} FROM {tables} WHERE r.id IN ({selected})", parameters,
    )
    found = {row["id"]: row for row in records}
    if len(records) != len(created) or set(found) != set(parameters.values()):
        raise TransactionScopeError("Canonical relation result is incomplete.")
    result = []
    sequence = 0
    for index, (identity, event_id, draft) in enumerate(created):
        record = found[identity]
        if source_fields:
            sequence = _require_event_receipt(record, event_id, source_fields[index][1], sequence)
        if (
            record["relation_type"],
            record["source_event_id"],
            record["weight"],
            record["schema_version"],
        ) != (draft.relation_type, event_id, draft.weight, draft.schema_version):
            raise TransactionScopeError("Canonical relation result differs from its command.")
        result.append(Relation(**record, participants=draft.participants))
    return tuple(result)


def _require_event_receipt(record, event_id, expected, previous_sequence):
    from branespace.data_layer.transactions.event_commands import read_stored_event

    event = read_stored_event({
        "id": event_id, "sequence": record.pop("event_sequence"),
        "created_at": record.pop("event_created_at"),
        **{key: record.pop(key) for key in ("event_type", "actor_id", "source", "payload_json")},
    })
    if (event.sequence <= previous_sequence or event.event_type != expected["event_type"]
            or event.actor_id != expected["actor_id"] or event.source != expected["source"]
            or event.payload != expected["payload"]):
        raise TransactionScopeError("Canonical relation event differs from its ordered command.")
    return event.sequence
