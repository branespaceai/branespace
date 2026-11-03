"""Cross-profile SQLite coordination for supervised computer challenges."""

from __future__ import annotations

import sqlite3
from uuid import RFC_4122, UUID

from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    expire_sequential_run_response_construction_challenge,
    invalidate_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    expire_sequential_run_challenge,
    invalidate_sequential_run_challenge,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunDurableSupervisedChallenge,
)

_SEQUENTIAL_MUTABLE_COLUMNS = (
    "state",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "job_id",
    "run_id",
    "delegation_id",
    "invalidation_code",
)


class SQLiteSupervisedChallengeCoordinationError(RuntimeError):
    """Raised when the shared direct/sequential challenge view is unprovable."""


def active_supervised_challenge_identity_for_tuple(
    connection: sqlite3.Connection,
    *,
    authority_scope: str,
    physical_resource_lock_id: str,
) -> tuple[str, str] | None:
    """Read the one active direct/sequential identity for an exact tuple."""

    if (
        type(native_sqlite_connection(connection)) is not sqlite3.Connection
        or type(authority_scope) is not str
        or not authority_scope
        or type(physical_resource_lock_id) is not str
        or not physical_resource_lock_id
    ):
        raise SQLiteSupervisedChallengeCoordinationError(
            "shared active challenge identity input is invalid."
        )
    rows = connection.execute(
        """
        SELECT 'direct' AS profile, challenge_id
        FROM computer_supervised_challenges
        WHERE authority_scope = ?
          AND physical_resource_lock_id = ?
          AND state IN ('prepared', 'approved')
        UNION ALL
        SELECT 'sequential' AS profile, challenge_id
        FROM agent_run_sequential_supervised_challenges
        WHERE authority_scope = ?
          AND physical_resource_lock_id = ?
          AND state IN ('prepared', 'approved')
        LIMIT 2
        """,
        (
            authority_scope,
            physical_resource_lock_id,
            authority_scope,
            physical_resource_lock_id,
        ),
    ).fetchall()
    if len(rows) > 1:
        raise SQLiteSupervisedChallengeCoordinationError(
            "shared active challenge identity is ambiguous."
        )
    if not rows:
        return None
    profile = rows[0]["profile"]
    challenge_id = rows[0]["challenge_id"]
    try:
        parsed = UUID(challenge_id)
    except TypeError, ValueError:
        raise SQLiteSupervisedChallengeCoordinationError(
            "shared active challenge identity is invalid."
        ) from None
    if (
        profile not in {"direct", "sequential"}
        or parsed.variant != RFC_4122
        or str(parsed) != challenge_id
    ):
        raise SQLiteSupervisedChallengeCoordinationError(
            "shared active challenge identity is invalid."
        )
    return (profile, challenge_id)


def expire_stale_sequential_challenges(
    connection: sqlite3.Connection,
    *,
    now: str,
    max_active_challenges: int,
) -> None:
    """Expire every stale sequential challenge in the caller's transaction."""

    columns_sql = _sequential_challenge_columns_sql()
    rows = connection.execute(
        f"""
        SELECT {columns_sql}
        FROM agent_run_sequential_supervised_challenges
        WHERE state IN ('prepared', 'approved')
          AND expires_at <= ?
        ORDER BY expires_at, challenge_id
        LIMIT ?
        """,
        (now, max_active_challenges + 1),
    ).fetchall()
    if len(rows) > max_active_challenges:
        rows.clear()
        del rows
        raise SQLiteSupervisedChallengeCoordinationError(
            "active sequential challenge cardinality exceeds the shared limit."
        )
    parsed = tuple(_sequential_challenge_from_row_or_none(row) for row in rows)
    rows.clear()
    del rows
    if any(challenge is None for challenge in parsed):
        raise SQLiteSupervisedChallengeCoordinationError(
            "durable sequential challenge is invalid."
        ) from None
    challenges = tuple(challenge for challenge in parsed if challenge is not None)
    del parsed
    for current in challenges:
        if current.payload["expires_at"] > now:
            raise SQLiteSupervisedChallengeCoordinationError(
                "stale sequential challenge selection is temporally inconsistent."
            )
        try:
            replacement = _expire_sequential_challenge(
                current,
                transitioned_at=now,
            )
        except SequentialRunChallengeValidationError as exc:
            raise SQLiteSupervisedChallengeCoordinationError(
                "stale sequential challenge cannot expire safely."
            ) from exc
        _replace_sequential_challenge(
            connection,
            expected=current,
            replacement=replacement,
        )


def active_sequential_challenge_for_tuple(
    connection: sqlite3.Connection,
    *,
    authority_scope: str,
    physical_resource_lock_id: str,
) -> SequentialRunDurableSupervisedChallenge | None:
    columns_sql = _sequential_challenge_columns_sql()
    rows = connection.execute(
        f"""
        SELECT {columns_sql}
        FROM agent_run_sequential_supervised_challenges
        WHERE authority_scope = ?
          AND physical_resource_lock_id = ?
          AND state IN ('prepared', 'approved')
        LIMIT 2
        """,
        (authority_scope, physical_resource_lock_id),
    ).fetchall()
    if len(rows) > 1:
        rows.clear()
        del rows
        raise SQLiteSupervisedChallengeCoordinationError(
            "active sequential challenge tuple is ambiguous."
        )
    if not rows:
        return None
    challenge = _sequential_challenge_from_row_or_none(rows[0])
    rows.clear()
    del rows
    if challenge is None:
        raise SQLiteSupervisedChallengeCoordinationError(
            "durable sequential challenge is invalid."
        ) from None
    return challenge


def replace_prepared_sequential_challenge(
    connection: sqlite3.Connection,
    *,
    challenge: SequentialRunDurableSupervisedChallenge,
    transitioned_at: str,
) -> SequentialRunDurableSupervisedChallenge:
    try:
        replacement = _invalidate_replaced_sequential_challenge(
            challenge,
            transitioned_at=transitioned_at,
        )
    except SequentialRunChallengeValidationError as exc:
        raise SQLiteSupervisedChallengeCoordinationError(
            "prepared sequential challenge cannot be replaced safely."
        ) from exc
    return _replace_sequential_challenge(
        connection,
        expected=challenge,
        replacement=replacement,
    )


def mixed_active_challenge_count(
    connection: sqlite3.Connection,
    *,
    max_active_challenges: int,
) -> int:
    row = connection.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM computer_supervised_challenges
                WHERE state IN ('prepared', 'approved'))
            + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                WHERE state IN ('prepared', 'approved')) AS active_count
        """
    ).fetchone()
    if row is None or type(row["active_count"]) is not int:
        raise SQLiteSupervisedChallengeCoordinationError(
            "shared active challenge cardinality is unavailable."
        )
    count = row["active_count"]
    if not 0 <= count <= max_active_challenges:
        raise SQLiteSupervisedChallengeCoordinationError(
            "shared active challenge cardinality exceeds its limit."
        )
    return count


def _replace_sequential_challenge(
    connection: sqlite3.Connection,
    *,
    expected: SequentialRunDurableSupervisedChallenge,
    replacement: SequentialRunDurableSupervisedChallenge,
) -> SequentialRunDurableSupervisedChallenge:
    assignments = ",\n                ".join(
        f"{column} = ?" for column in _SEQUENTIAL_MUTABLE_COLUMNS
    )
    values = tuple(replacement.payload[column] for column in _SEQUENTIAL_MUTABLE_COLUMNS)
    columns_sql = _sequential_challenge_columns_sql()
    try:
        row = connection.execute(
            f"""
            UPDATE agent_run_sequential_supervised_challenges
            SET {assignments}
            WHERE challenge_id = ?
              AND state = ?
              AND state_changed_at = ?
            RETURNING {columns_sql}
            """,
            (
                *values,
                expected.challenge_id,
                expected.state.value,
                expected.payload["state_changed_at"],
            ),
        ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise SQLiteSupervisedChallengeCoordinationError(
            "sequential challenge transition violated durable invariants."
        ) from exc
    if row is None:
        raise SQLiteSupervisedChallengeCoordinationError(
            "sequential challenge is no longer current."
        )
    persisted = _sequential_challenge_from_row_or_none(row)
    del row
    if persisted is None:
        raise SQLiteSupervisedChallengeCoordinationError(
            "durable sequential challenge is invalid."
        ) from None
    if persisted != replacement:
        raise SQLiteSupervisedChallengeCoordinationError(
            "sequential challenge transition readback is inexact."
        )
    return persisted


def _sequential_challenge_from_row_or_none(
    row: sqlite3.Row,
) -> SequentialRunDurableSupervisedChallenge | None:
    from branespace.data_layer.sqlite.agents.challenges.records import (
        _challenge_from_row_or_none as parse_challenge_row,
    )

    return parse_challenge_row(row)


def _sequential_challenge_columns_sql() -> str:
    # Local import avoids an import-time cycle through the package facade while
    # preserving the one canonical durable column inventory.
    from branespace.data_layer.sqlite.agents.challenges.records import (
        CHALLENGE_COLUMNS_SQL,
    )

    return CHALLENGE_COLUMNS_SQL


def _expire_sequential_challenge(
    challenge: SequentialRunDurableSupervisedChallenge,
    *,
    transitioned_at: str,
) -> SequentialRunDurableSupervisedChallenge:
    if type(challenge) is SequentialRunSupervisedChallenge:
        return expire_sequential_run_challenge(
            challenge,
            transitioned_at=transitioned_at,
        )
    if type(challenge) is SequentialRunResponseConstructionSupervisedChallenge:
        return expire_sequential_run_response_construction_challenge(
            challenge,
            transitioned_at=transitioned_at,
        )
    raise SQLiteSupervisedChallengeCoordinationError("sequential challenge family is unsupported.")


def _invalidate_replaced_sequential_challenge(
    challenge: SequentialRunDurableSupervisedChallenge,
    *,
    transitioned_at: str,
) -> SequentialRunDurableSupervisedChallenge:
    if type(challenge) is SequentialRunSupervisedChallenge:
        return invalidate_sequential_run_challenge(
            challenge,
            invalidation_code=SequentialRunSupervisedChallengeInvalidationCode.REPLACED,
            transitioned_at=transitioned_at,
        )
    if type(challenge) is SequentialRunResponseConstructionSupervisedChallenge:
        return invalidate_sequential_run_response_construction_challenge(
            challenge,
            invalidation_code=(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED
            ),
            transitioned_at=transitioned_at,
        )
    raise SQLiteSupervisedChallengeCoordinationError("sequential challenge family is unsupported.")
