from __future__ import annotations

import sqlite3
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.substrate.branes import (
    Brane,
    BraneValidationError,
    require_non_empty,
)
from branespace.kernel.ports.substrate.branes import BraneReadError


class SQLiteBraneStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def list_branes(self, *, limit: int) -> tuple[Brane, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BraneReadError("brane inspection limit must be between 1 and 100.")
        rows = self._connection.execute(
            "SELECT id, brane_type, source_event_id, created_at FROM branes "
            "ORDER BY created_at, id LIMIT ?",
            (limit,),
        ).fetchall()
        return tuple(brane_from_read_row(row) for row in rows)

    def create_brane(
        self,
        *,
        brane_id: str,
        brane_type: str,
        source_event_id: str,
    ) -> Brane:
        normalized_brane_id = require_non_empty("brane_id", brane_id)
        normalized_brane_type = require_non_empty("brane_type", brane_type)
        normalized_source_event_id = require_non_empty("source_event_id", source_event_id)

        try:
            row = self._connection.execute(
                """
                INSERT INTO branes (id, brane_type, source_event_id)
                VALUES (?, ?, ?)
                RETURNING id, brane_type, source_event_id, created_at
                """,
                (normalized_brane_id, normalized_brane_type, normalized_source_event_id),
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise BraneValidationError("brane could not be persisted.") from exc
        return brane_from_row(row)

    def get_branes(self, brane_ids):
        from branespace.data_layer.agent_custody.graph_sets.read import read_exact_branes

        if getattr(self.get_brane, "__func__", None) is not _SCALAR_BRANE_READ:
            return tuple(self.get_brane(identity) for identity in brane_ids)
        return read_exact_branes(self._connection, brane_ids, dialect="sqlite",
                                decode=brane_from_row)

    def get_brane(self, brane_id: str) -> Brane | None:
        row = self._connection.execute(
            """
            SELECT id, brane_type, source_event_id, created_at
            FROM branes
            WHERE id = ?
            """,
            (brane_id,),
        ).fetchone()
        return None if row is None else brane_from_row(row)

    def _brane_by_id(self, brane_id: str) -> Brane:
        brane = self.get_brane(brane_id)
        if brane is None:
            raise BraneValidationError(f"brane not found: {brane_id}.")
        return brane


BRANE_READ_FAILED_REASON = "brane registry could not be read."


def brane_from_read_row(row: sqlite3.Row) -> Brane:
    try:
        return brane_from_row(row)
    except (TypeError, ValueError) as exc:
        raise BraneReadError("brane registry contains invalid data.") from exc


def read_branes(
    path: Path,
    *,
    limit: int,
) -> tuple[Brane, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT id, brane_type, source_event_id, created_at
                FROM branes
                ORDER BY created_at, id
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise BraneReadError(BRANE_READ_FAILED_REASON) from exc
    return tuple(brane_from_read_row(row) for row in rows)


def read_brane(
    path: Path,
    brane_id: str,
) -> Brane | None:
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                """
                SELECT id, brane_type, source_event_id, created_at
                FROM branes
                WHERE id = ?
                """,
                (brane_id,),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise BraneReadError(BRANE_READ_FAILED_REASON) from exc
    return None if row is None else brane_from_read_row(row)


def read_branes_by_type(
    path: Path,
    *,
    brane_type: str,
    limit: int,
) -> tuple[Brane, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT id, brane_type, source_event_id, created_at
                FROM branes
                WHERE brane_type = ?
                ORDER BY created_at, id
                LIMIT ?
                """,
                (brane_type, limit),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise BraneReadError(BRANE_READ_FAILED_REASON) from exc
    return tuple(brane_from_read_row(row) for row in rows)


def brane_from_row(row: sqlite3.Row) -> Brane:
    return Brane(
        id=row["id"],
        brane_type=row["brane_type"],
        source_event_id=row["source_event_id"],
        created_at=row["created_at"],
    )


_SCALAR_BRANE_READ = SQLiteBraneStore.get_brane
