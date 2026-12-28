from __future__ import annotations

import threading
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.core import commands as agent_run_commands
from branespace.app.services.agents.runs.core import invocation as agent_run_invocation
from branespace.app.services.agents.runs.core import (
    invoke_agent_run,
    prepare_agent_run_binding,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import (
    read_jobs,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.agents.runs.invocation_fixtures import (
    authorized_caller,
)
from tests.support.extensions.runtime_artifacts import all_events
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    CALLER_PLUGIN_ID,
    MODEL_ID,
    MODEL_PROVIDER_ID,
    invoke_fixture,
)


def _job(app_home, job_id):
    return next(job for job in read_jobs(database_path(app_home), limit=20) if job.id == job_id)


def _events_and_relations(app_home, move_id):
    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection).list_events()
        relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
            target_type="move",
            target_id=move_id,
            relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
            limit=10,
        )
        return events, relations


class AgentRunInvocationTests(unittest.TestCase):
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
        with authorized_caller() as (app_home, source_root):
            with patch(
                "branespace.app.services.agents.runs.core.commands.revalidate_agent_run_operation",
                return_value=None,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "agent_authority_denied")
            events = all_events(app_home)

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
        with (
            authorized_caller() as (app_home, source_root),
            load_plugin_runtime_providers(
                home=app_home, plugin_source_roots=(source_root,)
            ) as runtime,
        ):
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

    def test_unknown_host_attempt_state_fails_closed_without_durable_failure(self) -> None:
        original = agent_run_commands.invoke_bound_model_for_agent

        with authorized_caller() as (app_home, source_root):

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
            job = _job(app_home, result.job_id)
            events, relations = _events_and_relations(app_home, result.move_id)

        self.assertEqual(job.state.value, "running")
        self.assertEqual(relations, ())
        self.assertFalse(
            any(event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE for event in events)
        )

    def test_success_outer_trace_failure_uses_exact_degraded_failure_shape(self) -> None:
        with authorized_caller() as (app_home, source_root):
            with patch(
                "branespace.app.services.agents.runs.core.terminalization.append_outer_trace",
                side_effect=RuntimeError("private trace detail"),
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "agent_terminal_provenance_failed")
            events = all_events(app_home)

        closure = next(
            event for event in events if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
        )
        self.assertFalse(closure.payload["model_relation_recorded"])
        self.assertFalse(closure.payload["outer_trace_recorded"])


if __name__ == "__main__":
    unittest.main()
