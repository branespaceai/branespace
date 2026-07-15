from __future__ import annotations

import json
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs import (
    AgentRunHandlerMissingError,
    grant_agent_run_authority,
    invoke_agent_run,
    invoke_agent_run_from_local_operator,
    prepare_agent_run_binding,
    revoke_agent_run_authority,
)
from branespace.app.services.agent_runs import commands as agent_run_commands
from branespace.app.services.agent_runs import model_child as agent_run_model_child
from branespace.app.services.model_inference import grant_model_inference_authority
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.runtime.store import (
    read_jobs,
    read_moves_for_run,
    read_runs_for_job,
)
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    AgentRunResponse,
)
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.runtime import JOB_CREATED_EVENT_TYPE
from tests.test_capability_admission_inspection import install_enable_activate_plugin

CALLER_PLUGIN_ID = "ai.example.agent_run_caller"
AGENT_PLUGIN_ID = "ai.example.agent_strategy"
AGENT_PROVIDER_ID = "ai.example.agent_strategy.default"
MODEL_PLUGIN_ID = "ai.example.leaf_model"
MODEL_PROVIDER_ID = "ai.example.leaf_model.default"
MODEL_ID = "example-model-1"


class AgentRunInvocationTests(unittest.TestCase):
    def test_real_runtime_success_commits_exact_lifecycle_and_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            result = invoke_agent_run(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "transient goal"}],
                    "metadata": {},
                },
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(source_root,),
            )
            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertIsInstance(result.response_envelope, AgentRunResponse)
            assert isinstance(result.response_envelope, AgentRunResponse)
            self.assertEqual(
                result.response_envelope.text_outputs,
                ("leaf model output",),
            )
            self.assertIsNotNone(result.agent_run_invocation_id)
            self.assertIsNotNone(result.child_model_invocation_id)
            self.assertIsNotNone(result.trace_event_id)
            assert result.job_id is not None
            assert result.run_id is not None
            assert result.move_id is not None

            jobs = read_jobs(database_path(app_home), limit=20)
            runs = read_runs_for_job(
                database_path(app_home),
                job_id=result.job_id,
                limit=20,
            )
            moves = read_moves_for_run(
                database_path(app_home),
                run_id=result.run_id,
                limit=20,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="move",
                    target_id=result.move_id,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=10,
                )

        job = next(job for job in jobs if job.id == result.job_id)
        self.assertEqual(job.state.value, "completed")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].state.value, "completed")
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0].state.value, "completed")
        self.assertEqual(len(relations), 1)
        self.assertEqual(len(relations[0].participants), 5)
        self.assertEqual(
            [participant.role for participant in relations[0].participants],
            [
                "move",
                "model_inference_intent_event",
                "model_invocation_started_event",
                "model_invocation_terminal_event",
                "model_inference_trace_event",
            ],
        )
        event_types = [event.event_type for event in events]
        self.assertEqual(event_types.count(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE), 1)
        self.assertEqual(event_types.count(MODEL_INVOCATION_STARTED_EVENT_TYPE), 1)
        self.assertEqual(event_types.count(MODEL_INVOCATION_COMPLETED_EVENT_TYPE), 1)
        self.assertEqual(event_types.count(AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE), 0)
        self.assertLess(
            event_types.index(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE),
            event_types.index(MODEL_INVOCATION_STARTED_EVENT_TYPE),
        )
        self.assertLess(
            event_types.index(MODEL_INVOCATION_STARTED_EVENT_TYPE),
            event_types.index(MODEL_INVOCATION_COMPLETED_EVENT_TYPE),
        )
        durable_text = repr(
            (
                job.payload,
                moves[0].payload,
                tuple(event.payload for event in events),
                relations,
            )
        )
        self.assertNotIn("transient goal", durable_text)
        self.assertNotIn("leaf model output", durable_text)

    def test_direct_local_operator_needs_no_caller_plugin_or_outer_agent_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            for plugin_id in (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID):
                install_enable_activate_plugin(app_home, plugin_id, source_root)
            grant_model_authority(app_home, source_root)

            result = invoke_agent_run_from_local_operator(
                home=app_home,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "transient direct goal"}],
                    "metadata": {},
                },
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(source_root,),
            )

            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertEqual(result.initiator_kind, "local_operator")
            self.assertEqual(result.initiator_id, AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID)
            self.assertIsNone(result.caller_plugin_id)
            assert result.job_id is not None
            job = next(
                job
                for job in read_jobs(database_path(app_home), limit=20)
                if job.id == result.job_id
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(job.payload["schema_id"], "agent.run.job_metadata.v2")
        self.assertNotIn("caller_plugin_id", job.payload)
        self.assertEqual(job.payload["initiator"]["kind"], "local_operator")
        self.assertEqual(
            job.payload["initiator"]["actor_id"],
            AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
        )
        intent = next(
            event
            for event in events
            if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        )
        outer = next(event for event in events if event.id == result.trace_event_id)
        self.assertEqual(intent.payload["schema_id"], "agent.run.model_inference_intent.v2")
        self.assertEqual(intent.payload["initiator"], job.payload["initiator"])
        self.assertEqual(outer.payload["schema_version"], 2)
        self.assertEqual(outer.payload["initiator"], job.payload["initiator"])
        self.assertNotIn("caller_plugin_id", outer.payload)
        self.assertNotIn(
            "transient direct goal", repr((job.payload, intent.payload, outer.payload))
        )

    def test_direct_local_operator_still_requires_agent_provider_model_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            for plugin_id in (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID):
                install_enable_activate_plugin(app_home, plugin_id, source_root)

            result = invoke_agent_run_from_local_operator(
                home=app_home,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "not persisted"}],
                },
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(source_root,),
            )

            self.assertEqual(result.invocation_state, "admission_denied")
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())

    def test_public_direct_operator_service_does_not_admit_http_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = invoke_agent_run_from_local_operator(
                home=Path(tmpdir) / ".branespace",
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "must not be evaluated"}],
                    "metadata": {},
                },
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertIsNone(result.app_home)

    def test_failed_caller_runtime_blocks_before_lifecycle_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            (source_root / "caller" / "agent_run_caller_runtime.py").write_text(
                "raise RuntimeError('private caller import failure')\n",
                encoding="utf-8",
            )

            result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(result.invocation_reason, "agent run binding is unavailable.")
            self.assertIsNone(result.job_id)
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())
            self.assertNotIn("private caller import failure", repr(result))

    def test_missing_either_exact_grant_creates_no_lifecycle(self) -> None:
        for missing in ("agent", "model"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                source_root = root / "plugins"
                write_fixture_plugins(source_root, behavior="success")
                app_home = initialized_home(root)
                activate_fixture_plugins(app_home, source_root)
                if missing != "model":
                    grant_model_authority(app_home, source_root)
                if missing != "agent":
                    grant_composed_agent_authority(app_home, source_root)

                result = invoke_agent_run(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    request_payload={
                        "schema_version": 1,
                        "goal": [{"type": "text", "text": "not persisted"}],
                    },
                    agent_provider_id=AGENT_PROVIDER_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    model_id=MODEL_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(source_root,),
                )

                self.assertEqual(result.invocation_state, "admission_denied")
                self.assertIsNone(result.job_id)
                self.assertEqual(read_jobs(database_path(app_home), limit=20), ())

    def test_missing_selected_handler_has_distinct_pre_lifecycle_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)

            with patch.object(
                agent_run_commands,
                "prepare_agent_run_binding",
                side_effect=AgentRunHandlerMissingError("private handler detail"),
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "handler_missing")
            self.assertEqual(result.invocation_reason, "agent run handler is unavailable.")
            self.assertIsNone(result.job_id)
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())

    def test_handler_faults_fail_once_without_success_response(self) -> None:
        expected_reasons = {
            "zero": "bound_model_not_attempted",
            "double": "bound_model_cardinality_violated",
            "raise": "agent_provider_failed",
            "invalid_result": "agent_provider_result_invalid",
        }
        for behavior, expected_reason in expected_reasons.items():
            with self.subTest(behavior=behavior), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                source_root = root / "plugins"
                write_fixture_plugins(source_root, behavior=behavior)
                app_home = initialized_home(root)
                activate_fixture_plugins(app_home, source_root)
                grant_fixture_authority(app_home, source_root)

                result = invoke_agent_run(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    request_payload={
                        "schema_version": 1,
                        "goal": [{"type": "text", "text": "transient goal"}],
                    },
                    agent_provider_id=AGENT_PROVIDER_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    model_id=MODEL_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(source_root,),
                )

                self.assertEqual(result.invocation_state, "failed", result)
                self.assertEqual(result.invocation_reason, expected_reason)
                self.assertIsNone(result.response_envelope)
                assert result.job_id is not None
                job = next(
                    job
                    for job in read_jobs(database_path(app_home), limit=20)
                    if job.id == result.job_id
                )
                self.assertEqual(job.state.value, "failed")
                with closing(connect_database(database_path(app_home))) as connection:
                    events = SQLiteEventStore(connection).list_events()
                closures = [
                    event
                    for event in events
                    if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
                ]
                self.assertEqual(len(closures), 1)
                self.assertEqual(closures[0].payload["failure_reason_code"], expected_reason)
                model_started_count = sum(
                    event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events
                )
                self.assertLessEqual(model_started_count, 1)

    def test_command_and_payload_denial_precede_home_or_runtime_work(self) -> None:
        missing_home = Path("/must/not/be/created")
        command_denied = invoke_agent_run(
            home=missing_home,
            caller_plugin_id=" padded caller ",
            request_payload=object(),
            agent_provider_id=" padded agent ",
            model_provider_id=" padded model ",
            model_id=" padded model id ",
            command_origin="local.http",
        )
        self.assertEqual(command_denied.invocation_state, "command_denied")
        self.assertFalse(missing_home.exists())

        payload_denied = invoke_agent_run(
            home=missing_home,
            caller_plugin_id=" padded caller ",
            request_payload={"schema_version": 1, "goal": [], "model_id": "override"},
            agent_provider_id=" padded agent ",
            model_provider_id=" padded model ",
            model_id=" padded model id ",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertEqual(payload_denied.invocation_state, "payload_invalid")
        self.assertFalse(missing_home.exists())

    def test_post_initialization_authority_denial_closes_without_provider_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            with patch(
                "branespace.app.services.agent_runs.commands.revalidate_agent_run_operation",
                return_value=None,
            ):
                result = invoke_agent_run(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    request_payload={
                        "schema_version": 1,
                        "goal": [{"type": "text", "text": "transient goal"}],
                    },
                    agent_provider_id=AGENT_PROVIDER_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    model_id=MODEL_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(source_root,),
                )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "agent_authority_denied")
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertFalse(
            any(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events)
        )
        closures = [
            event for event in events if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
        ]
        self.assertEqual(len(closures), 1)
        self.assertEqual(
            closures[0].payload["failure_reason_code"],
            "agent_authority_denied",
        )

    def test_combined_authority_reads_one_coherent_sqlite_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            prepared = prepare_agent_run_binding(
                runtime_snapshot=load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(source_root,),
                ),
                caller_plugin_id=CALLER_PLUGIN_ID,
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE scoped_permission_grants
                    SET status = 'revoked', revoked_by = 'test',
                        revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE capability_name = 'model.infer'
                    """
                )
                connection.commit()

            original_get = SQLiteScopedPermissionGrantStore.get
            read_count = 0
            start_authority_swap = threading.Event()
            commit_attempted = threading.Event()
            writer_errors: list[Exception] = []

            def swap_authority() -> None:
                start_authority_swap.wait()
                try:
                    with closing(connect_database(database_path(app_home))) as writer:
                        writer.execute("BEGIN IMMEDIATE")
                        writer.execute(
                            """
                            UPDATE scoped_permission_grants
                            SET status = 'revoked', revoked_by = 'test',
                                revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                            WHERE capability_name = 'agent.run'
                            """
                        )
                        writer.execute(
                            """
                            UPDATE scoped_permission_grants
                            SET status = 'active', revoked_by = NULL, revoked_at = NULL
                            WHERE capability_name = 'model.infer'
                            """
                        )
                        commit_attempted.set()
                        writer.execute("COMMIT")
                except Exception as exc:
                    writer_errors.append(exc)

            def get_then_swap_authority(store, **kwargs):
                nonlocal read_count
                record = original_get(store, **kwargs)
                read_count += 1
                if read_count == 1:
                    start_authority_swap.set()
                    if not commit_attempted.wait(timeout=1):
                        raise RuntimeError("authority writer did not reach commit")
                return record

            writer_thread = threading.Thread(target=swap_authority, daemon=True)
            writer_thread.start()
            try:
                with (
                    patch.object(
                        SQLiteScopedPermissionGrantStore,
                        "get",
                        new=get_then_swap_authority,
                    ),
                    self.assertRaises(agent_run_commands.AgentRunAuthorityUnavailable),
                ):
                    agent_run_commands.require_exact_agent_run_grants(
                        app_home=app_home,
                        prepared=prepared,
                    )
            finally:
                start_authority_swap.set()
                writer_thread.join(timeout=6)

            self.assertEqual(read_count, 2)
            self.assertFalse(writer_thread.is_alive())
            self.assertEqual(writer_errors, [])
            with closing(connect_database(database_path(app_home))) as connection:
                grant_states = {
                    row["capability_name"]: row["status"]
                    for row in connection.execute(
                        """
                        SELECT capability_name, status
                        FROM scoped_permission_grants
                        WHERE capability_name IN ('agent.run', 'model.infer')
                        """
                    )
                }
            self.assertEqual(
                grant_states,
                {"agent.run": "revoked", "model.infer": "active"},
            )

    def test_malformed_initialization_prefix_stops_before_provider_without_repair(self) -> None:
        original = agent_run_commands.initialize_agent_run_lifecycle

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            def initialize_then_duplicate(**kwargs):
                initialized = original(**kwargs)
                assert initialized.lifecycle is not None
                with closing(connect_database(database_path(app_home))) as connection:
                    events = SQLiteEventStore(connection)
                    created = next(
                        event
                        for event in events.list_events()
                        if event.event_type == JOB_CREATED_EVENT_TYPE
                        and event.payload.get("job_id") == initialized.lifecycle.job_id
                    )
                    events.append(
                        event_type=created.event_type,
                        actor_id=created.actor_id,
                        source=created.source,
                        payload=created.payload,
                    )
                    connection.commit()
                return initialized

            with patch.object(
                agent_run_commands,
                "initialize_agent_run_lifecycle",
                side_effect=initialize_then_duplicate,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "unavailable", result)
            self.assertEqual(result.invocation_reason, "agent_lifecycle_invalid")
            assert result.job_id is not None
            job = next(
                job
                for job in read_jobs(database_path(app_home), limit=20)
                if job.id == result.job_id
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(job.state.value, "running")
        self.assertFalse(
            any(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events)
        )
        self.assertFalse(
            any(event.event_type == MODEL_INVOCATION_COMPLETED_EVENT_TYPE for event in events)
        )
        self.assertFalse(
            any(event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE for event in events)
        )

    def test_unknown_host_attempt_state_fails_closed_without_durable_failure(self) -> None:
        original = agent_run_commands.invoke_bound_model_for_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            def return_unknown_attempt(**kwargs):
                attempt = original(**kwargs)
                return replace(attempt, attempt_state="unknown-private-state")

            with patch.object(
                agent_run_commands,
                "invoke_bound_model_for_agent",
                side_effect=return_unknown_attempt,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "unavailable", result)
            self.assertEqual(
                result.invocation_reason,
                AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
            )
            assert result.job_id is not None
            job = next(
                job
                for job in read_jobs(database_path(app_home), limit=20)
                if job.id == result.job_id
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="move",
                    target_id=result.move_id,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=10,
                )

        self.assertEqual(job.state.value, "running")
        self.assertEqual(relations, ())
        self.assertFalse(
            any(event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE for event in events)
        )

    def test_immediate_child_authority_denial_precedes_model_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            with patch(
                "branespace.app.services.agent_runs.commands.revalidate_agent_run_child_authority",
                return_value=("authority_denied", None),
            ):
                result = invoke_agent_run(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    request_payload={
                        "schema_version": 1,
                        "goal": [{"type": "text", "text": "transient goal"}],
                    },
                    agent_provider_id=AGENT_PROVIDER_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    model_id=MODEL_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(source_root,),
                )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "bound_model_authority_denied")
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertFalse(
            any(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events)
        )

    def test_composed_authority_revocation_after_intent_prevents_model_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original_append = agent_run_model_child.append_strict_event

            def append_then_revoke(**kwargs):
                event = original_append(**kwargs)
                if kwargs["event_type"] == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE:
                    revoke_agent_run_authority(
                        home=app_home,
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        agent_provider_id=AGENT_PROVIDER_ID,
                        model_provider_id=MODEL_PROVIDER_ID,
                        model_id=MODEL_ID,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        plugin_source_roots=(source_root,),
                    )
                return event

            with patch.object(
                agent_run_model_child,
                "append_strict_event",
                side_effect=append_then_revoke,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "bound_model_authority_denied")
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(
            sum(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events),
            1,
        )
        self.assertFalse(
            any(event.event_type == MODEL_INVOCATION_COMPLETED_EVENT_TYPE for event in events)
        )
        closure = next(
            event for event in events if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
        )
        self.assertTrue(closure.payload["model_intent_recorded"])
        self.assertFalse(closure.payload["model_relation_recorded"])

    def test_success_relation_failure_degrades_to_terminal_failed_without_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            with patch(
                "branespace.app.services.agent_runs.commands."
                "BraneRegistryService.create_relation_in_current_transaction",
                side_effect=RuntimeError("private storage detail"),
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "agent_terminal_provenance_failed")
            assert result.move_id is not None
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="move",
                    target_id=result.move_id,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=10,
                )

        self.assertEqual(relations, ())
        closure = next(
            event for event in events if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
        )
        self.assertFalse(closure.payload["model_relation_recorded"])
        self.assertTrue(closure.payload["outer_trace_recorded"])

    def test_success_outer_trace_failure_uses_exact_degraded_failure_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            with patch(
                "branespace.app.services.agent_runs.commands.append_outer_trace",
                side_effect=RuntimeError("private trace detail"),
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "agent_terminal_provenance_failed")
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        closure = next(
            event for event in events if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
        )
        self.assertFalse(closure.payload["model_relation_recorded"])
        self.assertFalse(closure.payload["outer_trace_recorded"])

    def test_completed_transition_failure_closes_as_terminalization_failed(self) -> None:
        original = agent_run_commands.transition_agent_run_lifecycle_in_current_transaction

        def fail_completed_only(**kwargs):
            if kwargs["terminal_state"] == "completed":
                raise RuntimeError("private transition detail")
            return original(**kwargs)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            with patch(
                "branespace.app.services.agent_runs.commands."
                "transition_agent_run_lifecycle_in_current_transaction",
                side_effect=fail_completed_only,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "agent_terminalization_failed")
            assert result.job_id is not None
            job = next(
                job
                for job in read_jobs(database_path(app_home), limit=20)
                if job.id == result.job_id
            )

        self.assertEqual(job.state.value, "failed")


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def invoke_fixture(app_home: Path, source_root: Path):
    return invoke_agent_run(
        home=app_home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": "transient goal"}],
        },
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(source_root,),
    )


def activate_fixture_plugins(app_home: Path, source_root: Path) -> None:
    for plugin_id in (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID, CALLER_PLUGIN_ID):
        install_enable_activate_plugin(app_home, plugin_id, source_root)


def grant_fixture_authority(app_home: Path, source_root: Path) -> None:
    grant_model_authority(app_home, source_root)
    grant_composed_agent_authority(app_home, source_root)


def grant_model_authority(app_home: Path, source_root: Path) -> None:
    grant_model_inference_authority(
        home=app_home,
        caller_plugin_id=AGENT_PLUGIN_ID,
        provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(source_root,),
    )


def grant_composed_agent_authority(app_home: Path, source_root: Path) -> None:
    grant_agent_run_authority(
        home=app_home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(source_root,),
    )


def write_fixture_plugins(source_root: Path, *, behavior: str) -> None:
    source_root.mkdir(parents=True, exist_ok=True)
    write_model_plugin(source_root)
    write_agent_plugin(source_root, behavior=behavior)
    write_caller_plugin(source_root)


def write_model_plugin(source_root: Path) -> None:
    plugin_dir = source_root / "leaf_model"
    module_name = "leaf_model_runtime"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": "model.infer", "risk_class": "high"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "def handle(request, context):",
                "    return {'schema_version': 1, 'output': [",
                "        {'type': 'text', 'text': 'leaf model output'},",
                "    ]}",
                "",
                "def register(registration):",
                "    registration.provide_capability(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                "        capability_name='model.infer',",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    registration.declare_model_inference_authority(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                "        provider_class='deterministic_test',",
                "        data_egress_class='none',",
                "        connection_type_id=None,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )


def write_agent_plugin(source_root: Path, *, behavior: str) -> None:
    plugin_dir = source_root / f"agent_{behavior}"
    module_name = f"agent_runtime_{behavior}"
    write_manifest(
        plugin_dir,
        plugin_id=AGENT_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": "agent.run", "risk_class": "high"}],
        requires=["model.infer"],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                f"BEHAVIOR = {behavior!r}",
                "",
                "def handle(request, context):",
                "    if BEHAVIOR == 'zero':",
                "        return {'schema_version': 1, 'output': [",
                "            {'type': 'text', 'text': 'unused'},",
                "        ]}",
                "    if BEHAVIOR == 'raise':",
                "        raise RuntimeError('private provider detail')",
                "    narrowed = {",
                "        'schema_version': 1,",
                "        'input': request.payload['goal'],",
                "        'generation': {},",
                "        'metadata': {},",
                "    }",
                "    delegated = context.invoke_bound_model_inference(narrowed)",
                "    if BEHAVIOR == 'double':",
                "        context.invoke_bound_model_inference(narrowed)",
                "    if getattr(delegated, 'invocation_state', None) != 'succeeded':",
                "        raise RuntimeError('bound model unavailable')",
                "    if BEHAVIOR == 'invalid_result':",
                "        return {'schema_version': 1, 'output': [], 'job_id': 'forged'}",
                "    return {",
                "        'schema_version': 1,",
                "        'output': delegated.response_envelope.data['output'],",
                "    }",
                "",
                "def register(registration):",
                "    registration.provide_capability(",
                f"        provider_id={AGENT_PROVIDER_ID!r},",
                "        capability_name='agent.run',",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    registration.declare_agent_run_model_requirement(",
                f"        provider_id={AGENT_PROVIDER_ID!r},",
                "        execution_profile='agent.run.single_move.model_only.v1',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )


def write_caller_plugin(source_root: Path) -> None:
    plugin_dir = source_root / "caller"
    module_name = "agent_run_caller_runtime"
    write_manifest(
        plugin_dir,
        plugin_id=CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=["agent.run"],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "def register(registration):\n    return None\n",
        encoding="utf-8",
    )


def write_manifest(
    plugin_dir: Path,
    *,
    plugin_id: str,
    entrypoint: str,
    provides: list[dict[str, str]],
    requires: list[str],
) -> None:
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": plugin_id,
        "name": plugin_id.rsplit(".", 1)[-1].replace("_", " ").title(),
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": entrypoint},
        "capabilities": {"provides": provides, "requires": requires},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
