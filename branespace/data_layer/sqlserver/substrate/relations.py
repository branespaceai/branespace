"""Normalized SQLServer relations and deterministic bounded graph inspection."""

from __future__ import annotations

from collections.abc import Sequence

from pyodbc import Connection, Error

from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    require_non_empty,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_target_type,
    validate_relation_weight,
)
from branespace.kernel.ports.substrate.relations import (
    RELATION_READ_FAILED_REASON,
    RelationAdjacencyEntry,
    RelationReadError,
    RelationReadResult,
)


class SQLServerRelationStore:
    def __init__(self, connection: Connection, transactions: SQLServerUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def create_relations(self, projections):
        from branespace.data_layer.agent_custody.graph_sets.write import create_relation_projections

        return create_relation_projections(self, projections, dialect="sqlserver")

    def create_relation(
        self,
        *,
        relation_id: str,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        source_event_id: str,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation:
        self._transactions.require_writable(self._connection)
        parameters = {
            "id": require_non_empty("relation_id", relation_id),
            "relation_type": require_non_empty("relation_type", relation_type),
            "event_id": require_non_empty("source_event_id", source_event_id),
            "weight": validate_relation_weight(weight),
            "schema_version": validate_relation_schema_version(schema_version),
        }
        participants = tuple(participants)
        validate_relation_participants(participants)
        with self._transactions.savepoint():
            returned = row(
                self._connection,
                "DECLARE @created TABLE (created_at nvarchar(24)); "
                "INSERT INTO relations (id,relation_type,source_event_id,weight,schema_version) "
                "OUTPUT INSERTED.created_at INTO @created "
                "VALUES (%(id)s,%(relation_type)s,%(event_id)s,%(weight)s,%(schema_version)s); "
                "SELECT created_at FROM @created",
                parameters,
            )
            if returned is None:
                raise BraneValidationError("relation was not persisted.")
            for participant in participants:
                execute(
                    self._connection,
                    (
                        "INSERT INTO relation_participants (relation_id,position,role,target_ty"
                        "pe,target_id) VALUES (%(id)s,%(position)s,%(role)s,%(target_type)s,%(t"
                        "arget_id)s)"
                    ),
                    {
                        "id": relation_id,
                        "position": participant.position,
                        "role": participant.role,
                        "target_type": participant.target_type.value,
                        "target_id": participant.target_id,
                    },
                )
        return Relation(
            id=parameters["id"],
            relation_type=parameters["relation_type"],
            source_event_id=parameters["event_id"],
            created_at=returned["created_at"],
            weight=parameters["weight"],
            schema_version=parameters["schema_version"],
            participants=participants,
        )

    def read_matches(self, selectors):
        from branespace.data_layer.agent_custody.graph_sets.read import read_relation_matches

        self._transactions.require_readable(self._connection)
        return read_relation_matches(
            self._connection, selectors, dialect='sqlserver', decode=_relation
        )

    def get_relations(self, relation_ids) -> dict[str, Relation]:
        """Read exact graph witnesses in bounded sets within the caller's snapshot."""
        self._transactions.require_readable(self._connection)
        identities = tuple(
            dict.fromkeys(require_non_empty("relation_id", value) for value in relation_ids)
        )
        result = {}
        query = (
            "SELECT r.id,r.relation_type,r.source_event_id,r.created_at,r.weight,r.schema_version,"
            "p.role,p.target_type,p.target_id,p.position FROM relations r "
            "LEFT JOIN relation_participants p ON p.relation_id=r.id "
            "WHERE r.id IN ({}) ORDER BY r.id,p.position"
        )
        for offset in range(0, len(identities), 500):
            batch = identities[offset : offset + 500]
            parameters = {f"id{index}": value for index, value in enumerate(batch)}
            placeholders = ",".join("%(" + name + ")s" for name in parameters)
            found = rows(self._connection, query.format(placeholders), parameters)
            grouped = {}
            for found_row in found:
                record, participants = grouped.setdefault(
                    found_row["id"],
                    (
                        {
                            key: found_row[key]
                            for key in (
                                "id",
                                "relation_type",
                                "source_event_id",
                                "created_at",
                                "weight",
                                "schema_version",
                            )
                        },
                        [],
                    ),
                )
                if found_row["position"] is not None:
                    participants.append(
                        {
                            key: found_row[key]
                            for key in ("role", "target_type", "target_id", "position")
                        }
                    )
            result.update(
                {
                    identity: _relation(record, participants)
                    for identity, (record, participants) in grouped.items()
                }
            )
        return result

    def get_relation(self, relation_id: str) -> Relation | None:
        record = row(
            self._connection,
            "SELECT * FROM relations WHERE id=%(id)s",
            {"id": require_non_empty("relation_id", relation_id)},
        )
        if record is None:
            return None
        return _relation(record, self._participants((record,))[relation_id])

    def list_relations_for_brane(self, brane_id: str) -> tuple[Relation, ...]:
        records = rows(
            self._connection,
            (
                "SELECT r.* FROM relations r WHERE EXISTS (SELECT 1 FROM relation_participants "
                "p WHERE p.relation_id=r.id AND p.target_type='brane' AND p.target_id=%(id)s) "
                "ORDER BY r.created_at,r.id"
            ),
            {"id": require_non_empty("brane_id", brane_id)},
        )
        return self._materialize(records)

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]:
        if type(limit) is not int or not 1 <= limit <= (1 << 63) - 1:
            raise BraneValidationError("limit must be a positive integer.")
        parameters = {
            "target_type": validate_relation_target_type(target_type).value,
            "target_id": require_non_empty("target_id", target_id),
            "page_limit": limit,
        }
        predicate, types = _types(relation_types)
        return self._materialize(
            rows(
                self._connection,
                (
                    f"SELECT r.* FROM relations r WHERE "
                    f"{predicate}"
                    f" AND EXISTS (SELECT 1 FROM relation_participants p WHERE "
                    f"p.relation_id=r.id AND p.target_type=%(target_type)s AND "
                    f"p.target_id=%(target_id)s) ORDER BY r.created_at,r.id OFFSET 0 ROWS FETCH "
                    f"NEXT %(page_limit)s ROWS ONLY"
                ),
                {**parameters, **types},
            )
        )

    def find_relation_by_type_and_participants(
        self,
        *,
        relation_type: str,
        participants: Sequence[RelationParticipant],
    ) -> Relation | None:
        participants = tuple(participants)
        validate_relation_participants(participants)
        parameters = {
            "kind": require_non_empty("relation_type", relation_type),
            "total": len(participants),
        }
        alternatives = []
        for i, participant in enumerate(participants):
            parameters.update(
                {
                    f"role_{i}": participant.role,
                    f"type_{i}": participant.target_type.value,
                    f"id_{i}": participant.target_id,
                    f"pos_{i}": participant.position,
                }
            )
            alternatives.append(
                f"(p.role=%(role_"
                f"{i}"
                f")s AND p.target_type=%(type_"
                f"{i}"
                f")s AND p.target_id=%(id_"
                f"{i}"
                f")s AND p.position=%(pos_"
                f"{i}"
                f")s)"
            )
        record = row(
            self._connection,
            (
                f"SELECT r.* FROM relations r WHERE r.relation_type=%(kind)s AND (SELECT "
                f"COUNT(*) FROM relation_participants p WHERE p.relation_id=r.id)=%(total)s AND "
                f"(SELECT COUNT(*) FROM relation_participants p WHERE p.relation_id=r.id AND ("
                f"{' OR '.join(alternatives)}"
                f"))=%(total)s ORDER BY r.created_at,r.id OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
            ),
            parameters,
        )
        return (
            None
            if record is None
            else _relation(record, self._participants((record,))[record["id"]])
        )

    def read_results_by_types(
        self,
        *,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[RelationReadResult, ...]:
        if type(limit) is not int or not 1 <= limit <= 101:
            raise RelationReadError("relation inspection limit must be between 1 and 101.")
        predicate, parameters = _types(relation_types)
        parameters["page_limit"] = limit
        return self._diagnostics(predicate, parameters)

    def read_results_for_target(
        self,
        *,
        target_type: str,
        target_id: str,
        limit: int,
    ) -> tuple[RelationReadResult, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise RelationReadError("relation inspection limit must be between 1 and 100.")
        return self._diagnostics(
            (
                "EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id=r.id AND "
                "p.target_type=%(target_type)s AND p.target_id=%(target_id)s)"
            ),
            {
                "target_type": validate_relation_target_type(target_type).value,
                "target_id": require_non_empty("target_id", target_id),
                "page_limit": limit,
            },
        )

    def _diagnostics(self, predicate: str, parameters: dict) -> tuple[RelationReadResult, ...]:
        try:
            records = rows(
                self._connection,
                (
                    f"SELECT r.* FROM relations r WHERE "
                    f"{predicate}"
                    f" ORDER BY r.created_at,r.id OFFSET 0 ROWS FETCH NEXT %(page_limit)s ROWS "
                    f"ONLY"
                ),
                parameters,
            )
            participants = self._participants(records)
            return tuple(_read_result(record, participants[record["id"]]) for record in records)
        except Error, OSError, OverflowError:
            raise RelationReadError(RELATION_READ_FAILED_REASON) from None

    def read_adjacency_window(
        self,
        *,
        anchor_target_type: str,
        anchor_target_id: str,
        relation_type: str,
        limit: int,
        after_sequence: int | None = None,
        before_sequence: int | None = None,
    ) -> tuple[RelationAdjacencyEntry, ...]:
        if type(limit) is not int or not 1 <= limit <= 101:
            raise RelationReadError("relation window limit must be between 1 and 101.")
        if after_sequence is not None and before_sequence is not None:
            raise RelationReadError("relation window cursors are mutually exclusive.")
        for value, minimum in ((after_sequence, 0), (before_sequence, 1)):
            if value is not None and (
                type(value) is not int or not minimum <= value <= (1 << 63) - 1
            ):
                raise RelationReadError("relation window cursor is invalid.")
        parameters = {
            "target_type": validate_relation_target_type(anchor_target_type).value,
            "target_id": require_non_empty("anchor_target_id", anchor_target_id),
            "kind": require_non_empty("relation_type", relation_type),
            "page_limit": limit,
        }
        direction, predicate = ("ASC" if after_sequence is not None else "DESC"), "1=1"
        if after_sequence is not None:
            predicate, parameters["cursor_seq"] = "e.sequence > %(cursor_seq)s", after_sequence
        elif before_sequence is not None:
            predicate, parameters["cursor_seq"] = "e.sequence < %(cursor_seq)s", before_sequence
        try:
            records = rows(
                self._connection,
                (
                    f"WITH candidates AS (SELECT DISTINCT e.sequence FROM relations r JOIN "
                    f"events e ON e.id=r.source_event_id JOIN relation_participants a ON "
                    f"a.relation_id=r.id WHERE a.target_type=%(target_type)s AND "
                    f"a.target_id=%(target_id)s AND r.relation_type=%(kind)s AND "
                    f"{predicate}"
                    f" ORDER BY e.sequence "
                    f"{direction}"
                    f" OFFSET 0 ROWS FETCH NEXT %(page_limit)s ROWS ONLY) SELECT * FROM "
                    f"(SELECT DISTINCT a.target_type AS anchor_target_type, a.target_id AS "
                    f"anchor_target_id, r.relation_type, e.sequence AS "
                    f"source_event_sequence, r.id AS relation_id, p.role AS peer_role, "
                    f"p.target_type AS peer_target_type, p.target_id AS peer_target_id, "
                    f"r.created_at AS relation_created_at, e.id AS source_event_id FROM "
                    f"relations r JOIN events e ON e.id=r.source_event_id JOIN candidates c "
                    f"ON c.sequence=e.sequence JOIN relation_participants a ON "
                    f"a.relation_id=r.id JOIN relation_participants p ON p.relation_id=r.id "
                    f"AND p.position<>a.position WHERE a.target_type=%(target_type)s AND "
                    f"a.target_id=%(target_id)s AND r.relation_type=%(kind)s) AS derived_0 "
                    f"ORDER BY source_event_sequence "
                    f"{direction}"
                    f",relation_id "
                    f"{direction}"
                    f",peer_role "
                    f"{direction}"
                    f",peer_target_type "
                    f"{direction}"
                    f",peer_target_id "
                    f"{direction}"
                ),
                parameters,
            )
            return tuple(RelationAdjacencyEntry(**record) for record in records)
        except Error, OSError, OverflowError, TypeError, ValueError:
            raise RelationReadError(RELATION_READ_FAILED_REASON) from None

    def _participants(self, records: tuple[dict, ...]) -> dict[str, list[dict]]:
        result = {record["id"]: [] for record in records}
        ids = tuple(result)
        # A bounded batch also supports complete legacy inventory reads without
        # a query for each relation or exceeding SQLServer's IN-list limit.
        for offset in range(0, len(ids), 900):
            parameters = {f"id_{i}": value for i, value in enumerate(ids[offset : offset + 900])}
            for participant in rows(
                self._connection,
                "SELECT relation_id,position,role,target_type,target_id FROM relation_participants "
                "WHERE relation_id IN ("
                + ",".join(f"%({name})s" for name in parameters)
                + ") ORDER BY relation_id,position",
                parameters,
            ):
                result[participant.pop("relation_id")].append(participant)
        return result

    def _materialize(self, records: tuple[dict, ...]) -> tuple[Relation, ...]:
        participants = self._participants(records)
        return tuple(_relation(record, participants[record["id"]]) for record in records)


def _types(relation_types: Sequence[str]) -> tuple[str, dict]:
    parameters = {
        f"kind_{i}": require_non_empty("relation_type", value)
        for i, value in enumerate(relation_types)
    }
    if not parameters:
        return "1=0", parameters
    # SQLServer 19c accepts at most 1,000 expressions in a single IN list.
    names = tuple(parameters)
    groups = [
        "r.relation_type IN (" + ",".join(f"%({n})s" for n in names[i : i + 900]) + ")"
        for i in range(0, len(names), 900)
    ]
    return "(" + " OR ".join(groups) + ")", parameters


def _relation(record: dict, participants: list[dict]) -> Relation:
    return Relation(**record, participants=tuple(RelationParticipant(**p) for p in participants))


def _read_result(record: dict, participants: list[dict]) -> RelationReadResult:
    relation, error = None, None
    try:
        relation = _relation(record, participants)
    except TypeError, ValueError:
        error = "relation registry contains invalid data."
    return RelationReadResult(
        relation_id=record["id"],
        relation_type=record["relation_type"],
        source_event_id=record["source_event_id"],
        created_at=record["created_at"],
        relation=relation,
        error=error,
    )
