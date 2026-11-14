"""Optional Oracle statistics with independent, exact-store transaction custody."""

import json
from contextlib import closing, contextmanager
from datetime import date, timedelta

from branespace.data_layer.oracle.database.connection import (
    OracleCleanupReceipt,
    OracleDestination,
    open_connection,
)
from branespace.data_layer.oracle.database.event_queries import EXECUTION_LOOKUPS
from branespace.data_layer.oracle.database.migrations import require_migration_history
from branespace.data_layer.oracle.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.oracle.database.statements import (
    iter_rows as native_iter_rows,
)
from branespace.data_layer.oracle.database.statements import (
    row as native_row,
)
from branespace.data_layer.oracle.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.oracle.runtime.history import OracleHistoryReader, read_current_admission
from branespace.data_layer.oracle.runtime.identity import inspect_core_identity
from branespace.data_layer.oracle.runtime.provider_selection import require_selected_revision
from branespace.data_layer.oracle.substrate.events import OracleEventStore, _event
from branespace.data_layer.oracle.substrate.statistics_queries import (
    AGENT_RUN_QUERY,
    DAILY_INCOMPLETE,
    DAILY_REPORTED,
    DAILY_VALUES,
)
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    NATIVE_METRICS,
    NATIVE_STATS_EVENT_SOURCE,
    NATIVE_STATS_EVENT_TYPE,
    OUTPUT_TOKENS,
    AgentRunStatsScope,
    NativeStatsAggregate,
    NativeStatsDay,
    NativeStatsObservation,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


class OracleNativeStatsRepository:
    def __init__(
        self,
        destination: OracleDestination,
        *,
        expected_identity: CoreStoreIdentity,
        expected_revision: CoreStorageRevision | None = None,
        expected_history: CoreHistoryAdmission | None = None,
        connection_owner=None,
    ) -> None:
        if (
            type(destination) is not OracleDestination
            or type(expected_identity) is not CoreStoreIdentity
            or (
                expected_revision is not None
                and (
                    type(expected_revision) is not CoreStorageRevision
                    or expected_revision.identity != expected_identity
                )
            )
        ):
            raise CoreStorageUnavailable("Native statistics storage binding is invalid.")
        self._destination = destination
        self._connection_owner = connection_owner
        self._identity = expected_identity
        self._revision = expected_revision
        self._history = expected_history

    def _require_identity(self, connection, *, transactions=None, scope=None):
        owner = transactions if transactions is not None else OracleUnitOfWork(connection)
        with owner.coherent_read():
            owner.require_readable(connection)
            if self._connection_owner is not None and self._revision is not None:
                # The selected lease owns structural admission and maintenance
                # exclusion. This snapshot still checks every current pin.
                read_current_admission(
                    connection, owner, expected_identity=self._identity,
                    expected_revision=self._revision, expected_history=self._history,
                )
                return
            if self._revision is not None:
                require_selected_revision(connection, self._revision, transactions=owner)
            else:
                require_migration_history(connection, complete=True)
                if (
                    inspect_core_identity(
                        connection, owner, expected_store_id=self._identity.store_id
                    )
                    != self._identity
                ):
                    raise CoreStorageUnavailable("Native statistics store identity differs.")
            OracleHistoryReader(
                connection, owner, expected_store_id=self._identity.store_id
            ).require_current(self._history, scope=scope)

    @contextmanager
    def _read(self):
        cleanup = OracleCleanupReceipt()
        with open_connection(
            self._destination,
            connection_owner=self._connection_owner,
            expected_revision=self._revision,
            expected_history=self._history,
            cleanup_receipt=cleanup,
            readonly=True,
        ) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            cleanup.transactions = transactions
            with transactions.read_snapshot():
                self._require_identity(connection, transactions=transactions)
                yield connection

    @contextmanager
    def _write(self):
        cleanup = OracleCleanupReceipt()
        with open_connection(
            self._destination,
            connection_owner=self._connection_owner,
            expected_revision=self._revision,
            expected_history=self._history,
            cleanup_receipt=cleanup,
        ) as connection:
            from branespace.data_layer.transactions.connections import local_storage_changes

            transactions = OracleUnitOfWork(connection, local_changes=local_storage_changes(self._identity))
            cleanup.transactions = transactions
            with transactions.transaction(defer_unstarted=True) as scope:
                self._require_identity(connection, transactions=transactions, scope=scope)
                yield (connection, OracleEventStore(connection, transactions))

    def record(self, observation: NativeStatsObservation) -> None:
        with self._write() as (connection, events):
            record = native_row(
                connection,
                (
                    "SELECT * FROM events WHERE event_type=:kind AND source=:source AND "
                    f"({EXECUTION_LOOKUPS["invocation_id"]}) IN (:locator,'?') AND "
                    "DBMS_LOB.COMPARE(JSON_VALUE(payload_json,'$.invocation_id.stringOnly()' "
                    "RETURNING CLOB),:identity)=0 ORDER BY sequence FETCH FIRST 1 ROW ONLY"
                ),
                {
                    "kind": NATIVE_STATS_EVENT_TYPE,
                    "source": NATIVE_STATS_EVENT_SOURCE,
                    "identity": observation.invocation_id,
                    "locator": observation.invocation_id,
                },
                clob_parameters=("identity",),
            )
            if record is None:
                event = events.append(
                    event_type=NATIVE_STATS_EVENT_TYPE,
                    source=NATIVE_STATS_EVENT_SOURCE,
                    actor_id=observation.caller_plugin_id,
                    payload=observation.payload,
                )
            else:
                event = _event(record)
                observation = NativeStatsObservation.from_payload(event.payload)
            _project(connection, event.id, observation)

    def rebuild(self) -> None:
        with self._write() as (connection, _):
            native_execute(connection, "DELETE FROM native_stat_values")
            native_execute(connection, "DELETE FROM native_stat_observations")
            for definition in NATIVE_METRICS.values():
                values = {
                    "metric": definition.metric_id,
                    "label": definition.label,
                    "unit": definition.unit,
                    "kind": definition.numeric_kind,
                }
                if (
                    native_execute(
                        connection,
                        (
                            "UPDATE native_stat_metrics SET label=:label, unit=:unit, numeric_kind=:kind "
                            "WHERE metric_id=:metric"
                        ),
                        values,
                    )
                    == 0
                ):
                    native_execute(
                        connection,
                        (
                            "INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind) "
                            "VALUES(:metric,:label,:unit,:kind)"
                        ),
                        values,
                    )
            with closing(
                native_iter_rows(
                    connection,
                    "SELECT * FROM events WHERE event_type=:kind AND source=:source ORDER BY sequence",
                    {"kind": NATIVE_STATS_EVENT_TYPE, "source": NATIVE_STATS_EVENT_SOURCE},
                )
            ) as records:
                for record in records:
                    event = _event(record)
                    _project(
                        connection, event.id, NativeStatsObservation.from_payload(event.payload)
                    )

    def read_agent_runs(
        self, scopes: tuple[AgentRunStatsScope, ...]
    ) -> dict[str, NativeStatsAggregate]:
        if not scopes:
            return {}
        if len(scopes) > 100:
            raise ValueError("Agent statistics read exceeds the session page bound.")
        result = {scope.invocation_id: NativeStatsAggregate({}, 0, 0, 0) for scope in scopes}
        if len(result) != len(scopes):
            raise ValueError("Agent statistics scopes must be distinct.")
        requested = json.dumps(
            [{"root_id": s.invocation_id, "job_id": s.job_id, "run_id": s.run_id} for s in scopes]
        )
        with self._read() as connection:
            for record in native_rows(
                connection,
                AGENT_RUN_QUERY,
                {
                    "requested": requested,
                    "input_metric": INPUT_TOKENS,
                    "output_metric": OUTPUT_TOKENS,
                },
                clob_parameters=("requested",),
            ):
                values = {
                    metric: int(record[column])
                    for metric, column in (
                        (INPUT_TOKENS, "input_tokens"),
                        (OUTPUT_TOKENS, "output_tokens"),
                    )
                    if record[column] is not None
                }
                result[scopes[record["root_index"] - 1].invocation_id] = NativeStatsAggregate(
                    values,
                    record["attempted_calls"],
                    record["reported_calls"],
                    record["incomplete_calls"],
                )
        return result

    def read_daily(
        self,
        *,
        start: date,
        end: date,
        metric_ids: tuple[str, ...],
        attempt_sources: tuple[tuple[str, str], ...],
    ) -> tuple[NativeStatsDay, ...]:
        if not metric_ids or not attempt_sources:
            raise ValueError("Statistics query requires metric and source identities.")
        bindings = {
            "start_day": start.isoformat(),
            "end_day": (end + timedelta(days=1)).isoformat(),
            "metrics": json.dumps(metric_ids),
        }
        values, reported, incomplete = ({}, {}, {})
        with self._read() as connection:
            for record in native_rows(
                connection, DAILY_VALUES, bindings, clob_parameters=("metrics",)
            ):
                values.setdefault(record["day"], {})[record["metric_id"]] = int(record["value"])
            for record in native_rows(
                connection, DAILY_REPORTED, bindings, clob_parameters=("metrics",)
            ):
                reported[record["day"]] = record["count"]
            arguments = bindings | {
                "sources": json.dumps(
                    [{"kind": kind, "source": source} for kind, source in attempt_sources]
                ),
                "metric_count": len(metric_ids),
            }
            for record in native_rows(
                connection, DAILY_INCOMPLETE, arguments, clob_parameters=("sources", "metrics")
            ):
                incomplete[record["day"]] = record["count"]
        return tuple(
            NativeStatsDay(
                date.fromisoformat(day),
                values.get(day, {}),
                reported.get(day, 0),
                incomplete.get(day, 0),
            )
            for day in sorted(values.keys() | incomplete.keys())
        )


def _project(connection, event_id: str, observation: NativeStatsObservation) -> None:
    existing = native_row(
        connection,
        "SELECT source_event_id FROM native_stat_observations WHERE invocation_id=:identity",
        {"identity": observation.invocation_id},
    )
    if existing is not None:
        if existing["source_event_id"] != event_id:
            raise ValueError("Duplicate native statistic observation.")
        return
    native_execute(
        connection,
        (
            "INSERT INTO native_stat_observations(source_event_id,invocation_id) "
            "VALUES(:event_id,:identity)"
        ),
        {"event_id": event_id, "identity": observation.invocation_id},
    )
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO native_stat_values(source_event_id,metric_id,value) VALUES(:1,:2,:3)",
            [(event_id, metric, value) for metric, value in observation.metrics.items()],
        )
