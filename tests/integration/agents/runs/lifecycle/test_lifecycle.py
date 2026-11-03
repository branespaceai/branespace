from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.runs.core.lifecycle import (
    _initialize_agent_run_lifecycle_with_payloads,
    initialize_agent_run_lifecycle,
    transition_agent_run_lifecycle_in_current_transaction,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    parse_agent_run_job_metadata_payload,
    parse_agent_run_move_metadata_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_MOVE_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JobState,
    MoveState,
    RunState,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.substrate.home import initialized_home

BINDING_DIGEST = "sha256:" + ("1" * 64)
AGENT_SCOPE_DIGEST = "sha256:" + ("2" * 64)
MODEL_SCOPE_DIGEST = "sha256:" + ("3" * 64)


class AgentRunLifecycleTests(unittest.TestCase):
    def test_invalid_metadata_returns_unavailable_without_persisting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as baseline_connection:
                baseline = SQLiteEventStore(baseline_connection).list_events()

            invalid_public = initialize_agent_run_lifecycle(
                app_home=app_home,
                agent_run_invocation_id="agent-invocation-1",
                caller_plugin_id="ai.example.caller",
                agent_provider_id="ai.example.agent.default",
                agent_provider_plugin_id="ai.example.agent",
                model_provider_id="ai.example.model.default",
                model_provider_plugin_id="ai.example.model",
                selected_model_id="",
                binding_digest=BINDING_DIGEST,
                agent_authority_scope_digest=AGENT_SCOPE_DIGEST,
                model_authority_scope_digest=MODEL_SCOPE_DIGEST,
            )
            invalid_internal = _initialize_agent_run_lifecycle_with_payloads(
                app_home=app_home,
                job_payload={"arbitrary": "payload"},
                move_payload={"arbitrary": "payload"},
            )

            self.assertEqual(invalid_public.state, "unavailable")
            self.assertEqual(invalid_internal.state, "unavailable")
            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), baseline)

    def test_initialization_commits_exact_six_fact_running_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as baseline_connection:
                baseline = SQLiteEventStore(baseline_connection).list_events()

            result = initialize_agent_run_lifecycle(
                app_home=app_home,
                agent_run_invocation_id="agent-invocation-1",
                caller_plugin_id="ai.example.caller",
                agent_provider_id="ai.example.agent.default",
                agent_provider_plugin_id="ai.example.agent",
                model_provider_id="ai.example.model.default",
                model_provider_plugin_id="ai.example.model",
                selected_model_id="example-model-1",
                binding_digest=BINDING_DIGEST,
                agent_authority_scope_digest=AGENT_SCOPE_DIGEST,
                model_authority_scope_digest=MODEL_SCOPE_DIGEST,
            )

            self.assertEqual(result.state, "initialized")
            assert result.lifecycle is not None
            with closing(connect_database(database_path(app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                job = runtime.get_job(result.lifecycle.job_id)
                run = runtime.get_run(result.lifecycle.run_id)
                move = runtime.get_move(result.lifecycle.move_id)
                events = SQLiteEventStore(connection).list_events()[len(baseline) :]

        assert job is not None
        assert run is not None
        assert move is not None
        self.assertEqual(job.job_type, AGENT_RUN_JOB_TYPE)
        self.assertIs(job.state, JobState.RUNNING)
        self.assertEqual(run.job_id, job.id)
        self.assertIs(run.state, RunState.RUNNING)
        self.assertEqual(move.run_id, run.id)
        self.assertEqual(move.sequence, 1)
        self.assertEqual(move.move_type, AGENT_RUN_MOVE_TYPE)
        self.assertIs(move.state, MoveState.RUNNING)
        parse_agent_run_job_metadata_payload(job.payload)
        parse_agent_run_move_metadata_payload(move.payload)
        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.job.created",
                "kernel.job.state_changed",
                "kernel.run.created",
                "kernel.run.state_changed",
                "kernel.move.created",
                "kernel.move.state_changed",
            ],
        )
        self.assertEqual(
            [event.actor_id for event in events],
            [
                "ai.example.caller",
                "ai.example.caller",
                "ai.example.agent",
                "ai.example.agent",
                "ai.example.agent",
                "ai.example.agent",
            ],
        )
        durable_text = repr((job.payload, move.payload, tuple(event.payload for event in events)))
        for forbidden in ("goal", "prompt", "input", "output", "secret"):
            self.assertNotIn(forbidden, durable_text)

    def test_terminal_suffix_transitions_move_run_job_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            initialized = initialize_agent_run_lifecycle(
                app_home=app_home,
                agent_run_invocation_id="agent-invocation-1",
                caller_plugin_id="ai.example.caller",
                agent_provider_id="ai.example.agent.default",
                agent_provider_plugin_id="ai.example.agent",
                model_provider_id="ai.example.model.default",
                model_provider_plugin_id="ai.example.model",
                selected_model_id="example-model-1",
                binding_digest=BINDING_DIGEST,
                agent_authority_scope_digest=AGENT_SCOPE_DIGEST,
                model_authority_scope_digest=MODEL_SCOPE_DIGEST,
            )
            assert initialized.lifecycle is not None

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                service = RuntimeService(
                    runtime=SQLiteRuntimeStore(connection),
                    events=events,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    move, run, job = transition_agent_run_lifecycle_in_current_transaction(
                        service=service,
                        scope=scope,
                        lifecycle=initialized.lifecycle,
                        terminal_state="completed",
                        caller_plugin_id="ai.example.caller",
                        agent_provider_plugin_id="ai.example.agent",
                    )
                terminal_events = events.list_events()[-3:]

        self.assertIs(move.state, MoveState.COMPLETED)
        self.assertIs(run.state, RunState.COMPLETED)
        self.assertIs(job.state, JobState.COMPLETED)
        self.assertEqual(
            [event.event_type for event in terminal_events],
            [
                "kernel.move.state_changed",
                "kernel.run.state_changed",
                "kernel.job.state_changed",
            ],
        )
        self.assertEqual(
            [event.actor_id for event in terminal_events],
            ["ai.example.agent", "ai.example.agent", "ai.example.caller"],
        )


if __name__ == "__main__":
    unittest.main()


class AgentInvocationStorageOwnershipTests(unittest.TestCase):
    def test_owned_runtime_closes_after_durable_terminal_and_preserves_late_close_failure(self):
        from unittest.mock import patch

        from branespace.app.services.agents.runs.core import invocation
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
        from branespace.app.services.extensions.runtime.loading import lifetime
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from tests.support.plugins import lifecycle as fixture

        for close_fails in (False, True):
            with self.subTest(close_fails=close_fails), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                source = root / "plugins"
                fixture.write_fixture_plugins(source, behavior="success")
                home = fixture.initialized_home(root)
                fixture.activate_fixture_plugins(home, source)
                fixture.grant_fixture_authority(home, source)
                loaded, closed = [], []
                original_load = invocation.load_plugin_runtime_providers
                original_close = PluginRuntimeLoadingResult.close

                def load(original_load=original_load, loaded=loaded, **inputs):
                    runtime = original_load(**inputs)
                    loaded.append(runtime)
                    return runtime

                def close(
                    runtime, loaded=loaded, home=home, closed=closed,
                    original_close=original_close, close_fails=close_fails,
                ):
                    if any(runtime is current for current in loaded):
                        with closing(connect_database(database_path(home))) as connection:
                            types = [event.event_type for event in SQLiteEventStore(connection).list_events()]
                        self.assertIn("kernel.capability.invocation.traced", types)
                        closed.append(runtime)
                    original_close(runtime)
                    if close_fails and any(runtime is current for current in loaded):
                        raise RuntimeError("synthetic late runtime closure failure")

                with (
                    patch.object(invocation, "load_plugin_runtime_providers", side_effect=load),
                    patch.object(PluginRuntimeLoadingResult, "close", new=close),
                    patch.object(lifetime, "report_storage_cleanup_failure") as warning,
                ):
                    result = fixture.invoke_fixture(home, source)
                self.assertEqual(result.invocation_state, "succeeded", result)
                self.assertEqual(len(loaded), 1)
                self.assertEqual(closed, loaded)
                self.assertEqual(warning.call_count, int(close_fails))
                with (
                    self.assertRaises((ConversationStorageError, RuntimeError)),
                    loaded[0]._publication_metadata.storage_provider.session(),
                ):
                    pass

    def test_injected_runtime_survives_the_whole_command(self):
        from unittest.mock import patch

        from branespace.app.services.agents.runs.core.commands import invoke_agent_run
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadingResult,
            load_plugin_runtime_providers,
        )
        from tests.support.plugins import lifecycle as fixture

        with tempfile.TemporaryDirectory() as tmpdir:
            root, source = Path(tmpdir), Path(tmpdir) / "plugins"
            fixture.write_fixture_plugins(source, behavior="success")
            home = fixture.initialized_home(root)
            fixture.activate_fixture_plugins(home, source)
            fixture.grant_fixture_authority(home, source)
            with load_plugin_runtime_providers(home=home, plugin_source_roots=(source,)) as runtime:
                original_close = PluginRuntimeLoadingResult.close
                closed = []

                def close(current):
                    closed.append(current)
                    original_close(current)

                with patch.object(PluginRuntimeLoadingResult, "close", new=close):
                    result = invoke_agent_run(
                        home=home, caller_plugin_id=fixture.CALLER_PLUGIN_ID,
                        request_payload={"schema_version": 1, "goal": [{"type": "text", "text": "fixture"}]},
                        agent_provider_id=fixture.AGENT_PROVIDER_ID,
                        model_provider_id=fixture.MODEL_PROVIDER_ID, model_id=fixture.MODEL_ID,
                        command_origin=fixture.LOCAL_CLI_COMMAND_ORIGIN,
                        plugin_source_roots=(source,), runtime_loading_result=runtime,
                    )
                self.assertEqual(result.invocation_state, "succeeded", result)
                self.assertFalse(any(current is runtime for current in closed))
                with runtime._publication_metadata.storage_provider.session(readonly=True) as session:
                    self.assertTrue(session.events.list_events())
