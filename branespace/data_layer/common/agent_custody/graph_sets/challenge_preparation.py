"""Prepare an unopposed challenge against the complete current lock and challenge inventory."""

from importlib import import_module

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.sequential import challenge_records, challenge_transitions
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePersistenceError,
    SequentialRunChallengePreparationResult,
    SequentialRunChallengePreparationState,
)

from .observations import quarantine_predicate


def preparation_program(namespace, dialect, store_type, driver_error, records):
    if dialect == "sqlite":
        quarantine = import_module("branespace.data_layer.sqlite.computer_executions.store")
        coordination = import_module(
            "branespace.data_layer.sqlite.computer_executions.challenge_coordination"
        )
    else:
        quarantine = import_module(f"branespace.data_layer.{dialect}.computer.quarantine")
        coordination = import_module(
            f"branespace.data_layer.{dialect}.computer.challenge_coordination"
        )
    programs = (
        capture_command_implementations(namespace, vars(challenge_transitions)),
        capture_command_implementations(vars(coordination)),
        capture_command_implementations(vars(records), vars(challenge_records)),
        quarantine._QUARANTINE_PROGRAM,
    )
    return store_type, driver_error, programs


def prepare_unopposed(store, scope, challenge, *, dialect, implementations, records):
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    store_type, driver_error, programs = implementations
    transactions = store._transactions
    phase = transactions._storage_phase
    if (
        type(store) is not store_type
        or type(phase) is not StorageObservationPhase
        or phase.scope is not scope
        or phase.session.sequential_challenges is not store
        or phase.session._connection is not store._connection
        or phase.session.transactions is not transactions
        or not all(
            command_implementations_current(program, participants=(store,)) for program in programs
        )
    ):
        return NotImplemented
    try:
        return _prepare_empty(store, scope, challenge, phase, dialect, records)
    except driver_error:
        raise SequentialRunChallengePersistenceError(
            "Prepared challenge and its active inventory could not be persisted exactly."
        ) from None


def _prepare_empty(store, scope, challenge, phase, dialect, records):
    transactions = store._transactions
    phase.require_scope(scope)
    native = _Native(dialect)
    active = " WHERE state IN ('prepared','approved')"
    tables = ("computer_supervised_challenges", "agent_run_sequential_supervised_challenges")
    present = " OR ".join(
        "EXISTS (SELECT 1 FROM " + native.table(table) + active + ")" for table in tables
    )
    present += " OR " + quarantine_predicate(native)
    source = " FROM dual" if dialect == "oracle" else ""
    rows = _read(
        store._connection,
        "SELECT CASE WHEN " + present + " THEN 1 ELSE 0 END AS occupied" + source,
        {},
        dialect=dialect,
        bound=1,
    )
    if len(rows) != 1 or rows[0]["occupied"] not in (0, 1):
        raise SequentialRunChallengePersistenceError("The challenge inventory is unavailable.")
    if rows[0]["occupied"]:
        return NotImplemented

    # BEGIN IMMEDIATE holds the entire SQLite store until this writer closes.
    # READ COMMITTED adapters retest the same predicate in the actual INSERT.
    if dialect == "sqlite":
        persisted = store._insert(challenge)
    else:
        columns = records.CHALLENGE_COLUMNS
        bindings = tuple(native.bind(str(i)) for i in range(1, len(columns) + 1))
        projection = ",".join(columns)
        table = native.table("agent_run_sequential_supervised_challenges")
        statement = (
            f"INSERT INTO {table} ({projection}) SELECT "
            + ",".join(bindings)
            + source
            + " WHERE NOT ("
            + present
            + ")"
        )
        values = records.payload_values(challenge.payload)
        if dialect == "postgresql":
            parameters = dict(
                zip((str(i) for i in range(1, len(columns) + 1)), values, strict=True)
            )
            with store._connection.execute(
                statement + " RETURNING " + projection, parameters
            ) as cursor:
                row = cursor.fetchone()
        else:
            mutate = import_module(
                f"branespace.data_layer.{dialect}.database.mutations"
            ).mutate_returning
            row = mutate(
                store._connection,
                transactions,
                statement,
                values,
                select=f"SELECT {projection} FROM {table} WHERE challenge_id=" + bindings[2],
                select_bindings=("3",),
            )
        if row is None:
            return NotImplemented
        persisted = records._challenge_from_row_or_none(row)
        if persisted != challenge:
            raise SequentialRunChallengePersistenceError(
                "Prepared challenge differs from its write."
            )
    return SequentialRunChallengePreparationResult(
        state=SequentialRunChallengePreparationState.PREPARED, challenge=persisted
    )
