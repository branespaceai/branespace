"""Selected-engine contracts for Memory turn persistence and result delivery."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialComputerCurrentnessProof,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    SequentialAgentRunTerminalIntegrityFence,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialAgentRunTerminalizer,
)
from branespace.app.services.agents.runs.sequential.memory.execution import observation_adapter
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
)
from branespace.app.services.memory.operation_authority import invocation_events
from branespace.app.services.memory.operation_invocations import recall_execution
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE as INTENT,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE as OUTCOME,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService


class MemoryOwnershipContract:
    def test_recall_provider_entry_owns_parent_and_lane_read(self):
        custody, observed = self.consume(), []
        inspect = recall_execution._revalidate_memory_recall_profile_lane
        acquire = type(self.provider).phase_session

        def checked(**values):
            acquisitions = []

            def counted(provider, **kwargs):
                acquisitions.append(kwargs.get("readonly"))
                return acquire(provider, **kwargs)

            with (
                patch.object(type(self.provider), "phase_session", counted),
                patch.object(
                    type(self.provider),
                    "memory_pair_authority_facts",
                    side_effect=AssertionError("Parent opened an independent read"),
                ),
                patch.object(
                    type(self.provider),
                    "memory_participant_facts",
                    side_effect=AssertionError("Lane opened an independent read"),
                ),
            ):
                result = inspect(**values)
            observed.append((acquisitions, result))
            return result

        with patch.object(recall_execution, "_revalidate_memory_recall_profile_lane", checked):
            turn = self.execute(custody)
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(observed, [([True], None)])

    def test_consumed_launch_handoff_acquires_no_storage(self):
        custody = self.consume()
        with ExitStack() as patches:
            for name in ("session", "phase_session", "_resource_read_phase"):
                if getattr(type(self.provider), name, None) is not None:
                    patches.enter_context(
                        patch.object(
                            type(self.provider),
                            name,
                            side_effect=AssertionError("local launch handoff acquired storage"),
                        )
                    )
            prepared, _, claim, _ = custody._claim_for_worker_launch()
        self.assertIs(prepared, custody._prepared)
        self.assertIs(claim.binding, prepared.binding)
        self.assertFalse(self.memory_log.exists())
        self.assertEqual(self.source.requests(), [])

    def test_cancelled_turn_is_not_disclosed_after_local_launch_handoff(self):
        from branespace.app.runtime.agent_worker.session import (
            AgentRunSequentialWorkerBootstrapSession,
        )

        custody = self.consume()
        result = self.sessions.cancel_turn(
            session_id=self.turn.conversation_id,
            turn_id=self.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        self.assertEqual(result.turn.state, AgentSessionTurnState.CANCELLATION_REQUESTED)
        with patch.object(AgentRunSequentialWorkerBootstrapSession, "execute") as dispatch:
            turn = self.execute(custody)
        dispatch.assert_not_called()
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertFalse(self.memory_log.exists())
        self.assertEqual(self.source.requests(), [])

    def test_memory_fanout_claim_and_metadata_collection_acquire_no_storage(self):
        from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
            SequentialBoundMemoryRunCustody,
        )
        from branespace.app.services.memory.operation_coordination.profiles.coordination import (
            _PreparedMemoryProfileCoordination,
        )

        custody, active, visited = self.consume(), [], set()

        def guarded(acquire):
            @contextmanager
            def opened(provider, **kwargs):
                self.assertFalse(active, f"Memory metadata acquired storage: {active}")
                with acquire(provider, **kwargs) as owner:
                    yield owner

            return opened

        def local(method, name):
            def called(owner, **kwargs):
                active.append(name)
                visited.add(name)
                try:
                    return method(owner, **kwargs)
                finally:
                    active.pop()

            return called

        with ExitStack() as patches:
            for name in ("session", "phase_session", "_resource_read_phase"):
                acquire = getattr(type(self.provider), name, None)
                if acquire is not None:
                    patches.enter_context(patch.object(type(self.provider), name, guarded(acquire)))
            for owner_type, name in (
                (_PreparedMemoryProfileCoordination, "_claim_for_fanout"),
                (_PreparedMemoryProfileCoordination, "_fanout_inputs"),
                (SequentialBoundMemoryRunCustody, "_build_runtime_owners"),
            ):
                method = getattr(owner_type, name)
                patches.enter_context(patch.object(owner_type, name, local(method, name)))
            self.assert_published(self.execute(custody))
        self.assertEqual(visited, {"_claim_for_fanout", "_fanout_inputs", "_build_runtime_owners"})

    def test_worker_initialization_shares_profile_facts_without_resolving_computer_again(self):
        from branespace.app.services.agents.tools.preparation.profile import (
            PreparedFunctionToolProfile,
        )
        from branespace.app.services.extensions.runtime.facets.computer_facets import (
            ComputerResourceResolverReference,
        )

        read, observed = RunStorage.read, []

        @contextmanager
        def owned(storage, operation):
            with read(storage, operation) as phase:
                if operation != "run.initialize":
                    yield phase
                    return
                observed.append(phase)
                with (
                    patch.object(
                        PreparedFunctionToolProfile,
                        "_require_configuration_current",
                        side_effect=AssertionError("independent initial Profile read"),
                    ),
                    patch.object(
                        ComputerResourceResolverReference,
                        "resolve",
                        side_effect=AssertionError("resolver inside initialization snapshot"),
                    ),
                ):
                    yield phase

        with patch.object(RunStorage, "read", owned):
            self.assert_published(self.execute())
        self.assertEqual(len(observed), 1)

    def test_observe_corpus_callback_owns_frontend_and_writer_authority(self):
        from branespace.app.services.memory.operation_invocations.observe_context import (
            _MemoryObserveContextController,
        )

        custody, callbacks = self.consume(), []
        transaction = _MemoryObserveContextController._with_transaction

        def owned(controller, **values):
            acquisitions = []

            def counted(acquire):
                @contextmanager
                def opened(provider, **kwargs):
                    acquisitions.append(kwargs)
                    with acquire(provider, **kwargs) as owner:
                        yield owner

                return opened

            with ExitStack() as patches:
                for name in ("phase_session", "_resource_read_phase"):
                    acquire = getattr(type(self.provider), name, None)
                    if acquire is not None:
                        patches.enter_context(
                            patch.object(type(self.provider), name, counted(acquire))
                        )
                result = transaction(controller, **values)
            callbacks.append(len(acquisitions))
            return result

        with patch.object(_MemoryObserveContextController, "_with_transaction", owned):
            self.assert_published(self.execute(custody))
        self.assertEqual(callbacks, [1, 1])

    def test_observe_rejects_a_foreign_corpus_context_before_provider_entry(self):
        from branespace.app.services.memory.operation_invocations.observe_context import (
            _MemoryObserveContextController,
        )

        custody, constructed, database_calls = self.consume(), [], []
        initialize = _MemoryObserveContextController.__init__

        class ForeignContext:
            def with_transaction(_self, work):
                database_calls.append(work)
                raise AssertionError("A foreign context must never receive provider work")

        def substituted(controller, **values):
            values["provider_database"] = ForeignContext()
            constructed.append(True)
            return initialize(controller, **values)

        with patch.object(_MemoryObserveContextController, "__init__", substituted):
            turn = self.execute(custody)
        self.assertEqual(constructed, [True])
        self.assertEqual(database_calls, [])
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.observations[0].observation_lane_state, "failed")
        self.assertEqual(
            self.memory_log.read_text().splitlines(), ["recall provider call sentinel"]
        )

    def test_recall_revocation_during_inert_handle_preparation_blocks_provider(self):
        self._recall_entry_revocation("recall")

    def _recall_entry_revocation(self, role):
        custody, revoked = self.consume(), []
        prepare = recall_execution._prepare_memory_recall_profile_database_facet
        binding = self.prepared.binding.payload

        def prepare_then_revoke(**values):
            result = prepare(**values)
            with self.provider.session() as writer:
                changed = ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(
                    caller_plugin_id=binding["agent_provider_plugin_id"],
                    capability_name=f"memory.{role}",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=f"memory.{role}.authority_scope.v1",
                    authority_scope_digest=binding[f"memory_{role}_authority_scope_digest"],
                    actor_id="fixture.admin",
                )
            self.assertTrue(changed.grant_found)
            self.assertFalse(changed.already_revoked)
            revoked.append(True)
            return result

        with patch.object(
            recall_execution, "_prepare_memory_recall_profile_database_facet", prepare_then_revoke
        ):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertFalse(self.memory_log.exists())
        self.assertEqual(self.source.requests(), [])

    def test_embedding_owns_claim_and_settlement_without_helper_acquisitions(self):
        from branespace.app.services.models.embedding import bound_invocations
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )

        custody = self.consume()
        active, counts = [], []

        def counted(acquire):
            @contextmanager
            def opened(provider, **kwargs):
                if active:
                    counts[-1][1] += 1
                with acquire(provider, **kwargs) as owner:
                    yield owner

            return opened

        def owned(invoke, name):
            def call(owner, *args, **kwargs):
                counts.append([name, 0])
                active.append(True)
                try:
                    return invoke(owner, *args, **kwargs)
                finally:
                    active.pop()

            return call

        with ExitStack() as patches:
            for name in ("phase_session", "_resource_read_phase"):
                acquire = getattr(type(self.provider), name, None)
                if acquire is not None:
                    patches.enter_context(patch.object(type(self.provider), name, counted(acquire)))
            for name in ("claim", "settle"):
                patches.enter_context(
                    patch.object(
                        _BoundEmbeddingOperation,
                        name,
                        owned(getattr(_BoundEmbeddingOperation, name), name),
                    )
                )
            patches.enter_context(
                patch.object(
                    bound_invocations,
                    "_inspect_current_embedding_child",
                    side_effect=AssertionError("Embedding reopened child metadata/authority"),
                )
            )
            self.assert_published(self.execute(custody))
        self.assertEqual(counts, [["claim", 1], ["settle", 1]])

    def _revoke_embedding(self, operation):
        from branespace.app.services.models.embedding.bound_types import _scope_from_binding

        binding = operation.prepared.operation_binding_context
        authority = _scope_from_binding(binding)
        with self.provider.session() as writer:
            result = ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer
            ).revoke(
                caller_plugin_id=binding.caller_plugin_id,
                capability_name="model.embed",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="fixture.admin",
            )
        self.assertTrue(result.grant_found)
        self.assertFalse(result.already_revoked)

    def _embedding_facts(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return tuple(
                tuple(reader.events.list_events_by_type(event_types=(event_type,)))
                for event_type in (
                    "kernel.model.embedding.started",
                    "kernel.model.embedding.completed",
                )
            )

    def test_embedding_revoked_before_claim_never_dispatches(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )

        custody, revoked = self.consume(), []
        claim = _BoundEmbeddingOperation.claim

        def revoke(owner):
            self._revoke_embedding(owner)
            revoked.append(True)
            return claim(owner)

        with patch.object(_BoundEmbeddingOperation, "claim", revoke):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.requests(), [])
        self.assertEqual(self._embedding_facts(), ((), ()))

    def test_embedding_later_callback_rechecks_authority_after_claim(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )

        custody, checked = self.consume(), []
        claim = _BoundEmbeddingOperation.claim

        def later_callback(owner):
            state = claim(owner)
            self.assertIsNone(state)
            self.assertTrue(owner.current_for_callback())
            self._revoke_embedding(owner)
            self.assertFalse(owner.current_for_callback())
            checked.append(True)
            return "authority_denied"

        with patch.object(_BoundEmbeddingOperation, "claim", later_callback):
            turn = self.execute(custody)
        self.assertEqual(checked, [True])
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.requests(), [])
        self.assertEqual(tuple(map(len, self._embedding_facts())), (1, 0))

    def test_embedding_revoked_during_provider_call_preserves_outcome_and_withholds_vectors(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )

        custody, revoked = self.consume(), []
        settle = _BoundEmbeddingOperation.settle

        def revoke(owner, **values):
            self.assertEqual(values["state"], "succeeded")
            self._revoke_embedding(owner)
            revoked.append(True)
            return settle(owner, **values)

        with patch.object(_BoundEmbeddingOperation, "settle", revoke):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.requests(), [])
        self.assertEqual(tuple(map(len, self._embedding_facts())), (1, 1))

    def test_embedding_settlement_authority_error_preserves_outcome(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _EmbeddingOperationInputs,
        )

        custody, reads = self.consume(), []
        inspect = _EmbeddingOperationInputs.inspect

        def unavailable(inputs, session, scope):
            reads.append(True)
            if len(reads) == 2:
                raise RuntimeError("synthetic parent metadata unavailable")
            return inspect(inputs, session, scope)

        with patch.object(_EmbeddingOperationInputs, "inspect", unavailable):
            turn = self.execute(custody)
        self.assertEqual(reads, [True, True])
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.requests(), [])
        self.assertEqual(tuple(map(len, self._embedding_facts())), (1, 1))

    def _embedding_cleanup_loss(self, lost_at):
        from branespace.app.services.models.embedding import bound_operation

        custody, receipts = self.consume(), []
        clean = bound_operation._require_clean

        def lose(session):
            clean(session)
            receipts.append(True)
            if len(receipts) == lost_at:
                raise TransactionCommitOutcomeUnknownError(
                    "synthetic embedding acknowledgement loss"
                )

        with patch.object(bound_operation, "_require_clean", lose):
            turn = self.execute(custody)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(receipts), lost_at)
        self.assertEqual(self.source.requests(), [])
        self.assertEqual(tuple(map(len, self._embedding_facts())), (1, lost_at - 1))

    def test_embedding_claim_ack_loss_never_dispatches(self):
        self._embedding_cleanup_loss(1)

    def test_embedding_settlement_ack_loss_never_replays(self):
        self._embedding_cleanup_loss(2)

    def test_embedding_claim_validator_mutation_rolls_back(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _EmbeddingOperationInputs,
        )

        custody, inserted = self.consume(), []
        inspect = _EmbeddingOperationInputs.inspect

        def mutate(inputs, session, scope):
            state = inspect(inputs, session, scope)
            event = session.events.append_in_current_transaction(
                scope=scope,
                event_type="fixture.embedding_mutation",
                actor_id="fixture.admin",
                source="fixture",
                payload={},
            )
            inserted.append(event.id)
            return state

        with patch.object(_EmbeddingOperationInputs, "inspect", mutate):
            turn = self.execute(custody)
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(len(inserted), 1)
        self.assertEqual(self.source.requests(), [])
        self.assertEqual(self._embedding_facts(), ((), ()))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(inserted[0]))

    def test_run_terminal_owns_one_acquisition_without_helper_reads_or_resolution(self):
        custody = self.consume()
        terminal = SequentialAgentRunTerminalizer.terminalize_success
        active, acquisitions = [], []

        def counted(acquire):
            @contextmanager
            def entered(provider, **kwargs):
                if active:
                    acquisitions.append(True)
                with acquire(provider, **kwargs) as owner:
                    yield owner

            return entered

        def owned(owner, **values):
            active.append(True)
            try:
                with (
                    patch.object(
                        RunStorage,
                        "read",
                        side_effect=AssertionError("terminal helper reopened storage"),
                    ),
                    patch.object(
                        SequentialComputerCurrentnessProof,
                        "_prepare_mounted_resource",
                        side_effect=AssertionError("terminal resolved a new resource"),
                    ),
                ):
                    return terminal(owner, **values)
            finally:
                active.pop()

        with ExitStack() as patches:
            for name in ("phase_session", "_resource_read_phase"):
                acquire = getattr(type(self.provider), name, None)
                if acquire is not None:
                    patches.enter_context(patch.object(type(self.provider), name, counted(acquire)))
            patches.enter_context(
                patch.object(SequentialAgentRunTerminalizer, "terminalize_success", owned)
            )
            self.assert_published(self.execute(custody))
        self.assertEqual(acquisitions, [True])

    def test_turn_cancellation_before_terminal_writer_wins_without_replaying_effects(self):
        self._require_terminal_cancellation_wins(revoke_model=False)

    def test_turn_cancellation_precedes_revoked_model_at_terminal_writer(self):
        self._require_terminal_cancellation_wins(revoke_model=True)

    def _require_terminal_cancellation_wins(
        self,
        *,
        revoke_model,
        expected_state=AgentSessionTurnState.CANCELLED,
    ):
        custody = self.consume()
        writer, requested = RunStorage.terminal_commit_writer, []
        controls = []

        def ready(control):
            controls.append(control)
            self.assertFalse(control._currentness._turn_cancellation_requested())

        @contextmanager
        def cancel(owner):
            if not requested:
                self.sessions.cancel_turn(
                    session_id=self.turn.conversation_id,
                    turn_id=self.turn.turn_id,
                    command_origin="local.cli",
                    authority_scope=f"app_home:{self.home}",
                    idempotency_key=str(uuid4()),
                )
                requested.append(True)
                self.assertTrue(controls[0]._currentness._turn_cancellation_requested())
                if revoke_model:
                    binding = self.prepared.binding.payload
                    with self.reopen().session() as session:
                        revoked = ScopedPermissionGrantService(
                            grants=session.scoped_permissions,
                            events=session.events,
                            transactions=session,
                        ).revoke(
                            actor_id="fixture.admin",
                            caller_plugin_id=binding["agent_provider_plugin_id"],
                            capability_name="model.infer",
                            risk_class=RiskClass.HIGH,
                            authority_scope_schema_id=binding["model_authority_scope_schema_id"],
                            authority_scope_digest=binding["model_authority_scope_digest"],
                        )
                    self.assertTrue(revoked.grant_found)
                    self.assertFalse(revoked.already_revoked)
            with writer(owner) as phase:
                yield phase

        with (
            patch.object(RunStorage, "terminal_commit_writer", cancel),
            self._terminal_decisions() as decisions,
        ):
            turn = self.execute(custody, live_control_ready=ready)
        self.assertEqual(requested, [True])
        self.assertEqual(
            (decisions[0].state, decisions[0].reason_code),
            ("unavailable", "cancellation_requested"),
        )
        self.assertIs(turn.state, expected_state)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(
                reader.runtime.get_run(turn.run_id).state,
                RunState.CANCELLED
                if expected_state is AgentSessionTurnState.CANCELLED
                else RunState.RUNNING,
            )
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 2)
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        return turn

    def test_run_terminal_receipt_mutation_rolls_back_without_replaying_effects(self):
        custody = self.consume()
        receipt, inserted = SequentialAgentRunTerminalIntegrityFence.require_terminal_readback, []

        def mutate(fence, **values):
            receipt(fence, **values)
            event = fence._events.append_in_current_transaction(
                scope=values["scope"],
                event_type="fixture.terminal_receipt_mutation",
                actor_id="fixture.admin",
                source="fixture",
                payload={},
            )
            inserted.append(event.id)

        with patch.object(
            SequentialAgentRunTerminalIntegrityFence, "require_terminal_readback", mutate
        ):
            turn = self.execute(custody)
        self.assertEqual(len(inserted), 1)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.RUNNING)
            self.assertIsNone(reader.events.get_event(inserted[0]))

    def test_run_terminal_commit_ack_loss_withholds_publication_without_replay(self):
        custody = self.consume()
        writer, lost = RunStorage.terminal_commit_writer, []

        @contextmanager
        def lose_ack(owner):
            with writer(owner) as phase:
                yield phase
            lost.append(True)
            raise TransactionCommitOutcomeUnknownError(
                "synthetic terminal commit acknowledgement loss"
            )

        with patch.object(RunStorage, "terminal_commit_writer", lose_ack):
            turn = self.execute(custody)
        self.assertEqual(lost, [True])
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
        self.assertEqual(self.observations, [])

    def test_host_handoff_is_local_and_actual_delivery_owns_one_snapshot(self):
        custody = self.consume()
        delivery = FunctionToolRunCurrentness._delivery_facts
        accept = FunctionToolRunCurrentness.accept_callback_settlement
        active, counts, owners = [], [], []

        def counted(acquire):
            @contextmanager
            def entered(provider, **kwargs):
                if active:
                    counts[-1] += 1
                with acquire(provider, **kwargs) as owner:
                    yield owner

            return entered

        def observed(live, **values):
            active.append(True)
            counts.append(0)
            owners.append("frame")
            try:
                with (
                    patch.object(
                        RunStorage,
                        "read",
                        side_effect=AssertionError("delivery reopened Run storage"),
                    ),
                    patch.object(
                        type(live._computer),
                        "_prepare_mounted_resource",
                        side_effect=AssertionError("delivery resolved a new resource"),
                    ),
                ):
                    facts = delivery(live, **values)
                    self.assertIsNone(live._storage._phase)
                    return facts
            finally:
                active.pop()

        def accepted(live, **values):
            active.append(True)
            counts.append(0)
            owners.append("handoff")
            try:
                return accept(live, **values)
            finally:
                active.pop()

        with ExitStack() as patches:
            for name in ("phase_session", "_resource_read_phase"):
                acquire = getattr(type(self.provider), name, None)
                if acquire is not None:
                    patches.enter_context(patch.object(type(self.provider), name, counted(acquire)))
            patches.enter_context(
                patch.object(FunctionToolRunCurrentness, "_delivery_facts", observed)
            )
            patches.enter_context(
                patch.object(FunctionToolRunCurrentness, "accept_callback_settlement", accepted)
            )
            self.assert_published(self.execute(custody))
        self.assertEqual(
            list(zip(owners, counts, strict=True)),
            [("handoff", 0), ("frame", 1), ("handoff", 0), ("frame", 1)],
        )

    def test_substituted_acknowledged_move_cannot_pass_actual_frame_delivery(self):
        custody = self.consume()
        delivery = FunctionToolRunCurrentness.require_frame_delivery_currentness
        inspected = []

        def substituted(live, moves):
            inspected.append(moves[-1].id)
            return delivery(live, moves[:-1] + (replace(moves[-1], id=str(uuid4())),))

        with patch.object(
            FunctionToolRunCurrentness, "require_frame_delivery_currentness", substituted
        ):
            turn = self.execute(custody)
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(len(inspected), 1)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_move(inspected[0]).state, MoveState.COMPLETED)

    def test_revocation_after_model_staging_withholds_memory_turn_frame(self):
        custody = self.consume()
        delivery = FunctionToolWorkerHostSession.callback_delivery_window
        denied = []

        @contextmanager
        def revoked(host, *, operation, operation_ordinal):
            if operation == "tool_model_inference":
                self.assertIsNotNone(host._pending_frame)
                facts = host._currentness._execution_facts
                authority = facts.context_scope
                with self.provider.session() as writer:
                    result = ScopedPermissionGrantService(
                        grants=writer.scoped_permissions, events=writer.events, transactions=writer
                    ).revoke(
                        caller_plugin_id=facts.caller_plugin_id,
                        capability_name="model.infer",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id=authority.schema_id,
                        authority_scope_digest=authority.digest,
                        actor_id="fixture.admin",
                    )
                self.assertTrue(result.grant_found)
            with delivery(
                host, operation=operation, operation_ordinal=operation_ordinal
            ) as current:
                if not current:
                    denied.append(operation)
                yield current

        with (
            patch.object(FunctionToolWorkerHostSession, "callback_delivery_window", revoked),
            patch.object(FunctionToolWorkerHostSession, "_materialize_model_frame") as materialize,
        ):
            turn = self.execute(custody)
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(denied, ["tool_model_inference"])
        materialize.assert_not_called()
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 2)
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))

    def test_observe_outcome_substitution_cannot_enter_settlement(self):
        custody = self.consume()
        invoke = observation_adapter.SequentialADR121MemoryObserveOwner.invoke_once
        write, settlements = RunStorage.write, []

        def substituted(owner, **values):
            result = invoke(owner, **values)
            payload = dict(result.memory_outcome_payload)
            payload["operation_id"] = str(uuid4())
            return replace(result, memory_outcome_payload=payload)

        @contextmanager
        def counted(storage, operation):
            if operation == "memory_observation_terminal":
                settlements.append(operation)
            with write(storage, operation) as phase:
                yield phase

        with (
            patch.object(
                observation_adapter.SequentialADR121MemoryObserveOwner, "invoke_once", substituted
            ),
            patch.object(RunStorage, "write", counted),
        ):
            turn = self.execute(custody)
        self.assertEqual(settlements, [])
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(self.observations[0].observation_lane_state, "outcome_unknown")
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(OUTCOME,),
                    capability_name="memory.observe",
                ),
                (),
            )
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,),
                    run_id=turn.run_id,
                ),
                (),
            )

    def test_observe_grant_revoked_after_claim_still_blocks_provider(self):
        custody = self.consume()
        claim = observation_adapter.SequentialMemoryObservationLedger.append_claim_and_readback
        binding, revoked = self.prepared.binding.payload, []

        def revoke_after_claim(ledger, **values):
            result = claim(ledger, **values)
            self.assertEqual(result.state, "confirmed")
            with self.provider.session() as writer:
                changed = ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(
                    caller_plugin_id=binding["agent_provider_plugin_id"],
                    capability_name="memory.observe",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id="memory.observe.authority_scope.v1",
                    authority_scope_digest=binding["memory_observe_authority_scope_digest"],
                    actor_id="fixture.admin",
                )
            self.assertTrue(changed.grant_found)
            self.assertFalse(changed.already_revoked)
            revoked.append(True)
            return result

        with patch.object(
            observation_adapter.SequentialMemoryObservationLedger,
            "append_claim_and_readback",
            revoke_after_claim,
        ):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.observations[0].observation_lane_state, "failed")
        self.assertEqual(
            self.memory_log.read_text().splitlines(), ["recall provider call sentinel"]
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (intent,) = reader.events.list_events_by_type(
                event_types=(INTENT,),
                capability_name="memory.observe",
            )
            (outcome,) = reader.events.list_events_by_type(
                event_types=(OUTCOME,),
                operation_id=intent.payload["operation_id"],
            )
            self.assertEqual(outcome.payload["outcome_state"], "failed")

    def test_observe_writes_use_only_their_owning_transactions(self):
        custody = self.consume()
        append = invocation_events._append_memory_fact_in_transaction
        write, read, phases, writes, acquisitions = RunStorage.write, RunStorage.read, [], [], []

        @contextmanager
        def owned_write(storage, operation):
            if not operation.startswith("memory_observation_"):
                with write(storage, operation) as phase:
                    yield phase
                return
            acquire = type(storage.provider).phase_session

            @contextmanager
            def counted(provider, **values):
                acquisitions.append(operation)
                with acquire(provider, **values) as owner:
                    yield owner

            with (
                patch.object(type(storage.provider), "phase_session", counted),
                write(storage, operation) as phase,
            ):
                phases.append(phase)
                try:
                    yield phase
                finally:
                    phases.pop()

        def own_event(session, scope, **values):
            self.assertIs(session, phases[-1].session)
            self.assertIs(scope, phases[-1].scope)
            writes.append((phases[-1].operation, values["event_type"]))
            return append(session, scope, **values)

        @contextmanager
        def owned_receipt(storage, operation):
            self.assertNotIn(
                operation,
                {
                    "memory_observation_claim_readback",
                    "memory_observation_effect_readback",
                    "memory_observation_terminal_readback",
                    "memory_observe_provider_readback",
                },
            )
            with read(storage, operation) as phase:
                yield phase

        with (
            patch.object(invocation_events, "_append_memory_fact_in_transaction", own_event),
            patch.object(
                invocation_events,
                "_append_and_confirm",
                side_effect=AssertionError("independent Memory writer"),
            ),
            patch.object(RunStorage, "write", owned_write),
            patch.object(RunStorage, "read", owned_receipt),
        ):
            self.assert_published(self.execute(custody))
        self.assertEqual(
            writes, [("memory_observation_claim", INTENT), ("memory_observation_terminal", OUTCOME)]
        )
        self.assertEqual(acquisitions, ["memory_observation_claim", "memory_observation_terminal"])

    def test_memory_receipt_validator_write_rolls_back_before_observe(self):
        custody = self.consume()
        append = invocation_events._append_memory_fact_in_transaction
        validate, attempted = invocation_events._require_exact_event, []

        def own_event(session, scope, **values):
            def mutate(*args, **kwargs):
                validate(*args, **kwargs)
                if kwargs["expected"] is not None:
                    event = session.events.append(
                        event_type="tests.receipt.unexpected_write",
                        actor_id=None,
                        source="tests.receipt",
                        payload={},
                    )
                    attempted.append(event.id)

            with patch.object(invocation_events, "_require_exact_event", mutate):
                return append(session, scope, **values)

        with patch.object(invocation_events, "_append_memory_fact_in_transaction", own_event):
            turn = self.execute(custody)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(attempted), 1)
        self.assertEqual(self.observations[0].observation_lane_state, "not_recorded")
        self.assertEqual(
            self.memory_log.read_text().splitlines(), ["recall provider call sentinel"]
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            self.assertIsNone(reader.events.get_event(attempted[0]))
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(INTENT,),
                    capability_name="memory.observe",
                ),
                (),
            )
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,),
                    run_id=turn.run_id,
                ),
                (),
            )

    def test_observe_terminal_receipt_write_rolls_back_without_replaying_effect(self):
        custody = self.consume()
        write, sessions, attempted = RunStorage.write, [], []
        validate = observation_adapter._require_exact_observation_event

        @contextmanager
        def acquire(storage, operation):
            with write(storage, operation) as phase:
                sessions.append(phase.session)
                try:
                    yield phase
                finally:
                    sessions.pop()

        def mutate(actual, expected, **kwargs):
            validate(actual, expected, **kwargs)
            if kwargs["event_type"] == SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE:
                event = sessions[-1].events.append(
                    event_type="tests.receipt.unexpected_write",
                    actor_id=None,
                    source="tests.receipt",
                    payload={},
                )
                attempted.append(event.id)

        with (
            patch.object(RunStorage, "write", acquire),
            patch.object(observation_adapter, "_require_exact_observation_event", mutate),
        ):
            turn = self.execute(custody)
        self.assertEqual(len(attempted), 1)
        self.assertEqual(self.observations[0].observation_lane_state, "outcome_unknown")
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(attempted[0]))
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(OUTCOME,),
                    capability_name="memory.observe",
                ),
                (),
            )
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,),
                    run_id=turn.run_id,
                ),
                (),
            )

    def lose_observe_acknowledgement(self, event_type):
        custody = self.consume()
        write, lost = RunStorage.write, []
        operation = (
            "memory_observation_claim" if event_type == INTENT else "memory_observation_terminal"
        )

        @contextmanager
        def uncertain(storage, name):
            with write(storage, name) as phase:
                yield phase
                if name == operation:
                    (event,) = phase.session.events.list_events_by_type(
                        event_types=(event_type,),
                        capability_name="memory.observe",
                    )
                    lost.append(event.id)
            if name == operation:
                raise TransactionCommitOutcomeUnknownError("synthetic lost Memory receipt")

        with patch.object(RunStorage, "write", uncertain):
            turn = self.execute(custody)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(lost), 1)
        self.assertEqual(self.observations[0].observation_lane_state, "outcome_unknown")
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel"]
            + (["observe provider call sentinel"] if event_type == OUTCOME else []),
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNotNone(reader.events.get_event(lost[0]))
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            claims = reader.events.list_events_by_type(
                event_types=(SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,),
                run_id=turn.run_id,
            )
            terminals = reader.events.list_events_by_type(
                event_types=(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,),
                run_id=turn.run_id,
            )
            self.assertEqual(len(claims), 1)
            self.assertEqual(len(terminals), int(event_type == OUTCOME))

    def test_lost_observe_intent_acknowledgement_never_dispatches_observe(self):
        self.lose_observe_acknowledgement(INTENT)

    def test_lost_observe_outcome_acknowledgement_preserves_uncertainty_without_retry(self):
        self.lose_observe_acknowledgement(OUTCOME)

    def test_wrong_history_at_observe_intent_refuses_dispatch(self):
        custody = self.consume()
        write, mismatched = RunStorage.write, []

        @contextmanager
        def wrong_history(storage, operation):
            if operation != "memory_observation_claim":
                with write(storage, operation) as phase:
                    yield phase
                return
            acquire = type(storage.provider).phase_session

            @contextmanager
            def foreign(provider, **values):
                history, history_id = values["expected_history"], str(uuid4())
                values["expected_history"] = replace(
                    history,
                    identity=replace(history.identity, history_id=history_id),
                    history_id=history_id,
                )
                mismatched.append(True)
                with acquire(provider, **values) as owner:
                    yield owner

            with (
                patch.object(type(storage.provider), "phase_session", foreign),
                write(storage, operation) as phase,
            ):
                yield phase

        with patch.object(RunStorage, "write", wrong_history):
            turn = self.execute(custody)
        self.assertEqual(mismatched, [True])
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertNotEqual(self.observations[0].observation_lane_state, "succeeded")
        self.assertEqual(
            self.memory_log.read_text().splitlines(), ["recall provider call sentinel"]
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(INTENT,),
                    capability_name="memory.observe",
                ),
                (),
            )
