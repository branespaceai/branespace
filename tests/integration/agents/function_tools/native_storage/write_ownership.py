"""Portable authority and receipt checks for Context, Run and turn writers."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.terminal import integrity
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
    AgentSessionOutcomeUnknown,
)
from branespace.app.services.agents.sessions.lifecycle import completion
from branespace.app.services.agents.sessions.runtime import function_tool_execution
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.models.context import journal
from branespace.data_layer.agent_custody.terminal import command as terminal_command
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
    turn_event_payload,
)
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_GENERATION_USED,
    CONTEXT_OPERATION_STARTED,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
    TransactionScopeError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService


class ContextWriteOwnershipContract:
    def test_model_entry_rechecks_context_revoked_by_participant_resolver(self):
        from branespace.app.services.agents.tools.execution import model
        from branespace.app.services.extensions.runtime.facets.computer_facets import (
            ComputerResourceResolverReference,
        )
        from branespace.app.services.models.context.provider import BoundCompactionProvider

        custody, captured, contexts, revoked = self.consume(), [], [], []
        initialize, resolve = BoundCompactionProvider.__init__, ComputerResourceResolverReference.resolve
        capture = model.capture_model_input

        def initialized(owner, **kwargs):
            initialize(owner, **kwargs)
            contexts.append(owner)

        def before_admission(*args, **kwargs):
            capture(*args, **kwargs)
            captured.append(True)

        def resolved(resolver):
            result = resolve(resolver)
            if captured and not revoked:
                owner = contexts[-1]
                self._revoke_context_test_grant(owner.caller, "context.compact", owner.authority)
                revoked.append(True)
            return result

        with (patch.object(BoundCompactionProvider, "__init__", initialized),
              patch.object(model, "capture_model_input", before_admission),
              patch.object(ComputerResourceResolverReference, "resolve", resolved)):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.requests(), [])

    def test_native_request_handoff_rechecks_model_grant(self):
        self._assert_native_handoff_revocation(model=True)

    def test_native_request_handoff_rechecks_context_grant(self):
        self._assert_native_handoff_revocation(model=False)

    def _assert_native_handoff_revocation(self, *, model):
        from branespace.app.services.governance.connection_context import ProviderInvocationContext
        from branespace.app.services.models.context.measurement import ModelMeasurementSession
        from branespace.app.services.models.context.provider import BoundCompactionProvider

        custody = self.consume()
        consume, handed, revoked, owners = ProviderInvocationContext.consume_prepared_model_request, [], [], []
        owner_type = ModelMeasurementSession if model else BoundCompactionProvider
        initialize = owner_type.__init__

        def initialized(owner, *args, **kwargs):
            initialize(owner, *args, **kwargs)
            owners.append(owner)

        def revoke_then_consume(context, *args, **kwargs):
            owner = owners[-1]
            self._revoke_context_test_grant(
                owner.envelope.caller_plugin_id if model else owner.caller,
                "model.infer" if model else "context.compact",
                owner.scope if model else owner.authority,
            )
            revoked.append(True)
            result = consume(context, *args, **kwargs)
            handed.append(True)
            return result

        with (patch.object(owner_type, "__init__", initialized),
              patch.object(ProviderInvocationContext, "consume_prepared_model_request", revoke_then_consume)):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertEqual(handed, [])
        self.assertEqual(self.source.requests(), [])
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)

    def _terminal_turn_values(self, session, scope, turn):
        event = session.events.append_in_current_transaction(
            scope=scope, event_type="kernel.conversation.turn.outcome_unknown",
            actor_id="local.node.operator", source=AGENT_SESSION_TURN_EVENT_SOURCE,
            payload=turn_event_payload({
                "turn_id": turn.turn_id, "conversation_id": turn.conversation_id,
                "previous_revision": turn.revision, "reason_code": "fixture_unknown",
                "agent_run_invocation_id": turn.agent_run_invocation_id,
                "job_id": turn.job_id, "run_id": turn.run_id, "move_id": turn.move_id,
            }),
        )
        return dict(
            turn_id=turn.turn_id, expected_revision=turn.revision,
            state=AgentSessionTurnState.OUTCOME_UNKNOWN, expected_state=turn.state,
            event_id=event.id, event_sequence=event.sequence,
            reason_code="fixture_unknown", reason="Fixture has no terminal effect evidence.",
            timestamp=turn.updated_at, agent_run_invocation_id=turn.agent_run_invocation_id,
            job_id=turn.job_id, run_id=turn.run_id, move_id=turn.move_id,
        )

    def test_direct_turn_settlement_uses_exact_admitted_writer_scope(self):
        turn = self.consume()._turn
        with (self.provider.phase_session() as owner,
              owner.admitted_transaction() as (session, scope, _)):
            values = self._terminal_turn_values(session, scope, turn)
            with self.assertRaises(TransactionScopeError):
                session.turns.mark_terminal(scope=object(), **values)
            terminal = session.turns.mark_terminal(scope=scope, **values)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), terminal)
            self.assertEqual(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)

    def test_direct_turn_settlement_cannot_acknowledge_an_unowned_write(self):
        turn = self.consume()._turn
        with (self.assertRaises(TransactionScopeError),
              self.provider.phase_session() as owner,
              owner.admitted_transaction() as (session, scope, _)):
            values = self._terminal_turn_values(session, scope, turn)
            session.events.append(
                event_type="test.unowned.turn_write", actor_id=None, source="fixture", payload={},
            )
            session.turns.mark_terminal(scope=scope, **values)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
            self.assertEqual(reader.events.list_events_by_type(
                event_types=("test.unowned.turn_write",)), ())

    def test_steering_after_model_claim_waits_for_a_later_round(self):
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )

        custody, start, inserted = self.consume(), FunctionToolModelMoves._start, []
        text = "steering committed after this round's input observation"

        def claimed(owner, *args):
            result = start(owner, *args)
            turn = owner._bound.session._turn
            inserted.append(PendingInputs(
                self.home, execution=PersonalExecutionStorage(self.provider),
            ).enqueue(session_id=turn.conversation_id, input_id=str(uuid4()), mode="steer",
                target_turn_id=turn.turn_id,
                command={"family": "steer", "submission": {"text": text}}))
            return result

        with patch.object(FunctionToolModelMoves, "_start", claimed):
            self.assert_published(self.execute(custody))
        self.assertEqual(len(inserted), 1)
        self.assertNotIn(text, repr(self.source.requests()))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.events.list_events_by_type(
                event_types=("kernel.conversation_inputs.model_context.selected",)), ())

    def test_native_preparation_revocation_blocks_the_next_effect(self):
        from branespace.app.services.models.context.measurement import ModelMeasurementSession

        custody = self.consume()
        initialize, prepare = ModelMeasurementSession.__init__, ModelMeasurementSession.prepare
        revoked, returned = [], []

        def initialize_measurement(owner, *args, **kwargs):
            initialize(owner, *args, **kwargs)
            native = owner.handler.model_request_preparer

            def measured(envelope, context):
                result = native(envelope, context)
                self._revoke_context_test_grant(envelope.caller_plugin_id, "model.infer", owner.scope)
                revoked.append(True)
                return result

            owner.handler = replace(owner.handler, model_request_preparer=measured)

        def prepared(owner, *args, **kwargs):
            result = prepare(owner, *args, **kwargs)
            returned.append(result)
            return result

        with (patch.object(ModelMeasurementSession, "__init__", initialize_measurement),
              patch.object(ModelMeasurementSession, "prepare", prepared)):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertEqual(len(returned), 1)  # Internal facts returned; no subsequent disclosure.
        # The existing worker protocol conservatively loses the known failure
        # classification on model-grant revocation. This also occurs before this
        # change; it must still withhold inference and all Context publication.
        self.assertEqual(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(self.source.requests(), [])
        self._assert_context_not_published()

    def test_compactor_return_revocation_blocks_publication(self):
        from branespace.app.services.models.context.provider import BoundCompactionProvider

        custody, invoke, revoked = self.consume(), BoundCompactionProvider.invoke, []

        def compact(owner, *args):
            result = invoke(owner, *args)
            self._revoke_context_test_grant(owner.caller, "context.compact", owner.authority)
            revoked.append(True)
            return result

        with patch.object(BoundCompactionProvider, "invoke", compact):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertEqual(turn.state, AgentSessionTurnState.FAILED)
        self.assertEqual(self.source.requests(), [])
        self._assert_context_not_published()

    def _revoke_context_test_grant(self, caller, capability, authority):
        with self.provider.session() as writer:
            result = ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer,
            ).revoke(caller_plugin_id=caller, capability_name=capability,
                risk_class=RiskClass.HIGH, authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest, actor_id="fixture.admin")
        self.assertTrue(result.grant_found)
        self.assertFalse(result.already_revoked)

    def _assert_context_not_published(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,))), 1)
            self.assertEqual(reader.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)), ())

    def test_turn_publication_owns_one_acquisition_and_one_run_proof(self):
        from branespace.app.services.agents.runs.function_tools.inspection import runs

        custody = self.consume()
        complete, inspect = completion.complete_sequential_turn, runs._inspect_rows
        active, acquisitions, proofs = [], [], []

        def counted(acquire):
            @contextmanager
            def opened(provider, **kwargs):
                if active:
                    acquisitions.append(True)
                with acquire(provider, **kwargs) as owner:
                    yield owner
            return opened

        def publish(**kwargs):
            active.append(True)
            try:
                return complete(**kwargs)
            finally:
                active.pop()

        def inspect_once(rows):
            if active:
                proofs.append(True)
            return inspect(rows)

        with ExitStack() as patches:
            for name in ("session", "phase_session", "_resource_read_phase"):
                acquire = getattr(type(self.provider), name, None)
                if acquire is not None:
                    patches.enter_context(patch.object(type(self.provider), name, counted(acquire)))
            patches.enter_context(patch.object(completion, "complete_sequential_turn", publish))
            patches.enter_context(patch.object(runs, "_inspect_rows", inspect_once))
            patches.enter_context(patch.object(function_tool_execution, "inspect_function_tool_run",
                side_effect=AssertionError("Publication opened another Run inspection")))
            self.assert_published(self.execute(custody))
        self.assertEqual((acquisitions, proofs), ([True], [True]))

    def test_turn_publication_receipt_mutation_rolls_back_output(self):
        self._turn_publication_failure("receipt_mutation")

    def test_turn_publication_proof_mutation_rolls_back_output(self):
        self._turn_publication_failure("proof_mutation")

    def test_turn_publication_forged_result_rolls_back_output(self):
        self._turn_publication_failure("forged_result")

    def test_turn_publication_commit_ack_loss_preserves_output_without_replay(self):
        self._turn_publication_failure("lost_ack")

    def test_turn_publication_cleanup_failure_preserves_output_without_replay(self):
        self._turn_publication_failure("cleanup")

    def test_turn_publication_honors_late_owner_cancellation(self):
        custody, complete, requests = self.consume(), completion.complete_sequential_turn, []

        def cancel(**kwargs):
            claimed = kwargs["claimed"]
            self.sessions.cancel_turn(session_id=claimed.conversation_id, turn_id=claimed.turn_id,
                command_origin="local.cli", authority_scope=f"app_home:{self.home}",
                idempotency_key=str(uuid4()))
            requests.append(True)
            return complete(**kwargs)

        with patch.object(completion, "complete_sequential_turn", cancel):
            turn = self.execute(custody)
        self.assertEqual(requests, [True])
        self.assertEqual(turn.state, AgentSessionTurnState.CANCELLED)
        self._assert_turn_publication(turn, published=False)

    def _turn_publication_failure(self, failure):
        custody = self.consume()
        complete, proof = completion.complete_sequential_turn, completion._require_proven_sequential_completion
        receipt = completion.require_function_tool_publication_receipt
        publish = completion.publish_sequential_output_in_current_transaction
        acquire = type(self.provider).phase_session
        active, attempts, errors = [], [], []

        def invoke(**kwargs):
            active.append(True)
            try:
                return complete(**kwargs)
            except AgentSessionError as exc:
                errors.append(exc)
                raise
            finally:
                active.pop()

        def mutate(session):
            attempts.append(failure)
            session.events.append(event_type="fixture.publication_validator_mutated",
                source="fixture.publication", actor_id=None, payload={})

        def prove(**kwargs):
            rows = proof(**kwargs)
            if failure == "proof_mutation":
                mutate(kwargs["storage"])
            return rows

        def written(context, **kwargs):
            terminal = publish(context, **kwargs)
            if failure == "forged_result":
                attempts.append(failure)
                return replace(terminal, latest_event_id=str(uuid4()))
            return terminal

        def validate(context, **kwargs):
            receipt(context, **kwargs)
            if failure == "receipt_mutation":
                mutate(context.session)

        @contextmanager
        def opened(provider, **kwargs):
            with acquire(provider, **kwargs) as owner:
                yield owner
            if active and failure in {"lost_ack", "cleanup"}:
                attempts.append(failure)
                error = (TransactionCommitOutcomeUnknownError if failure == "lost_ack"
                         else TransactionCommittedCleanupError)
                raise error("synthetic turn publication acknowledgement failure")

        with (patch.object(completion, "complete_sequential_turn", invoke),
              patch.object(completion, "_require_proven_sequential_completion", prove),
              patch.object(completion, "publish_sequential_output_in_current_transaction", written),
              patch.object(completion, "require_function_tool_publication_receipt", validate),
              patch.object(type(self.provider), "phase_session", opened)):
            turn = self.execute(custody)
        self.assertEqual(attempts, [failure])
        self.assertEqual(len(errors), 1)
        committed = failure in {"lost_ack", "cleanup"}
        if committed:
            self.assertIsInstance(errors[0], AgentSessionOutcomeUnknown)
            # Exceptional fresh classification can recover the committed result;
            # no effect or publication write is repeated to obtain it.
            self.assertEqual(turn.state, AgentSessionTurnState.COMPLETED)
            if failure == "cleanup":
                self.assertIsInstance(errors[0].__cause__, TransactionCommittedCleanupError)
        else:
            self.assertEqual(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self._assert_turn_publication(turn, published=committed)

    def _assert_turn_publication(self, turn, *, published):
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"])
        view = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(bool(view.output_text_blocks), published)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            events = reader.events.list_events_by_type(event_types=(AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,))
            self.assertEqual(len(events), int(published))
            self.assertEqual(reader.events.list_events_by_type(
                event_types=("fixture.publication_validator_mutated",)), ())
            rows = reader.function_tool_turns.by_id(turn.turn_id)
            self.assertEqual(rows.turn, turn)

    def test_model_settlement_owns_receipt_and_context_lineage(self):
        custody = self.consume()
        self.assertFalse(hasattr(RunStorage, "model_move_receipt"))
        settle = FunctionToolModelMoves._settle
        active, acquired = [], []

        def counted(acquire):
            @contextmanager
            def opened(provider, **kwargs):
                if active:
                    acquired.append(True)
                with acquire(provider, **kwargs) as owner:
                    yield owner
            return opened

        def settling(owner, *args, **kwargs):
            active.append(True)
            try:
                return settle(owner, *args, **kwargs)
            finally:
                active.pop()

        with ExitStack() as patches:
            for name in ("phase_session", "_resource_read_phase"):
                acquire = getattr(type(self.provider), name, None)
                if acquire is not None:
                    patches.enter_context(patch.object(type(self.provider), name, counted(acquire)))
            patches.enter_context(patch.object(FunctionToolModelMoves, "_settle", settling))
            patches.enter_context(patch.object(journal.ContextJournal, "record_model_use",
                side_effect=AssertionError("Context lineage opened its own writer")))
            self.assert_published(self.execute(custody))
        self.assertEqual(acquired, [True])
        self._assert_model_context_settlement(committed=True)

    def test_model_settlement_receipt_mutation_rolls_back_lineage(self):
        self._model_settlement_failure("mutation")

    def test_model_settlement_invalid_receipt_rolls_back_lineage(self):
        self._model_settlement_failure("invalid_receipt")

    def test_model_settlement_lineage_failure_rolls_back_terminal(self):
        self._model_settlement_failure("lineage")

    def test_model_settlement_ack_loss_preserves_lineage_without_replay(self):
        self._model_settlement_failure("lost_ack")

    def test_model_revocation_after_response_preserves_lineage_and_blocks_delivery(self):
        custody = self.consume()
        settle = FunctionToolModelMoves._settle
        attempts = []

        def revoked(owner, *args, **kwargs):
            attempts.append(True)
            bound, scope = owner._bound, owner._bound.admission.model_scope
            with self.provider.session() as writer:
                result = ScopedPermissionGrantService(
                    grants=writer.scoped_permissions, events=writer.events, transactions=writer,
                ).revoke(caller_plugin_id=bound.identity.agent_provider_plugin_id,
                    capability_name="model.infer", risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=scope.schema_id, authority_scope_digest=scope.digest,
                    actor_id="fixture.admin")
            self.assertTrue(result.grant_found)
            self.assertFalse(result.already_revoked)
            return settle(owner, *args, **kwargs)

        with patch.object(FunctionToolModelMoves, "_settle", revoked):
            turn = self.execute(custody)
        self.assertEqual(attempts, [True])
        self.assertEqual(len(self.source.requests()), 1)
        # The existing worker protocol classifies this withheld callback as
        # uncertain. Its known model outcome and lineage must still be durable.
        self.assertEqual(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        view = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertFalse(view.output_text_blocks)
        self._assert_model_context_settlement(committed=True)

    def _model_settlement_failure(self, failure):
        custody = self.consume()
        receipt = FunctionToolModelMoves._read_receipt
        lineage = journal.ContextJournal.record_model_use_in_session
        write = RunStorage.write
        attempts = []

        def inspected(owner, *args, **kwargs):
            value = receipt(owner, *args, **kwargs)
            if failure in {"mutation", "invalid_receipt"}:
                attempts.append(failure)
                if failure == "mutation":
                    kwargs["phase"].session.events.append(event_type="fixture.receipt_mutated",
                        source="fixture.context", actor_id=None, payload={})
                else:
                    value = replace(value, trace=())
            return value

        def linked(owner, *args, **kwargs):
            lineage(owner, *args, **kwargs)
            if failure == "lineage":
                attempts.append(failure)
                raise ValueError("synthetic lineage failure after write")

        @contextmanager
        def writer(owner, operation):
            with write(owner, operation) as phase:
                yield phase
            if operation == "model_move_settle" and failure == "lost_ack":
                attempts.append(failure)
                raise TransactionCommitOutcomeUnknownError("synthetic settlement acknowledgement loss")

        with (patch.object(FunctionToolModelMoves, "_read_receipt", inspected),
              patch.object(journal.ContextJournal, "record_model_use_in_session", linked),
              patch.object(RunStorage, "write", writer)):
            turn = self.execute(custody)
        self.assertEqual(attempts, [failure])
        self.assertEqual(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(self.memory_log.read_text().splitlines(), ["recall provider call sentinel"])
        self._assert_model_context_settlement(committed=failure == "lost_ack")

    def _assert_model_context_settlement(self, *, committed):
        from branespace.kernel.domain.model_context.persistence import GENERATION_MODEL_INPUT
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        )

        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            terminal = reader.events.list_events_by_type(event_types=(MODEL_INVOCATION_COMPLETED_EVENT_TYPE,))
            uses = reader.events.list_events_by_type(event_types=(CONTEXT_GENERATION_USED,))
            self.assertEqual(len(terminal), int(committed))
            self.assertEqual(len(uses), int(committed))
            self.assertEqual(reader.events.list_events_by_type(event_types=("fixture.receipt_mutated",)), ())
            if committed:
                self.assertEqual(uses[0].payload["terminal_event_id"], terminal[0].id)
                links = reader.relations.read_adjacency_window(
                    anchor_target_type="event", anchor_target_id=terminal[0].id,
                    relation_type=GENERATION_MODEL_INPUT, limit=2,
                )
                self.assertEqual(len(links), 1)

    def test_context_writers_use_one_acquisition_and_one_authority_decision(self):
        custody = self.consume()
        begin, publish = journal.ContextJournal.begin.__func__, journal.ContextJournal.publish
        acquire = type(self.provider).phase_session
        active, acquisitions, decisions = [], [], []

        @contextmanager
        def counted(provider, **kwargs):
            if active:
                acquisitions.append(active[-1])
            with acquire(provider, **kwargs) as owner:
                if active:
                    owner._confirmation_factory = lambda: self.fail("writer opened independent confirmation")
                yield owner

        def authorized(name, authority):
            def check(session, *, scope):
                self.assertEqual(active, [name])
                session.require_participants(scope)
                decisions.append(name)
                return authority(session, scope=scope)
            return check

        def start(cls, **kwargs):
            active.append("begin")
            try:
                kwargs["require_authority"] = authorized("begin", kwargs["require_authority"])
                return begin(cls, **kwargs)
            finally:
                active.pop()

        def settle(owner, *args, **kwargs):
            active.append("publish")
            try:
                kwargs["require_authority"] = authorized("publish", kwargs["require_authority"])
                return publish(owner, *args, **kwargs)
            finally:
                active.pop()

        with (patch.object(type(self.provider), "phase_session", counted),
              patch.object(journal.ContextJournal, "begin", classmethod(start)),
              patch.object(journal.ContextJournal, "publish", settle)):
            self.assert_published(self.execute(custody))
        self.assertEqual(acquisitions, ["begin", "publish"])
        self.assertEqual(decisions, ["begin", "publish"])

    def test_context_revocation_before_begin_blocks_operation(self):
        self._context_writer_failure("begin", "revoke")

    def test_context_revocation_before_publication_blocks_model(self):
        self._context_writer_failure("publish", "revoke")

    def test_context_begin_authority_mutation_rolls_back(self):
        self._context_writer_failure("begin", "mutate")

    def test_context_publication_authority_mutation_rolls_back(self):
        self._context_writer_failure("publish", "mutate")

    def test_context_begin_lost_acknowledgement_withholds_dispatch(self):
        self._context_writer_failure("begin", "lost_ack")

    def test_context_publication_lost_acknowledgement_withholds_dispatch(self):
        self._context_writer_failure("publish", "lost_ack")

    def _context_writer_failure(self, stage, failure):
        custody = self.consume()
        original = (journal.ContextJournal.begin.__func__ if stage == "begin"
                    else journal.ContextJournal.publish)
        attempts = []

        def intercepted(owner, *args, **kwargs):
            attempts.append(stage)
            self.assertEqual(attempts, [stage])
            authority = kwargs["require_authority"]
            if failure == "revoke":
                bound = authority.__self__
                with self.provider.session() as writer:
                    result = ScopedPermissionGrantService(
                        grants=writer.scoped_permissions, events=writer.events, transactions=writer,
                    ).revoke(caller_plugin_id=bound.caller, capability_name="context.compact",
                        risk_class=RiskClass.HIGH, authority_scope_schema_id=bound.authority.schema_id,
                        authority_scope_digest=bound.authority.digest, actor_id="fixture.admin")
                self.assertTrue(result.grant_found)
                self.assertFalse(result.already_revoked)
            elif failure == "mutate":
                def changed(session, *, scope):
                    authority(session, scope=scope)
                    session.events.append(event_type="fixture.context_authority_changed",
                        source="fixture.context", actor_id=None, payload={})
                kwargs["require_authority"] = changed
            if failure != "lost_ack":
                return original(owner, *args, **kwargs)
            transaction = journal._journal_transaction

            @contextmanager
            def lost(*args, **options):
                with transaction(*args, **options) as value:
                    yield value
                raise TransactionCommitOutcomeUnknownError("synthetic Context acknowledgement loss")

            with patch.object(journal, "_journal_transaction", lost):
                return original(owner, *args, **kwargs)

        method = classmethod(intercepted) if stage == "begin" else intercepted
        with patch.object(journal.ContextJournal, "begin" if stage == "begin" else "publish", method):
            turn = self.execute(custody)
        self.assertEqual(attempts, [stage])
        self.assertEqual(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN if failure == "lost_ack"
                         else AgentSessionTurnState.FAILED)
        self.assertEqual(self.source.requests(), [])
        # Known failed Runs retain their separately authorized Observe lane.
        # Uncertain Context persistence cannot close the Run or start Observe.
        self.assertEqual(self.memory_log.read_text().splitlines(), ["recall provider call sentinel"]
                         + ([] if failure == "lost_ack" else ["observe provider call sentinel"]))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            starts = reader.events.list_events_by_type(event_types=(CONTEXT_OPERATION_STARTED,))
            publications = reader.events.list_events_by_type(event_types=(CONTEXT_GENERATION_PUBLISHED,))
            self.assertEqual(len(starts), int(stage == "publish" or failure == "lost_ack"))
            self.assertEqual(len(publications), int(stage == "publish" and failure == "lost_ack"))
            self.assertEqual(reader.events.list_events_by_type(
                event_types=("fixture.context_authority_changed",)), ())


class TerminalReceiptOwnershipContract:
    def test_recall_result_handoff_does_not_reauthorize_internal_value(self):
        from branespace.app.services.memory.operation_invocations import recall_execution

        custody = self.consume()
        with patch.object(recall_execution, "_profile_reveal_result_state",
                          side_effect=AssertionError("internal Recall handoff opened authority")) as reveal:
            self.assert_published(self.execute(custody))
        self.assertEqual(reveal.call_count, 0)

    def test_recall_revoked_after_provider_return_settles_but_never_reaches_worker(self):
        self._recall_return_change("grant")

    def test_recall_settings_changed_after_provider_return_withholds_worker_delivery(self):
        self._recall_return_change("settings")

    def _recall_return_change(self, change):
        from branespace.app.runtime.agent_worker import session as worker_session
        from branespace.app.services.extensions.management.settings import replace_plugin_settings
        from branespace.app.services.memory.operation_invocations.recall_context import (
            _MemoryRecallContextController,
        )
        from branespace.kernel.domain.memory.memory_operation_invocations import (
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        )
        from tests.integration.agents.function_tool_preparation.coordinators import (
            test_memory as memory_fixture,
        )

        custody, changes, deliveries, enqueued = self.consume(), [], [], []
        freeze = _MemoryRecallContextController.freeze
        send = worker_session._send_host_callback_result
        binding = self.prepared.binding.payload

        def returned(controller):
            result = freeze(controller)
            if not changes and change == "grant":
                with self.reopen().session() as writer:
                    changed = ScopedPermissionGrantService(
                        grants=writer.scoped_permissions, events=writer.events, transactions=writer,
                    ).revoke(
                        actor_id="fixture.admin", caller_plugin_id=binding["agent_provider_plugin_id"],
                        capability_name="memory.recall", risk_class=RiskClass.HIGH,
                        authority_scope_schema_id="memory.recall.authority_scope.v1",
                        authority_scope_digest=binding["memory_recall_authority_scope_digest"],
                    )
                self.assertTrue(changed.grant_found)
                self.assertFalse(changed.already_revoked)
                changes.append(change)
            elif not changes and change == "settings":
                plugin_id = memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    settings = reader.settings.get(plugin_id=plugin_id)
                document = dict(settings.settings)
                document["retention_target"] = {
                    "provider_id": self.document.model_provider_id,
                    "model_id": self.document.model_id,
                }
                self.assertNotEqual(document, settings.settings)
                replace_plugin_settings(
                    home=self.home, plugin_source_roots=(self.root,), plugin_id=plugin_id,
                    expected_revision=settings.revision, command_origin="local.cli",
                    runtime_snapshot=self.generation, storage_provider=self.provider,
                    settings=document,
                )
                changes.append(change)
            return result

        def delivery(**values):
            if values["request"].operation == "memory_recall":
                deliveries.append(True)
                enqueue = values["send_operation_result"]

                def observed(*args, **kwargs):
                    enqueued.append(True)
                    return enqueue(*args, **kwargs)

                values["send_operation_result"] = observed
            return send(**values)

        with (patch.object(_MemoryRecallContextController, "freeze", returned),
              patch.object(worker_session, "_send_host_callback_result", delivery)):
            turn = self.execute(custody)
        self.assertEqual(changes, [change])
        self.assertEqual(deliveries, [True])
        self.assertEqual(enqueued, [])
        self.assertEqual(self.source.requests(), [])
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (outcome,) = reader.events.list_events_by_type(
                event_types=(MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,),
                capability_name="memory.recall",
            )
            self.assertEqual(outcome.payload["outcome_state"], "success")
            (move,) = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(move.state.value, "completed")

    def test_terminal_writer_reads_prefix_once_and_uses_native_write_results(self):
        fence = integrity.SequentialAgentRunTerminalIntegrityFence
        before, receipt = fence.require_terminalizable_in_current_transaction, fence.require_terminal_readback
        apply = terminal_command.apply_sequential_terminal
        inventories, commands = [], []

        def inspect(owner, **values):
            with patch.object(integrity, "_require_lifecycle_facts",
                              wraps=integrity._require_lifecycle_facts) as reads:
                result = before(owner, **values)
            inventories.append(reads.call_count)
            return result

        def applied(session, command, **values):
            result = apply(session, command, **values)
            commands.append(command)
            # These exact native results already belong to this writer. Its
            # remaining receipt validation must not fetch them or the Move list.
            for repository, name in (
                (session.runtime, "get_job"), (session.runtime, "get_run"),
                (session.runtime, "list_moves_for_run"),
                (session.sequential_delegations, "get"), (session.events, "get_event"),
            ):
                patches.enter_context(patch.object(repository, name,
                    side_effect=AssertionError("terminal receipt reread an owned result")))
            return result

        def validate(owner, **values):
            with patch.object(integrity, "_require_lifecycle_facts",
                              side_effect=AssertionError("terminal receipt repeated prefix scan")):
                return receipt(owner, **values)

        with ExitStack() as patches:
            patches.enter_context(patch.object(fence, "require_terminalizable_in_current_transaction", inspect))
            patches.enter_context(patch.object(fence, "require_terminal_readback", validate))
            patches.enter_context(patch.object(terminal_command, "apply_sequential_terminal", applied))
            turn = self.execute()
        self.assert_published(turn)
        self.assertEqual(inventories, [1])
        self.assertEqual(len(commands), 1)

    def test_terminal_native_event_mismatch_rolls_back_without_replay(self):
        self._require_terminal_result_mismatch("event")

    def test_terminal_native_parent_mismatch_rolls_back_without_replay(self):
        self._require_terminal_result_mismatch("parent")

    def _require_terminal_result_mismatch(self, kind):
        apply, commands = terminal_command._TerminalWrites.apply, []

        def changed(writer, command):
            result = apply(writer, command)
            commands.append(command)
            if kind == "event":
                return replace(result, event=replace(result.event, source="fixture.wrong_source"))
            return replace(result, run=replace(result.run, job_id="fixture.wrong_job"))

        with patch.object(terminal_command._TerminalWrites, "apply", changed):
            turn = self.execute()
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(len(commands), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_run(commands[0].run.id), commands[0].run)
            self.assertEqual(reader.runtime.get_job(commands[0].job.id), commands[0].job)
            self.assertEqual(reader.sequential_delegations.get(commands[0].delegation.delegation_id),
                             commands[0].delegation)

    def test_terminal_prefix_cannot_be_borrowed_by_another_scope(self):
        self._require_terminal_prefix_mismatch("scope")

    def test_terminal_prefix_rejects_changed_local_acknowledgements(self):
        self._require_terminal_prefix_mismatch("lifecycle")

    def test_terminal_prefix_cannot_be_consumed_twice(self):
        self._require_terminal_prefix_mismatch("repeat")

    def _require_terminal_prefix_mismatch(self, kind):
        fence = integrity.SequentialAgentRunTerminalIntegrityFence
        receipt, reached = fence.require_terminal_readback, []

        def changed(owner, **values):
            reached.append(values["run"].id)
            if kind == "scope":
                owner._validated_prefix = object(), owner._validated_prefix[1]
            elif kind == "repeat":
                receipt(owner, **values)
            else:
                values["lifecycle"] = replace(values["lifecycle"],
                    callback_return_count=values["lifecycle"].callback_return_count + 1)
            return receipt(owner, **values)

        with patch.object(fence, "require_terminal_readback", changed):
            turn = self.execute()
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(len(reached), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(reached[0]).state, RunState.RUNNING)

    def test_rejected_late_cancellation_preserves_the_completed_answer(self):
        self._assert_late_cancellation("missing")

    def test_stale_late_cancellation_still_settles_the_durable_request(self):
        self._assert_late_cancellation("stale")

    def test_late_revocation_after_model_completion_withholds_the_answer(self):
        self._assert_late_cancellation("revoked")

    def test_cancellation_reaps_returned_worker_before_normal_close(self):
        self._assert_late_cancellation("reaped")

    def _assert_late_cancellation(self, mode):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from branespace.app.runtime.agent_worker.session import (
            AgentRunSequentialWorkerBootstrapSession,
        )
        from branespace.app.services.agents.runs.function_tools.execution.host_session import (
            FunctionToolWorkerHostSession,
        )

        custody = self.consume()
        original_turn = custody._turn
        controls, futures, publications = [], [], []
        reserved, entered, release = Event(), Event(), Event()
        execute = AgentRunSequentialWorkerBootstrapSession.execute
        reserve = FunctionToolWorkerHostSession.reserve_cancellation_attempt
        publish = FunctionToolWorkerHostSession.publish_cancellation_result
        claim = FunctionToolWorkerHostSession.claim_cancellation_continuation

        def reserved_attempt(host):
            value = reserve(host)
            if value is not None:
                reserved.set()
            return value

        def cancel():
            if mode != "missing":
                self.sessions.cancel_turn(session_id=original_turn.conversation_id,
                    turn_id=original_turn.turn_id, command_origin="local.cli",
                    authority_scope=f"app_home:{self.home}", idempotency_key=str(uuid4()))
            revision = None
            if mode == "stale":
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    revision = reader.sequential_delegations.get(controls[0]._delegation.delegation_id).revision + 1
            return controls[0].cancel(reason_code="operator_cancelled",
                                      expected_delegation_revision=revision)

        def after_execute(worker, **values):
            result = execute(worker, **values)
            futures.append(pool.submit(cancel))
            self.assertTrue(reserved.wait(20))
            if mode == "reaped":
                self.assertTrue(entered.wait(20))
            return result

        def delayed(host, reservation, result):
            publications.append(result.state)
            entered.set()
            self.assertTrue(release.wait(20))
            return publish(host, reservation, result)

        def returned(host, **values):
            self.assertTrue(entered.wait(20))
            release.set()
            return claim(host, **values)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with (patch.object(AgentRunSequentialWorkerBootstrapSession, "execute", after_execute),
                  patch.object(FunctionToolWorkerHostSession, "reserve_cancellation_attempt", reserved_attempt),
                  patch.object(FunctionToolWorkerHostSession, "publish_cancellation_result", delayed),
                  patch.object(FunctionToolWorkerHostSession, "claim_cancellation_continuation", returned)):
                try:
                    turn = self.execute(custody, live_control_ready=controls.append)
                finally:
                    release.set()
            self.assertEqual(len(futures), 1)
            attempt = futures[0].result(timeout=20)
        self.assertEqual(attempt.state, {"missing": "unavailable", "stale": "revision_conflict",
                                        "revoked": "revoked", "reaped": "revoked"}[mode])
        self.assertEqual(publications, [attempt.state] + (["revoked"] if mode == "stale" else []))
        self.assertEqual(len(self.source.requests()), 1)
        if mode == "missing":
            self.assert_published(turn)
        else:
            self.assertIs(turn.state, AgentSessionTurnState.CANCELLED)
            self.assertIsNone(turn.output_message_id)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state,
                          RunState.COMPLETED if mode == "missing" else RunState.CANCELLED)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 2)
            self.assertEqual([move.state.value for move in moves], ["completed", "completed"])
        self.assertEqual(self.memory_log.read_text().splitlines(),
                         ["recall provider call sentinel", "observe provider call sentinel"])
