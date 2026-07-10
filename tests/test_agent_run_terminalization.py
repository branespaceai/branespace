from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs import commands as agent_run_commands
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    agent_run_failure_closure_payload,
    agent_run_model_inference_intent_payload,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
)
from branespace.kernel.ports.transactions import TransactionScopeError
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.test_agent_run_bindings import prepared_binding
from tests.test_agent_run_invocation import (
    AGENT_PROVIDER_ID,
    MODEL_PROVIDER_ID,
    activate_fixture_plugins,
    grant_fixture_authority,
    initialized_home,
    invoke_fixture,
    write_fixture_plugins,
)

_RUNTIME_EVENT_TYPES = {
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
}


class AgentRunTerminalizationTests(unittest.TestCase):
    def test_outer_trace_helper_rejects_an_inactive_transaction_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                with transactions.transaction() as scope:
                    pass

                with self.assertRaises(TransactionScopeError):
                    agent_run_commands.append_outer_trace(
                        events=events,
                        transactions=transactions,
                        scope=scope,
                        prepared=prepared_binding(),
                        agent_run_invocation_id="agent-run-invocation",
                        invocation_state="succeeded",
                        invocation_reason="agent_run_completed",
                    )

                self.assertEqual(events.list_events(), ())

    def test_structural_preterminal_facts_stop_success_without_any_later_write(self) -> None:
        for corruption in ("outer_trace", "failure_closure", "relation"):
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                source_root = root / "plugins"
                write_fixture_plugins(source_root, behavior="success")
                app_home = initialized_home(root)
                activate_fixture_plugins(app_home, source_root)
                grant_fixture_authority(app_home, source_root)
                snapshot_after_injection = []
                original = agent_run_commands.write_success_terminal

                def inject_then_terminalize(
                    _corruption=corruption,
                    _app_home=app_home,
                    _snapshots=snapshot_after_injection,
                    _original=original,
                    **kwargs,
                ):
                    inject_preterminal_fact(
                        corruption=_corruption,
                        **kwargs,
                    )
                    _snapshots.append(durable_snapshot(_app_home))
                    return _original(**kwargs)

                with patch.object(
                    agent_run_commands,
                    "write_success_terminal",
                    side_effect=inject_then_terminalize,
                ):
                    result = invoke_fixture(app_home, source_root)

                self.assertEqual(result.invocation_state, "unavailable", result)
                self.assertEqual(result.invocation_reason, "agent_lifecycle_invalid")
                self.assertIsNone(result.response_envelope)
                self.assertEqual(len(snapshot_after_injection), 1)
                self.assertEqual(
                    durable_snapshot(app_home),
                    snapshot_after_injection[0],
                    "terminal handling wrote facts after structural parent corruption",
                )
                assert result.job_id is not None
                assert result.run_id is not None
                assert result.move_id is not None
                self.assertEqual(
                    runtime_states(
                        app_home,
                        job_id=result.job_id,
                        run_id=result.run_id,
                        move_id=result.move_id,
                    ),
                    ("running", "running", "running"),
                )

    def test_duplicate_parent_lifecycle_event_stops_failure_without_any_later_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="zero")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            snapshot_after_injection = []
            original = agent_run_commands.write_failure_terminal

            def inject_then_terminalize(**kwargs):
                duplicate_parent_lifecycle_event(
                    app_home=app_home,
                    job_id=kwargs["lifecycle"].job_id,
                )
                snapshot_after_injection.append(durable_snapshot(app_home))
                return original(**kwargs)

            with patch.object(
                agent_run_commands,
                "write_failure_terminal",
                side_effect=inject_then_terminalize,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "unavailable", result)
            self.assertEqual(result.invocation_reason, "agent_lifecycle_invalid")
            self.assertEqual(len(snapshot_after_injection), 1)
            self.assertEqual(durable_snapshot(app_home), snapshot_after_injection[0])
            assert result.job_id is not None
            assert result.run_id is not None
            assert result.move_id is not None
            self.assertEqual(
                runtime_states(
                    app_home,
                    job_id=result.job_id,
                    run_id=result.run_id,
                    move_id=result.move_id,
                ),
                ("running", "running", "running"),
            )

    def test_duplicate_child_fact_closes_as_provenance_invalid_without_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original = agent_run_commands.write_success_terminal

            def inject_then_terminalize(**kwargs):
                duplicate_event(app_home, kwargs["attempt"].started_event)
                return original(**kwargs)

            with patch.object(
                agent_run_commands,
                "write_success_terminal",
                side_effect=inject_then_terminalize,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "bound_model_provenance_invalid")
            self.assert_failure_shape(
                app_home,
                result,
                reason="bound_model_provenance_invalid",
                intent_recorded=True,
                relation_recorded=False,
                outer_trace_recorded=True,
            )

    def test_foreign_intent_reusing_captured_child_fails_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original = agent_run_commands.write_success_terminal

            def inject_then_terminalize(**kwargs):
                prepared = kwargs["prepared"]
                attempt = kwargs["attempt"]
                assert attempt.child_model_invocation_id is not None
                with closing(connect_database(database_path(app_home))) as connection:
                    SQLiteEventStore(connection).append(
                        event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                        actor_id=prepared.agent_provider_plugin_id,
                        source=AGENT_RUN_EVENT_SOURCE,
                        payload=agent_run_model_inference_intent_payload(
                            agent_run_invocation_id="foreign-agent-run",
                            child_model_invocation_id=attempt.child_model_invocation_id,
                            job_id="foreign-job",
                            run_id="foreign-run",
                            move_id="foreign-move",
                            caller_plugin_id=prepared.caller_plugin_id,
                            agent_provider_id=prepared.agent_provider_id,
                            agent_provider_plugin_id=prepared.agent_provider_plugin_id,
                            model_provider_id=prepared.model_provider_id,
                            model_provider_plugin_id=prepared.model_provider_plugin_id,
                            selected_model_id=prepared.selected_model_id,
                            binding_digest=prepared.binding.digest,
                            agent_authority_scope_digest=prepared.authority_scope.digest,
                            model_authority_scope_digest=prepared.model_authority_scope.digest,
                        ),
                    )
                    connection.commit()
                return original(**kwargs)

            with patch.object(
                agent_run_commands,
                "write_success_terminal",
                side_effect=inject_then_terminalize,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "bound_model_provenance_invalid")
            self.assert_failure_shape(
                app_home,
                result,
                reason="bound_model_provenance_invalid",
                intent_recorded=False,
                relation_recorded=False,
                outer_trace_recorded=True,
            )

    def test_malformed_durable_child_fact_is_not_trusted_from_captured_memory(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original = agent_run_commands.write_success_terminal

            def inject_then_terminalize(**kwargs):
                attempt = kwargs["attempt"]
                assert attempt.trace_event is not None
                with closing(connect_database(database_path(app_home))) as connection:
                    SQLiteEventStore(connection).append(
                        event_type=attempt.trace_event.event_type,
                        actor_id="ai.example.forged_actor",
                        source=attempt.trace_event.source,
                        payload=attempt.trace_event.payload,
                    )
                    connection.commit()
                return original(**kwargs)

            with patch.object(
                agent_run_commands,
                "write_success_terminal",
                side_effect=inject_then_terminalize,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "bound_model_provenance_invalid")
            self.assert_failure_shape(
                app_home,
                result,
                reason="bound_model_provenance_invalid",
                intent_recorded=True,
                relation_recorded=False,
                outer_trace_recorded=True,
            )

    def test_success_readback_failure_after_commit_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original = SQLiteEventStore.list_events_by_type

            def fail_only_after_terminal_commit(store, *, event_types):
                terminal = store._connection.execute(
                    """
                    SELECT 1
                    FROM jobs
                    WHERE job_type = ? AND state IN ('completed', 'failed')
                    LIMIT 1
                    """,
                    (AGENT_RUN_JOB_TYPE,),
                ).fetchone()
                if terminal is not None:
                    raise RuntimeError("fault-injected terminal readback failure")
                return original(store, event_types=event_types)

            with patch.object(
                SQLiteEventStore,
                "list_events_by_type",
                new=fail_only_after_terminal_commit,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "outcome_unknown", result)
            self.assertIsNone(result.response_envelope)
            assert result.job_id is not None
            assert result.run_id is not None
            assert result.move_id is not None
            self.assertEqual(
                runtime_states(
                    app_home,
                    job_id=result.job_id,
                    run_id=result.run_id,
                    move_id=result.move_id,
                ),
                ("completed", "completed", "completed"),
            )
            self.assert_success_fact_counts(app_home, result)

    def test_pretransaction_terminal_connection_failure_never_enters_fallback(self) -> None:
        for behavior in ("success", "invalid_result"):
            with self.subTest(behavior=behavior), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                source_root = root / "plugins"
                agent_counter = root / "agent_calls"
                model_counter = root / "model_calls"
                write_counting_fixture_plugins(
                    source_root,
                    behavior=behavior,
                    agent_counter=agent_counter,
                    model_counter=model_counter,
                )
                app_home = initialized_home(root)
                activate_fixture_plugins(app_home, source_root)
                grant_fixture_authority(app_home, source_root)
                open_count = 0

                def fail_first_terminal_open(path):
                    nonlocal open_count
                    open_count += 1
                    if open_count == 2:
                        raise RuntimeError("fault-injected pretransaction connection failure")
                    return connect_existing_database(path)

                with patch.object(
                    agent_run_commands,
                    "connect_existing_database",
                    side_effect=fail_first_terminal_open,
                ):
                    result = invoke_fixture(app_home, source_root)

                self.assertEqual(result.invocation_state, "unavailable", result)
                self.assertEqual(
                    result.invocation_reason,
                    "agent run terminalization is unavailable.",
                )
                self.assertEqual(read_counter(agent_counter), 1)
                self.assertEqual(read_counter(model_counter), 1)
                assert result.job_id is not None
                assert result.run_id is not None
                assert result.move_id is not None
                self.assertEqual(
                    runtime_states(
                        app_home,
                        job_id=result.job_id,
                        run_id=result.run_id,
                        move_id=result.move_id,
                    ),
                    ("running", "running", "running"),
                )
                with closing(connect_database(database_path(app_home))) as connection:
                    events = SQLiteEventStore(connection).list_events()
                    relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                        target_type="move",
                        target_id=result.move_id,
                        relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                        limit=10,
                    )

                self.assertEqual(relations, ())
                self.assertFalse(
                    any(
                        event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE for event in events
                    )
                )
                self.assertEqual(
                    outer_agent_traces(events, result.agent_run_invocation_id),
                    (),
                )

    def test_failure_readback_failure_after_commit_is_outcome_unknown_without_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            agent_counter = root / "agent_calls"
            model_counter = root / "model_calls"
            write_counting_fixture_plugins(
                source_root,
                behavior="invalid_result",
                agent_counter=agent_counter,
                model_counter=model_counter,
            )
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original = SQLiteEventStore.list_events_by_type

            def fail_only_after_terminal_commit(store, *, event_types):
                terminal = store._connection.execute(
                    """
                    SELECT 1
                    FROM jobs
                    WHERE job_type = ? AND state IN ('completed', 'failed')
                    LIMIT 1
                    """,
                    (AGENT_RUN_JOB_TYPE,),
                ).fetchone()
                if terminal is not None:
                    raise RuntimeError("fault-injected terminal readback failure")
                return original(store, event_types=event_types)

            with patch.object(
                SQLiteEventStore,
                "list_events_by_type",
                new=fail_only_after_terminal_commit,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "outcome_unknown", result)
            self.assertIsNone(result.response_envelope)
            self.assertEqual(read_counter(agent_counter), 1)
            self.assertEqual(read_counter(model_counter), 1)
            self.assert_failure_shape(
                app_home,
                result,
                reason="agent_provider_result_invalid",
                intent_recorded=True,
                relation_recorded=True,
                outer_trace_recorded=True,
            )

    def test_preferred_failure_shape_has_exact_flags_counts_and_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="invalid_result")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "agent_provider_result_invalid")
            self.assert_failure_shape(
                app_home,
                result,
                reason="agent_provider_result_invalid",
                intent_recorded=True,
                relation_recorded=True,
                outer_trace_recorded=True,
            )

    def test_relation_fallback_never_reinvokes_agent_or_model_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            agent_counter = root / "agent_calls"
            model_counter = root / "model_calls"
            write_counting_fixture_plugins(
                source_root,
                behavior="success",
                agent_counter=agent_counter,
                model_counter=model_counter,
            )
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original = BraneRegistryService.create_relation_in_current_transaction

            def reject_agent_relation(service, **kwargs):
                if kwargs["relation_type"] == AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE:
                    raise RuntimeError("fault-injected relation write failure")
                return original(service, **kwargs)

            with patch.object(
                BraneRegistryService,
                "create_relation_in_current_transaction",
                new=reject_agent_relation,
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "agent_terminal_provenance_failed")
            self.assertEqual(read_counter(agent_counter), 1)
            self.assertEqual(read_counter(model_counter), 1)
            self.assert_failure_shape(
                app_home,
                result,
                reason="agent_terminal_provenance_failed",
                intent_recorded=True,
                relation_recorded=False,
                outer_trace_recorded=True,
            )

    def test_unconfirmed_rollback_stops_before_any_terminal_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            agent_counter = root / "agent_calls"
            model_counter = root / "model_calls"
            write_counting_fixture_plugins(
                source_root,
                behavior="success",
                agent_counter=agent_counter,
                model_counter=model_counter,
            )
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            with (
                patch.object(
                    BraneRegistryService,
                    "create_relation_in_current_transaction",
                    side_effect=RuntimeError("fault-injected relation write failure"),
                ),
                patch.object(
                    SQLiteUnitOfWork,
                    "require_rolled_back",
                    side_effect=TransactionScopeError("rollback proof unavailable"),
                ),
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "outcome_unknown", result)
            self.assertIsNone(result.response_envelope)
            self.assertEqual(read_counter(agent_counter), 1)
            self.assertEqual(read_counter(model_counter), 1)
            assert result.job_id is not None
            assert result.run_id is not None
            assert result.move_id is not None
            self.assertEqual(
                runtime_states(
                    app_home,
                    job_id=result.job_id,
                    run_id=result.run_id,
                    move_id=result.move_id,
                ),
                ("running", "running", "running"),
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="move",
                    target_id=result.move_id,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=10,
                )
            self.assertEqual(relations, ())
            self.assertEqual(outer_agent_traces(events, result.agent_run_invocation_id), ())
            self.assertFalse(
                any(
                    event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
                    and event.payload.get("agent_run_invocation_id")
                    == result.agent_run_invocation_id
                    for event in events
                )
            )

    def test_trace_fallback_never_reinvokes_agent_or_model_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            agent_counter = root / "agent_calls"
            model_counter = root / "model_calls"
            write_counting_fixture_plugins(
                source_root,
                behavior="invalid_result",
                agent_counter=agent_counter,
                model_counter=model_counter,
            )
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)

            with patch.object(
                agent_run_commands,
                "append_outer_trace",
                side_effect=RuntimeError("fault-injected trace write failure"),
            ):
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "agent_provider_result_invalid")
            self.assertEqual(read_counter(agent_counter), 1)
            self.assertEqual(read_counter(model_counter), 1)
            self.assert_failure_shape(
                app_home,
                result,
                reason="agent_provider_result_invalid",
                intent_recorded=True,
                relation_recorded=False,
                outer_trace_recorded=False,
            )

    def assert_failure_shape(
        self,
        app_home: Path,
        result,
        *,
        reason: str,
        intent_recorded: bool,
        relation_recorded: bool,
        outer_trace_recorded: bool,
    ) -> None:
        assert result.agent_run_invocation_id is not None
        assert result.job_id is not None
        assert result.run_id is not None
        assert result.move_id is not None
        with closing(connect_database(database_path(app_home))) as connection:
            events = SQLiteEventStore(connection).list_events()
            relation_store = SQLiteRelationStore(connection)
            relations = relation_store.list_relations_for_target_by_types(
                target_type="move",
                target_id=result.move_id,
                relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                limit=10,
            )
            event_by_id = {event.id: event for event in events}

        closures = [
            event
            for event in events
            if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
            and event.payload.get("agent_run_invocation_id") == result.agent_run_invocation_id
        ]
        outer_traces = outer_agent_traces(events, result.agent_run_invocation_id)
        lifecycle_events = runtime_events_for_result(events, result)

        self.assertEqual(len(closures), 1)
        closure = closures[0]
        self.assertEqual(closure.payload["failure_reason_code"], reason)
        self.assertIs(closure.payload["model_intent_recorded"], intent_recorded)
        self.assertIs(closure.payload["model_relation_recorded"], relation_recorded)
        self.assertIs(closure.payload["outer_trace_recorded"], outer_trace_recorded)
        self.assertFalse(closure.payload["payload_persisted"])
        self.assertFalse(closure.payload["response_data_persisted"])
        self.assertEqual(len(relations), int(relation_recorded))
        self.assertEqual(len(outer_traces), int(outer_trace_recorded))
        self.assertEqual(len(lifecycle_events), 9)
        self.assertEqual(
            [event.event_type for event in lifecycle_events[-3:]],
            [
                MOVE_STATE_CHANGED_EVENT_TYPE,
                RUN_STATE_CHANGED_EVENT_TYPE,
                JOB_STATE_CHANGED_EVENT_TYPE,
            ],
        )
        self.assertEqual(
            [event.payload["from_state"] for event in lifecycle_events[-3:]],
            ["running", "running", "running"],
        )
        self.assertEqual(
            [event.payload["to_state"] for event in lifecycle_events[-3:]],
            ["failed", "failed", "failed"],
        )
        ordered_terminal_facts = []
        if relation_recorded:
            ordered_terminal_facts.append(event_by_id[relations[0].source_event_id])
        if outer_trace_recorded:
            ordered_terminal_facts.append(outer_traces[0])
        ordered_terminal_facts.extend((closure, *lifecycle_events[-3:]))
        self.assertEqual(
            [event.sequence for event in ordered_terminal_facts],
            sorted(event.sequence for event in ordered_terminal_facts),
        )
        self.assertEqual(
            runtime_states(
                app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                move_id=result.move_id,
            ),
            ("failed", "failed", "failed"),
        )

    def assert_success_fact_counts(self, app_home: Path, result) -> None:
        assert result.agent_run_invocation_id is not None
        assert result.move_id is not None
        with closing(connect_database(database_path(app_home))) as connection:
            events = SQLiteEventStore(connection).list_events()
            relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                target_type="move",
                target_id=result.move_id,
                relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                limit=10,
            )
        self.assertEqual(len(relations), 1)
        self.assertEqual(len(outer_agent_traces(events, result.agent_run_invocation_id)), 1)
        self.assertFalse(
            any(
                event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
                and event.payload.get("agent_run_invocation_id") == result.agent_run_invocation_id
                for event in events
            )
        )
        lifecycle_events = runtime_events_for_result(events, result)
        self.assertEqual(len(lifecycle_events), 9)
        self.assertEqual(
            [event.payload["to_state"] for event in lifecycle_events[-3:]],
            ["completed", "completed", "completed"],
        )


def inject_preterminal_fact(
    *,
    corruption: str,
    app_home: Path,
    prepared,
    lifecycle,
    agent_run_invocation_id: str,
    attempt,
) -> None:
    if corruption == "relation":
        with closing(connect_existing_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=SQLiteRelationStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            registry.create_relation(
                relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                participants=agent_run_commands.relation_participants_from_attempt(
                    lifecycle=lifecycle,
                    attempt=attempt,
                ),
                actor_id=prepared.agent_provider_plugin_id,
                schema_version=1,
            )
        return

    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection)
        transactions = SQLiteUnitOfWork(connection)
        if corruption == "outer_trace":
            with transactions.transaction() as scope:
                agent_run_commands.append_outer_trace(
                    events=events,
                    transactions=transactions,
                    scope=scope,
                    prepared=prepared,
                    agent_run_invocation_id=agent_run_invocation_id,
                    invocation_state="succeeded",
                    invocation_reason="agent_run_completed",
                )
        elif corruption == "failure_closure":
            events.append(
                event_type=AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
                actor_id=prepared.agent_provider_plugin_id,
                source=AGENT_RUN_EVENT_SOURCE,
                payload=agent_run_failure_closure_payload(
                    agent_run_invocation_id=agent_run_invocation_id,
                    job_id=lifecycle.job_id,
                    run_id=lifecycle.run_id,
                    move_id=lifecycle.move_id,
                    caller_plugin_id=prepared.caller_plugin_id,
                    agent_provider_id=prepared.agent_provider_id,
                    agent_provider_plugin_id=prepared.agent_provider_plugin_id,
                    model_provider_id=prepared.model_provider_id,
                    model_provider_plugin_id=prepared.model_provider_plugin_id,
                    selected_model_id=prepared.selected_model_id,
                    binding_digest=prepared.binding.digest,
                    agent_authority_scope_digest=prepared.authority_scope.digest,
                    model_authority_scope_digest=prepared.model_authority_scope.digest,
                    failure_reason_code="agent_provider_result_invalid",
                    model_intent_recorded=True,
                    model_relation_recorded=False,
                    outer_trace_recorded=False,
                ),
            )
        else:
            raise AssertionError(f"unsupported corruption: {corruption}")
        connection.commit()


def duplicate_parent_lifecycle_event(*, app_home: Path, job_id: str) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection)
        candidate = next(
            event
            for event in events.list_events()
            if event.event_type == JOB_CREATED_EVENT_TYPE and event.payload.get("job_id") == job_id
        )
        events.append(
            event_type=candidate.event_type,
            actor_id=candidate.actor_id,
            source=candidate.source,
            payload=candidate.payload,
        )
        connection.commit()


def duplicate_event(app_home: Path, event) -> None:
    assert event is not None
    with closing(connect_database(database_path(app_home))) as connection:
        SQLiteEventStore(connection).append(
            event_type=event.event_type,
            actor_id=event.actor_id,
            source=event.source,
            payload=event.payload,
        )
        connection.commit()


def durable_snapshot(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection).list_events()
        relation_rows = connection.execute(
            "SELECT id, relation_type, source_event_id FROM relations ORDER BY id"
        ).fetchall()
        job_rows = connection.execute("SELECT id, state FROM jobs ORDER BY id").fetchall()
        run_rows = connection.execute("SELECT id, state FROM runs ORDER BY id").fetchall()
        move_rows = connection.execute(
            "SELECT id, state, sequence FROM moves ORDER BY id"
        ).fetchall()
    return (
        events,
        tuple(tuple(row) for row in relation_rows),
        tuple(tuple(row) for row in job_rows),
        tuple(tuple(row) for row in run_rows),
        tuple(tuple(row) for row in move_rows),
    )


def runtime_states(
    app_home: Path,
    *,
    job_id: str,
    run_id: str,
    move_id: str,
) -> tuple[str, str, str]:
    with closing(connect_database(database_path(app_home))) as connection:
        job_state = connection.execute(
            "SELECT state FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()["state"]
        run_state = connection.execute(
            "SELECT state FROM runs WHERE id = ?",
            (run_id,),
        ).fetchone()["state"]
        move_state = connection.execute(
            "SELECT state FROM moves WHERE id = ?",
            (move_id,),
        ).fetchone()["state"]
    return job_state, run_state, move_state


def runtime_events_for_result(events, result):
    ids = {result.job_id, result.run_id, result.move_id}
    return tuple(
        event
        for event in events
        if event.event_type in _RUNTIME_EVENT_TYPES
        and any(value in ids for value in event.payload.values())
    )


def outer_agent_traces(events, invocation_id: str):
    return tuple(
        event
        for event in events
        if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        and event.payload.get("invocation_id") == invocation_id
        and event.payload.get("capability_name") == AGENT_RUN_CAPABILITY_NAME
    )


def write_counting_fixture_plugins(
    source_root: Path,
    *,
    behavior: str,
    agent_counter: Path,
    model_counter: Path,
) -> None:
    write_fixture_plugins(source_root, behavior=behavior)
    model_module = source_root / "leaf_model" / "leaf_model_runtime.py"
    model_module.write_text(
        "\n".join(
            (
                "from pathlib import Path",
                f"COUNTER = Path({str(model_counter)!r})",
                "",
                "def bump():",
                "    value = int(COUNTER.read_text()) if COUNTER.exists() else 0",
                "    COUNTER.write_text(str(value + 1))",
                "",
                "def handle(request, context):",
                "    bump()",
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
    agent_module = source_root / f"agent_{behavior}" / f"agent_runtime_{behavior}.py"
    agent_module.write_text(
        "\n".join(
            (
                "from pathlib import Path",
                f"COUNTER = Path({str(agent_counter)!r})",
                f"BEHAVIOR = {behavior!r}",
                "",
                "def bump():",
                "    value = int(COUNTER.read_text()) if COUNTER.exists() else 0",
                "    COUNTER.write_text(str(value + 1))",
                "",
                "def handle(request, context):",
                "    bump()",
                "    narrowed = {",
                "        'schema_version': 1,",
                "        'input': request.payload['goal'],",
                "        'generation': {},",
                "        'metadata': {},",
                "    }",
                "    delegated = context.invoke_bound_model_inference(narrowed)",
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


def read_counter(path: Path) -> int:
    return int(path.read_text()) if path.exists() else 0


if __name__ == "__main__":
    unittest.main()
