import json
import shutil
import tempfile
import unittest
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.models.composition import AppModelTokenUsageReader
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    initialize_database,
    initialize_database_with_result,
    load_migrations,
)
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    MAX_STAT_VALUE,
    NATIVE_STATS_EVENT_SOURCE,
    NATIVE_STATS_EVENT_TYPE,
    OUTPUT_TOKENS,
    AgentRunStatsScope,
    NativeStatsObservation,
    validate_native_metrics,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.services.substrate.events.native_stats import InvocationNativeStats
from branespace.kernel.services.substrate.events.token_usage import (
    agent_run_token_usage,
    token_usage_summary,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService


def observation(invocation="call-1", *, metrics=None, provider="provider.first"):
    return NativeStatsObservation(
        invocation,
        "caller.plugin",
        "model.infer",
        provider,
        f"{provider}.plugin",
        metrics or {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25},
    )


def invocation_inputs(home, invocation, capability):
    request = CapabilityInvocationRequestEnvelope(
        invocation,
        capability,
        "local.cli",
        "caller.plugin",
        capability,
        None,
        "provider.first",
        "provider.first.plugin",
        capability,
        "high",
        {},
    )
    preparation = SimpleNamespace(
        app_home=home,
        command_name=capability,
        command_origin="local.cli",
        command_allowed=True,
        command_reason="allowed",
        caller_plugin_id="caller.plugin",
        capability_name=capability,
        requested_provider_id=None,
    )
    return request, preparation


def _recorder(store, expected):
    return InvocationNativeStats(
        store,
        **{k: v for k, v in expected.payload.items() if k not in {"schema_version", "metrics"}},
    )


class NativeMetricContractTests(unittest.TestCase):
    def test_native_metrics_are_optional_closed_numeric_values(self):
        for metrics in [
            {INPUT_TOKENS: True},
            {INPUT_TOKENS: -1},
            {INPUT_TOKENS: 1.5},
            {INPUT_TOKENS: float("nan")},
            {INPUT_TOKENS: "PRIVATE"},
            {"provider.custom_json": {"secret": "PRIVATE"}},
            {},
            {INPUT_TOKENS: 2**53},
            {INPUT_TOKENS: 2**53 - 1, OUTPUT_TOKENS: 1},
        ]:
            with self.subTest(metrics=metrics), self.assertRaises(ValueError):
                validate_native_metrics(metrics, "model.infer")
        self.assertEqual(
            dict(validate_native_metrics({INPUT_TOKENS: 0}, "model.infer")), {INPUT_TOKENS: 0}
        )
        with self.assertRaises(ValueError):
            validate_native_metrics({INPUT_TOKENS: 2}, "unrelated.capability")
        with self.assertRaises(ValueError):
            validate_native_metrics({OUTPUT_TOKENS: 2}, "model.embed")


class NativeStatisticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.template.cleanup)
        migrations = load_migrations()
        with patch(
            "branespace.data_layer.sqlite.database.manager.load_migrations",
            return_value=migrations[:-1],
        ):
            cls.template_path = initialize_database(Path(cls.template.name))
        cls.legacy_path = Path(cls.template.name) / "legacy.sqlite3"
        shutil.copy2(cls.template_path, cls.legacy_path)
        initialize_database(Path(cls.template.name))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.path = self.home / self.template_path.relative_to(Path(self.template.name).resolve())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.template_path, self.path)
        self.repo = SQLiteNativeStatsRepository(self.path)
        self.today = datetime.now(UTC).date()

    def insert_event(
        self,
        payload,
        *,
        kind=NATIVE_STATS_EVENT_TYPE,
        source=NATIVE_STATS_EVENT_SOURCE,
        created_at="2026-09-21T10:00:00Z",
    ):
        with closing(connect_existing_database(self.path)) as connection, connection:
            connection.execute(
                "INSERT INTO events(id,event_type,source,payload_json,created_at) VALUES(?,?,?,?,?)",
                (str(uuid.uuid4()), kind, source, json.dumps(payload), created_at),
            )

    def test_upgrade_preserves_existing_events_and_does_not_invent_old_counts(self):
        shutil.copy2(self.legacy_path, self.path)
        self.insert_event(
            {"invocation_id": "historical"},
            kind=MODEL_INVOCATION_STARTED_EVENT_TYPE,
            source=MODEL_INVOCATION_EVENT_SOURCE,
            created_at=f"{self.today.isoformat()}T00:00:00Z",
        )
        result = initialize_database_with_result(self.home)
        self.assertEqual(result.applied_count, 1)
        self.assertEqual(initialize_database_with_result(self.home).applied_count, 0)
        summary = token_usage_summary(self.repo, days=30, today=self.today)
        self.assertEqual((summary.reported_calls, summary.unreported_calls), (0, 1))
        self.repo.record(observation())
        self.assertEqual(
            token_usage_summary(self.repo, days=30, today=self.today).total_tokens, 125
        )

    def test_short_sqlite_contention_preserves_counts_without_replaying_the_write(self):
        def exercise(transaction):
            ready, recording, release = Event(), Event(), Event()
            errors = []

            def contender():
                try:
                    with closing(connect_existing_database(self.path)) as connection:
                        connection.execute(transaction)
                        connection.execute("SELECT COUNT(*) FROM events").fetchone()
                        ready.set()
                        if not recording.wait(2):
                            raise AssertionError("Statistics write never reached the lock.")
                        release.wait(0.025)
                        connection.rollback()
                except BaseException as exc:
                    errors.append(exc)
                    ready.set()

            def open_stats(*args, **kwargs):
                # An exclusive lock can block connection setup; a writer
                # blocks BEGIN, and a reader blocks COMMIT in DELETE mode.
                if transaction == "BEGIN EXCLUSIVE":
                    recording.set()
                connection = connect_existing_database(*args, **kwargs)
                blocked_sql = "COMMIT" if transaction == "BEGIN" else "BEGIN IMMEDIATE"
                connection.set_trace_callback(
                    lambda sql: recording.set() if sql == blocked_sql else None
                )
                return connection

            thread = Thread(target=contender)
            thread.start()
            try:
                self.assertTrue(ready.wait(2))
                expected = observation(str(uuid.uuid4()))
                with (
                    patch(
                        "branespace.data_layer.sqlite.transactions.resources."
                        "connect_existing_database",
                        side_effect=open_stats,
                    ),
                    patch.object(self.repo, "record", wraps=self.repo.record) as record,
                ):
                    recorder = _recorder(self.repo, expected)
                    recorder.record(expected.metrics)
                    recorder.finish()
                    recorder.finish()
                record.assert_called_once_with(expected)
            finally:
                release.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            with closing(connect_existing_database(self.path)) as connection:
                events = connection.execute(
                    "SELECT payload_json FROM events WHERE event_type=? "
                    "AND json_extract(payload_json,'$.invocation_id')=?",
                    (NATIVE_STATS_EVENT_TYPE, expected.invocation_id),
                ).fetchall()
            self.assertEqual([json.loads(row[0]) for row in events], [expected.payload])

        for transaction in ("BEGIN", "BEGIN IMMEDIATE", "BEGIN EXCLUSIVE"):
            with self.subTest(transaction=transaction):
                exercise(transaction)

    def client(self, reader=None):
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=FakeAuthorityVerifier(),
                    model_token_usage_reader=reader
                    or AppModelTokenUsageReader(repository=self.repo),
                )
            )
        )

    def test_authenticated_http_returns_daily_totals_and_rejects_ambiguous_periods(self):
        self.repo.record(observation())
        client = self.client()
        self.assertEqual(client.get("/api/v1/model-token-usage?days=PRIVATE").status_code, 401)
        headers = {"Authorization": "Bearer test"}
        response = client.get("/api/v1/model-token-usage", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["days"], 30)
        self.assertEqual(response.json()["total_tokens"], 125)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(len(response.json()["daily"]), 30)
        for query in ["days=0", "days=900", "days=7&days=30", "days=PRIVATE"]:
            invalid = client.get(f"/api/v1/model-token-usage?{query}", headers=headers)
            self.assertEqual(invalid.status_code, 422, invalid.text)
            self.assertNotIn("PRIVATE", invalid.text)


class AgentRunUsageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.template.cleanup)
        cls.template_path = initialize_database(Path(cls.template.name))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.sqlite3"
        shutil.copy2(self.template_path, self.path)
        self.repo = SQLiteNativeStatsRepository(self.path)
        self.scope = AgentRunStatsScope(str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()))

    def event(self, kind, source, payload):
        # Exact numeric-query fixture fields; full contract/lifecycle integration
        # is covered through the real session service in the session tests.
        with closing(connect_existing_database(self.path)) as connection, connection:
            connection.execute(
                "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
                (str(uuid.uuid4()), kind, source, json.dumps(payload)),
            )

    def call(
        self,
        *,
        scope=None,
        metrics=None,
        sequential=True,
        started=True,
        source="kernel.agent.runtime",
        kind="kernel.agent.move.model_inference.intent_recorded",
    ):
        scope = scope or self.scope
        child = str(uuid.uuid4())
        intent = {
            "invocation_id" if sequential else "agent_run_invocation_id": scope.invocation_id,
            "job_id": scope.job_id,
            "run_id": scope.run_id,
            "child_model_invocation_id": child,
            "model_provider_id": "provider.model",
            "model_provider_plugin_id": "plugin.model",
        }
        self.event(kind, source, intent)
        if started:
            self.event(
                "kernel.model.invocation.started",
                "kernel.model.invocation",
                {
                    "invocation_id": child,
                    "selected_provider_id": "provider.model",
                    "selected_provider_plugin_id": "plugin.model",
                },
            )
        if metrics is not None:
            self.report(child, metrics)
        return child, intent

    def report(self, child, metrics, provider="provider.model"):
        self.repo.record(
            NativeStatsObservation(
                child,
                "plugin.agent",
                "model.infer",
                provider,
                "plugin.model",
                metrics,
            )
        )

    def usage(self):
        return agent_run_token_usage(self.repo, (self.scope,))[self.scope.invocation_id]

    def test_partial_metric_is_preserved_and_unsafe_aggregate_is_unavailable(self):
        self.call(metrics={OUTPUT_TOKENS: 12})
        self.assertEqual(self.usage().total_tokens, 12)
        self.assertIsNone(self.usage().input_tokens)
        self.call(metrics={INPUT_TOKENS: MAX_STAT_VALUE, OUTPUT_TOKENS: 0})
        self.assertIsNone(self.usage())

    def test_restart_and_projection_rebuild_preserve_counts_without_model_calls(self):
        self.call(metrics={INPUT_TOKENS: 100, OUTPUT_TOKENS: 25})
        expected = self.usage()
        self.repo = SQLiteNativeStatsRepository(self.path)
        self.repo.rebuild()
        self.assertEqual(self.usage(), expected)
        with closing(connect_readonly_database(self.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM native_stat_observations").fetchone()[0], 1
            )
