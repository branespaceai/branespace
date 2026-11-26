"""Embedding claim and settlement ownership across selected storage adapters."""

from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService


class EmbeddingOwnershipChecks:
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
