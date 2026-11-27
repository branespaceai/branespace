"""Optional PostgreSQL statistics with independent, exact-store transaction custody."""

from contextlib import contextmanager
from datetime import date, timedelta

from branespace.data_layer.common.transactions.query_parts.run_statistics import (
    admitted_run_usage,
    aggregate_usage,
)
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLCleanupReceipt,
    PostgreSQLDestination,
    runtime_connection,
)
from branespace.data_layer.postgresql.database.migrations import require_migration_history
from branespace.data_layer.postgresql.database.schema import inspect_core_identity
from branespace.data_layer.postgresql.runtime.history import (
    PostgreSQLHistoryReader,
    read_current_admission,
)
from branespace.data_layer.postgresql.runtime.provider_selection import require_selected_revision
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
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


class PostgreSQLNativeStatsRepository:
    def __init__(
        self,
        destination: PostgreSQLDestination,
        *,
        stats_reader=None,
        expected_identity: CoreStoreIdentity,
        expected_revision: CoreStorageRevision | None = None,
        expected_history: CoreHistoryAdmission | None = None,
        connection_owner=None,
    ) -> None:
        if (
            type(destination) is not PostgreSQLDestination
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
        self._stats_reader = stats_reader
        self._destination = destination
        self._connection_owner = connection_owner
        self._identity = expected_identity
        self._revision = expected_revision
        self._history = expected_history

    def _require_identity(self, connection, *, transactions=None, scope=None):
        if self._connection_owner is not None and self._revision is not None:
            read_current_admission(
                connection,
                expected_identity=self._identity,
                expected_revision=self._revision,
                expected_history=self._history,
            )
            return
        if self._revision is not None:
            require_selected_revision(connection, self._revision)
        else:
            require_migration_history(connection, complete=True)
            if inspect_core_identity(connection, expected_store_id=self._identity.store_id) != (
                self._identity
            ):
                raise CoreStorageUnavailable("Native statistics store identity differs.")
        PostgreSQLHistoryReader(
            connection,
            transactions if transactions is not None else PostgreSQLUnitOfWork(connection),
            expected_store_id=self._identity.store_id,
        ).require_current(self._history, scope=scope)

    @contextmanager
    def _read(self):
        with (
            runtime_connection(
                self._destination,
                readonly=True,
                connection_owner=self._connection_owner,
                expected_revision=self._revision,
                expected_history=self._history,
            ) as connection,
            postgresql_read_snapshot(connection),
        ):
            self._require_identity(connection)
            yield connection

    @contextmanager
    def _write(self):
        cleanup = PostgreSQLCleanupReceipt()
        with runtime_connection(
            self._destination,
            connection_owner=self._connection_owner,
            expected_revision=self._revision,
            expected_history=self._history,
            wait_for_locks=False,
            cleanup_receipt=cleanup,
        ) as connection:
            # Optional reporting must not wait for the normal five-second writer
            # budget. Both the resource admission and native lock wait are bounded.
            connection.execute("SET lock_timeout = '100ms'")
            transactions = PostgreSQLUnitOfWork(connection)
            cleanup.retirement = transactions.retire
            with transactions.transaction() as scope:
                self._require_identity(connection, transactions=transactions, scope=scope)
                yield connection, PostgreSQLEventStore(connection, transactions)

    def record(self, observation: NativeStatsObservation) -> None:
        with self._write() as (connection, events):
            row = connection.execute(
                "SELECT * FROM events WHERE event_type = %s AND source = %s "
                "AND (payload_json::jsonb ->> 'invocation_id') COLLATE \"C\" = %s "
                "ORDER BY sequence LIMIT 1",
                (NATIVE_STATS_EVENT_TYPE, NATIVE_STATS_EVENT_SOURCE, observation.invocation_id),
            ).fetchone()
            if row is None:
                event = events.append(
                    event_type=NATIVE_STATS_EVENT_TYPE,
                    source=NATIVE_STATS_EVENT_SOURCE,
                    actor_id=observation.caller_plugin_id,
                    payload=observation.payload,
                )
            else:
                event = _event(row)
                observation = NativeStatsObservation.from_payload(event.payload)
            _project(connection, event.id, observation)

    def rebuild(self) -> None:
        """Replay this exact store's immutable observations; never execute a provider."""
        with self._write() as (connection, _):
            connection.execute("DELETE FROM native_stat_values")
            connection.execute("DELETE FROM native_stat_observations")
            for definition in NATIVE_METRICS.values():
                connection.execute(
                    "INSERT INTO native_stat_metrics (metric_id,label,unit,numeric_kind) "
                    "VALUES (%s,%s,%s,%s) ON CONFLICT (metric_id) DO UPDATE SET "
                    "label=excluded.label,unit=excluded.unit,numeric_kind=excluded.numeric_kind",
                    (
                        definition.metric_id,
                        definition.label,
                        definition.unit,
                        definition.numeric_kind,
                    ),
                )
            rows = connection.execute(
                "SELECT * FROM events WHERE event_type = %s AND source = %s ORDER BY sequence",
                (NATIVE_STATS_EVENT_TYPE, NATIVE_STATS_EVENT_SOURCE),
            )
            for row in rows:
                event = _event(row)
                _project(connection, event.id, NativeStatsObservation.from_payload(event.payload))

    def read_agent_runs(
        self, scopes: tuple[AgentRunStatsScope, ...]
    ) -> dict[str, NativeStatsAggregate]:
        if not scopes:
            return {}
        if len(scopes) > 100:
            raise ValueError("Agent statistics read exceeds the session page bound.")
        if len({scope.invocation_id for scope in scopes}) != len(scopes):
            raise ValueError("Agent statistics scopes must be distinct.")
        requested = ",".join(
            f'( %(usage_root{i})s::text COLLATE "C",%(usage_job{i})s::text COLLATE "C",'
            f'%(usage_run{i})s::text COLLATE "C")'
            for i in range(len(scopes))
        )
        parameters = {
            f"usage_{name}{i}": getattr(scope, field)
            for i, scope in enumerate(scopes)
            for name, field in (("root", "invocation_id"), ("job", "job_id"), ("run", "run_id"))
        }
        parameters.update(input_metric=INPUT_TOKENS, output_metric=OUTPUT_TOKENS)
        ctes = f"""requested(root_id, job_id, run_id) AS (VALUES {requested}),
            calls AS (
                SELECT DISTINCT r.root_id,
                    (i.payload_json::jsonb ->> 'child_model_invocation_id') COLLATE "C" AS child_id,
                    (i.payload_json::jsonb ->> 'model_provider_id') COLLATE "C" AS provider_id,
                    (i.payload_json::jsonb ->> 'model_provider_plugin_id') COLLATE "C"
                        AS provider_plugin_id
                FROM requested r JOIN events i
                  ON (i.payload_json::jsonb ->> 'job_id') COLLATE "C" = r.job_id
                JOIN events started
                  ON started.event_type = 'kernel.model.invocation.started'
                 AND started.source = 'kernel.model.invocation'
                 AND (started.payload_json::jsonb ->> 'invocation_id') COLLATE "C"
                       = (i.payload_json::jsonb ->> 'child_model_invocation_id') COLLATE "C"
                 AND (started.payload_json::jsonb ->> 'selected_provider_id') COLLATE "C"
                       = (i.payload_json::jsonb ->> 'model_provider_id') COLLATE "C"
                 AND (started.payload_json::jsonb ->> 'selected_provider_plugin_id') COLLATE "C"
                       = (i.payload_json::jsonb ->> 'model_provider_plugin_id') COLLATE "C"
                WHERE ((i.event_type = 'kernel.agent.move.model_inference.intent_recorded'
                        AND i.source = 'kernel.agent.runtime')
                    OR (i.event_type = 'kernel.context.summary.requested' AND i.source = 'kernel.context'))
                  AND (i.payload_json::jsonb ->> 'run_id') COLLATE "C" = r.run_id
                  AND coalesce(i.payload_json::jsonb ->> 'agent_run_invocation_id',
                               i.payload_json::jsonb ->> 'invocation_id') COLLATE "C" = r.root_id
            ), per_call AS (
                SELECT c.root_id, c.child_id,
                    MAX(v.value) FILTER (WHERE v.metric_id = %(input_metric)s) AS input_tokens,
                    MAX(v.value) FILTER (WHERE v.metric_id = %(output_metric)s) AS output_tokens
                FROM calls c LEFT JOIN native_stat_observations o
                  ON o.invocation_id = c.child_id COLLATE "C"
                LEFT JOIN events e ON e.id = o.source_event_id
                    AND e.event_type = 'kernel.native_stats.recorded'
                    AND e.source = 'kernel.native_stats'
                    AND e.payload_json::jsonb ->> 'capability_name' = 'model.infer'
                    AND (e.payload_json::jsonb ->> 'provider_id') COLLATE "C"
                        = c.provider_id COLLATE "C"
                    AND (e.payload_json::jsonb ->> 'provider_plugin_id') COLLATE "C"
                        = c.provider_plugin_id COLLATE "C"
                LEFT JOIN native_stat_values v ON v.source_event_id = e.id
                GROUP BY c.root_id, c.child_id
            )
        """
        totals = """
            SELECT root_id, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
                COUNT(*) AS attempted_calls,
                COUNT(*) FILTER (WHERE input_tokens IS NOT NULL OR output_tokens IS NOT NULL)
                    AS reported_calls,
                COUNT(*) FILTER (WHERE input_tokens IS NULL OR output_tokens IS NULL)
                    AS incomplete_calls
            FROM per_call GROUP BY root_id
        """
        if self._stats_reader is not None:
            return admitted_run_usage(
                self, scopes, dialect="postgresql", ctes=ctes, totals=totals, parameters=parameters
            )
        with self._read() as connection:
            records = connection.execute("WITH " + ctes + totals, parameters)
            return aggregate_usage(scopes, records, indexed=False)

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
        bounds = (start.isoformat(), (end + timedelta(days=1)).isoformat())
        values, reported, incomplete = {}, {}, {}
        with self._read() as connection:
            for row in connection.execute(
                "SELECT substr(e.created_at,1,10) AS day, v.metric_id, SUM(v.value) AS value "
                "FROM native_stat_values v JOIN events e ON e.id = v.source_event_id "
                "WHERE e.event_type = 'kernel.native_stats.recorded' "
                "AND e.source = 'kernel.native_stats' AND v.metric_id = ANY(%s) "
                "AND e.created_at >= %s AND e.created_at < %s "
                "GROUP BY day,v.metric_id",
                (list(metric_ids), *bounds),
            ):
                values.setdefault(row["day"], {})[row["metric_id"]] = int(row["value"])
            for row in connection.execute(
                "SELECT substr(e.created_at,1,10) AS day, "
                "COUNT(DISTINCT v.source_event_id) AS count "
                "FROM native_stat_values v JOIN events e ON e.id = v.source_event_id "
                "WHERE e.event_type = 'kernel.native_stats.recorded' "
                "AND e.source = 'kernel.native_stats' AND v.metric_id = ANY(%s) "
                "AND e.created_at >= %s AND e.created_at < %s "
                "GROUP BY day",
                (list(metric_ids), *bounds),
            ):
                reported[row["day"]] = row["count"]
            source_filter = " OR ".join(
                "(e.event_type = %s AND e.source = %s)" for _ in attempt_sources
            )
            for row in connection.execute(
                "SELECT substr(e.created_at,1,10) AS day, "
                "COUNT(DISTINCT (e.payload_json::jsonb ->> 'invocation_id') COLLATE \"C\") AS count "
                f"FROM events e WHERE ({source_filter}) "
                "AND e.created_at >= %s AND e.created_at < %s "
                "AND (SELECT COUNT(*) FROM native_stat_observations o "
                "JOIN native_stat_values v ON v.source_event_id = o.source_event_id "
                "WHERE o.invocation_id = (e.payload_json::jsonb ->> 'invocation_id') COLLATE \"C\" "
                "AND v.metric_id = ANY(%s)) < %s GROUP BY day",
                (
                    *[item for pair in attempt_sources for item in pair],
                    *bounds,
                    list(metric_ids),
                    len(metric_ids),
                ),
            ):
                incomplete[row["day"]] = row["count"]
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
    existing = connection.execute(
        "SELECT source_event_id FROM native_stat_observations WHERE invocation_id = %s",
        (observation.invocation_id,),
    ).fetchone()
    if existing is not None:
        if existing["source_event_id"] != event_id:
            raise ValueError("Duplicate native statistic observation.")
        return
    connection.execute(
        "INSERT INTO native_stat_observations (source_event_id,invocation_id) VALUES (%s,%s)",
        (event_id, observation.invocation_id),
    )
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO native_stat_values (source_event_id,metric_id,value) VALUES (%s,%s,%s)",
            ((event_id, metric_id, value) for metric_id, value in observation.metrics.items()),
        )
