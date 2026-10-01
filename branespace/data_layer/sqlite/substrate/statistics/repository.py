from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.kernel.domain.substrate.native_stats import (
    NATIVE_METRICS,
    NATIVE_STATS_EVENT_SOURCE,
    NATIVE_STATS_EVENT_TYPE,
    NativeStatsDay,
    NativeStatsObservation,
)


class SQLiteNativeStatsRepository:
    def __init__(self, path: Path) -> None:
        self._path = path

    def record(self, observation: NativeStatsObservation) -> None:
        # Optional usage must not wait on SQLite contention before the model
        # result can settle. Its owner preserves missing counts without retry.
        with (
            closing(connect_existing_database(self._path, busy_timeout_ms=0)) as connection,
            connection,
        ):
            connection.execute("BEGIN IMMEDIATE")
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
        with closing(connect_existing_database(self._path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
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
        with closing(connect_readonly_database(self._path)) as connection, connection:
            connection.execute("BEGIN")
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
