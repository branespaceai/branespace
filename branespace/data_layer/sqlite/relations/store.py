from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from branespace.kernel.domain.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    require_non_empty,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_weight,
)

CREATE_RELATION_SAVEPOINT = "create_relation_projection"


class SQLiteRelationStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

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
        normalized_relation_id = require_non_empty("relation_id", relation_id)
        normalized_relation_type = require_non_empty("relation_type", relation_type)
        normalized_source_event_id = require_non_empty("source_event_id", source_event_id)
        normalized_participants = tuple(participants)
        validate_relation_participants(normalized_participants)
        normalized_weight = validate_relation_weight(weight)
        normalized_schema_version = validate_relation_schema_version(schema_version)

        self._connection.execute(f"SAVEPOINT {CREATE_RELATION_SAVEPOINT}")
        try:
            self._connection.execute(
                """
                INSERT INTO relations (
                    id,
                    relation_type,
                    source_event_id,
                    weight,
                    schema_version
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    normalized_relation_id,
                    normalized_relation_type,
                    normalized_source_event_id,
                    normalized_weight,
                    normalized_schema_version,
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO relation_participants (
                    relation_id,
                    position,
                    role,
                    target_type,
                    target_id
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    (
                        normalized_relation_id,
                        participant.position,
                        participant.role,
                        participant.target_type.value,
                        participant.target_id,
                    )
                    for participant in normalized_participants
                ),
            )
        except sqlite3.IntegrityError as exc:
            rollback_savepoint(self._connection, CREATE_RELATION_SAVEPOINT)
            raise BraneValidationError("relation could not be persisted.") from exc
        except Exception:
            rollback_savepoint(self._connection, CREATE_RELATION_SAVEPOINT)
            raise
        else:
            self._connection.execute(f"RELEASE SAVEPOINT {CREATE_RELATION_SAVEPOINT}")

        return self._relation_by_id(normalized_relation_id)

    def get_relation(self, relation_id: str) -> Relation | None:
        relation_row = self._connection.execute(
            """
            SELECT id, relation_type, source_event_id, created_at, weight, schema_version
            FROM relations
            WHERE id = ?
            """,
            (relation_id,),
        ).fetchone()
        if relation_row is None:
            return None
        return relation_from_rows(relation_row, self._participant_rows(relation_id))

    def list_relations_for_brane(self, brane_id: str) -> tuple[Relation, ...]:
        rows = self._connection.execute(
            """
            SELECT DISTINCT
                r.id,
                r.relation_type,
                r.source_event_id,
                r.created_at,
                r.weight,
                r.schema_version
            FROM relations AS r
            JOIN relation_participants AS rp ON rp.relation_id = r.id
            WHERE rp.target_type = 'brane'
                AND rp.target_id = ?
            ORDER BY r.created_at, r.id
            """,
            (brane_id,),
        ).fetchall()
        return tuple(relation_from_rows(row, self._participant_rows(row["id"])) for row in rows)

    def _relation_by_id(self, relation_id: str) -> Relation:
        relation = self.get_relation(relation_id)
        if relation is None:
            raise BraneValidationError(f"relation not found: {relation_id}.")
        return relation

    def _participant_rows(self, relation_id: str) -> tuple[sqlite3.Row, ...]:
        return participant_rows(self._connection, relation_id)


class RelationReadError(RuntimeError):
    """Raised when the relation registry cannot be read from SQLite."""


def read_relations_for_target(
    path: Path,
    *,
    target_type: str,
    target_id: str,
    limit: int,
) -> tuple[Relation, ...]:
    database_file = path.expanduser().resolve()
    try:
        connection = sqlite3.connect(
            f"file:{database_file}?mode=ro",
            uri=True,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                """
                SELECT DISTINCT
                    r.id,
                    r.relation_type,
                    r.source_event_id,
                    r.created_at,
                    r.weight,
                    r.schema_version
                FROM relations AS r
                JOIN relation_participants AS rp ON rp.relation_id = r.id
                WHERE rp.target_type = ?
                    AND rp.target_id = ?
                ORDER BY r.created_at, r.id
                LIMIT ?
                """,
                (target_type, target_id, limit),
            ).fetchall()
            return tuple(
                relation_from_rows(row, participant_rows(connection, row["id"])) for row in rows
            )
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def participant_rows(
    connection: sqlite3.Connection,
    relation_id: str,
) -> tuple[sqlite3.Row, ...]:
    rows = connection.execute(
        """
        SELECT role, target_type, target_id, position
        FROM relation_participants
        WHERE relation_id = ?
        ORDER BY position
        """,
        (relation_id,),
    ).fetchall()
    return tuple(rows)


def relation_from_rows(
    relation_row: sqlite3.Row,
    participant_rows: Sequence[sqlite3.Row],
) -> Relation:
    return Relation(
        id=relation_row["id"],
        relation_type=relation_row["relation_type"],
        participants=tuple(
            RelationParticipant(
                role=row["role"],
                target_type=row["target_type"],
                target_id=row["target_id"],
                position=row["position"],
            )
            for row in participant_rows
        ),
        source_event_id=relation_row["source_event_id"],
        created_at=relation_row["created_at"],
        weight=relation_row["weight"],
        schema_version=relation_row["schema_version"],
    )


def rollback_savepoint(connection: sqlite3.Connection, savepoint_name: str) -> None:
    connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name}")
    connection.execute(f"RELEASE SAVEPOINT {savepoint_name}")
