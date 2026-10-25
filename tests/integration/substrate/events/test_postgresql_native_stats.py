"""Focused optional-statistics conformance against disposable native PostgreSQL."""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Barrier, Thread
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    MAX_STAT_VALUE,
    NATIVE_STATS_EVENT_SOURCE,
    NATIVE_STATS_EVENT_TYPE,
    OUTPUT_TOKENS,
    AgentRunStatsScope,
    NativeStatsObservation,
)
from branespace.kernel.domain.substrate.storage import (
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.substrate.events.native_stats import InvocationNativeStats
from branespace.kernel.services.substrate.events.token_usage import (
    agent_run_token_usage,
    token_usage_summary,
)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLNativeStatisticsTests(unittest.TestCase):
    def setUp(self):
        import psycopg

        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import (
            initialize_conversation_proof,
            inspect_core_identity,
        )
        from branespace.data_layer.postgresql.substrate.statistics import (
            PostgreSQLNativeStatsRepository,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace="native_stats_" + uuid4().hex,
            password=lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.open = open_connection
        self.uow = PostgreSQLUnitOfWork
        self.native_error = psycopg.Error
        self.repository = PostgreSQLNativeStatsRepository
        self.addCleanup(self.drop_namespace)
        store = initialize_conversation_proof(self.destination)
        with self.open(self.destination) as connection:
            self.identity = inspect_core_identity(connection, expected_store_id=store)
        self.repo = self.repository(self.destination, expected_identity=self.identity)
        self.today = datetime.now(UTC).date()
        self.scope = AgentRunStatsScope(str(uuid4()), str(uuid4()), str(uuid4()))

    def drop_namespace(self):
        from psycopg import sql

        # The exact independently generated namespace is this test's only SQL
        # custody. Never enumerate/drop other fixture schemas or the database.
        with self.open(self.destination, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.destination.namespace)
                )
            )
            self.assertIsNone(
                connection.execute(
                    "SELECT oid FROM pg_namespace WHERE nspname=%s", (self.destination.namespace,)
                ).fetchone()
            )

    def observation(self, invocation=None, *, metrics=None, provider="provider.model"):
        return NativeStatsObservation(
            invocation or str(uuid4()),
            "plugin.agent",
            "model.infer",
            provider,
            "plugin.model",
            metrics if metrics is not None else {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25},
        )

    def event(self, kind, source, payload, *, created_at=None):
        # Exact numeric-query fixture facts, rather than a fabricated complete
        # lifecycle. Real Engine/HTTP reporting composition is covered separately.
        with self.open(self.destination) as connection, self.uow(connection).transaction():
            return self.insert_event(connection, kind, source, payload, created_at=created_at)

    def insert_event(self, connection, kind, source, payload, *, created_at=None):
        event_id = str(uuid4())
        connection.execute(
            "INSERT INTO events (id,event_type,actor_id,source,payload_json,created_at) "
            "VALUES (%s,%s,%s,%s,%s,COALESCE(%s,to_char(clock_timestamp() AT TIME ZONE 'UTC', "
            '\'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"\')))',
            (event_id, kind, "plugin.agent", source, json.dumps(payload), created_at),
        )
        return event_id

    def call(
        self,
        *,
        metrics=None,
        scope=None,
        started=True,
        source="kernel.agent.runtime",
        kind="kernel.agent.move.model_inference.intent_recorded",
    ):
        scope = scope or self.scope
        child = str(uuid4())
        intent = {
            "agent_run_invocation_id": scope.invocation_id,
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
            self.repo.record(self.observation(child, metrics=metrics))
        return child, intent

    def test_summary_usage_counts_child_calls_once(self):
        self.call(metrics={INPUT_TOKENS: 100, OUTPUT_TOKENS: 25})
        _, intent = self.call(
            metrics={INPUT_TOKENS: 200, OUTPUT_TOKENS: 50},
            source="kernel.context",
            kind="kernel.context.summary.requested",
        )
        self.event("kernel.context.summary.requested", "kernel.context", intent)
        self.call(source="kernel.context", kind="kernel.context.summary.requested")
        usage = agent_run_token_usage(self.repo, (self.scope,))[self.scope.invocation_id]
        self.assertEqual(
            (usage.input_tokens, usage.output_tokens, usage.total_tokens), (300, 75, 375)
        )
        self.assertEqual(
            (usage.model_calls, usage.reported_calls, usage.unreported_calls), (3, 2, 1)
        )

    def summary(self, repo=None):
        return token_usage_summary(repo or self.repo, days=30, today=self.today)

    def test_record_deduplicates_and_rebuilds_after_reopen(self):
        observation = self.observation()
        self.repo.record(observation)
        self.repo.record(replace(observation, metrics={INPUT_TOKENS: 999}))
        reopened = self.repository(self.destination, expected_identity=self.identity)
        expected = self.summary(reopened)
        self.assertEqual((expected.input_tokens, expected.output_tokens), (100, 25))
        self.assertEqual(expected.reported_calls, 1)
        with self.open(self.destination) as connection, self.uow(connection).transaction():
            connection.execute("DELETE FROM native_stat_values")
            connection.execute("DELETE FROM native_stat_observations")
        reopened.rebuild()
        self.assertEqual(self.summary(reopened), expected)
        with self.open(self.destination) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) AS n FROM events WHERE event_type=%s",
                    (NATIVE_STATS_EVENT_TYPE,),
                ).fetchone()["n"],
                1,
            )

    def test_daily_utc_bounds_partial_zero_and_missing(self):
        for name, created_at, metrics in (
            ("outside", "2026-09-14T23:59:59Z", {INPUT_TOKENS: 999}),
            ("first", "2026-09-15T00:00:00Z", {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25}),
            ("last", "2026-09-21T23:59:59Z", {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25}),
            ("future", "2026-09-22T00:00:00Z", {INPUT_TOKENS: 999}),
            ("partial", "2026-09-21T10:00:00Z", {INPUT_TOKENS: 7}),
            ("zero", "2026-09-21T10:00:00Z", {INPUT_TOKENS: 0, OUTPUT_TOKENS: 0}),
        ):
            self.event(
                NATIVE_STATS_EVENT_TYPE,
                NATIVE_STATS_EVENT_SOURCE,
                self.observation(name, metrics=metrics).payload,
                created_at=created_at,
            )
        for child in ("first", "last", "partial", "zero", "missing"):
            self.event(
                "kernel.model.invocation.started",
                "kernel.model.invocation",
                {"invocation_id": child},
                created_at="2026-09-21T10:00:00Z",
            )
        self.repo.rebuild()
        summary = token_usage_summary(self.repo, days=7, today=date(2026, 9, 21))
        self.assertEqual((summary.total_tokens, summary.reported_calls), (257, 4))
        self.assertEqual(summary.unreported_calls, 2)
        self.assertEqual(summary.daily[0].total_tokens, 125)
        self.assertEqual(summary.daily[1].total_tokens, 0)

    def test_exact_runs_count_each_child_once_and_preserve_missing(self):
        child, intent = self.call(metrics={INPUT_TOKENS: 100, OUTPUT_TOKENS: 25})
        self.event(
            "kernel.agent.move.model_inference.intent_recorded", "kernel.agent.runtime", intent
        )
        self.repo.record(self.observation(child, metrics={INPUT_TOKENS: 999}))
        self.call(metrics={INPUT_TOKENS: 0, OUTPUT_TOKENS: 0})
        self.call(metrics={INPUT_TOKENS: 7})
        self.call()
        self.call(started=False, metrics={INPUT_TOKENS: 999})
        self.call(source="plugin.untrusted", metrics={INPUT_TOKENS: 999})
        foreign = replace(self.scope, run_id=str(uuid4()))
        self.call(scope=foreign, metrics={INPUT_TOKENS: 999})
        child, _ = self.call()
        self.repo.record(self.observation(child, metrics={INPUT_TOKENS: 999}, provider="foreign"))
        usage = agent_run_token_usage(self.repo, (self.scope,))[self.scope.invocation_id]
        self.assertEqual(
            (usage.input_tokens, usage.output_tokens, usage.total_tokens), (107, 25, 132)
        )
        self.assertEqual(
            (usage.model_calls, usage.reported_calls, usage.unreported_calls), (5, 3, 3)
        )

    def test_batch_zero_absent_and_overflow_stay_distinct(self):
        other = AgentRunStatsScope(str(uuid4()), str(uuid4()), str(uuid4()))
        self.call(metrics={INPUT_TOKENS: 0, OUTPUT_TOKENS: 0})
        self.call(scope=other)
        values = agent_run_token_usage(self.repo, (self.scope, other))
        self.assertEqual(values[self.scope.invocation_id].total_tokens, 0)
        self.assertIsNone(values[other.invocation_id].total_tokens)
        self.call(metrics={INPUT_TOKENS: MAX_STAT_VALUE})
        self.call(metrics={OUTPUT_TOKENS: 1})
        self.assertIsNone(agent_run_token_usage(self.repo, (self.scope,))[self.scope.invocation_id])
        with self.assertRaises(ValueError):
            self.repo.read_agent_runs((self.scope, self.scope))
        with self.assertRaises(ValueError):
            self.repo.read_agent_runs((self.scope,) * 101)

    def test_native_guards_reject_forged_projection_and_duplicate_event(self):
        observation = self.observation()
        self.repo.record(observation)
        with self.open(self.destination) as connection:
            event_id = connection.execute(
                "SELECT source_event_id FROM native_stat_observations"
            ).fetchone()["source_event_id"]
            for statement, parameters in (
                ("INSERT INTO native_stat_observations VALUES (%s,%s)", (str(uuid4()), "forged")),
                ("UPDATE native_stat_observations SET invocation_id='forged'", ()),
                ("UPDATE native_stat_values SET value=900", ()),
            ):
                with self.assertRaises(self.native_error), connection.transaction():
                    connection.execute(statement, parameters)
            with self.uow(connection).transaction():
                connection.execute("DELETE FROM native_stat_values")
                with self.assertRaises(self.native_error), connection.transaction():
                    connection.execute(
                        "INSERT INTO native_stat_values VALUES (%s,%s,%s)",
                        (event_id, INPUT_TOKENS, 900),
                    )
                with self.assertRaises(self.native_error), connection.transaction():
                    self.insert_event(
                        connection,
                        NATIVE_STATS_EVENT_TYPE,
                        NATIVE_STATS_EVENT_SOURCE,
                        observation.payload,
                    )

    def test_projection_failure_rolls_back_canonical_event(self):
        from branespace.data_layer.postgresql.substrate import statistics

        with (
            patch.object(statistics, "_project", side_effect=ValueError("fixture failure")),
            self.assertRaises(ValueError),
        ):
            self.repo.record(self.observation())
        self.assertEqual(self.summary().reported_calls, 0)
        with self.open(self.destination) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) AS n FROM events WHERE event_type=%s",
                    (NATIVE_STATS_EVENT_TYPE,),
                ).fetchone()["n"],
                0,
            )

    def test_independent_writers_keep_one_first_observation(self):
        barrier, errors = Barrier(2), []
        observation = self.observation()

        def record(value):
            try:
                barrier.wait(2)
                self.repo.record(replace(observation, metrics={INPUT_TOKENS: value}))
            except BaseException as error:
                errors.append(error)

        threads = [Thread(target=record, args=(value,)) for value in (10, 20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        summary = self.summary()
        self.assertEqual(summary.reported_calls, 1)
        self.assertIn(summary.input_tokens, (10, 20))

    def test_writer_contention_is_bounded_and_optional_recorder_never_retries(self):
        observation = self.observation()
        recorder = InvocationNativeStats(
            self.repo,
            **{
                key: value
                for key, value in observation.payload.items()
                if key not in {"schema_version", "metrics"}
            },
        )
        recorder.record(observation.metrics)
        with self.open(self.destination) as connection, self.uow(connection).transaction():
            started = monotonic()
            with patch.object(self.repo, "record", wraps=self.repo.record) as record:
                recorder.finish()
                recorder.finish()
            record.assert_called_once()
            self.assertLess(monotonic() - started, 1)
        self.assertEqual(self.summary().reported_calls, 0)

    def test_identity_pin_is_checked_on_every_operation(self):
        wrong = replace(self.identity, history_id=str(uuid4()))
        repo = self.repository(self.destination, expected_identity=wrong)
        for operation in (
            lambda: repo.record(self.observation()),
            lambda: self.summary(repo),
            lambda: repo.read_agent_runs((self.scope,)),
            repo.rebuild,
        ):
            with self.subTest(operation=operation), self.assertRaises(CoreStorageUnavailable):
                operation()

    def test_new_provider_revision_invalidates_previous_repository(self):
        from branespace.data_layer.postgresql.database.migrations import manifest_digest
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore

        previous = CoreStorageRevision(self.identity, 1, "a" * 64, self.identity.bootstrap_digest)
        repo = self.repository(
            self.destination, expected_identity=self.identity, expected_revision=previous
        )
        repo.record(self.observation())
        current = CoreStorageRevision(self.identity, 2, "b" * 64, "c" * 64)
        with self.open(self.destination) as connection:
            transactions = self.uow(connection)
            with transactions.transaction():
                PostgreSQLEventStore(connection, transactions).append(
                    event_type=CORE_PROVIDER_ADMITTED_EVENT,
                    source=CORE_STORE_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload={
                        **current.to_payload(),
                        "previous_binding_digest": previous.binding_digest,
                        "migration_digest": manifest_digest(),
                    },
                )
        for operation in (lambda: repo.record(self.observation()), lambda: self.summary(repo)):
            with self.assertRaises(CoreStorageUnavailable):
                operation()
        reopened = self.repository(
            self.destination, expected_identity=self.identity, expected_revision=current
        )
        self.assertEqual(self.summary(reopened).reported_calls, 1)

    def test_read_pin_and_aggregate_share_one_snapshot(self):
        original = self.repo._require_identity
        concurrent = self.repository(self.destination, expected_identity=self.identity)

        def require(connection):
            original(connection)
            concurrent.record(self.observation())

        with patch.object(self.repo, "_require_identity", side_effect=require):
            self.assertEqual(self.summary().reported_calls, 0)
        self.assertEqual(self.summary().reported_calls, 1)

    def test_incomplete_migration_receipt_denies_before_write(self):
        with self.open(self.destination) as connection, self.uow(connection).transaction():
            connection.execute(
                "DELETE FROM core_schema_migrations WHERE version = "
                "(SELECT MAX(version) FROM core_schema_migrations)"
            )
        with self.assertRaises(ConversationStorageError):
            self.repo.record(self.observation())

    def test_run_batch_uses_native_identity_indexes(self):
        self.call(metrics={INPUT_TOKENS: 10, OUTPUT_TOKENS: 2})
        other = AgentRunStatsScope(str(uuid4()), str(uuid4()), str(uuid4()))
        self.call(scope=other, metrics={INPUT_TOKENS: 20, OUTPUT_TOKENS: 4})
        with self.open(self.destination) as connection, self.uow(connection).transaction():
            connection.execute(
                "INSERT INTO events (id,event_type,source,payload_json) "
                "SELECT %s || n::text,'fixture.unrelated','fixture','{}' "
                "FROM generate_series(1,2000) n",
                (str(uuid4()),),
            )
            connection.execute("ANALYZE events")
        original_read, queries = self.repo._read, []

        @contextmanager
        def capture():
            with original_read() as connection:

                def execute(query, parameters):
                    queries.append((query, parameters))
                    return connection.execute(query, parameters)

                yield SimpleNamespace(execute=execute)

        with patch.object(self.repo, "_read", capture):
            usage = agent_run_token_usage(self.repo, (self.scope, other))
        self.assertEqual(
            [usage[item.invocation_id].total_tokens for item in (self.scope, other)], [12, 24]
        )
        self.assertEqual(len(queries), 1)
        query, parameters = queries[0]
        with self.open(self.destination) as connection:
            plan = json.dumps(
                connection.execute("EXPLAIN (FORMAT JSON) " + query, parameters).fetchone()[
                    "QUERY PLAN"
                ]
            )
        self.assertIn("events_native_stat_run_intent", plan)
        self.assertIn("events_native_stat_model_started", plan)

    def test_actual_membrane_reports_to_authenticated_overview_on_postgresql(self):
        from fastapi.testclient import TestClient

        from branespace.app.server.features.models.composition import AppModelTokenUsageReader
        from branespace.app.services.extensions.runtime import ProviderHandlerReference
        from branespace.app.services.governance.capabilities.invocations.queries import (
            _invoke_provider_handler_membrane,
        )
        from branespace.kernel.domain.capabilities.capability_invocations import (
            CapabilityInvocationRequestEnvelope,
        )
        from branespace.kernel.domain.substrate.status import KernelStatus
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from branespace.surfaces.http.application.services import HttpServices
        from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

        with tempfile.TemporaryDirectory() as directory:
            home, callbacks, calls = Path(directory), [], []
            for fail in (False, True):

                def handler(request, context, *, should_fail=fail):
                    calls.append(request.invocation_id)
                    callbacks.append(context.record_native_stats)
                    context.record_native_stats({INPUT_TOKENS: 10, OUTPUT_TOKENS: 5})
                    context.record_native_stats({INPUT_TOKENS: 900})
                    if should_fail:
                        raise ValueError("fixture translation failure")
                    return {"output": "fixture result"}

                request = CapabilityInvocationRequestEnvelope(
                    str(uuid4()),
                    "model.infer",
                    "local.cli",
                    "caller.plugin",
                    "model.infer",
                    None,
                    "provider.model",
                    "plugin.model",
                    "model.infer",
                    "high",
                    {},
                )
                result = _invoke_provider_handler_membrane(
                    preparation=SimpleNamespace(
                        app_home=home,
                        command_name="model.infer",
                        command_origin="local.cli",
                        command_allowed=True,
                        command_reason="allowed",
                        caller_plugin_id="caller.plugin",
                        capability_name="model.infer",
                        requested_provider_id=None,
                    ),
                    request_envelope=request,
                    handler_ref=ProviderHandlerReference(
                        "provider.model", "plugin.model", "model.infer", handler, True
                    ),
                    plugin_source_roots=(),
                    vault=None,
                    native_stats_repository=self.repo,
                )
                self.assertEqual(
                    result.invocation_state, "provider_failed" if fail else "succeeded"
                )
                callbacks[-1]({INPUT_TOKENS: 999})
            self.assertEqual(len(calls), 2)
            app = create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=FakeAuthorityVerifier(),
                    model_token_usage_reader=AppModelTokenUsageReader(repository=self.repo),
                )
            )
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/v1/model-token-usage").status_code, 401)
                response = client.get(
                    "/api/v1/model-token-usage", headers={"Authorization": "Bearer test"}
                )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.json()["total_tokens"], 30)
            self.assertEqual(response.json()["reported_calls"], 2)
            self.assertEqual(list(home.rglob("*.sqlite3")), [])
