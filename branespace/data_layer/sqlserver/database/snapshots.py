"""Exact SQL Server snapshot custody and lossless JSON for projection readers."""

import json
from contextlib import contextmanager

from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def decode(value):
    return to_json_compatible(
        json.loads(value, object_pairs_hook=json_object_without_duplicate_keys)
    )


def encode(value):
    return json.dumps(
        to_json_compatible(value), allow_nan=False, sort_keys=True, separators=(",", ":")
    )


@contextmanager
def authority_snapshot(connection, transactions):
    if transactions._connection is not connection:
        raise TransactionScopeError("Authority read belongs to another connection.")
    with transactions.coherent_read():
        transactions.require_readable(connection)
        yield
