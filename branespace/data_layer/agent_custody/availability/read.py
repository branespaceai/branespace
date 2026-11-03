"""Closed local-worker availability reads, never work or disclosure authority.

Only fixed adapter-owned expressions enter this module. Every negative result
includes fresh selected-storage admission and returns after native cleanup.
No result, identity list, or authority is retained between calls.
"""

import re
from contextlib import closing
from dataclasses import replace
from importlib import import_module

from branespace.data_layer.transactions.admission import require_current_confirmation
from branespace.data_layer.transactions.observations import fixed_storage_acquisition
from branespace.data_layer.transactions.query_parts import statement
from branespace.data_layer.transactions.schema_current import installed_schema
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)

_MAXIMUM_ROWS = 2048
_DIALECTS = ("sqlite", "postgresql", "mysql", "oracle", "sqlserver")


class AvailabilityNative:
    """Trusted native spelling for the three closed worker query owners."""

    def __init__(self, dialect):
        if dialect not in _DIALECTS:
            raise ValueError("Unknown worker availability adapter.")
        self.dialect = dialect

    def bind(self, name):
        return ":" + name if self.dialect in ("sqlite", "oracle") else f"%({name})s"

    def table(self, name):
        if re.fullmatch(r"[a-z][a-z0-9_]*", name) is None:
            raise ValueError("Invalid worker availability table.")
        return "[__core__].[" + name + "]" if self.dialect == "sqlserver" else name

    def read(self, connection, sql, parameters):
        if self.dialect in ("sqlite", "postgresql"):
            with closing(connection.execute(sql, parameters)) as cursor:
                records = tuple(dict(row) for row in cursor.fetchmany(_MAXIMUM_ROWS + 1))
        else:
            module = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
            with closing(module.iter_rows(connection, sql, parameters)) as rows:
                records = []
                for row in rows:
                    records.append(row)
                    if len(records) > _MAXIMUM_ROWS:
                        break
                records = tuple(records)
        if not records or len(records) > _MAXIMUM_ROWS:
            raise CoreStorageUnavailable("Worker availability evidence exceeds its bound.")
        return records


def _acquire(provider, *, dialect, expressions, parameters):
    """Private SQL composition; not a provider port or application callback."""
    native = AvailabilityNative(dialect)
    names = tuple(expression.rpartition(" AS ")[2] for expression in expressions)
    if not names or any(re.fullmatch(r"[a-z][a-z0-9_]*", name) is None for name in names):
        raise ValueError("Invalid worker availability expression.")
    if provider.expected_history is None:
        revision = provider.expected_revision
        if type(revision) is not CoreStorageRevision:
            # Generic providers have not captured a selection. Their existing
            # full admission remains responsible for every worker cycle.
            return (True,) * len(names)
        # The admitted revision already names the original history. Supply that
        # exact expectation; never discover or adopt a later native history.
        provider = replace(provider, expected_history=CoreHistoryAdmission(
            revision.identity, revision.identity.history_id,
        ))
    history = import_module(f"branespace.data_layer.{dialect}.runtime.history")
    migrations, manifest = installed_schema(dialect)
    decoder_options = dict(schema_manifest=manifest)
    if dialect != "sqlite":
        decoder_options["migrations"] = migrations
    with fixed_storage_acquisition(
        provider, dialect=dialect, expected_history=provider.expected_history, single_statement=True,
    ) as session:
        pins = dict(
            expected_identity=(provider.expected_revision.identity
                if provider.expected_revision is not None else provider.expected_history.identity),
            expected_revision=provider.expected_revision,
            expected_history=provider.expected_history,
            cursor=None,
        )
        if dialect == "oracle":
            records = history.acquire_current_admission_records(
                read=lambda sql, bindings: native.read(session._connection, sql, bindings),
                expected_history=provider.expected_history,
            )
            values = native.read(session._connection, "SELECT " + ",".join(expressions)
                + " FROM dual", parameters)
        else:
            parts = history.current_admission_query_parts(
                expected_history=provider.expected_history,
            )
            extra = (
                ["worker_availability AS (SELECT " + ",".join(expressions) + ")"],
                ["SELECT 'worker_availability','1',0 FROM worker_availability"],
                ["w." + name + " AS " + name for name in names],
                ["LEFT JOIN worker_availability w ON k.record_role='worker_availability'"],
                parameters,
            )
            sql, bindings = statement((parts, extra), dialect=dialect,
                maximum_rows=_MAXIMUM_ROWS)
            records = native.read(session._connection, sql, bindings)
            values = tuple(row for row in records if row["record_role"] == "worker_availability")
        observed = history.decode_current_admission_records(records, **pins, **decoder_options)
        require_current_confirmation(observed,
            expected_store_id=pins["expected_identity"].store_id,
            **pins)
        if len(values) != 1 or any(type(values[0][name]) is not int
                or values[0][name] not in (0, 1) for name in names):
            raise CoreStorageUnavailable("Worker availability evidence is malformed.")
        result = tuple(bool(values[0][name]) for name in names)
    return result


def pending_input_work_available(provider, *, dialect):
    expression, parameters = _pending_parts(AvailabilityNative(dialect))
    return _acquire(provider, dialect=dialect, expressions=(expression,), parameters=parameters)[0]


def _pending_parts(native):
    from branespace.kernel.domain.agents.sessions.pending_inputs import INPUT_EVENT

    expression = (
        f"CASE WHEN EXISTS (SELECT 1 FROM {native.table('events')} "
        f"WHERE event_type={native.bind('input_event')}) OR EXISTS "
        f"(SELECT 1 FROM {native.table('conversation_pending_inputs')}) "
        "THEN 1 ELSE 0 END AS pending_input_work_available"
    )
    return expression, dict(input_event=INPUT_EVENT)


def queued_turn_work_available(provider, *, dialect):
    expression, parameters = _turn_parts(AvailabilityNative(dialect))
    return _acquire(provider, dialect=dialect, expressions=(expression,), parameters=parameters)[0]


def _turn_parts(native):
    from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES

    parameters = {f"turn_event_{i}": value for i, value in enumerate(TURN_EVENT_TYPES)}
    kinds = ",".join(native.bind(name) for name in parameters)
    # A terminal-looking projection is not a valid canonical closure. Any
    # lifecycle evidence takes the unchanged complete inventory/authority path.
    expression = (
        f"CASE WHEN EXISTS (SELECT 1 FROM {native.table('events')} "
        f"WHERE event_type IN ({kinds})) OR EXISTS "
        f"(SELECT 1 FROM {native.table('conversation_agent_turns')}) "
        "THEN 1 ELSE 0 END AS queued_turn_work_available"
    )
    return expression, parameters


def agent_work_availability(provider, *, dialect, due_at):
    from branespace.data_layer.agent_custody.scheduling.availability import availability_expressions
    from branespace.kernel.domain.agents.scheduling.collections import ScheduleWorkAvailability
    from branespace.kernel.domain.agents.scheduling.contract import utc_time
    from branespace.kernel.ports.agents.conversation_storage import AgentWorkAvailability

    utc_time(due_at)
    native = AvailabilityNative(dialect)
    pending, pending_parameters = _pending_parts(native)
    turns, turn_parameters = _turn_parts(native)
    values = _acquire(provider, dialect=dialect,
        expressions=(pending, turns, *availability_expressions(native)),
        parameters=dict(**pending_parameters, **turn_parameters, due_at=due_at))
    return AgentWorkAvailability(values[0], values[1], ScheduleWorkAvailability(*values[2:]))
