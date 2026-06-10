from __future__ import annotations

import sqlite3

from branespace.kernel.domain.branes import Brane, BraneValidationError, require_non_empty


class SQLiteBraneStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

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
            self._connection.execute(
                """
                INSERT INTO branes (id, brane_type, source_event_id)
                VALUES (?, ?, ?)
                """,
                (normalized_brane_id, normalized_brane_type, normalized_source_event_id),
            )
        except sqlite3.IntegrityError as exc:
            raise BraneValidationError("brane could not be persisted.") from exc
        return self._brane_by_id(normalized_brane_id)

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


def brane_from_row(row: sqlite3.Row) -> Brane:
    return Brane(
        id=row["id"],
        brane_type=row["brane_type"],
        source_event_id=row["source_event_id"],
        created_at=row["created_at"],
    )
