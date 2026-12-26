"""SQLite bindings for canonical sequential Run challenge rows."""

from __future__ import annotations

import sqlite3

from branespace.data_layer.common.sequential import challenge_records
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePersistenceError,
    SequentialRunDurableSupervisedChallenge,
)

CHALLENGE_PAYLOAD_COLUMNS = challenge_records.CHALLENGE_PAYLOAD_COLUMNS
CHALLENGE_COLUMNS = challenge_records.CHALLENGE_COLUMNS
CHALLENGE_COLUMNS_SQL = challenge_records.CHALLENGE_COLUMNS_SQL
_challenge_from_row_or_none = challenge_records._challenge_from_row_or_none
payload_values = challenge_records.payload_values
require_timestamp = challenge_records.require_timestamp
require_uuid = challenge_records.require_uuid
revalidate_challenge = challenge_records.revalidate_challenge


def challenge_from_required_row(
    row: sqlite3.Row | None,
) -> SequentialRunDurableSupervisedChallenge:
    if row is None:
        raise SequentialRunChallengePersistenceError("initial Run challenge write returned no row.")
    challenge = _challenge_from_row_or_none(row)
    del row
    if challenge is None:
        raise SequentialRunChallengePersistenceError(
            "durable initial Run challenge is invalid."
        ) from None
    return challenge


def challenge_from_row(row: sqlite3.Row) -> SequentialRunDurableSupervisedChallenge:
    challenge = _challenge_from_row_or_none(row)
    del row
    if challenge is None:
        raise SequentialRunChallengePersistenceError(
            "durable initial Run challenge is invalid."
        ) from None
    return challenge


def placeholders(columns: tuple[str, ...] = CHALLENGE_COLUMNS) -> str:
    return ", ".join("?" for _ in columns)
