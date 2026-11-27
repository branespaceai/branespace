"""Publication custody for a terminal turn and its canonical receipts."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
    AgentSessionOutcomeUnknown,
)
from branespace.app.services.agents.sessions.lifecycle import completion
from branespace.app.services.agents.sessions.runtime import function_tool_execution
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AgentSessionTurnState,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
)


class TurnPublicationOwnershipChecks:
    def test_turn_publication_owns_one_acquisition_and_one_run_proof(self):
        from branespace.app.services.agents.runs.function_tools.inspection import runs
        from branespace.data_layer.common.agent_custody.turns.personal_reads import (
            PersonalTurnReadAdapter,
        )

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
        from branespace.data_layer.common.agent_custody.turns.personal_reads import (
            PersonalTurnReadAdapter,
        )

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
        from branespace.data_layer.common.agent_custody.turns.personal_reads import (
            PersonalTurnReadAdapter,
        )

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
