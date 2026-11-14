"""Canonical graph projections participating in one PostgreSQL transaction."""

from __future__ import annotations

import json
from collections.abc import Sequence

from psycopg import Connection, Error

from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.substrate.branes import (
    Brane,
    BraneValidationError,
    Relation,
    RelationParticipant,
    require_non_empty,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_target_type,
    validate_relation_weight,
)
from branespace.kernel.ports.substrate.branes import BraneReadError
from branespace.kernel.ports.substrate.relations import (
    RELATION_READ_FAILED_REASON,
    RelationAdjacencyEntry,
    RelationReadError,
    RelationReadResult,
)


class PostgreSQLBraneStore:
    def __init__(self, connection: Connection, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def list_branes(self, *, limit: int) -> tuple[Brane, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BraneReadError("brane inspection limit must be between 1 and 100.")
        rows = self._connection.execute(
            "SELECT id, brane_type, source_event_id, created_at FROM branes "
            'ORDER BY created_at COLLATE "C", id COLLATE "C" LIMIT %s',
            (limit,),
        ).fetchall()
        try:
            return tuple(_brane(row) for row in rows)
        except TypeError, ValueError:
            raise BraneReadError("brane registry contains invalid data.") from None

    def create_brane(self, *, brane_id: str, brane_type: str, source_event_id: str) -> Brane:
        self._transactions.require_writable(self._connection)
        row = self._connection.execute(
            "INSERT INTO branes (id, brane_type, source_event_id) VALUES (%s, %s, %s) RETURNING *",
            (
                require_non_empty("brane_id", brane_id),
                require_non_empty("brane_type", brane_type),
                require_non_empty("source_event_id", source_event_id),
            ),
        ).fetchone()
        return _brane(row)

    def get_branes(self, brane_ids):
        from branespace.data_layer.agent_custody.graph_sets.read import read_exact_branes

        if getattr(self.get_brane, "__func__", None) is not _SCALAR_BRANE_READ:
            return tuple(self.get_brane(identity) for identity in brane_ids)
        return read_exact_branes(self._connection, brane_ids, dialect="postgresql",
                                decode=lambda row: Brane(**row))

    def get_brane(self, brane_id: str) -> Brane | None:
        row = self._connection.execute(
            "SELECT * FROM branes WHERE id = %s", (require_non_empty("brane_id", brane_id),)
        ).fetchone()
        return None if row is None else _brane(row)


class PostgreSQLRelationStore:
    def __init__(self, connection: Connection, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read_results_for_target(
        self, *, target_type: str, target_id: str, limit: int
    ) -> tuple[RelationReadResult, ...]:
        target_type = validate_relation_target_type(target_type).value
        target_id = require_non_empty("target_id", target_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise RelationReadError("relation inspection limit must be between 1 and 100.")
        try:
            rows = self._connection.execute(
                "SELECT r.id, r.relation_type, r.source_event_id, r.created_at, "
                "r.weight, r.schema_version FROM relations r "
                "WHERE EXISTS (SELECT 1 FROM relation_participants p "
                'WHERE p.relation_id COLLATE "C" = r.id COLLATE "C" '
                'AND p.target_type COLLATE "C" = %s AND p.target_id COLLATE "C" = %s) '
                'ORDER BY r.created_at COLLATE "C", r.id COLLATE "C" LIMIT %s',
                (target_type, target_id, limit),
            ).fetchall()
            return tuple(
                _relation_read_result(row, self._participant_rows(row["id"])) for row in rows
            )
        except Error, OSError, OverflowError:
            raise RelationReadError(RELATION_READ_FAILED_REASON) from None

    def read_results_by_types(
        self, *, relation_types: Sequence[str], limit: int
    ) -> tuple[RelationReadResult, ...]:
        if type(limit) is not int or not 1 <= limit <= 101:
            raise RelationReadError("relation inspection limit must be between 1 and 101.")
        types = [require_non_empty("relation_type", value) for value in relation_types]
        if not types:
            return ()
        try:
            rows = self._connection.execute(
                'SELECT * FROM relations WHERE relation_type COLLATE "C" = ANY(%s) '
                'ORDER BY created_at COLLATE "C", id COLLATE "C" LIMIT %s',
                (types, limit),
            ).fetchall()
            return tuple(
                _relation_read_result(row, self._participant_rows(row["id"])) for row in rows
            )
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
        for _name, value, minimum in (
            ("after_sequence", after_sequence, 0),
            ("before_sequence", before_sequence, 1),
        ):
            if value is not None and (
                type(value) is not int or not minimum <= value <= (1 << 63) - 1
            ):
                raise RelationReadError("relation window cursor is invalid.")
        target_type = validate_relation_target_type(anchor_target_type).value
        target_id = require_non_empty("anchor_target_id", anchor_target_id)
        relation_type = require_non_empty("relation_type", relation_type)
        direction = "ASC" if after_sequence is not None else "DESC"
        predicate = "TRUE"
        cursor = ()
        if after_sequence is not None:
            predicate, cursor = "e.sequence > %s", (after_sequence,)
        elif before_sequence is not None:
            predicate, cursor = "e.sequence < %s", (before_sequence,)
        try:
            rows = self._connection.execute(
                "WITH candidates AS (SELECT DISTINCT e.sequence FROM relations r "
                "JOIN events e ON e.id = r.source_event_id "
                "JOIN relation_participants a ON a.relation_id = r.id "
                'WHERE a.target_type COLLATE "C" = %s AND a.target_id COLLATE "C" = %s '
                f'AND r.relation_type COLLATE "C" = %s AND {predicate} '
                f"ORDER BY e.sequence {direction} LIMIT %s) "
                "SELECT * FROM (SELECT DISTINCT a.target_type AS anchor_target_type, a.target_id AS anchor_target_id, "
                "r.relation_type, e.sequence AS source_event_sequence, r.id AS relation_id, "
                "p.role AS peer_role, p.target_type AS peer_target_type, p.target_id AS peer_target_id, "
                "r.created_at AS relation_created_at, e.id AS source_event_id "
                "FROM relations r JOIN events e ON e.id = r.source_event_id "
                "JOIN candidates c ON c.sequence = e.sequence "
                "JOIN relation_participants a ON a.relation_id = r.id "
                "JOIN relation_participants p ON p.relation_id = r.id AND p.position <> a.position "
                'WHERE a.target_type COLLATE "C" = %s AND a.target_id COLLATE "C" = %s '
                'AND r.relation_type COLLATE "C" = %s) AS peers '
                f'ORDER BY source_event_sequence {direction}, relation_id COLLATE "C" {direction}, '
                f'peer_role COLLATE "C" {direction}, '
                f'peer_target_type COLLATE "C" {direction}, peer_target_id COLLATE "C" {direction}',
                (
                    target_type,
                    target_id,
                    relation_type,
                    *cursor,
                    limit,
                    target_type,
                    target_id,
                    relation_type,
                ),
            ).fetchall()
            return tuple(RelationAdjacencyEntry(**row) for row in rows)
        except Error, OSError, OverflowError, TypeError, ValueError:
            raise RelationReadError(RELATION_READ_FAILED_REASON) from None

    def _participant_rows(self, relation_id):
        return self._connection.execute(
            "SELECT position, role, target_type, target_id FROM relation_participants "
            'WHERE relation_id COLLATE "C" = %s ORDER BY position',
            (relation_id,),
        ).fetchall()

    def create_relations(self, projections):
        from branespace.data_layer.agent_custody.graph_sets.write import create_relation_projections

        return create_relation_projections(self, projections, dialect="postgresql")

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
        relation_id = require_non_empty("relation_id", relation_id)
        relation_type = require_non_empty("relation_type", relation_type)
        source_event_id = require_non_empty("source_event_id", source_event_id)
        participants = tuple(participants)
        validate_relation_participants(participants)
        weight = validate_relation_weight(weight)
        schema_version = validate_relation_schema_version(schema_version)
        # A savepoint preserves statement-level graph atomicity if a caller
        # handles a rejected relation inside its larger command transaction.
        with self._connection.transaction():
            row = self._connection.execute(
                "INSERT INTO relations (id, relation_type, source_event_id, weight, schema_version) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING *",
                (relation_id, relation_type, source_event_id, weight, schema_version),
            ).fetchone()
            for participant in participants:
                self._connection.execute(
                    "INSERT INTO relation_participants "
                    "(relation_id, position, role, target_type, target_id) VALUES (%s, %s, %s, %s, %s)",
                    (
                        relation_id,
                        participant.position,
                        participant.role,
                        participant.target_type.value,
                        participant.target_id,
                    ),
                )
        return Relation(**row, participants=participants)

    def read_matches(self, selectors):
        from branespace.data_layer.agent_custody.graph_sets.read import read_relation_matches

        return read_relation_matches(
            self._connection, selectors, dialect='postgresql', decode=_relation
        )

    def get_relations(self, relation_ids) -> dict[str, Relation]:
        """Read exact graph witnesses in bounded sets within the caller's snapshot."""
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
            placeholders = ",".join("%s" for _ in batch)
            found = self._connection.execute(query.format(placeholders), batch).fetchall()
            grouped = {}
            for row in found:
                record, participants = grouped.setdefault(
                    row["id"],
                    (
                        {
                            key: row[key]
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
                if row["position"] is not None:
                    participants.append(
                        {key: row[key] for key in ("role", "target_type", "target_id", "position")}
                    )
            result.update(
                {
                    identity: _relation(record, participants)
                    for identity, (record, participants) in grouped.items()
                }
            )
        return result

    def get_relation(self, relation_id: str) -> Relation | None:
        row = self._connection.execute(
            "SELECT * FROM relations WHERE id = %s",
            (require_non_empty("relation_id", relation_id),),
        ).fetchone()
        if row is None:
            return None
        return _relation(row, self._participant_rows(relation_id))

    def list_relations_for_target_by_types(
        self, *, target_type: str, target_id: str, relation_types: Sequence[str], limit: int
    ) -> tuple[Relation, ...]:
        target_type = validate_relation_target_type(target_type).value
        target_id = require_non_empty("target_id", target_id)
        relation_types = [require_non_empty("relation_type", value) for value in relation_types]
        if type(limit) is not int or not 1 <= limit <= (1 << 63) - 1:
            raise BraneValidationError("limit must be a positive integer.")
        if not relation_types:
            return ()
        rows = self._connection.execute(
            "SELECT r.id FROM relations r WHERE r.relation_type = ANY(%s) "
            "AND EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id = r.id "
            "AND p.target_type = %s AND p.target_id = %s) ORDER BY r.created_at, r.id LIMIT %s",
            (relation_types, target_type, target_id, limit),
        ).fetchall()
        return tuple(self.get_relation(row["id"]) for row in rows)

    def list_relations_for_brane(self, brane_id: str) -> tuple[Relation, ...]:
        rows = self._connection.execute(
            "SELECT r.id FROM relations r WHERE EXISTS (SELECT 1 FROM relation_participants p "
            "WHERE p.relation_id = r.id AND p.target_type = 'brane' AND p.target_id = %s) "
            "ORDER BY r.created_at, r.id",
            (require_non_empty("brane_id", brane_id),),
        ).fetchall()
        return tuple(self.get_relation(row["id"]) for row in rows)

    def find_relation_by_type_and_participants(
        self,
        *,
        relation_type: str,
        participants: Sequence[RelationParticipant],
    ) -> Relation | None:
        relation_type = require_non_empty("relation_type", relation_type)
        participants = tuple(participants)
        validate_relation_participants(participants)
        expected = json.dumps(
            [
                [value.position, value.role, value.target_type.value, value.target_id]
                for value in sorted(participants, key=lambda value: value.position)
            ]
        )
        row = self._connection.execute(
            "SELECT r.id FROM relations r WHERE r.relation_type = %s "
            "AND (SELECT jsonb_agg(jsonb_build_array(p.position, p.role, p.target_type, p.target_id) "
            "ORDER BY p.position) FROM relation_participants p WHERE p.relation_id = r.id) = %s::jsonb "
            "ORDER BY r.created_at, r.id LIMIT 1",
            (relation_type, expected),
        ).fetchone()
        return None if row is None else self.get_relation(row["id"])


def _brane(row) -> Brane:
    return Brane(
        id=row["id"],
        brane_type=row["brane_type"],
        source_event_id=row["source_event_id"],
        created_at=row["created_at"],
    )


def _relation(row, participants) -> Relation:
    return Relation(
        id=row["id"],
        relation_type=row["relation_type"],
        source_event_id=row["source_event_id"],
        created_at=row["created_at"],
        weight=row["weight"],
        schema_version=row["schema_version"],
        participants=tuple(RelationParticipant(**participant) for participant in participants),
    )


def _relation_read_result(row, participants) -> RelationReadResult:
    try:
        relation = _relation(row, participants)
    except BraneValidationError:
        relation = None
    return RelationReadResult(
        relation_id=row["id"],
        relation_type=row["relation_type"],
        source_event_id=row["source_event_id"],
        created_at=row["created_at"],
        relation=relation,
        error="relation invalid" if relation is None else None,
    )


_SCALAR_BRANE_READ = PostgreSQLBraneStore.get_brane
