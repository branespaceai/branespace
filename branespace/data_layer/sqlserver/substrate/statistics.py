"""Optional SQLServer statistics with independent, exact-store transaction custody."""

import json
from contextlib import closing, contextmanager
from datetime import date, timedelta

from branespace.data_layer.sqlserver.database.connection import (
    SQLServerDestination,
)
from branespace.data_layer.sqlserver.database.migrations import require_migration_history
from branespace.data_layer.sqlserver.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.sqlserver.database.statements import execute_many
from branespace.data_layer.sqlserver.database.statements import (
    iter_rows as native_iter_rows,
)
from branespace.data_layer.sqlserver.database.statements import (
    row as native_row,
)
from branespace.data_layer.sqlserver.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.sqlserver.runtime.history import (
    SQLServerHistoryReader,
    read_current_admission,
)
from branespace.data_layer.sqlserver.runtime.identity import inspect_core_identity
from branespace.data_layer.sqlserver.runtime.provider_selection import require_selected_revision
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.statistics_queries import (
    AGENT_RUN_QUERY,
    DAILY_INCOMPLETE,
    DAILY_REPORTED,
    DAILY_VALUES,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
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


class SQLServerNativeStatsRepository:
    def __init__(
        self,
        destination: SQLServerDestination,
        *,
        connections,
        expected_identity: CoreStoreIdentity,
        expected_revision: CoreStorageRevision | None = None,
        expected_history: CoreHistoryAdmission | None = None,
    ) -> None:
        if (
            type(destination) is not SQLServerDestination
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
        self._connections = connections
        self._identity = expected_identity
        self._revision = expected_revision
        self._history = expected_history

    def _require_identity(self, connection, *, transactions=None, scope=None):
        owner = transactions if transactions is not None else SQLServerUnitOfWork(connection)
        with owner.coherent_read():
            owner.require_readable(connection)
            if self._connections is not None and self._revision is not None:
                read_current_admission(connection, owner, expected_identity=self._identity,
                                       expected_revision=self._revision, expected_history=self._history)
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
            SQLServerHistoryReader(
                connection, owner, expected_store_id=self._identity.store_id
            ).require_current(self._history, scope=scope)

    @contextmanager
    def _read(self):
        with self._connections.borrow(
            self._destination,
            readonly=True,
            expected_revision=self._revision,
            expected_history=self._history,
        ) as connection:
            transactions = SQLServerUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                self._require_identity(connection, transactions=transactions)
                yield connection

    @contextmanager
    def _write(self):
        with self._connections.borrow(
            self._destination,
            nonblocking=True,
            expected_revision=self._revision,
            expected_history=self._history,
        ) as connection:
            transactions = SQLServerUnitOfWork(connection)
            with transactions.transaction(defer_unstarted=True) as scope:
                self._require_identity(connection, transactions=transactions, scope=scope)
                yield (connection, SQLServerEventStore(connection, transactions))

    def record(self, observation: NativeStatsObservation) -> None:
        with self._write() as (connection, events):
            record = native_row(
                connection,
                (
                    "SELECT * FROM events WHERE event_type=%(kind)s AND source=%(source)s "
                    "AND correlation_invocation_id=CONVERT(binary(32),HASHBYTES('SHA2_256',"
                    "CONVERT(varbinary(max),%(identity)s))) "
                    "AND (CASE WHEN CONVERT(varbinary(max),([__core__].core_json_scalar(pay"
                    "load_json,N'$',N'invocation_id',N'1') COLLATE "
                    "Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(identity)s) "
                    "THEN 0 WHEN ([__core__].core_json_scalar(payload_json,N'$',N'invocatio"
                    "n_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR "
                    "%(identity)s IS NULL THEN NULL ELSE 1 END)=0 ORDER BY sequence OFFSET "
                    "0 ROWS FETCH NEXT 1 ROWS ONLY"
                ),
                {
                    "kind": NATIVE_STATS_EVENT_TYPE,
                    "source": NATIVE_STATS_EVENT_SOURCE,
                    "identity": observation.invocation_id,
                },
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
                            "UPDATE native_stat_metrics SET label=%(label)s, "
                            "unit=%(unit)s, numeric_kind=%(kind)s WHERE "
                            "metric_id=%(metric)s"
                        ),
                        values,
                    )
                    == 0
                ):
                    native_execute(
                        connection,
                        (
                            "INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_k"
                            "ind) VALUES(%(metric)s,%(label)s,%(unit)s,%(kind)s)"
                        ),
                        values,
                    )
            with closing(
                native_iter_rows(
                    connection,
                    "SELECT * FROM events WHERE event_type=%(kind)s AND source=%(source)s ORDER BY sequence",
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
                connection,
                DAILY_VALUES,
                bindings,
            ):
                values.setdefault(record["day"], {})[record["metric_id"]] = int(record["value"])
            for record in native_rows(
                connection,
                DAILY_REPORTED,
                bindings,
            ):
                reported[record["day"]] = record["count"]
            arguments = bindings | {
                "sources": json.dumps(
                    [{"kind": kind, "source": source} for kind, source in attempt_sources]
                ),
                "metric_count": len(metric_ids),
            }
            for record in native_rows(
                connection,
                DAILY_INCOMPLETE,
                arguments,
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
        "SELECT source_event_id FROM native_stat_observations WHERE invocation_id=%(identity)s",
        {"identity": observation.invocation_id},
    )
    if existing is not None:
        if existing["source_event_id"] != event_id:
            raise ValueError("Duplicate native statistic observation.")
        return
    native_execute(
        connection,
        (
            "INSERT INTO native_stat_observations(source_event_id,invocation_id) VALUES(%(event_id)s,%(identity)s)"
        ),
        {"event_id": event_id, "identity": observation.invocation_id},
    )
    execute_many(
        connection,
        "INSERT INTO native_stat_values(source_event_id,metric_id,value) VALUES(%(1)s,%(2)s,%(3)s)",
        [(event_id, metric, value) for metric, value in observation.metrics.items()],
    )
