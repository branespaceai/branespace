from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.core import AgentRunInvocationResult, inspect_agent_run
from branespace.app.services.agents.runs.core.lifecycle import AgentRunInitializationResult
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
)
from branespace.app.services.governance.local_access.http_agent_runs import (
    invoke_agent_run_from_local_http,
)
from branespace.app.services.governance.local_access.http_agent_runs.commands import (
    result_from_invocation,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import read_jobs
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactProviderResult,
    AgentRunArtifactResponse,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    grant_model_authority,
    initialized_home,
    install_enable_activate_plugin,
    write_fixture_plugins,
)
from tests.support.substrate.home import sqlite_storage_provider

NOW = datetime(2026, 7, 14, 10, 0, 0, tzinfo=UTC)
PRIVATE_GOAL = "PRIVATE_HTTP_AGENT_GOAL"
PRIVATE_OUTPUT = "leaf model output"


def fixed_clock() -> datetime:
    return NOW


class LocalHttpAgentRunTests(unittest.TestCase):
    def test_receipt_or_lifecycle_cleanup_failure_stops_before_model_effect(self):
        for target in (1, 2):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                source_root = root / "plugins"
                write_fixture_plugins(source_root, behavior="success")
                app_home = initialized_home(root)
                activate_direct_plugins(app_home, source_root)
                grant_model_authority(app_home, source_root)

                class CleanupFailure:
                    def __init__(self, wrapped, target):
                        self.wrapped, self.target, self.writes = wrapped, target, 0

                    def __getattr__(self, name):
                        return getattr(self.wrapped, name)

                    def session(self, *, readonly=False):
                        return self._visit(self.wrapped.session(readonly=readonly), readonly)

                    def phase_session(self, *, readonly=False, **options):
                        return self._visit(
                            self.wrapped.phase_session(readonly=readonly, **options), readonly
                        )

                    @contextmanager
                    def _visit(self, boundary, readonly):
                        with boundary as session:
                            yield session
                        if not readonly:
                            self.writes += 1
                            if self.writes == self.target:
                                raise ConversationStorageError("controlled cleanup failure")

                provider = CleanupFailure(
                    select_core_storage(app_home).conversation_storage(), target
                )
                result = invoke_fixture(
                    app_home, source_root, goal=PRIVATE_GOAL, storage_provider=provider
                )
                self.assertEqual(result.result_state, "outcome_unknown", result)
                self.assertEqual(provider.writes, target)
                self.assertIsNone(result.child_model_invocation_id)
                self.assertIsNone(result.response_payload)
                rows = command_idempotency_rows(app_home)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["state"], "in_progress")
                self.assertEqual(len(read_jobs(database_path(app_home), limit=20)), target - 1)

    def test_unknown_reservation_does_not_start_or_retry_an_agent_run(self):
        for outcome in ("commit", "rollback"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                source_root = root / "plugins"
                write_fixture_plugins(source_root, behavior="success")
                app_home = initialized_home(root)
                activate_direct_plugins(app_home, source_root)
                grant_model_authority(app_home, source_root)
                attempts = []

                original = SQLiteUnitOfWork.transaction

                @contextmanager
                def unknown_acknowledgement(
                    owner, *args, attempts=attempts, outcome=outcome, original=original, **kwargs
                ):
                    attempts.append(outcome)
                    try:
                        with original(owner, *args, **kwargs) as scope:
                            yield scope
                            if outcome == "rollback":
                                raise ValueError("controlled rollback")
                    except ValueError:
                        raise TransactionRollbackOutcomeUnknownError("ack lost") from None
                    raise TransactionCommitOutcomeUnknownError("ack lost")

                with patch.object(SQLiteUnitOfWork, "transaction", unknown_acknowledgement):
                    result = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)
                self.assertEqual(result.result_state, "outcome_unknown", result)
                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertIsNone(result.response_payload)
                self.assertIsNotNone(result.agent_run_invocation_id)
                self.assertEqual(attempts, [outcome])
                self.assertEqual(read_jobs(database_path(app_home), limit=20), ())
                rows = command_idempotency_rows(app_home)
                self.assertEqual(len(rows), 1 if outcome == "commit" else 0)
                if outcome == "commit":
                    self.assertEqual(rows[0]["state"], "in_progress")
                    duplicate = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)
                    self.assertEqual(duplicate.result_state, "duplicate_in_progress")

    def test_falsey_selected_provider_is_retained_through_real_callback_and_finalization(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)
            delegate = select_core_storage(app_home).conversation_storage()

            class FalseyProvider:
                def __bool__(self):
                    return False

                def __getattr__(self, name):
                    return getattr(delegate, name)

            with patch(
                "branespace.app.runtime.storage.selection.select_core_storage",
                side_effect=AssertionError("pinned provider must not be reselected"),
            ):
                result = invoke_fixture(
                    app_home, source_root, goal=PRIVATE_GOAL, storage_provider=FalseyProvider()
                )
            self.assertEqual(result.result_state, "completed", result)
            self.assertEqual(result.idempotency_record_state, "completed")
            self.assertEqual(result.response_payload["output"][0]["text"], PRIVATE_OUTPUT)
            self.assertEqual(len(read_jobs(database_path(app_home), limit=20)), 1)

    def test_completed_artifact_response_reaches_the_first_local_http_caller(self) -> None:
        response = AgentRunArtifactResponse.from_result(
            job_id="00000000-0000-4000-8000-000000000001",
            run_id="00000000-0000-4000-8000-000000000002",
            move_id="00000000-0000-4000-8000-000000000003",
            provider_result=AgentRunArtifactProviderResult.from_payload(
                {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "Created the PDF."}],
                    "artifacts": [
                        {
                            "display_name": "john-von-neumann.pdf",
                            "media_type": "application/pdf",
                            "content_base64": "JVBERi0xLjQKJSVFT0YK",
                        }
                    ],
                }
            ),
        )
        invocation = AgentRunInvocationResult(
            app_home=None,
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            command_allowed=True,
            command_reason="allowed",
            initiator_kind="local_operator",
            initiator_id="local.node.operator",
            caller_plugin_id=None,
            requested_agent_provider_id=AGENT_PROVIDER_ID,
            requested_model_provider_id=MODEL_PROVIDER_ID,
            selected_model_id=MODEL_ID,
            invocation_state="succeeded",
            invocation_reason="agent run completed.",
            response_envelope=response,
        )

        first = result_from_invocation(invocation)
        duplicate = result_from_invocation(invocation, include_response=False)

        self.assertEqual(first.response_payload, response.payload)
        self.assertIsNone(duplicate.response_payload)

    def test_admitted_run_completes_once_and_duplicate_does_not_replay_output(self) -> None:
        from branespace.data_layer.common.agent_custody.terminal.validation import (
            read_model_run_admission,
        )
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from tests.support.agents.performance.budgets import statement_executions
        from tests.support.agents.performance.timer import StageTimer

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)

            timer = StageTimer(capture_statement_callsites=True)
            timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
            timer.watch(read_model_run_admission, kind="stage", label="model_run_admission")
            with timer:
                first = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)
            self.assertEqual(statement_executions(timer.snapshot(), stage="model_run_admission"), 1)
            duplicate = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)

            self.assertEqual(first.result_state, "completed", first)
            self.assertEqual(first.invocation_state, "succeeded")
            self.assertEqual(first.idempotency_state, "reserved")
            self.assertEqual(first.idempotency_record_state, "completed")
            self.assertIsNotNone(first.response_payload)
            assert first.response_payload is not None
            self.assertEqual(first.response_payload["output"][0]["text"], PRIVATE_OUTPUT)
            self.assertEqual(duplicate.result_state, "duplicate_completed")
            self.assertEqual(duplicate.agent_run_invocation_id, first.agent_run_invocation_id)
            self.assertIsNone(duplicate.response_payload)
            self.assertIsNone(duplicate.invocation_state)
            self.assertEqual(len(read_jobs(database_path(app_home), limit=20)), 1)
            assert first.job_id is not None
            inspection = inspect_agent_run(
                home=app_home,
                storage_provider=sqlite_storage_provider(app_home),
                job_id=first.job_id,
            )
            self.assertEqual(inspection.inspection_state, "completed", inspection)

            rows = command_idempotency_rows(app_home)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], "completed")
            self.assertEqual(rows[0]["invocation_id"], first.agent_run_invocation_id)

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        intent = next(
            event
            for event in events
            if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        )
        model_started = next(
            event for event in events if event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
        )
        outer_trace = next(event for event in events if event.id == first.trace_event_id)
        self.assertEqual(intent.payload["initiator"]["command_origin"], "local.http")
        self.assertEqual(model_started.payload["command_origin"], "local.http")
        self.assertEqual(outer_trace.payload["command_origin"], "local.http")
        self.assertEqual(outer_trace.payload["schema_version"], 2)
        durable = repr((rows, tuple(event.payload for event in events)))
        self.assertNotIn(PRIVATE_GOAL, durable)
        self.assertNotIn(PRIVATE_OUTPUT, durable)

    def test_missing_exact_model_grant_denies_before_idempotency_or_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)

            with patch(
                "branespace.app.services.governance.local_access.http_agent_runs.commands.reserve_command_idempotency"
            ) as reserve:
                result = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)

            self.assertEqual(result.result_state, "admission_denied")
            self.assertIsNone(result.idempotency_state)
            self.assertIsNone(result.agent_run_invocation_id)
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())
            self.assertEqual(command_idempotency_rows(app_home), ())
            reserve.assert_not_called()

    def test_same_key_with_changed_goal_conflicts_without_second_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)

            first = invoke_fixture(app_home, source_root, goal="first goal")
            conflict = invoke_fixture(app_home, source_root, goal="different goal")

            self.assertEqual(first.result_state, "completed")
            self.assertEqual(conflict.result_state, "idempotency_conflict")
            self.assertEqual(conflict.idempotency_state, "conflict")
            self.assertIsNone(conflict.response_payload)
            self.assertEqual(len(read_jobs(database_path(app_home), limit=20)), 1)

    def test_failed_run_closes_idempotency_without_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="raise")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)

            result = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)

            self.assertEqual(result.result_state, "failed")
            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "agent_provider_failed")
            self.assertEqual(result.idempotency_record_state, "failed")
            self.assertEqual(result.idempotency_failure_category, "agent_run")
            self.assertEqual(result.idempotency_failure_reason, "failed")
            self.assertIsNone(result.response_payload)

    def test_unexpected_host_failure_is_sanitized_and_suppresses_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)

            with patch(
                "branespace.app.services.governance.local_access.http_agent_runs.commands."
                "_invoke_agent_run_from_local_http_with_id",
                side_effect=RuntimeError("PRIVATE_HOST_FAILURE_DETAIL"),
            ):
                result = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)
            duplicate = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)

            self.assertEqual(result.result_state, "outcome_unknown")
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertNotIn("PRIVATE_HOST_FAILURE_DETAIL", repr(result))
            self.assertEqual(result.idempotency_record_state, "in_progress")
            self.assertIsNone(result.idempotency_failure_reason)
            self.assertEqual(duplicate.result_state, "duplicate_in_progress")
            self.assertIsNone(duplicate.response_payload)
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())

    def test_returned_outcome_unknown_remains_in_progress_and_suppresses_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)

            with patch(
                "branespace.app.services.agents.runs.core.commands.initialize_agent_run_lifecycle",
                return_value=AgentRunInitializationResult(
                    state="outcome_unknown",
                    reason="bounded unknown",
                    lifecycle=None,
                ),
            ):
                result = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)
            duplicate = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)

            self.assertEqual(result.result_state, "outcome_unknown")
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(result.idempotency_record_state, "in_progress")
            self.assertEqual(duplicate.result_state, "duplicate_in_progress")
            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")

    def test_stale_completion_is_reported_as_outcome_unknown_without_response_replay(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)

            with patch(
                "branespace.app.services.governance.local_access.http_agent_runs.commands."
                "complete_command_idempotency",
                side_effect=CommandIdempotencyCommandError("stale reservation"),
            ):
                result = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)
            duplicate = invoke_fixture(app_home, source_root, goal=PRIVATE_GOAL)

            self.assertEqual(result.result_state, "outcome_unknown")
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertIsNone(result.response_payload)
            self.assertEqual(duplicate.result_state, "duplicate_in_progress")
            self.assertIsNone(duplicate.response_payload)
            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")


def activate_direct_plugins(app_home: Path, source_root: Path) -> None:
    for plugin_id in (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID):
        install_enable_activate_plugin(app_home, plugin_id, source_root)


def invoke_fixture(
    app_home: Path,
    source_root: Path,
    *,
    goal: str,
    storage_provider=None,
):
    return invoke_agent_run_from_local_http(
        home=app_home,
        authority_scope=f"app_home:{app_home}",
        idempotency_key="agent-request-1",
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": goal}],
            "metadata": {},
        },
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
        plugin_source_roots=(source_root,),
        clock=fixed_clock,
        storage_provider=storage_provider,
    )


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT state, invocation_id, trace_event_id, failure_category, failure_reason
            FROM command_idempotency
            ORDER BY idempotency_key
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


if __name__ == "__main__":
    unittest.main()
