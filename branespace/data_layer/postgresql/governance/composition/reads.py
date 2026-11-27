"""Snapshot and JSON mechanics shared by the two exact authority readers."""

import json
from contextlib import contextmanager

from psycopg.pq import TransactionStatus

from branespace.data_layer.common.transactions.phase import require_read_observation
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

UTC_NOW = "to_char(statement_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"')"


def encode(value):
    return json.dumps(
        to_json_compatible(value), allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def decode(value):
    return to_json_compatible(
        json.loads(value, object_pairs_hook=json_object_without_duplicate_keys)
    )


@contextmanager
def authority_snapshot(connection, transactions):
    """Own one snapshot, or prove a caller's serialized write/read snapshot."""
    if require_read_observation(transactions, connection):
        yield
        return
    if connection.info.transaction_status == TransactionStatus.IDLE:
        with postgresql_read_snapshot(connection):
            yield
        return
    try:
        transactions.require_writable(connection)
    except TransactionScopeError:
        if connection.info.transaction_status != TransactionStatus.INTRANS:
            raise TransactionScopeError("Authority read needs a coherent transaction.") from None
        row = connection.execute(
            "SELECT current_setting('transaction_isolation') AS isolation, "
            "current_setting('transaction_read_only') AS readonly"
        ).fetchone()
        if row["isolation"] not in ("repeatable read", "serializable") or row["readonly"] != "on":
            raise TransactionScopeError("Authority read needs a coherent transaction.") from None
    yield
