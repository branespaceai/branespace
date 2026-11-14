"""Brane projections in the caller's Oracle transaction."""

from __future__ import annotations

from oracledb import Connection

from branespace.data_layer.oracle.database.statements import execute_returning, row, rows
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.branes import Brane, require_non_empty
from branespace.kernel.ports.substrate.branes import BraneReadError


class OracleBraneStore:
    def __init__(self, connection: Connection, transactions: OracleUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def list_branes(self, *, limit: int) -> tuple[Brane, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BraneReadError("brane inspection limit must be between 1 and 100.")
        records = rows(
            self._connection,
            "SELECT id, brane_type, source_event_id, created_at FROM branes "
            "ORDER BY created_at, id FETCH FIRST :page_limit ROWS ONLY",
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
        returned = execute_returning(
            self._connection,
            "INSERT INTO branes (id, brane_type, source_event_id) "
            "VALUES (:id, :brane_type, :source_event_id) RETURNING created_at INTO :returned_created_at",
            parameters,
            outputs=(("returned_created_at", str),),
        )
        return Brane(**parameters, created_at=returned["returned_created_at"])

    def get_branes(self, brane_ids):
        from branespace.data_layer.agent_custody.graph_sets.read import read_exact_branes

        if getattr(self.get_brane, "__func__", None) is not _SCALAR_BRANE_READ:
            return tuple(self.get_brane(identity) for identity in brane_ids)
        return read_exact_branes(self._connection, brane_ids, dialect="oracle",
                                decode=lambda row: Brane(**row))

    def get_brane(self, brane_id: str) -> Brane | None:
        record = row(
            self._connection,
            "SELECT id, brane_type, source_event_id, created_at FROM branes WHERE id = :id",
            {"id": require_non_empty("brane_id", brane_id)},
        )
        return None if record is None else Brane(**record)


_SCALAR_BRANE_READ = OracleBraneStore.get_brane
