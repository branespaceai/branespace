"""Portable authority and acknowledgement checks for the Memory turn's Context writers."""

from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.models.context import journal
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_OPERATION_STARTED,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService


class ContextWriteOwnershipContract:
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
