"""Portable authority and acknowledgement checks for the Memory turn's Context writers."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.models.context import journal
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_GENERATION_USED,
    CONTEXT_OPERATION_STARTED,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService


class ContextWriteOwnershipContract:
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
