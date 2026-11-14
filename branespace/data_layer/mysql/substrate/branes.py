"""Brane projections in the caller's MySQL transaction."""

from __future__ import annotations

import heapq

from pymysql import Connection

from branespace.data_layer.mysql.database.statements import execute, row, rows
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.substrate.branes import Brane, BraneValidationError, require_non_empty
from branespace.kernel.ports.substrate.branes import BraneReadError


class MySQLBraneStore:
    def __init__(self, connection: Connection, transactions: MySQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def list_branes(self, *, limit: int) -> tuple[Brane, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BraneReadError("brane inspection limit must be between 1 and 100.")
        records = rows(
            self._connection,
            "SELECT id, brane_type, source_event_id, created_at FROM branes ",
        )
        records = heapq.nsmallest(
            limit, records, key=lambda record: (record["created_at"], record["id"])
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
        execute(
            self._connection,
            "INSERT INTO branes (id, brane_type, source_event_id) "
            "VALUES (%(id)s, %(brane_type)s, %(source_event_id)s)",
            parameters,
        )
        result = self.get_brane(brane_id)
        if result is None:
            raise BraneValidationError("brane was not persisted.")
        return result

    def get_branes(self, brane_ids):
        from branespace.data_layer.agent_custody.graph_sets.read import read_exact_branes

        if getattr(self.get_brane, "__func__", None) is not _SCALAR_BRANE_READ:
            return tuple(self.get_brane(identity) for identity in brane_ids)
        return read_exact_branes(self._connection, brane_ids, dialect="mysql",
                                decode=lambda row: Brane(**row))

    def get_brane(self, brane_id: str) -> Brane | None:
        record = row(
            self._connection,
            "SELECT id, brane_type, source_event_id, created_at FROM branes WHERE id = %(id)s",
            {"id": require_non_empty("brane_id", brane_id)},
        )
        return None if record is None else Brane(**record)


_SCALAR_BRANE_READ = MySQLBraneStore.get_brane
