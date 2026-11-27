from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

from branespace.data_layer.common.transactions.query_parts.run_statistics import (
    admitted_run_usage,
    aggregate_usage,
)
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader, read_current_admission
from branespace.data_layer.sqlite.runtime.initialization import require_core_store_identity
from branespace.data_layer.sqlite.runtime.provider_selection import (
    migration_manifest_digest,
    require_selected_revision,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.transactions.resources import ordinary_connection
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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
    CoreStoreIdentity,
)


class SQLiteNativeStatsRepository:
    def __init__(
        self,
        path: Path,
        *,
        stats_reader=None,
        expected_identity: CoreStoreIdentity | None = None,
        expected_revision: CoreStorageRevision | None = None,
        expected_history: CoreHistoryAdmission | None = None,
        connection_owner=None,
    ) -> None:
        self._stats_reader = stats_reader
        self._path = path
        self._connection_owner = connection_owner
        self._identity = expected_identity
        self._revision = expected_revision
        self._history = expected_history
        self._migration_digest = (
            migration_manifest_digest() if expected_revision is not None else None
        )

    def _require_selection(self, connection) -> None:
        if self._connection_owner is not None and self._revision is not None:
            read_current_admission(
                connection,
                expected_identity=self._identity,
                expected_revision=self._revision,
                expected_history=self._history,
            )
            return
        if self._identity is not None:
            require_core_store_identity(connection, self._identity)
        if self._revision is not None:
            require_selected_revision(
                connection,
                self._revision,
                migration_digest=self._migration_digest,
                expected_history=self._history,
            )
        elif self._identity is not None or self._history is not None:
            SQLiteHistoryReader(connection, SQLiteUnitOfWork(connection)).require_current(
                self._history
            )

    @contextmanager
    def _reader(self):
        with (
            ordinary_connection(
                self._path,
                owner=self._connection_owner,
                readonly=True,
                expected_identity=self._identity,
                expected_revision=self._revision,
                expected_history=self._history,
            ) as connection,
            sqlite_read_snapshot(connection),
        ):
            self._require_selection(connection)
            yield connection

    @contextmanager
    def _writer(self, *, busy_timeout_ms=None):
        retirement = []
        with ordinary_connection(
            self._path,
            owner=self._connection_owner,
            busy_timeout_ms=busy_timeout_ms,
            retirement=retirement,
            wait_for_locks=busy_timeout_ms is None,
            expected_identity=self._identity,
            expected_revision=self._revision,
            expected_history=self._history,
        ) as connection:
            transactions = SQLiteUnitOfWork(connection)
            retirement.append(transactions)
            with transactions.transaction():
                self._require_selection(connection)
                yield connection

    def read_agent_runs(
        self, scopes: tuple[AgentRunStatsScope, ...]
    ) -> dict[str, NativeStatsAggregate]:
        if not scopes:
            return {}
        if len(scopes) > 100:
            raise ValueError("Agent statistics read exceeds the session page bound.")
        if len({scope.invocation_id for scope in scopes}) != len(scopes):
            raise ValueError("Agent statistics scopes must be distinct.")
        # Existing Job/Run identity indexes bound intent reads. The exact indexed
        # CASE expression bounds started-event lookups; no ledger-wide scan or
        # per-turn query is needed. DISTINCT prevents repeated facts multiplying
        # consumption, and metric rows are collapsed before counting calls.
        requested = ",".join(
            f"(:usage_root{i},:usage_job{i},:usage_run{i})" for i in range(len(scopes))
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
                    json_extract(i.payload_json, '$.child_model_invocation_id') AS child_id,
                    json_extract(i.payload_json, '$.model_provider_id') AS provider_id,
                    json_extract(i.payload_json, '$.model_provider_plugin_id') AS provider_plugin_id
                FROM requested r JOIN events i
                  ON json_extract(i.payload_json, '$.job_id') = r.job_id
                JOIN events started
                  ON started.event_type = 'kernel.model.invocation.started'
                 AND CASE WHEN json_valid(started.payload_json)
                     THEN json_extract(started.payload_json, '$.invocation_id') END
                       = json_extract(i.payload_json, '$.child_model_invocation_id')
                 AND started.source = 'kernel.model.invocation'
                 AND json_extract(started.payload_json, '$.selected_provider_id')
                       = json_extract(i.payload_json, '$.model_provider_id')
                 AND json_extract(started.payload_json, '$.selected_provider_plugin_id')
                       = json_extract(i.payload_json, '$.model_provider_plugin_id')
                WHERE ((i.event_type = 'kernel.agent.move.model_inference.intent_recorded'
                        AND i.source = 'kernel.agent.runtime')
                    OR (i.event_type = 'kernel.context.summary.requested' AND i.source = 'kernel.context'))
                  AND json_extract(i.payload_json, '$.run_id') = r.run_id
                  AND coalesce(json_extract(i.payload_json, '$.agent_run_invocation_id'),
                               json_extract(i.payload_json, '$.invocation_id')) = r.root_id
            ), per_call AS (
                SELECT c.root_id, c.child_id,
                    MAX(CASE WHEN v.metric_id = :input_metric THEN v.value END) AS input_tokens,
                    MAX(CASE WHEN v.metric_id = :output_metric THEN v.value END) AS output_tokens
                FROM calls c LEFT JOIN native_stat_observations o ON o.invocation_id = c.child_id
                LEFT JOIN events e ON e.id = o.source_event_id
                    AND e.event_type = 'kernel.native_stats.recorded'
                    AND e.source = 'kernel.native_stats'
                    AND json_extract(e.payload_json, '$.capability_name') = 'model.infer'
                    AND json_extract(e.payload_json, '$.provider_id') = c.provider_id
                    AND json_extract(e.payload_json, '$.provider_plugin_id') = c.provider_plugin_id
                LEFT JOIN native_stat_values v ON v.source_event_id = e.id
                GROUP BY c.root_id, c.child_id
            )
        """
        totals = """
            SELECT root_id, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
                COUNT(*) AS attempted_calls,
                SUM(input_tokens IS NOT NULL OR output_tokens IS NOT NULL) AS reported_calls,
                SUM(input_tokens IS NULL OR output_tokens IS NULL) AS incomplete_calls
            FROM per_call GROUP BY root_id
        """
        if self._stats_reader is not None:
            return admitted_run_usage(
                self, scopes, dialect="sqlite", ctes=ctes, totals=totals, parameters=parameters
            )
        with self._reader() as connection:
            records = connection.execute("WITH " + ctes + totals, parameters)
            return aggregate_usage(scopes, records, indexed=False)

    def record(self, observation: NativeStatsObservation) -> None:
        # Let short concurrent reads/writes finish instead of losing valid
        # provider counts immediately. Keep each SQLite lock wait to 100 ms,
        # below the ordinary 5 s budget; never replay a failed transaction.
        with self._writer(busy_timeout_ms=100) as connection:
            existing = connection.execute(
                "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
                "FROM events WHERE event_type = ? AND source = ? "
                "AND json_extract(payload_json, '$.invocation_id') = ? ORDER BY sequence LIMIT 1",
                (NATIVE_STATS_EVENT_TYPE, NATIVE_STATS_EVENT_SOURCE, observation.invocation_id),
            ).fetchone()
            if existing is None:
                event = SQLiteEventStore(connection).append(
                    event_type=NATIVE_STATS_EVENT_TYPE,
                    source=NATIVE_STATS_EVENT_SOURCE,
                    actor_id=observation.caller_plugin_id,
                    payload=observation.payload,
                )
            else:
                event = event_from_row(existing)
                observation = NativeStatsObservation.from_payload(event.payload)
            _project(connection, event.id, observation)

    def rebuild(self) -> None:
        """Reconstruct disposable rows in one transaction; never call a provider."""
        with self._writer() as connection:
            connection.execute("DELETE FROM native_stat_values")
            connection.execute("DELETE FROM native_stat_observations")
            for definition in NATIVE_METRICS.values():
                connection.execute(
                    "INSERT INTO native_stat_metrics(metric_id, label, unit, numeric_kind) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT(metric_id) DO UPDATE SET "
                    "label=excluded.label, unit=excluded.unit, numeric_kind=excluded.numeric_kind",
                    (
                        definition.metric_id,
                        definition.label,
                        definition.unit,
                        definition.numeric_kind,
                    ),
                )
            cursor = connection.execute(
                "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
                "FROM events WHERE event_type = ? AND source = ? ORDER BY sequence",
                (NATIVE_STATS_EVENT_TYPE, NATIVE_STATS_EVENT_SOURCE),
            )
            for row in cursor:
                event = event_from_row(row)
                _project(connection, event.id, NativeStatsObservation.from_payload(event.payload))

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
        placeholders = ",".join("?" for _ in metric_ids)
        source_filter = " OR ".join("(e.event_type = ? AND e.source = ?)" for _ in attempt_sources)
        bounds = (start.isoformat(), (end + timedelta(days=1)).isoformat())
        values: dict[str, dict[str, int]] = {}
        reported: dict[str, int] = {}
        incomplete: dict[str, int] = {}
        with self._reader() as connection:
            for row in connection.execute(
                "SELECT substr(e.created_at, 1, 10) AS day, v.metric_id, SUM(v.value) AS value "
                "FROM native_stat_values v JOIN events e ON e.id = v.source_event_id "
                f"WHERE v.metric_id IN ({placeholders}) AND e.created_at >= ? AND e.created_at < ? "
                "GROUP BY day, v.metric_id",
                (*metric_ids, *bounds),
            ):
                values.setdefault(row["day"], {})[row["metric_id"]] = row["value"]
            for row in connection.execute(
                "SELECT substr(e.created_at, 1, 10) AS day, COUNT(DISTINCT v.source_event_id) AS count "
                "FROM native_stat_values v JOIN events e ON e.id = v.source_event_id "
                f"WHERE v.metric_id IN ({placeholders}) AND e.created_at >= ? AND e.created_at < ? "
                "GROUP BY day",
                (*metric_ids, *bounds),
            ):
                reported[row["day"]] = row["count"]
            # Attribution comes from canonical attempts, including older providers.
            # A partial metric report is still incomplete, rather than a zero for
            # every omitted metric. Joining all observations also handles midnight.
            for row in connection.execute(
                "SELECT substr(e.created_at, 1, 10) AS day, "
                "COUNT(DISTINCT json_extract(e.payload_json, '$.invocation_id')) AS count "
                f"FROM events e WHERE ({source_filter}) AND e.created_at >= ? AND e.created_at < ? "
                "AND (SELECT COUNT(*) FROM native_stat_observations o "
                "JOIN native_stat_values v ON v.source_event_id = o.source_event_id "
                "WHERE o.invocation_id = json_extract(e.payload_json, '$.invocation_id') "
                f"AND v.metric_id IN ({placeholders})) < ? GROUP BY day",
                (
                    *[item for pair in attempt_sources for item in pair],
                    *bounds,
                    *metric_ids,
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
        "SELECT source_event_id FROM native_stat_observations WHERE invocation_id = ?",
        (observation.invocation_id,),
    ).fetchone()
    if existing is not None:
        if existing["source_event_id"] != event_id:
            raise ValueError("Duplicate native statistic observation.")
        return
    connection.execute(
        "INSERT INTO native_stat_observations(source_event_id, invocation_id) VALUES (?, ?)",
        (event_id, observation.invocation_id),
    )
    connection.executemany(
        "INSERT INTO native_stat_values(source_event_id, metric_id, value) VALUES (?, ?, ?)",
        ((event_id, metric_id, value) for metric_id, value in observation.metrics.items()),
    )
