"""Portable authority and receipt checks for Context, Run and turn writers."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
    AgentSessionOutcomeUnknown,
)
from branespace.app.services.agents.sessions.lifecycle import completion
from branespace.app.services.agents.sessions.runtime import function_tool_execution
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.models.context import journal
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
        initialize, resolve = (
            BoundCompactionProvider.__init__,
            ComputerResourceResolverReference.resolve,
        )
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

        with (
            patch.object(BoundCompactionProvider, "__init__", initialized),
            patch.object(model, "capture_model_input", before_admission),
            patch.object(ComputerResourceResolverReference, "resolve", resolved),
        ):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.requests(), [])

    def test_native_request_handoff_rechecks_model_grant(self):
        self._assert_native_handoff_revocation(model=True)

    def test_native_request_handoff_rechecks_context_grant(self):
        self._assert_native_handoff_revocation(model=False)

    def test_native_handoff_reads_authority_once_without_repeating_role_callbacks(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.governance.connection_context import ProviderInvocationContext

        custody = self.consume()
        consume = ProviderInvocationContext.consume_prepared_model_request
        acquire = RunStorage.currentness_facts
        participants = SelectedFunctionToolCurrentness._require_participant_callbacks
        active, reads, callbacks, releases = [], [], [], []

        def release(context, *args, **kwargs):
            active.append(True)
            try:
                value = consume(context, *args, **kwargs)
                releases.append(True)
                return value
            finally:
                active.pop()

        def read(storage, request):
            if active:
                reads.append(request)
            return acquire(storage, request)

        def callback(owner, *args, **kwargs):
            callbacks.append(bool(active))
            return participants(owner, *args, **kwargs)

        with (
            patch.object(ProviderInvocationContext, "consume_prepared_model_request", release),
            patch.object(RunStorage, "currentness_facts", read),
            patch.object(
                SelectedFunctionToolCurrentness, "_require_participant_callbacks", callback
            ),
        ):
            self.assert_published(self.execute(custody))
        self.assertEqual(releases, [True])
        self.assertEqual(len(reads), 1)
        self.assertIsNotNone(reads[0].context)
        self.assertIn(False, callbacks, "Provider admission still resolves its participants")
        self.assertNotIn(True, callbacks, "Native release is not another role admission")
        self.assertEqual(len(self.source.requests()), 1)

    def test_native_request_handoff_denial_survives_reapproval(self):
        self._assert_native_handoff_revocation(model=True, reapprove=True)

    def _assert_native_handoff_revocation(self, *, model, reapprove=False):
        from branespace.app.services.governance.connection_context import ProviderInvocationContext
        from branespace.app.services.models.context.measurement import ModelMeasurementSession
        from branespace.app.services.models.context.provider import BoundCompactionProvider

        custody = self.consume()
        consume, handed, revoked, owners = (
            ProviderInvocationContext.consume_prepared_model_request,
            [],
            [],
            [],
        )
        restored = []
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
            try:
                result = consume(context, *args, **kwargs)
            finally:
                if reapprove:
                    authority = owner.scope
                    with self.provider.session() as writer:
                        restored.append(
                            ScopedPermissionGrantService(
                                grants=writer.scoped_permissions,
                                events=writer.events,
                                transactions=writer,
                            ).grant(
                                caller_plugin_id=owner.envelope.caller_plugin_id,
                                capability_name="model.infer",
                                risk_class=RiskClass.HIGH,
                                authority_scope_schema_id=authority.schema_id,
                                authority_scope=authority.payload,
                                authority_scope_digest=authority.digest,
                                actor_id="fixture.admin",
                            )
                        )
            handed.append(True)
            return result

        with (
            patch.object(owner_type, "__init__", initialized),
            patch.object(
                ProviderInvocationContext, "consume_prepared_model_request", revoke_then_consume
            ),
        ):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertEqual(len(restored), int(reapprove))
        self.assertEqual(handed, [])
        self.assertEqual(self.source.requests(), [])
        self.assertIs(turn.state, AgentSessionTurnState.FAILED)
        self.assertIsNone(turn.output_message_id)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            run = reader.runtime.get_run(turn.run_id)
            self.assertIs(run.state, RunState.FAILED)
            self.assertEqual(reader.runtime.get_job(run.job_id).state.value, run.state.value)
            self.assertEqual(
                [move.state.value for move in reader.runtime.list_moves_for_run(run.id)],
                ["completed", "failed"],
            )
            (closure,) = reader.events.list_events_by_type(
                event_types=("kernel.agent.run.sequential.failure_closed",)
            )
            self.assertEqual(closure.payload["reason_code"], "binding_or_authority_changed")

    def _terminal_turn_values(self, session, scope, turn):
        event = session.events.append_in_current_transaction(
            scope=scope,
            event_type="kernel.conversation.turn.outcome_unknown",
            actor_id="local.node.operator",
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            payload=turn_event_payload(
                {
                    "turn_id": turn.turn_id,
                    "conversation_id": turn.conversation_id,
                    "previous_revision": turn.revision,
                    "reason_code": "fixture_unknown",
                    "agent_run_invocation_id": turn.agent_run_invocation_id,
                    "job_id": turn.job_id,
                    "run_id": turn.run_id,
                    "move_id": turn.move_id,
                }
            ),
        )
        return dict(
            turn_id=turn.turn_id,
            expected_revision=turn.revision,
            state=AgentSessionTurnState.OUTCOME_UNKNOWN,
            expected_state=turn.state,
            event_id=event.id,
            event_sequence=event.sequence,
            reason_code="fixture_unknown",
            reason="Fixture has no terminal effect evidence.",
            timestamp=turn.updated_at,
            agent_run_invocation_id=turn.agent_run_invocation_id,
            job_id=turn.job_id,
            run_id=turn.run_id,
            move_id=turn.move_id,
        )

    def test_direct_turn_settlement_uses_exact_admitted_writer_scope(self):
        turn = self.consume()._turn
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            values = self._terminal_turn_values(session, scope, turn)
            with self.assertRaises(TransactionScopeError):
                session.turns.mark_terminal(scope=object(), **values)
            terminal = session.turns.mark_terminal(scope=scope, **values)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), terminal)
            self.assertEqual(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)

    def test_direct_turn_settlement_cannot_acknowledge_an_unowned_write(self):
        turn = self.consume()._turn
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            values = self._terminal_turn_values(session, scope, turn)
            session.events.append(
                event_type="test.unowned.turn_write",
                actor_id=None,
                source="fixture",
                payload={},
            )
            session.turns.mark_terminal(scope=scope, **values)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
            self.assertEqual(
                reader.events.list_events_by_type(event_types=("test.unowned.turn_write",)), ()
            )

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
            inserted.append(
                PendingInputs(
                    self.home,
                    execution=PersonalExecutionStorage(self.provider),
                ).enqueue(
                    session_id=turn.conversation_id,
                    input_id=str(uuid4()),
                    mode="steer",
                    target_turn_id=turn.turn_id,
                    command={"family": "steer", "submission": {"text": text}},
                )
            )
            return result

        with patch.object(FunctionToolModelMoves, "_start", claimed):
            self.assert_published(self.execute(custody))
        self.assertEqual(len(inserted), 1)
        self.assertNotIn(text, repr(self.source.requests()))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=("kernel.conversation_inputs.model_context.selected",)
                ),
                (),
            )

    def test_native_preparation_revocation_blocks_the_next_effect(self):
        self._assert_known_preparation_revocation(reapprove=False)

    def test_reapproval_cannot_erase_a_known_preparation_revocation(self):
        self._assert_known_preparation_revocation(reapprove=True)

    def test_known_preparation_denial_does_not_hide_terminal_read_failure(self):
        self._assert_known_preparation_revocation(reapprove=False, read_unavailable=True)

    def _assert_known_preparation_revocation(self, *, reapprove, read_unavailable=False):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.models.context.measurement import ModelMeasurementSession

        custody = self.consume()
        initialize, prepare = ModelMeasurementSession.__init__, ModelMeasurementSession.prepare
        settle = FunctionToolModelMoves._settle
        revoked, returned, restored, failed_reads = [], [], [], []

        def unavailable_read(*args, **kwargs):
            failed_reads.append(True)
            raise OSError("synthetic terminal observation failure")

        if read_unavailable:
            self.enterContext(
                patch.object(SelectedFunctionToolCurrentness, "lifecycle", unavailable_read)
            )

        def initialize_measurement(owner, *args, **kwargs):
            initialize(owner, *args, **kwargs)
            native = owner.handler.model_request_preparer

            def measured(envelope, context):
                result = native(envelope, context)
                self._revoke_context_test_grant(
                    envelope.caller_plugin_id, "model.infer", owner.scope
                )
                revoked.append((envelope.caller_plugin_id, owner.scope))
                return result

            owner.handler = replace(owner.handler, model_request_preparer=measured)

        def prepared(owner, *args, **kwargs):
            result = prepare(owner, *args, **kwargs)
            returned.append(result)
            return result

        def settled(owner, *args):
            result = settle(owner, *args)
            if reapprove:
                caller, authority = revoked[0]
                with self.provider.session() as writer:
                    restored.append(
                        ScopedPermissionGrantService(
                            grants=writer.scoped_permissions,
                            events=writer.events,
                            transactions=writer,
                        ).grant(
                            caller_plugin_id=caller,
                            capability_name="model.infer",
                            risk_class=RiskClass.HIGH,
                            authority_scope_schema_id=authority.schema_id,
                            authority_scope=authority.payload,
                            authority_scope_digest=authority.digest,
                            actor_id="fixture.admin",
                        )
                    )
            return result

        with (
            patch.object(ModelMeasurementSession, "__init__", initialize_measurement),
            patch.object(ModelMeasurementSession, "prepare", prepared),
            patch.object(FunctionToolModelMoves, "_settle", settled),
        ):
            turn = self.execute(custody)
        self.assertEqual(len(revoked), 1)
        self.assertEqual(len(restored), int(reapprove))
        self.assertEqual(failed_reads, [True] if read_unavailable else [])
        self.assertEqual(len(returned), 1)  # Internal facts returned; no subsequent disclosure.
        self.assertEqual(
            turn.state,
            AgentSessionTurnState.OUTCOME_UNKNOWN
            if read_unavailable
            else AgentSessionTurnState.FAILED,
        )
        self.assertEqual(self.source.requests(), [])
        self._assert_context_not_published()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            run = reader.runtime.get_run(turn.run_id)
            self.assertIs(run.state, RunState.RUNNING if read_unavailable else RunState.FAILED)
            self.assertEqual(reader.runtime.get_job(run.job_id).state.value, run.state.value)
            self.assertEqual(
                [move.state.value for move in reader.runtime.list_moves_for_run(run.id)],
                ["completed", "failed"],
            )
            closures = reader.events.list_events_by_type(
                event_types=("kernel.agent.run.sequential.failure_closed",)
            )
            if read_unavailable:
                self.assertEqual(closures, ())
            else:
                (closure,) = closures
                self.assertEqual(closure.payload["reason_code"], "binding_or_authority_changed")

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
                grants=writer.scoped_permissions,
                events=writer.events,
                transactions=writer,
            ).revoke(
                caller_plugin_id=caller,
                capability_name=capability,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="fixture.admin",
            )
        self.assertTrue(result.grant_found)
        self.assertFalse(result.already_revoked)

    def _assert_context_not_published(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                len(reader.events.list_events_by_type(event_types=(CONTEXT_OPERATION_STARTED,))), 1
            )
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(CONTEXT_GENERATION_PUBLISHED,)), ()
            )

    def test_turn_publication_owns_one_acquisition_and_one_run_proof(self):
        from branespace.app.services.agents.runs.function_tools.inspection import runs
        from branespace.data_layer.agent_custody.turns.personal_reads import PersonalTurnReadAdapter

        custody = self.consume()
        turn_id = custody._turn.turn_id
        complete, inspect = completion.complete_sequential_turn, runs._inspect_rows
        active, acquisitions, proofs, turn_receipts = [], [], [], []
        acquire_turn = PersonalTurnReadAdapter.acquire

        def canonical_turn(adapter, personal, *args, **kwargs):
            record = acquire_turn(adapter, personal, *args, **kwargs)
            if active and getattr(record, "state", None) is AgentSessionTurnState.COMPLETED:
                self.assertIsNotNone(personal._transactions._scope)
                turn_receipts.append(record.turn_id)
            return record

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
            patches.enter_context(patch.object(PersonalTurnReadAdapter, "acquire", canonical_turn))
            patches.enter_context(
                patch.object(
                    function_tool_execution,
                    "inspect_function_tool_run",
                    side_effect=AssertionError("Publication opened another Run inspection"),
                )
            )
            self.assert_published(self.execute(custody))
        self.assertEqual((acquisitions, proofs), ([True], [True]))
        self.assertEqual(turn_receipts, [turn_id])

    def test_turn_publication_rejects_a_different_canonical_receipt(self):
        self._canonical_turn_receipt_failure("different_receipt")

    def test_turn_publication_receipt_rechecks_the_operator(self):
        self._canonical_turn_receipt_failure("operator_unavailable")

    def _canonical_turn_receipt_failure(self, failure):
        from branespace.data_layer.agent_custody.turns.personal_reads import PersonalTurnReadAdapter

        custody = self.consume()
        complete, acquire = completion.complete_sequential_turn, PersonalTurnReadAdapter.acquire
        active, attempts, errors = [], [], []

        def publish(**kwargs):
            active.append(True)
            try:
                return complete(**kwargs)
            except AgentSessionError as error:
                errors.append(error)
                raise
            finally:
                active.pop()

        def observed(adapter, personal, *args, **kwargs):
            record = acquire(adapter, personal, *args, **kwargs)
            if active and getattr(record, "state", None) is AgentSessionTurnState.COMPLETED:
                attempts.append(failure)
                self.assertIsNotNone(personal._transactions._scope)
                if failure == "different_receipt":
                    return replace(record, output_message_id=str(uuid4()))
                # Invalidate operator proof after the canonical turn acquisition.
                # The receipt must not reuse the pre-write identity observation.
                patches.enter_context(patch.object(personal._identities, "read", return_value=None))
            return record

        with ExitStack() as patches:
            patches.enter_context(patch.object(completion, "complete_sequential_turn", publish))
            patches.enter_context(patch.object(PersonalTurnReadAdapter, "acquire", observed))
            turn = self.execute(custody)
        self.assertEqual(attempts, [failure])
        self.assertEqual(len(errors), 1)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self._assert_turn_publication(turn, published=False)

    def test_turn_publication_keeps_the_ordinary_reader_fallback(self):
        from branespace.data_layer.agent_custody.turns.personal_reads import PersonalTurnReadAdapter

        custody, complete = self.consume(), completion.complete_sequential_turn
        fallbacks = []

        def publish(**kwargs):
            with patch.object(
                PersonalTurnReadAdapter, "acquire", return_value=NotImplemented
            ) as read:
                result = complete(**kwargs)
                fallbacks.append(read.call_count)
                return result

        with patch.object(completion, "complete_sequential_turn", publish):
            self.assert_published(self.execute(custody))
        self.assertEqual(len(fallbacks), 1)
        self.assertGreaterEqual(fallbacks[0], 2)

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
            self.sessions.cancel_turn(
                session_id=claimed.conversation_id,
                turn_id=claimed.turn_id,
                command_origin="local.cli",
                authority_scope=f"app_home:{self.home}",
                idempotency_key=str(uuid4()),
            )
            requests.append(True)
            return complete(**kwargs)

        with patch.object(completion, "complete_sequential_turn", cancel):
            turn = self.execute(custody)
        self.assertEqual(requests, [True])
        self.assertEqual(turn.state, AgentSessionTurnState.CANCELLED)
        self._assert_turn_publication(turn, published=False)

    def _turn_publication_failure(self, failure):
        custody = self.consume()
        complete, proof = (
            completion.complete_sequential_turn,
            completion._require_proven_sequential_completion,
        )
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
            session.events.append(
                event_type="fixture.publication_validator_mutated",
                source="fixture.publication",
                actor_id=None,
                payload={},
            )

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
                error = (
                    TransactionCommitOutcomeUnknownError
                    if failure == "lost_ack"
                    else TransactionCommittedCleanupError
                )
                raise error("synthetic turn publication acknowledgement failure")

        with (
            patch.object(completion, "complete_sequential_turn", invoke),
            patch.object(completion, "_require_proven_sequential_completion", prove),
            patch.object(completion, "publish_sequential_output_in_current_transaction", written),
            patch.object(completion, "require_function_tool_publication_receipt", validate),
            patch.object(type(self.provider), "phase_session", opened),
        ):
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
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )
        view = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(bool(view.output_text_blocks), published)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            events = reader.events.list_events_by_type(
                event_types=(AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,)
            )
            self.assertEqual(len(events), int(published))
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=("fixture.publication_validator_mutated",)
                ),
                (),
            )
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
            patches.enter_context(
                patch.object(
                    journal.ContextJournal,
                    "record_model_use",
                    side_effect=AssertionError("Context lineage opened its own writer"),
                )
            )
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
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(
                    caller_plugin_id=bound.identity.agent_provider_plugin_id,
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                    actor_id="fixture.admin",
                )
            self.assertTrue(result.grant_found)
            self.assertFalse(result.already_revoked)
            return settle(owner, *args, **kwargs)

        with patch.object(FunctionToolModelMoves, "_settle", revoked):
            turn = self.execute(custody)
        self.assertEqual(attempts, [True])
        self.assertEqual(len(self.source.requests()), 1)
        # A known result is retained, while its revoked delivery closes as failure.
        self.assertEqual(turn.state, AgentSessionTurnState.FAILED)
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
                    kwargs["phase"].session.events.append(
                        event_type="fixture.receipt_mutated",
                        source="fixture.context",
                        actor_id=None,
                        payload={},
                    )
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
                raise TransactionCommitOutcomeUnknownError(
                    "synthetic settlement acknowledgement loss"
                )

        with (
            patch.object(FunctionToolModelMoves, "_read_receipt", inspected),
            patch.object(journal.ContextJournal, "record_model_use_in_session", linked),
            patch.object(RunStorage, "write", writer),
        ):
            turn = self.execute(custody)
        self.assertEqual(attempts, [failure])
        self.assertEqual(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(
            self.memory_log.read_text().splitlines(), ["recall provider call sentinel"]
        )
        self._assert_model_context_settlement(committed=failure == "lost_ack")

    def _assert_model_context_settlement(self, *, committed):
        from branespace.kernel.domain.model_context.persistence import GENERATION_MODEL_INPUT
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        )

        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            terminal = reader.events.list_events_by_type(
                event_types=(MODEL_INVOCATION_COMPLETED_EVENT_TYPE,)
            )
            uses = reader.events.list_events_by_type(event_types=(CONTEXT_GENERATION_USED,))
            self.assertEqual(len(terminal), int(committed))
            self.assertEqual(len(uses), int(committed))
            self.assertEqual(
                reader.events.list_events_by_type(event_types=("fixture.receipt_mutated",)), ()
            )
            if committed:
                self.assertEqual(uses[0].payload["terminal_event_id"], terminal[0].id)
                links = reader.relations.read_adjacency_window(
                    anchor_target_type="event",
                    anchor_target_id=terminal[0].id,
                    relation_type=GENERATION_MODEL_INPUT,
                    limit=2,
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
                    owner._confirmation_factory = lambda: self.fail(
                        "writer opened independent confirmation"
                    )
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

        with (
            patch.object(type(self.provider), "phase_session", counted),
            patch.object(journal.ContextJournal, "begin", classmethod(start)),
            patch.object(journal.ContextJournal, "publish", settle),
        ):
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
        original = (
            journal.ContextJournal.begin.__func__
            if stage == "begin"
            else journal.ContextJournal.publish
        )
        attempts = []

        def intercepted(owner, *args, **kwargs):
            attempts.append(stage)
            self.assertEqual(attempts, [stage])
            authority = kwargs["require_authority"]
            if failure == "revoke":
                bound = authority.__self__
                with self.provider.session() as writer:
                    result = ScopedPermissionGrantService(
                        grants=writer.scoped_permissions,
                        events=writer.events,
                        transactions=writer,
                    ).revoke(
                        caller_plugin_id=bound.caller,
                        capability_name="context.compact",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id=bound.authority.schema_id,
                        authority_scope_digest=bound.authority.digest,
                        actor_id="fixture.admin",
                    )
                self.assertTrue(result.grant_found)
                self.assertFalse(result.already_revoked)
            elif failure == "mutate":

                def changed(session, *, scope):
                    authority(session, scope=scope)
                    session.events.append(
                        event_type="fixture.context_authority_changed",
                        source="fixture.context",
                        actor_id=None,
                        payload={},
                    )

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
        with patch.object(
            journal.ContextJournal, "begin" if stage == "begin" else "publish", method
        ):
            turn = self.execute(custody)
        self.assertEqual(attempts, [stage])
        self.assertEqual(
            turn.state,
            AgentSessionTurnState.OUTCOME_UNKNOWN
            if failure == "lost_ack"
            else AgentSessionTurnState.FAILED,
        )
        self.assertEqual(self.source.requests(), [])
        # Known failed Runs retain their separately authorized Observe lane.
        # Uncertain Context persistence cannot close the Run or start Observe.
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel"]
            + ([] if failure == "lost_ack" else ["observe provider call sentinel"]),
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            starts = reader.events.list_events_by_type(event_types=(CONTEXT_OPERATION_STARTED,))
            publications = reader.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
            self.assertEqual(len(starts), int(stage == "publish" or failure == "lost_ack"))
            self.assertEqual(len(publications), int(stage == "publish" and failure == "lost_ack"))
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=("fixture.context_authority_changed",)
                ),
                (),
            )
