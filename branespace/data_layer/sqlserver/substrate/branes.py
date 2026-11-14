"""Brane projections in the caller's SQLServer transaction."""

from __future__ import annotations

from pyodbc import Connection

from branespace.data_layer.sqlserver.database.statements import row, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.branes import Brane, BraneValidationError, require_non_empty
from branespace.kernel.ports.substrate.branes import BraneReadError


class SQLServerBraneStore:
    def __init__(self, connection: Connection, transactions: SQLServerUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def list_branes(self, *, limit: int) -> tuple[Brane, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BraneReadError("brane inspection limit must be between 1 and 100.")
        records = rows(
            self._connection,
            (
                "SELECT id, brane_type, source_event_id, created_at FROM branes ORDER BY "
                "created_at, id OFFSET 0 ROWS FETCH NEXT %(page_limit)s ROWS ONLY"
            ),
            {"page_limit": limit},
        )
        try:
            return tuple(Brane(**record) for record in records)
        except TypeError, ValueError:
            raise BraneReadError("brane registry contains invalid data.") from None

    def create_brane(self, *, brane_id: str, brane_type: str, source_event_id: str) -> Brane:
        self._transactions.require_writable(self._connection)
        parameters = {
            "id": require_non_empty("brane_id", brane_id),
            "brane_type": require_non_empty("brane_type", brane_type),
            "source_event_id": require_non_empty("source_event_id", source_event_id),
        }
        returned = row(
            self._connection,
            "DECLARE @created TABLE (created_at nvarchar(24)); "
            "INSERT INTO branes (id, brane_type, source_event_id) "
            "OUTPUT INSERTED.created_at INTO @created "
            "VALUES (%(id)s, %(brane_type)s, %(source_event_id)s); "
            "SELECT created_at FROM @created",
            parameters,
        )
        if returned is None:
            raise BraneValidationError("brane was not persisted.")
        return Brane(**parameters, created_at=returned["created_at"])

    def get_branes(self, brane_ids):
        from branespace.data_layer.agent_custody.graph_sets.read import read_exact_branes

        if getattr(self.get_brane, "__func__", None) is not _SCALAR_BRANE_READ:
            return tuple(self.get_brane(identity) for identity in brane_ids)
        return read_exact_branes(self._connection, brane_ids, dialect="sqlserver",
                                decode=lambda row: Brane(**row))

    def get_brane(self, brane_id: str) -> Brane | None:
        record = row(
            self._connection,
            "SELECT id, brane_type, source_event_id, created_at FROM branes WHERE id = %(id)s",
            {"id": require_non_empty("brane_id", brane_id)},
        )
        return None if record is None else Brane(**record)


_SCALAR_BRANE_READ = SQLServerBraneStore.get_brane
