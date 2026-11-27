"""Closed local-worker availability reads, never work or disclosure authority.

Only fixed adapter-owned expressions enter this module. Every negative result
includes fresh selected-storage admission and returns after native cleanup.
No result, identity list, or authority is retained between calls.
"""

import re
from contextlib import closing
from dataclasses import replace
from importlib import import_module

from branespace.data_layer.common.transactions.admission import (
    require_current_confirmation,
    require_physical_schema,
)
from branespace.data_layer.common.transactions.observations import fixed_storage_acquisition
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.data_layer.common.transactions.schema_current import installed_schema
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


def _acquire(provider, *, dialect, expressions, parameters, include_clock=False):
    """Private SQL composition; not a provider port or application callback."""
    native = AvailabilityNative(dialect)
    names = tuple(expression.rpartition(" AS ")[2] for expression in expressions)
    if include_clock:
        wake_expressions, wake_parameters = _wake_parts(native)
        parameters = dict(parameters, **wake_parameters)
        table = native.table(
            "core_storage_changes" if dialect == "sqlite" else dialect + "_storage_changes"
        )
        expressions = (
            *expressions,
            f"(SELECT revision FROM {table} WHERE singleton=1) AS change_revision",
            (
                "(SELECT ORA_ROWSCN FROM oracle_storage_changes WHERE singleton=1)"
                if dialect == "oracle"
                else "0"
            )
            + " AS change_commit",
            f"(SELECT MIN(next_at) FROM {native.table('scheduled_tasks')} "
            "WHERE state='active') AS next_due_at",
            *wake_expressions,
        )
    selected_names = tuple(expression.rpartition(" AS ")[2] for expression in expressions)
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
        provider = replace(
            provider,
            expected_history=CoreHistoryAdmission(
                revision.identity,
                revision.identity.history_id,
            ),
        )
    history = import_module(f"branespace.data_layer.{dialect}.runtime.history")
    migrations, manifest = installed_schema(dialect)
    decoder_options = dict(schema_manifest=manifest)
    if dialect != "sqlite":
        decoder_options["migrations"] = migrations
    with fixed_storage_acquisition(
        provider,
        dialect=dialect,
        expected_history=provider.expected_history,
        single_statement=True,
    ) as session:
        pins = dict(
            expected_identity=(
                provider.expected_revision.identity
                if provider.expected_revision is not None
                else provider.expected_history.identity
            ),
            expected_revision=provider.expected_revision,
            expected_history=provider.expected_history,
            cursor=None,
        )
        dual = " FROM dual" if dialect == "oracle" else ""
        extra = (
            ["worker_availability AS (SELECT " + ",".join(expressions) + dual + ")"],
            [
                "SELECT 'worker_availability' AS record_role,'1' AS record_key,0 AS record_position "
                "FROM worker_availability"
            ],
            ["w." + name + " AS " + name for name in selected_names],
            ["LEFT JOIN worker_availability w ON k.record_role='worker_availability'"],
            parameters,
        )
        if dialect == "oracle":
            records = history.acquire_current_admission_records(
                read=lambda sql, bindings: native.read(session._connection, sql, bindings),
                expected_history=provider.expected_history,
                parts=(extra,),
                maximum_rows=_MAXIMUM_ROWS,
            )
        else:
            parts = history.current_admission_query_parts(
                expected_history=provider.expected_history
            )
            sql, bindings = statement((parts, extra), dialect=dialect, maximum_rows=_MAXIMUM_ROWS)
            records = native.read(session._connection, sql, bindings)
        values = tuple(row for row in records if row["record_role"] == "worker_availability")
        observed = history.decode_current_admission_records(records, **pins, **decoder_options)
        require_physical_schema(session._connection, observed)
        require_current_confirmation(
            observed, expected_store_id=pins["expected_identity"].store_id, **pins
        )
        if len(values) != 1 or any(
            type(values[0][name]) is not int or values[0][name] not in (0, 1) for name in names
        ):
            raise CoreStorageUnavailable("Worker availability evidence is malformed.")
        result = tuple(bool(values[0][name]) for name in names)
        if include_clock:
            clock = values[0]["change_revision"], values[0]["change_commit"]
            if any(type(value) is not int or not 0 <= value < 2**63 for value in clock):
                raise CoreStorageUnavailable("Worker change clock is unavailable.")
            due = values[0]["next_due_at"]
            if due is not None:
                from branespace.kernel.domain.agents.scheduling.contract import utc_time

                utc_time(due)
            revisions = tuple(
                values[0][key]
                for key in (
                    "pending_revision",
                    "configuration_revision",
                    "message_revision",
                    "record_revision",
                    "queued_revision",
                )
            )
            if any(type(value) is not int or not 0 <= value < 2**63 for value in revisions):
                raise CoreStorageUnavailable("Worker wake revisions are unavailable.")
            pending_session = values[0]["pending_session"]
            if pending_session is not None:
                from uuid import UUID

                try:
                    if str(UUID(pending_session)) != pending_session:
                        pending_session = None
                except TypeError, ValueError, AttributeError:
                    pending_session = None
            result = (
                *result,
                clock,
                due,
                revisions[0],
                revisions[1:4],
                revisions[4] if revisions[4] or not result[1] else None,
                pending_session,
            )

    return result


def _wake_parts(native):
    """Keyed durable wake hints, never authority or mutation invalidation.

    Unknown/projection-only changes still reconcile through the global clock.
    The event trigger advances these monotonic markers only for work a consumer
    can act on; intermediate routing progress is owned by the running router.
    """
    table = native.table("worker_wake_state")
    heads = (
        f"SELECT DISTINCT CASE WHEN invalid=1 THEN NULL ELSE session_id END AS session_id "
        f"FROM {native.table('conversation_intake_heads')} WHERE kind='pending' AND candidate=1 "
        "AND (invalid=1 OR state IS NULL OR state<>'held')"
    )
    inputs = (
        f"SELECT DISTINCT session_id FROM {native.table('conversation_pending_inputs')} "
        "WHERE state IN ('pending','dispatching','running','applied')"
    )

    def bounded(sql):
        if native.dialect == "sqlserver":
            return sql.replace("SELECT DISTINCT ", "SELECT DISTINCT TOP (2) ", 1)
        return sql + (" FETCH FIRST 2 ROWS ONLY" if native.dialect == "oracle" else " LIMIT 2")

    candidates = (
        f"SELECT h.session_id FROM ({bounded(heads)}) h UNION "
        f"SELECT i.session_id FROM ({bounded(inputs)}) i"
    )
    return (
        "(SELECT CASE WHEN COUNT(*)=1 THEN MIN(q.session_id) END FROM ("
        + candidates
        + ") q) AS pending_session",
        f"(SELECT pending_revision FROM {table} WHERE singleton=1) AS pending_revision",
        f"(SELECT configuration_revision FROM {table} WHERE singleton=1) AS configuration_revision",
        (
            f"(SELECT COALESCE(MAX(corpus_revision),0) FROM {native.table('conversation_relevance_changes')}) "
            "AS message_revision"
        ),
        (
            f"(SELECT revision FROM {native.table('plugin_domain_record_corpus_revision')} "
            "WHERE singleton=1) AS record_revision"
        ),
        (
            f"(SELECT COALESCE(MAX(event_sequence),0) FROM {native.table('conversation_turn_heads')} "
            "WHERE candidate=1 AND (invalid=1 OR state='accepted')) AS queued_revision"
        ),
    ), {}


def pending_input_work_available(provider, *, dialect):
    expression, parameters = _pending_parts(AvailabilityNative(dialect))
    return _acquire(provider, dialect=dialect, expressions=(expression,), parameters=parameters)[0]


def _pending_parts(native):
    expression = (
        f"CASE WHEN EXISTS (SELECT 1 FROM {native.table('conversation_intake_heads')} "
        "WHERE kind='pending' AND candidate=1 "
        "AND (invalid=1 OR state IS NULL OR state<>'held')) OR EXISTS "
        f"(SELECT 1 FROM {native.table('conversation_pending_inputs')} "
        "WHERE state IN ('pending','dispatching','running','applied')) "
        "THEN 1 ELSE 0 END AS pending_input_work_available"
    )
    return expression, {}


def queued_turn_work_available(provider, *, dialect):
    expression, parameters = _turn_parts(AvailabilityNative(dialect))
    return _acquire(provider, dialect=dialect, expressions=(expression,), parameters=parameters)[0]


def _turn_parts(native):
    return (
        f"CASE WHEN EXISTS (SELECT 1 FROM {native.table('conversation_turn_heads')} "
        "WHERE candidate=1 AND (invalid=1 OR state='accepted')) OR EXISTS "
        f"(SELECT 1 FROM {native.table('conversation_agent_turns')} "
        "WHERE state='queued') "
        "THEN 1 ELSE 0 END AS queued_turn_work_available",
        {},
    )


def work_signal_part(dialect):
    """The worker's own scheduling selectors at an already-required writer observation."""
    native = AvailabilityNative(dialect)
    table = native.table
    wake, _ = _wake_parts(native)
    pending, _ = _pending_parts(native)
    queued, _ = _turn_parts(native)
    # Scheduled work is clock driven. If there is any canonical or projected
    # schedule, keep the ordinary wake and its fresh due-at observation.
    schedule = (
        "CASE WHEN "
        + " OR ".join(
            f"EXISTS (SELECT 1 FROM {table(name)})"
            for name in ("scheduled_current_events", "scheduled_tasks", "scheduled_occurrences")
        )
        + " THEN 1 ELSE 0 END AS has_schedules"
    )
    fields = (schedule, pending, queued, *wake)
    names = tuple(field.rpartition(" AS ")[2] for field in fields)
    dual = " FROM dual" if dialect == "oracle" else ""
    return (
        ("work_signal AS (SELECT " + ",".join(fields) + dual + ")",),
        (
            "SELECT 'work_signal' AS record_role,'1' AS record_key,0 AS record_position FROM work_signal",
        ),
        tuple(f"ws.{name} AS ws_{name}" for name in names),
        ("LEFT JOIN work_signal ws ON k.record_role='work_signal'",),
        {},
    )


def work_signal_value(records):
    rows = [row for row in records if row["record_role"] == "work_signal"]
    if len(rows) != 1:
        return None
    row = rows[0]
    if row["ws_has_schedules"] != 0:
        return None
    revisions = tuple(
        row["ws_" + name]
        for name in (
            "pending_revision",
            "configuration_revision",
            "message_revision",
            "record_revision",
            "queued_revision",
        )
    )
    flags = row["ws_pending_input_work_available"], row["ws_queued_turn_work_available"]
    if any(type(value) is not int or not 0 <= value < 2**63 for value in revisions) or any(
        type(value) is not int or value not in (0, 1) for value in flags
    ):
        return None
    from branespace.kernel.domain.agents.scheduling.collections import ScheduleWorkAvailability
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
    from branespace.kernel.ports.agents.conversation_storage import AgentWorkAvailability

    try:
        return AgentWorkAvailability(
            bool(flags[0]),
            bool(flags[1]),
            ScheduleWorkAvailability(False, False),
            pending_revision=revisions[0],
            relevance_revision=revisions[1:4],
            queued_revision=revisions[4] if revisions[4] or not flags[1] else None,
            pending_session=row["ws_pending_session"],
        )
    except ValueError, CoreStorageUnavailable:
        return None


def agent_work_availability(provider, *, dialect, due_at):
    from branespace.data_layer.common.agent_custody.scheduling.availability import (
        availability_expressions,
    )
    from branespace.kernel.domain.agents.scheduling.collections import ScheduleWorkAvailability
    from branespace.kernel.domain.agents.scheduling.contract import utc_time
    from branespace.kernel.ports.agents.conversation_storage import AgentWorkAvailability

    utc_time(due_at)
    native = AvailabilityNative(dialect)
    pending, pending_parameters = _pending_parts(native)
    turns, turn_parameters = _turn_parts(native)
    values = _acquire(
        provider,
        dialect=dialect,
        expressions=(pending, turns, *availability_expressions(native)),
        parameters=dict(**pending_parameters, **turn_parameters, due_at=due_at),
        include_clock=True,
    )
    return AgentWorkAvailability(
        values[0],
        values[1],
        ScheduleWorkAvailability(*values[2:4]),
        *(values[4:] if len(values) > 4 else (None, None)),
    )
