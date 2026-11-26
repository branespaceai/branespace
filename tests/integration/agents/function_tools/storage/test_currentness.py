"""Selected persistence joined to actual worker, Profile and initial Run custody."""

import json
import os
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.function_tools.execution.coordinator import _semantic
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_values import (
    _resolved_model_layout,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_model as model_fixture
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    RecordingHostCallbacks,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class ModelEnvelope(RecordingHostCallbacks):
    """Fixture text sealing/framing only; real worker affinity, effect and delivery checks."""

    def __init__(self, test):
        super().__init__()
        self.test, self.frames = test, []

    def invoke_bound_tool_model_inference(self, *, operation_ordinal, payload):
        test = self.test
        layout = _resolved_model_layout(
            to_json_compatible(payload["layout"]),
            base_text=test.request.text_goals,
            memory_text=(),
            transient_text=(),
            memory_move=None,
        )
        result = test.moves.invoke(
            layout=layout,
            generation=dict(payload["generation"]),
            transcript=test.custody.transcript_handle(),
        )
        test.outer.require_frame_delivery_currentness(tuple(test.moves._prefix))
        frame = {
            "schema_id": "agent.run.sequential.model_callback_result.v2",
            "schema_version": 2,
            "transcript_ordinal": 1,
            "response_kind": "assistant",
            "assistant_text": result.response.result.text,
            "stop_reason": result.response.result.stop_reason,
        }
        self.frames.append(frame)
        return frame


class SelectedWorkerFixture(model_fixture.SelectedModelFixture):
    def setup_worker(self, setup):
        # This fixture's model has no conversation source; exercise the real
        # worker/currentness boundary with its declared base text only.
        source = worker_fixture.WORKER_SOURCE.replace(
            "layout=(*context.conversation_history_handles, *base)", "layout=base"
        )
        with patch.object(model_fixture.existing, "WORKER_SOURCE", source):
            setup(self)

    def worker_session(self):
        self.prepare_worker_session()
        with self.live_arguments["storage"].read("test.run.initialize") as phase:
            live = FunctionToolRunCurrentness(phase=phase, **self.live_arguments)
        self.addCleanup(live.close)
        return self.worker, live

    def prepare_worker_session(self):
        self.worker = launch_agent_run_sequential_worker(
            app_home=self.home, recipe=self.profile.agent.worker_recipe
        )
        self.addCleanup(self.worker.terminate)
        self.session_id = str(uuid4())
        computer = self.prepared.computer
        proof = _mint_sequential_computer_currentness_from_prepared_resource(
            app_home=self.home,
            plugin_source_roots=self.profile.source_roots,
            mounted_runtime=self.profile.mounted_runtime,
            prepared_resource=computer._prepared_resource_for_currentness(),
            run_resource=computer,
            binding=self.claim.binding,
            authority_scope=self.claim.authority_scope,
        )
        self.live_arguments = dict(
            profile=self.profile,
            claim=self.claim,
            computer_proof=proof,
            worker=self.worker,
            session_id=self.session_id,
            storage=self.storage,
            expected_history=self.history,
            execution_facts=self.prepared.execution_facts,
        )

    def assert_grant_phase_reads(self, request, *, provider):
        from branespace.data_layer.transactions import admission_rows, fact_readers

        storage = RunStorage(provider, self.history)
        self.addCleanup(storage.close)
        for readonly, factory in ((True, storage.read), (False, storage.write)):
            # Snapshots and SQLite BEGIN IMMEDIATE permit reuse. These other
            # ordinary native writers lack a closed program/global exclusion.
            reusable = readonly or self.dialect == "sqlite"
            with factory("fixture_grant_phase") as phase:
                self.assertEqual(phase.scope is None, readonly)
                store = phase.session.scoped_permissions
                self.assertIsNotNone(getattr(store, "_retained_fact_binding", None))
                with (
                    patch.object(
                        admission_rows,
                        "_acquire_current_grant_set",
                        wraps=admission_rows._acquire_current_grant_set,
                    ) as batch,
                    patch.object(
                        fact_readers,
                        "_acquire_retained_grant",
                        wraps=fact_readers._acquire_retained_grant,
                    ) as scalar,
                    patch.object(
                        fact_readers,
                        "_acquire_retained_identity",
                        wraps=fact_readers._acquire_retained_identity,
                    ) as identities,
                ):
                    expected = store.get_current_set_with_event_revisions(grants=request.grants)
                    first = store.get_current_with_event_revision(**asdict(request.grants[0]))
                    identity = phase.session.local_identity.read()
                    native = phase.session.transactions._storage_phase
                    checkpoint = native.checkpoint(native.scope)
                    native.require_unchanged(native.scope, checkpoint)
                    self.assertEqual(
                        store.get_current_set_with_event_revisions(grants=request.grants), expected
                    )
                    self.assertEqual(
                        store.get_current_with_event_revision(**asdict(request.grants[0])), first
                    )
                    self.assertEqual(phase.session.local_identity.read(), identity)
                    self.assertEqual(identities.call_count, 1 if reusable else 2)
                    self.assertEqual(expected, (first,))
                    self.assertEqual(batch.call_count, 1 if reusable else 2)
                    self.assertEqual(scalar.call_count, 0 if reusable else 2)
                    absent = tuple(
                        replace(request.grants[0], capability_name=f"fixture.phase.absent.{i}")
                        for i in range(2)
                    )
                    meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                    with meter.enabled(), meter.measure("overlapping_grants"):
                        self.assertEqual(
                            store.get_current_set_with_event_revisions(
                                grants=(request.grants[0], absent[0])
                            ),
                            (first, (None, None)),
                        )
                        self.assertEqual(
                            store.get_current_set_with_event_revisions(grants=absent),
                            ((None, None), (None, None)),
                        )
                        self.assertEqual(
                            store.get_current_set_with_event_revisions(
                                grants=(absent[1], request.grants[0], absent[0])
                            ),
                            ((None, None), first, (None, None)),
                        )
                    self.assertTrue(meter.report()["valid"])
                    if self.dialect == "sqlite":
                        self.assertEqual(
                            meter.report()["windows"]["overlapping_grants"]["product"]["execute"], 2
                        )
                    self.assertEqual(batch.call_count, 3 if reusable else 5)
                    expected_calls = (
                        (request.grants, (absent[0],), (absent[1],))
                        if reusable
                        else (
                            request.grants,
                            request.grants,
                            (request.grants[0], absent[0]),
                            absent,
                            (absent[1], request.grants[0], absent[0]),
                        )
                    )
                    self.assertEqual(
                        tuple(call.args[1] for call in batch.call_args_list), expected_calls
                    )

    def current_boundary(self, scope, selected, *, phase):
        return self.outer.read_current_boundary(scope, selected, phase=phase)

    def execute(self, *, session_id=None):
        self.request = AgentRunRequest.from_sequential_payload(
            self.prepared.prepare_result.plan.payload["request"]
        )
        self.envelope = ModelEnvelope(self)
        semantic = _semantic(
            self.prepared,
            self.claim,
            self.computer_plan,
            self.request,
            self.custody,
            self.session_id if session_id is None else session_id,
        )
        return self.worker.execute(semantic_input=semantic, host_callbacks=self.envelope)


class SelectedWorkerContract(SelectedWorkerFixture):
    def publish_unrelated_plugin(self, *, activate):
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activate_plugin,
            enable_plugin,
            install_plugin,
        )
        from tests.support.extensions.runtime_loading import write_manifest

        plugin_id = "fixture.unrelated.publication"
        write_manifest(self.root / plugin_id / "plugin.json", plugin_id=plugin_id, entrypoint=None)
        values = dict(
            home=self.home,
            plugin_id=plugin_id,
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        install_plugin(plugin_source_roots=(self.root,), **values)
        if activate:
            enable_plugin(**values)
            self.assertTrue(activate_plugin(plugin_source_roots=(self.root,), **values).activated)

    def assert_model_after_unrelated_plugin(self, *, activate):
        self.arrange()
        mounted = self.profile.mounted_runtime
        self.publish_unrelated_plugin(activate=activate)
        self.execute()
        self.assertIs(self.profile.mounted_runtime, mounted)
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.COMPLETED])
        self.assertEqual(len(self.envelope.frames), 1)

    def test_unrelated_plugin_install_preserves_mounted_worker_model_turn(self):
        self.assert_model_after_unrelated_plugin(activate=False)

    def test_unrelated_plugin_activation_preserves_mounted_worker_model_turn(self):
        self.assert_model_after_unrelated_plugin(activate=True)

    def test_model_resource_resolution_runs_outside_storage(self):
        self.arrange()
        catalog = self.outer._computer._catalog
        inspect_resource = catalog.inspect_bound_resource
        phases = []

        def resolve(owner, **values):
            phases.append(self.storage._phase)
            self.assertIsNone(self.storage._phase)
            return inspect_resource(**values)

        with patch.object(type(catalog), "inspect_bound_resource", resolve):
            self.execute()
        self.assertEqual(phases, [None])
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.COMPLETED])
        self.assertEqual(len(self.envelope.frames), 1)

    def test_resource_resolver_revocation_still_prevents_model_dispatch(self):
        self.arrange()
        catalog = self.outer._computer._catalog
        inspect_resource = catalog.inspect_bound_resource
        resolved = []

        def revoke(owner, **values):
            self.assertIsNone(self.storage._phase)
            prepared = inspect_resource(**values)
            self.revoke_model()
            resolved.append(True)
            return prepared

        with (
            patch.object(type(catalog), "inspect_bound_resource", revoke),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(resolved, [True])
        self.assertEqual(self.requests(), [])
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.FAILED])
        self.assertEqual(self.envelope.frames, [])

    def test_computer_plugin_revocation_after_unrelated_change_blocks_model(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin

        self.arrange()
        self.publish_unrelated_plugin(activate=True)
        disable_plugin(
            home=self.home,
            storage_provider=self.provider,
            command_origin="local.cli",
            plugin_id=self.outer._computer._direct_binding.provider_plugin_id,
        )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())
        self.assertEqual(self.envelope.frames, [])

    def test_actual_worker_ready_checks_selected_turn_and_profile_without_effect(self):
        self.arrange()
        with self.storage.write("fixture_boundary") as phase:
            evidence = self.outer.read_current_boundary(phase.scope, (), phase=phase)
        self.assertIs(evidence.runtime, self.profile.agent.generation)
        self.assertEqual(self.outer._turn, self.claim_turn())
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_read_boundary_uses_its_owned_snapshot_for_profile_metadata(self):
        self.arrange()
        tracker = self.profile._configuration.lease._owner._tracker
        with (
            self.storage.read("fixture_owned_profile_read") as phase,
            patch.object(
                tracker, "changes_since", side_effect=AssertionError("independent Profile read")
            ),
        ):
            evidence = self.outer.read_current_boundary(None, (), phase=phase)
        self.assertIs(evidence.runtime, self.profile.agent.generation)
        self.assertEqual(self.requests(), [])

    def test_read_boundary_observes_revocation_after_previous_snapshot_closed(self):
        self.arrange()
        with self.storage.read("fixture_profile_before_revocation") as phase:
            self.outer.read_current_boundary(None, (), phase=phase)
        self.revoke_model()
        with (
            self.storage.read("fixture_profile_after_revocation") as phase,
            self.assertRaises(FunctionToolSessionUnavailable),
        ):
            self.outer.read_current_boundary(None, (), phase=phase)
        self.assertEqual(self.requests(), [])

    def test_custom_composition_keeps_independent_profile_observations(self):
        self.arrange()
        selected = type(self.outer._selected)
        composition = selected.composition
        tracker = self.profile._configuration.lease._owner._tracker

        def callback(owner, *args, **kwargs):
            return composition(owner, *args, **kwargs)

        with (
            self.storage.read("fixture_custom_profile_read") as phase,
            patch.object(selected, "composition", callback),
            patch.object(tracker, "changes_since", wraps=tracker.changes_since) as reads,
        ):
            self.outer.read_current_boundary(None, (), phase=phase)
        self.assertGreaterEqual(reads.call_count, 2)

    def test_custom_composition_cannot_change_profile_during_read(self):
        self.arrange()
        selected = type(self.outer._selected)
        composition = selected.composition

        def callback(owner, *args, **kwargs):
            result = composition(owner, *args, **kwargs)
            object.__setattr__(self.profile, "worker_settings", {"unexpected": True})
            return result

        with (
            self.storage.read("fixture_changed_profile_read") as phase,
            patch.object(selected, "composition", callback),
            self.assertRaises(FunctionToolSessionUnavailable),
        ):
            self.outer.read_current_boundary(None, (), phase=phase)
        self.assertEqual(self.requests(), [])

    def test_post_write_boundary_uses_fresh_readers_and_observes_grant_revocation(self):
        self.arrange()
        for revoked in (False, True):
            if revoked:
                self.revoke_model()
            with self.storage.write("fixture_post_write_authority") as phase:
                session, scope = phase.session, phase.scope
                session.events.append_in_current_transaction(
                    scope=scope,
                    event_type="fixture.unrelated",
                    source="fixture",
                    actor_id="fixture.operator",
                    payload={},
                )
                with (
                    patch.object(
                        session,
                        "read_function_tool_invocation_currentness",
                        side_effect=AssertionError("Cannot reuse initial admission after a write"),
                    ),
                    self.assertRaises(FunctionToolSessionUnavailable) if revoked else nullcontext(),
                ):
                    self.outer.read_current_boundary(scope, (), phase=phase)
        self.assertEqual(self.requests(), [])

    def test_real_worker_model_callback_checks_currentness_and_delivers_one_settled_move(self):
        self.arrange()
        self.execute()
        self.assertEqual(len(self.requests()), 1)
        (move,) = self.durable_moves()
        self.assertEqual(move.state, MoveState.COMPLETED)
        self.assertEqual(len(self.envelope.frames), 1)
        self.assertEqual(
            self.envelope.frames[0]["assistant_text"], model_fixture.existing.PRIVATE_OUTPUT
        )
        # This callback proof does not claim aggregate terminalization/publication.
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_run(self.claim.run.id).state.value, "running")

    def test_ready_worker_cannot_authorize_an_out_of_session_model_effect(self):
        self.arrange()
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_terminated_worker_revokes_the_ready_boundary(self):
        self.arrange()
        self.worker.terminate()
        with (
            self.storage.write("fixture_boundary") as phase,
            self.assertRaises(FunctionToolSessionUnavailable),
        ):
            self.outer.read_current_boundary(phase.scope, (), phase=phase)
        self.assertEqual(self.requests(), [])

    def test_wrong_semantic_session_never_admits_a_move(self):
        self.arrange()
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute(session_id=str(uuid4()))
        self.assertEqual(self.durable_moves(), ())
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.envelope.frames, [])

    def test_fresh_revocation_prevents_worker_model_effect(self):
        self.arrange()
        self.revoke_model()
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.durable_moves(), ())
        self.assertEqual(self.requests(), [])

    def test_revocation_after_settlement_withholds_worker_frame(self):
        self.arrange()
        deliver = self.outer.require_frame_delivery_currentness

        def revoke(moves):
            self.revoke_model()
            return deliver(moves)

        with (
            patch.object(self.outer, "require_frame_delivery_currentness", revoke),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.durable_moves()[0].state, MoveState.COMPLETED)
        self.assertEqual(self.envelope.frames, [])

    def test_cancelled_turn_prevents_new_worker_effect(self):
        self.arrange()
        self.sessions.cancel_turn(
            session_id=self.turn.conversation_id,
            turn_id=self.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_changed_history_never_inherits_worker_custody(self):
        self.arrange()
        self.outer._selected.history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_replaced_participant_cannot_join_retained_currentness(self):
        self.arrange()

        def changed(acquire):
            @contextmanager
            def phase_with_foreign_participant(owner, operation):
                with (
                    acquire(owner, operation) as phase,
                    patch.object(phase.session, "scoped_permissions", foreign.scoped_permissions),
                ):
                    yield phase

            return phase_with_foreign_participant

        with (
            self.reopen().session() as foreign,
            patch.object(RunStorage, "read", changed(RunStorage.read)),
            patch.object(RunStorage, "write", changed(RunStorage.write)),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_canonical_second_turn_identity_is_not_hidden_by_projection(self):
        self.arrange()
        with self.reopen().session() as session, session.transaction() as scope:
            rows = session.function_tool_turns.for_run(
                job_id=self.claim.job.id, run_id=self.claim.run.id
            )
            bound = next(
                e for e in rows.lifecycle if e.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
            )
            session.events.append_in_current_transaction(
                scope=scope,
                event_type=bound.event_type,
                source=bound.source,
                actor_id=bound.actor_id,
                payload=dict(bound.payload) | {"turn_id": str(uuid4())},
            )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_missing_projection_cannot_erase_canonical_turn_custody(self):
        self.arrange()
        with self.reopen().session() as session, session.transaction():
            connection = session._connection
            # Corrupt only this disposable projection; canonical facts remain.
            placeholder = (
                "?"
                if getattr(
                    connection, "native_for_validation", lambda: connection
                )().__class__.__module__
                == "sqlite3"
                else "%s"
            )
            connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + placeholder,
                (self.turn.turn_id,),
            )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_retained_scope_is_unusable_after_the_admission_writer_ends(self):
        self.arrange()
        with self.storage.write("fixture_boundary") as phase:
            self.outer.read_current_boundary(phase.scope, (), phase=phase)
        with self.assertRaises(TransactionScopeError):
            self.outer._selected.require(phase)
        self.assertEqual(self.requests(), [])

    def test_selected_constructor_requires_exact_history_and_one_composition(self):
        self.arrange()
        for changes in (
            {"expected_history": None},
            {"connection": object()},
            {"transactions": object()},
            {"storage": None},
        ):
            with (
                self.subTest(changes=tuple(changes)),
                self.assertRaises((TypeError, ValueError, FunctionToolSessionUnavailable)),
                self.live_arguments["storage"].read("test.run.initialize") as phase,
            ):
                FunctionToolRunCurrentness(phase=phase, **(self.live_arguments | changes))

    def test_constructor_refuses_expired_or_foreign_initialization_phase(self):
        self.arrange()
        with self.storage.read("expired.initialize") as expired:
            pass
        other = RunStorage(self.provider, self.history)
        self.addCleanup(other.close)
        with other.read("foreign.initialize") as foreign:
            for phase in (expired, foreign):
                with self.subTest(phase=phase.operation), self.assertRaises(TransactionScopeError):
                    FunctionToolRunCurrentness(phase=phase, **self.live_arguments)

    def test_computer_preparation_preserves_other_native_and_cancellation_gates(self):
        self.arrange()
        operation_id = str(uuid4())
        prepared = self.outer.prepare_computer_operation(
            storage=self.storage,
            delegation=self.claim.delegation,
            run_id=self.claim.run.id,
            operation_id=operation_id,
        )
        self.addCleanup(
            self.mounted.computer_resources.revoke_prepared_resource,
            prepared._prepared_resource_for_currentness(),
        )
        self.assertEqual(prepared.operation_id, operation_id)
        self.assertEqual(prepared.binding, self.claim.binding.computer_binding)
        for role in (
            SequentialMoveRole.MEMORY_RECALL,
            SequentialMoveRole.IMAGE_GENERATION,
            SequentialMoveRole.WEB_SEARCH,
            SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
        ):
            with self.subTest(role=role), self.assertRaises(FunctionToolSessionUnavailable):
                self.outer._require_retained_role(role)
        with self.assertRaises(FunctionToolSessionUnavailable):
            self.outer._for_live_cancellation(host=None, reservation=None, storage=self.storage)
        self.outer.close()
        with patch("sqlite3.connect", side_effect=AssertionError("unselected lifecycle")):
            self.assertIs(
                self.outer.inspect_lifecycle_currentness(
                    phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
                    job=self.claim.job,
                    run=self.claim.run,
                    delegation=self.claim.delegation,
                    storage_phase=None,
                ),
                SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            )
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())
        self.assertFalse(self.source.computer_calls.exists())

    def test_run_join_rejects_invalid_ids_and_returns_no_unbound_turn(self):
        self.arrange()
        with self.storage.read("fixture_run_join") as phase:
            for bad in (None, False, "", "foreign"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    phase.session.function_tool_turns.for_run(job_id=bad, run_id=self.claim.run.id)
            self.assertIsNone(
                phase.session.function_tool_turns.for_run(
                    job_id=str(uuid4()),
                    run_id=str(uuid4()),
                )
            )

    def test_read_phase_shares_detached_turn_facts_and_next_phase_sees_cancellation(self):
        self.arrange()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.storage.read("fixture_turn_reuse") as phase:
            first = self.outer._selected.turn(
                job_id=self.claim.job.id, run_id=self.claim.run.id, phase=phase
            )
            expected = first.turn
            with meter.enabled(), meter.measure("context_events"):
                context = phase.session.function_tool_turns.context_events(expected.turn_id)
            self.assertEqual(len(context), 1)
            self.assertEqual(context[0].payload["turn_id"], expected.turn_id)
            # A consumer must not be able to poison another reader's facts.
            object.__setattr__(first, "turn", replace(expected, reason="consumer copy"))
            with meter.enabled(), meter.measure("same_phase"):
                second = self.outer._selected.turn(
                    job_id=self.claim.job.id, run_id=self.claim.run.id, phase=phase
                )
            self.assertEqual(second.turn, expected)
            self.assertIsNot(second, first)
        report = meter.report()
        calls = report["windows"].get("same_phase", {}).get("product", {})
        self.assertTrue(report["valid"])
        self.assertEqual(calls.get("execute", 0), 0)
        self.assertEqual(calls.get("executemany", 0), 0)
        self.assertEqual(report["windows"]["context_events"]["product"]["execute"], 1)

        self.sessions.cancel_turn(
            session_id=self.turn.conversation_id,
            turn_id=self.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        with self.storage.read("fixture_turn_after_cancel") as phase:
            changed = phase.session.function_tool_turns.for_run(
                job_id=self.claim.job.id, run_id=self.claim.run.id
            )
            self.assertEqual(changed.turn.state.value, "cancellation_requested")
            self.assertNotEqual(changed.turn, expected)

    def claim_turn(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.turns.get(self.turn.turn_id)


class InvocationRowsContract:
    def test_read_phase_shares_detached_invocation_facts_but_next_phase_reads_again(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.data_layer.agent_custody.currentness import invocation_graph

        self.arrange()
        request = self.invocation_request()
        observed = self.enterContext(
            PreparationObservations(
                provider=self.storage.provider, history=self.history, require_local=lambda: None
            )
        )
        with self.storage.read("fixture_prompt_history") as phase:
            observed.read_in_session(
                phase.session, "fixture.history", lambda: (), dependency="history"
            )
        with patch.object(invocation_graph, "_read", wraps=invocation_graph._read) as acquire:
            acquisitions = 0
            for open_phase in (self.storage.read, self.storage.write) * 2:
                with open_phase("fixture_same_phase_graph") as phase:
                    read = phase.session.read_function_tool_invocation_currentness
                    first = read(request, scope=phase.scope)
                    payload = dict(first.job.payload)
                    object.__setattr__(first.job, "payload", {"consumer": "changed"})
                    second = read(request, scope=phase.scope)
                    self.assertEqual(second.job.payload, payload)
                    # Independent writer getters retain their original fresh
                    # graph acquisition on every engine. Only a read snapshot
                    # shares its facts; the explicit invocation-parent owner is
                    # tested separately below, with its original 2/3 guards.
                    acquisitions += 1 if phase.scope is None else 2
                    self.assertEqual(acquire.call_count, acquisitions)
                    self.assertIsNot(first.turn, second.turn)

    def test_invocation_facts_match_original_writer_and_readback_without_reopening(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            invocation_parent_rows,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.arrange()
        request = self.invocation_request()
        for name, open_phase in (
            ("writer", lambda: self.storage.write("fixture_invocation")),
            ("readback", self.storage._tool_revalidation_readback),
            ("read", lambda: self.storage.read("fixture_invocation")),
        ):
            rows = None
            with self.subTest(owner=name), open_phase() as phase:
                session = phase.session
                expected = (
                    session.runtime.get_job(request.job_id),
                    session.runtime.get_run(request.run_id),
                    session.sequential_delegations.get(request.delegation_id),
                    self.outer._selected.turn(
                        job_id=request.job_id, run_id=request.run_id, phase=phase
                    ),
                )
                with (
                    patch.object(
                        type(self.provider),
                        "session",
                        side_effect=AssertionError("reopened provider"),
                    ),
                    patch.object(
                        session,
                        "observe_core_writer_reads",
                        side_effect=AssertionError("unnecessary reuse clock"),
                    ),
                ):
                    native_phase = session.transactions._storage_phase
                    # SQLite stamps are local; network witness assertions remain unchanged.
                    native_method = "checkpoint" if self.dialect == "sqlite" else "_observe"
                    if native_phase is not None and self.dialect == "sqlite":
                        self.assertIsNotNone(session.transactions._phase_guard)
                        self.assertTrue(session.transactions._phase_guard_active)
                    with (
                        nullcontext()
                        if native_phase is None
                        else patch.object(
                            native_phase,
                            native_method,
                            wraps=getattr(native_phase, native_method),
                        )
                    ) as native:
                        facts = session.read_function_tool_invocation_currentness(
                            request, scope=phase.scope
                        )
                        if native is not None:
                            native.assert_not_called()
                    self.assertEqual((facts.job, facts.run, facts.delegation, facts.turn), expected)
                    self.assertEqual(facts.private_turn, facts.turn.turn)
                    self.assertIsNot(facts.private_turn, facts.turn.turn)
                    self.assertEqual(facts.revision, session._expected_revision)
                    self.assertIsNot(facts.revision, session._expected_revision)
                    with invocation_parent_rows(self.outer, phase) as rows:
                        self.assertIsNotNone(rows)
                        observed = []
                        acquire = session.read_function_tool_invocation_currentness

                        def capture(*args, _acquire=acquire, _observed=observed, **kwargs):
                            value = _acquire(*args, **kwargs)
                            _observed.append(value)
                            return value

                        with (
                            patch.object(
                                session, "read_function_tool_invocation_currentness", capture
                            ),
                            (
                                nullcontext()
                                if native_phase is None
                                else patch.object(
                                    native_phase,
                                    native_method,
                                    wraps=getattr(native_phase, native_method),
                                )
                            ) as boundary_native,
                        ):
                            first = self.outer._rows(phase=phase, row_read=rows)
                            payload = dict(observed[0].job.payload)
                            object.__setattr__(observed[0].job, "payload", {"fixture": "discard"})
                            second = self.outer._rows(phase=phase, row_read=rows)
                            if boundary_native is not None:
                                # The first acquisition checks the supplied callback boundary;
                                # reuse checks the original checkpoint once.
                                self.assertEqual(boundary_native.call_count, 2)
                            isolated = rows.read()
                            self.assertEqual(isolated.job.payload, payload)
                            object.__setattr__(
                                isolated.job, "payload", {"fixture": "consumer edit"}
                            )
                            self.assertEqual(rows.read().job.payload, payload)
                        self.assertEqual(len(observed), 1)
                        self.assertEqual(first, second)
                        self.assertIsNot(first, second)
                    self.assertIsNone(rows.facts)
                with self.assertRaises(TransactionScopeError):
                    session.read_function_tool_invocation_currentness(request, scope=object())
            if rows is not None:
                with self.assertRaises(TransactionScopeError):
                    rows.read()

    def test_read_invocation_rejects_foreign_and_expired_native_checkpoints(self):
        from copy import copy

        self.arrange()
        request = self.invocation_request()
        with self.storage.read("fixture_read_checkpoint") as phase:
            session, transactions = phase.session, phase.session.transactions
            checkpoint = transactions.phase_checkpoint(None)
            foreign = copy(transactions)
            with self.assertRaises(TransactionScopeError):
                foreign.phase_checkpoint(None)
            with self.assertRaises(TransactionScopeError):
                foreign.require_phase_unchanged(None, checkpoint)
            with self.assertRaises(TransactionScopeError):
                session.read_function_tool_invocation_currentness(
                    request,
                    scope=None,
                    checkpoint=(object(), checkpoint[1]),
                )
            with self.assertRaises(TransactionScopeError):
                transactions.accept_phase_owned_writes(None)
        with self.assertRaises(TransactionScopeError):
            transactions.require_phase_unchanged(None, checkpoint)
        with (
            self.storage.read("fixture_fresh_read_checkpoint") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            phase.session.read_function_tool_invocation_currentness(
                request,
                scope=None,
                checkpoint=checkpoint,
            )

    def test_invocation_rows_reject_same_history_revision_rebase(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            invocation_parent_rows,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.arrange()
        with self.storage.write("fixture_revision") as phase:
            session = phase.session
            with invocation_parent_rows(self.outer, phase) as rows:
                first = rows.read()
                revision = replace(first.revision, revision=first.revision.revision + 1)
                # A matching history never authorizes a new provider revision.
                with (
                    patch.object(session, "_expected_revision", revision),
                    self.assertRaises((CoreStorageUnavailable, TransactionScopeError)),
                ):
                    rows.read()
                acquire = session.read_function_tool_invocation_currentness

                def rebase(*args, **kwargs):
                    return replace(acquire(*args, **kwargs), revision=revision)

                with (
                    patch.object(session, "read_function_tool_invocation_currentness", rebase),
                    self.assertRaisesRegex(TransactionScopeError, "reader changed"),
                ):
                    rows.read()
                for invalid in (
                    None,
                    replace(
                        revision,
                        identity=replace(
                            revision.identity,
                            store_id=str(uuid4()),
                        ),
                    ),
                ):
                    with self.assertRaises(ValueError):
                        replace(first, revision=invalid)

    def test_invocation_callback_write_cannot_rebase_the_supplied_checkpoint(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            invocation_parent_rows,
        )

        self.arrange()
        with self.storage.read("fixture_before_callback") as phase:
            before = phase.session.events.head_sequence()
        with (
            self.assertRaises(TransactionScopeError),
            self.storage.write("fixture_changed_callback") as phase,
            invocation_parent_rows(self.outer, phase) as rows,
        ):
            first = rows.read()
            phase.session.events.append_in_current_transaction(
                scope=phase.scope,
                event_type="fixture.callback_change",
                source="fixture",
                actor_id=None,
                payload={},
            )
            # The same original checkpoint reaches the acquisition. A new
            # checkpoint here would incorrectly admit the callback's mutation.
            with patch.object(rows, "require_facts", wraps=rows.require_facts) as validate:
                try:
                    rows.read()
                finally:
                    validate.assert_not_called()
            self.assertIsNotNone(first)
        with self.storage.read("fixture_after_callback") as phase:
            self.assertEqual(phase.session.events.head_sequence(), before)

    def test_invocation_acquisition_rejects_revision_change_during_read(self):
        from importlib import import_module

        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.arrange()
        with self.storage.write("fixture_revision_change") as phase:
            session = phase.session
            adapter = import_module(type(session).__module__)._INVOCATION_GRAPH
            acquire, revision = adapter.acquire, session._expected_revision

            def replace_revision(*args, **kwargs):
                facts = acquire(*args, **kwargs)
                session._expected_revision = replace(revision, revision=revision.revision + 1)
                return facts

            try:
                with (
                    patch.object(adapter, "acquire", replace_revision),
                    self.assertRaises((CoreStorageUnavailable, TransactionScopeError)),
                ):
                    session.read_function_tool_invocation_currentness(
                        self.invocation_request(),
                        scope=phase.scope,
                    )
            finally:
                session._expected_revision = revision

    def test_invocation_acquisition_rejects_guard_revision_replacement(self):
        self.arrange()
        with self.storage.write("fixture_exit_guard") as phase:
            session = phase.session
            require, revision = session.require_participants, session._expected_revision
            calls = 0

            def replace_after_validation(scope):
                nonlocal calls
                require(scope)
                calls += 1
                if calls == 2:
                    session._expected_revision = replace(revision, revision=revision.revision + 1)

            try:
                with (
                    patch.object(session, "require_participants", replace_after_validation),
                    self.assertRaisesRegex(TransactionScopeError, "original owner"),
                ):
                    session.read_function_tool_invocation_currentness(
                        self.invocation_request(),
                        scope=phase.scope,
                    )
            finally:
                session._expected_revision = revision


class SQLiteWorkerCurrentnessTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLWorkerCurrentnessTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_selected_worker_proof_never_opens_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")):
            self.test_real_worker_model_callback_checks_currentness_and_delivers_one_settled_move()

    def test_native_run_join_uses_job_and_run_correlation_indexes(self):
        self.arrange()
        statements = []

        def record(query, params=None):
            if query.startswith("SELECT DISTINCT (payload_json"):
                statements.append((query, params))
            return original(query, params)

        with self.storage.read("fixture_correlation_indexes") as phase:
            connection = phase.session._connection
            original = connection.execute
            with patch.object(connection, "execute", side_effect=record):
                phase.session.function_tool_turns.for_run(
                    job_id=self.claim.job.id, run_id=self.claim.run.id
                )
            # Index eligibility only; no production-scale plan claim.
            connection.execute("SET LOCAL enable_seqscan=off")
            self.assertEqual(len(statements), 2)
            for (query, params), indexes in zip(
                statements,
                (
                    ("computer_quarantine_job_event",),
                    ("events_run_type_sequence", "events_runtime_run_lineage"),
                ),
                strict=True,
            ):
                plan = json.dumps(
                    connection.execute("EXPLAIN (FORMAT JSON) " + query, params).fetchall()
                )
                # Migration 0030 adds an explicit-C Run correlation index;
                # either applicable Run index is a valid access path here.
                self.assertTrue(any(f'"Index Name": "{index}"' in plan for index in indexes), plan)


class _NativeWorkerFixture:
    def setUp(self):
        from tests.integration.agents.function_tools.storage.test_currentness_facts import (
            _NativeFactsFixture,
        )

        self.setup_worker(_NativeFactsFixture.setup_selected_fixture)

    def reopen(self):
        return self.native_facts.provider()


class MySQLWorkerCurrentnessTests(
    _NativeWorkerFixture, SelectedWorkerContract, MySQLRestoreFixture
):
    fixture_type = MySQLRestoreFixture


class OracleWorkerCurrentnessTests(
    _NativeWorkerFixture, SelectedWorkerContract, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture


class SQLServerWorkerCurrentnessTests(
    _NativeWorkerFixture, SelectedWorkerContract, SQLServerRestoreFixture
):
    fixture_type = SQLServerRestoreFixture
