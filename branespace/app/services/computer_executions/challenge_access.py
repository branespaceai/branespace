"""Small SQLite read adapter for direct supervised challenge access."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    invalidate_computer_supervised_challenge,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError

from .persistence_dtos import (
    ComputerExecutionPersistenceOutcomeUnknownError,
    ComputerExecutionPersistenceUnavailableError,
)


def _app_home(value: object) -> Path:
    if not isinstance(value, Path):
        raise TypeError("app_home must be a path.")
    return resolve_home(value)


def read_durable_challenge_from_sqlite(
    *,
    app_home: Path,
    challenge_id: str,
    connect: Callable[[Path], Any],
    path_for_home: Callable[[Path], Path],
) -> ComputerSupervisedChallenge | None:
    try:
        home = _app_home(app_home)
        with closing(connect(path_for_home(home))) as connection:
            challenge = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            ).get_challenge(challenge_id)
        if challenge is not None:
            revalidate_computer_supervised_challenge(challenge)
        return challenge
    except Exception:
        raise ComputerExecutionPersistenceUnavailableError from None


def access_durable_challenge_from_sqlite(
    *,
    app_home: Path,
    challenge_id: str,
    now: str,
    connect: Callable[[Path], Any],
    path_for_home: Callable[[Path], Path],
    readback: Callable[..., ComputerSupervisedChallenge | None],
    revoke_expired: Callable[..., None],
) -> ComputerSupervisedChallenge | None:
    write_committed = False
    try:
        home = _app_home(app_home)
        with closing(connect(path_for_home(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                transactions.require_active_for_connection(scope, connection=connection)
                accessed = store.access_challenge(
                    scope=scope,
                    challenge_id=challenge_id,
                    now=now,
                )
                transactions.require_active_for_connection(scope, connection=connection)
            write_committed = True
    except TransactionOutcomeUnknownError:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None
    except Exception:
        if write_committed:
            raise ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ) from None
        raise ComputerExecutionPersistenceUnavailableError from None
    try:
        durable = readback(app_home=home, challenge_id=challenge_id)
        if durable != accessed:
            raise ValueError("challenge fresh readback did not match.")
        if durable is not None and durable.state is ComputerSupervisedChallengeState.EXPIRED:
            revoke_expired(app_home=home, challenge=durable)
        return durable
    except Exception:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None


def invalidate_approved_challenge_in_sqlite(
    *,
    app_home: Path,
    expected: ComputerSupervisedChallenge,
    transitioned_at: str,
    invalidation_code: ComputerSupervisedChallengeInvalidationCode,
    admitted_codes: frozenset[ComputerSupervisedChallengeInvalidationCode],
    connect: Callable[[Path], Any],
    path_for_home: Callable[[Path], Path],
    readback: Callable[..., ComputerSupervisedChallenge | None],
) -> ComputerSupervisedChallenge:
    write_committed = False
    try:
        home = _app_home(app_home)
        exact = revalidate_computer_supervised_challenge(expected)
        if (
            exact.state is not ComputerSupervisedChallengeState.APPROVED
            or invalidation_code not in admitted_codes
        ):
            raise ValueError("approved challenge invalidation is not admitted.")
        replacement = invalidate_computer_supervised_challenge(
            exact,
            transitioned_at=transitioned_at,
            invalidation_code=invalidation_code,
        )
        with closing(connect(path_for_home(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                transactions.require_active_for_connection(scope, connection=connection)
                written = store.compare_and_set_challenge(
                    scope=scope,
                    expected=exact,
                    replacement=replacement,
                )
                transactions.require_active_for_connection(scope, connection=connection)
            write_committed = True
    except TransactionOutcomeUnknownError:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None
    except Exception:
        if write_committed:
            raise ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ) from None
        raise ComputerExecutionPersistenceUnavailableError from None
    try:
        durable = readback(app_home=home, challenge_id=written.challenge_id)
        if durable != written:
            raise ValueError("challenge fresh readback did not match.")
        return written
    except Exception:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None


__all__: tuple[str, ...] = ()
