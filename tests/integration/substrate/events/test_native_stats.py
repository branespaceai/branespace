import json
import shutil
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.server.features.models.composition import AppModelTokenUsageReader
from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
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
    NATIVE_STATS_EVENT_SOURCE,
    NATIVE_STATS_EVENT_TYPE,
    OUTPUT_TOKENS,
    NativeStatsDay,
    NativeStatsObservation,
    validate_native_metrics,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.services.events.native_stats import InvocationNativeStats
from branespace.kernel.services.events.token_usage import token_usage_summary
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

    def test_core_recorder_merges_distinct_metrics_but_never_sums_repeated_reports(self):
        store = Mock()
        recorder = InvocationNativeStats(
            store,
            **{
                k: v
                for k, v in observation().payload.items()
                if k not in {"schema_version", "metrics"}
            },
        )
        recorder.record({INPUT_TOKENS: 100})
        recorder.record({INPUT_TOKENS: 999, OUTPUT_TOKENS: 25})
        recorder.finish()
        recorder.record({OUTPUT_TOKENS: 1000})
        recorder.finish()
        store.record.assert_called_once_with(observation())

    def test_recording_failure_is_not_retried_or_propagated(self):
        store = Mock()
        store.record.side_effect = RuntimeError("uncertain commit")
        recorder = InvocationNativeStats(
            store,
            **{
                k: v
                for k, v in observation().payload.items()
                if k not in {"schema_version", "metrics"}
            },
        )
        recorder.record({INPUT_TOKENS: 1})
        recorder.finish()
        recorder.finish()
        store.record.assert_called_once()

    def test_persistence_deduplication_and_rebuild_across_repository_instances(self):
        self.repo.record(observation())
        self.repo.record(observation(metrics={INPUT_TOKENS: 999, OUTPUT_TOKENS: 999}))
        reopened = SQLiteNativeStatsRepository(self.path)
        before = token_usage_summary(reopened, days=30, today=self.today)
        self.assertEqual(
            (before.input_tokens, before.output_tokens, before.reported_calls), (100, 25, 1)
        )
        self.assertEqual(len(before.daily), 30)
        with closing(connect_existing_database(self.path)) as connection, connection:
            connection.execute("DELETE FROM native_stat_values")
            connection.execute("DELETE FROM native_stat_observations")
        reopened.rebuild()
        self.assertEqual(token_usage_summary(reopened, days=30, today=self.today), before)

    def test_daily_boundaries_and_missing_or_partial_reports(self):
        self.insert_event(observation("outside").payload, created_at="2026-09-14T23:59:59Z")
        self.insert_event(observation("first").payload, created_at="2026-09-15T00:00:00Z")
        self.insert_event(
            observation("last", provider="provider.other").payload,
            created_at="2026-09-21T23:59:59Z",
        )
        self.insert_event(observation("future").payload, created_at="2026-09-22T00:00:00Z")
        self.insert_event(observation("partial", metrics={INPUT_TOKENS: 7}).payload)
        for invocation in ["first", "last", "legacy", "partial"]:
            self.insert_event(
                {"invocation_id": invocation},
                kind=MODEL_INVOCATION_STARTED_EVENT_TYPE,
                source=MODEL_INVOCATION_EVENT_SOURCE,
            )
        self.repo.rebuild()
        summary = token_usage_summary(self.repo, days=7, today=date(2026, 9, 21))
        self.assertEqual((summary.start_date, summary.end_date), ("2026-09-15", "2026-09-21"))
        self.assertEqual(
            (summary.total_tokens, summary.reported_calls, summary.unreported_calls), (257, 3, 2)
        )
        self.assertEqual(summary.daily[0].total_tokens, 125)
        self.assertEqual(summary.daily[1].total_tokens, 0)
        self.assertEqual(summary.daily[-1].total_tokens, 132)

    def test_observed_zero_is_distinct_from_no_reporting(self):
        before = token_usage_summary(self.repo, days=7, today=self.today)
        self.repo.record(observation(metrics={INPUT_TOKENS: 0, OUTPUT_TOKENS: 0}))
        after = token_usage_summary(self.repo, days=7, today=self.today)
        self.assertEqual((before.total_tokens, after.total_tokens), (0, 0))
        self.assertEqual((before.reported_calls, after.reported_calls), (0, 1))

    def test_core_daily_summary_uses_only_the_repository_port(self):
        store = Mock()
        store.read_daily.return_value = (
            NativeStatsDay(date(2026, 9, 21), {INPUT_TOKENS: 8, OUTPUT_TOKENS: 2}, 1, 1),
        )
        summary = token_usage_summary(store, days=7, today=date(2026, 9, 21))
        self.assertEqual(len(summary.daily), 7)
        self.assertEqual(summary.daily[0].total_tokens, 0)
        self.assertEqual(summary.daily[-1].total_tokens, 10)
        self.assertEqual((summary.reported_calls, summary.unreported_calls), (1, 1))
        store.read_daily.assert_called_once()

    def test_source_guards_reject_forged_projection_values(self):
        self.repo.record(observation())
        with closing(connect_existing_database(self.path)) as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO native_stat_observations VALUES('missing', 'forged')"
                )
            event_id = connection.execute(
                "SELECT source_event_id FROM native_stat_observations"
            ).fetchone()[0]
            for statement in [
                "UPDATE native_stat_values SET value = 900",
                "UPDATE native_stat_observations SET invocation_id = 'forged'",
            ]:
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement)
            connection.execute("DELETE FROM native_stat_values")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO native_stat_values VALUES(?, ?, ?)", (event_id, INPUT_TOKENS, 900)
                )

    def test_membrane_records_even_when_translation_fails_and_revokes_callback(self):
        retained = []

        def handler(request, context):
            retained.append(context.record_native_stats)
            context.record_native_stats({INPUT_TOKENS: 10, OUTPUT_TOKENS: 5})
            raise ValueError("provider translation failed")

        request = CapabilityInvocationRequestEnvelope(
            "membrane",
            "model.infer",
            "local.cli",
            "caller.plugin",
            "model.infer",
            None,
            "provider.first",
            "provider.first.plugin",
            "model.infer",
            "high",
            {},
        )
        preparation = SimpleNamespace(
            app_home=self.home,
            command_name="model.infer",
            command_origin="local.cli",
            command_allowed=True,
            command_reason="allowed",
            caller_plugin_id="caller.plugin",
            capability_name="model.infer",
            requested_provider_id=None,
        )
        result = _invoke_provider_handler_membrane(
            preparation=preparation,
            request_envelope=request,
            handler_ref=ProviderHandlerReference(
                "provider.first", "provider.first.plugin", "model.infer", handler, True
            ),
            plugin_source_roots=(),
            vault=None,
        )
        self.assertEqual(result.invocation_state, "provider_failed")
        retained[0]({INPUT_TOKENS: 900})
        summary = token_usage_summary(self.repo, days=30, today=self.today)
        self.assertEqual((summary.total_tokens, summary.reported_calls), (15, 1))
        response = self.client().get(
            "/api/v1/model-token-usage", headers={"Authorization": "Bearer test"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total_tokens"], 15)

    def test_optional_recording_does_not_wait_for_sqlite_or_change_model_result(self):
        for capability in ("model.infer", "model.embed"):
            for transaction in (None, "BEGIN IMMEDIATE", "BEGIN EXCLUSIVE", "BEGIN"):
                with self.subTest(capability=capability, transaction=transaction):
                    invocation = str(uuid.uuid4())
                    calls = []
                    statements = []

                    def open_stats(*args, _statements=statements, **kwargs):
                        connection = connect_existing_database(*args, **kwargs)
                        connection.set_trace_callback(_statements.append)
                        return connection

                    def handler(request, context, _calls=calls):
                        _calls.append(request.invocation_id)
                        context.record_native_stats({INPUT_TOKENS: 19, OUTPUT_TOKENS: 0})
                        return {"output": "fixture result"}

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
                        app_home=self.home,
                        command_name=capability,
                        command_origin="local.cli",
                        command_allowed=True,
                        command_reason="allowed",
                        caller_plugin_id="caller.plugin",
                        capability_name=capability,
                        requested_provider_id=None,
                    )
                    with closing(connect_existing_database(self.path)) as contender:
                        if transaction is not None:
                            contender.execute(transaction)
                        if transaction == "BEGIN":
                            contender.execute("SELECT COUNT(*) FROM events").fetchone()
                        try:
                            started = monotonic()
                            with patch(
                                "branespace.data_layer.sqlite.substrate.statistics.repository."
                                "connect_existing_database",
                                side_effect=open_stats,
                            ) as opened:
                                result = _invoke_provider_handler_membrane(
                                    preparation=preparation,
                                    request_envelope=request,
                                    handler_ref=ProviderHandlerReference(
                                        "provider.first",
                                        "provider.first.plugin",
                                        capability,
                                        handler,
                                        True,
                                    ),
                                    plugin_source_roots=(),
                                    vault=None,
                                )
                            elapsed = monotonic() - started
                        finally:
                            contender.rollback()
                    self.assertLess(elapsed, 0.5)
                    opened.assert_called_once_with(self.path.resolve(), busy_timeout_ms=0)
                    if transaction == "BEGIN":
                        self.assertIn("COMMIT", statements)
                        self.assertIn("ROLLBACK", statements)
                    self.assertEqual(calls, [invocation])
                    self.assertEqual(result.invocation_state, "succeeded")
                    self.assertEqual(
                        dict(result.response_envelope.data), {"output": "fixture result"}
                    )
                    with closing(connect_existing_database(self.path)) as connection:
                        recorded = connection.execute(
                            "SELECT COUNT(*) FROM native_stat_observations WHERE invocation_id=?",
                            (invocation,),
                        ).fetchone()[0]
                        events = connection.execute(
                            "SELECT COUNT(*) FROM events WHERE event_type=? "
                            "AND json_extract(payload_json,'$.invocation_id')=?",
                            (NATIVE_STATS_EVENT_TYPE, invocation),
                        ).fetchone()[0]
                    self.assertEqual(recorded, 1 if transaction is None else 0)
                    self.assertEqual(events, recorded)

    def client(self, reader=None):
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=FakeAuthorityVerifier(),
                    model_token_usage_reader=reader or AppModelTokenUsageReader(app_home=self.home),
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

    def test_unavailable_database_does_not_become_an_empty_usage_chart(self):
        reader = Mock()
        reader.read_usage.side_effect = RuntimeError("PRIVATE_DATABASE_ERROR")
        response = self.client(reader).get(
            "/api/v1/model-token-usage", headers={"Authorization": "Bearer test"}
        )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("PRIVATE", response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
