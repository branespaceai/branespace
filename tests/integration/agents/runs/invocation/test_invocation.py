from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.core import (
    AgentRunHandlerMissingError,
    invoke_agent_run,
    invoke_agent_run_from_local_operator,
    prepare_agent_run_binding,
    revoke_agent_run_authority,
)
from branespace.app.services.agents.runs.core import commands as agent_run_commands
from branespace.app.services.agents.runs.core import invocation as agent_run_invocation
from branespace.app.services.agents.runs.core import model_child as agent_run_model_child
from branespace.app.services.agents.runs.core import (
    terminalization as agent_run_terminalization,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import (
    read_jobs,
    read_moves_for_run,
    read_runs_for_job,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunResponse
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.extensions.runtime import JOB_CREATED_EVENT_TYPE
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    CALLER_PLUGIN_ID,
    MODEL_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    activate_fixture_plugins,
    grant_composed_agent_authority,
    grant_fixture_authority,
    grant_model_authority,
    initialized_home,
    install_enable_activate_plugin,
    invoke_fixture,
    write_fixture_plugins,
)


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
                agent_run_invocation,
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
                "branespace.app.services.agents.runs.core.commands.revalidate_agent_run_operation",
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
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(source_root,),
            )
            prepared = prepare_agent_run_binding(
                runtime_snapshot=runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
            )
            from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
            from branespace.kernel.services.permissions.scoped_grants import (
                ScopedPermissionGrantService,
            )

            def change_grants(*, swap=False):
                with closing(connect_database(database_path(app_home))) as connection:
                    transactions = SQLiteUnitOfWork(connection)
                    service = ScopedPermissionGrantService(
                        grants=SQLiteScopedPermissionGrantStore(
                            connection, transactions=transactions
                        ),
                        events=SQLiteEventStore(connection, transactions=transactions),
                        transactions=transactions,
                    )
                    with transactions.transaction() as scope:
                        authority = (
                            prepared.authority_scope if swap else prepared.model_authority_scope
                        )
                        service.revoke_in_current_transaction(
                            scope=scope,
                            caller_plugin_id=CALLER_PLUGIN_ID if swap else AGENT_PLUGIN_ID,
                            capability_name="agent.run" if swap else "model.infer",
                            risk_class="high",
                            authority_scope_schema_id=authority.schema_id,
                            authority_scope_digest=authority.digest,
                            actor_id="test-user",
                        )
                        if swap:
                            authority = prepared.model_authority_scope
                            service.grant_in_current_transaction(
                                scope=scope,
                                caller_plugin_id=AGENT_PLUGIN_ID,
                                capability_name="model.infer",
                                risk_class="high",
                                authority_scope_schema_id=authority.schema_id,
                                authority_scope_digest=authority.digest,
                                authority_scope=authority.payload,
                                actor_id="test-user",
                            )
                            commit_attempted.set()

            change_grants()
            original_get = SQLiteScopedPermissionGrantStore.get_current_with_event_revision
            read_count = 0
            start_authority_swap = threading.Event()
            commit_attempted = threading.Event()
            writer_errors: list[Exception] = []

            def swap_authority() -> None:
                start_authority_swap.wait()
                try:
                    change_grants(swap=True)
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
                        "get_current_with_event_revision",
                        new=get_then_swap_authority,
                    ),
                    self.assertRaises(agent_run_invocation.AgentRunAuthorityUnavailable),
                ):
                    agent_run_invocation.require_exact_agent_run_grants(
                        app_home=app_home,
                        prepared=prepared,
                        runtime_loading_result=runtime,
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
                "branespace.app.services.agents.runs.core.commands.revalidate_agent_run_child_authority",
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

    def test_composed_authority_revocation_after_claim_prevents_model_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original_write = agent_run_model_child.RunStorage.write

            @contextmanager
            def claim_then_revoke(owner, operation):
                with original_write(owner, operation) as phase:
                    yield phase
                if operation == "single_model.claim":
                    revoke_agent_run_authority(
                        storage_provider=owner.provider,
                        home=app_home,
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        agent_provider_id=AGENT_PROVIDER_ID,
                        model_provider_id=MODEL_PROVIDER_ID,
                        model_id=MODEL_ID,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        plugin_source_roots=(source_root,),
                    )

            with patch.object(agent_run_model_child.RunStorage, "write", claim_then_revoke):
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
                "branespace.kernel.services.branes.service."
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
                "branespace.app.services.agents.runs.core.terminalization.append_outer_trace",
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
        original = agent_run_terminalization.transition_agent_run_lifecycle_in_current_transaction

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
                "branespace.app.services.agents.runs.core.terminalization."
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


if __name__ == "__main__":
    unittest.main()
