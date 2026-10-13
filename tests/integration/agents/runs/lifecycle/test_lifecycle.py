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
