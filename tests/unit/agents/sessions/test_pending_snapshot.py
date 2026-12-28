"""Queue reconciliation observes immutable state before materializing command content."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord
from branespace.kernel.ports.agents.personal_pending_inputs import (
    PersonalQueueControl,
    PersonalQueueSnapshotFacts,
)
from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead


class PendingSnapshotTests(unittest.TestCase):
    def facts(self, state="completed", *, mode="queue", input_state="running"):
        session_id, turn_id = str(uuid4()), str(uuid4())
        record = PendingInput(
            str(uuid4()),
            session_id,
            mode,
            3,
            input_state,
            1,
            "a" * 64,
            "b" * 64,
            target_turn_id=turn_id if mode == "steer" else None,
            turn_id=turn_id if input_state in {"running", "applied"} else None,
        )
        session = AgentSessionRecord(
            session_id,
            str(uuid4()),
            "now",
            "now",
            1,
            latest_turn_id=turn_id,
            latest_turn_state=state,
        )
        return PersonalQueueSnapshotFacts(
            session,
            (record,),
            PersonalQueueControl(session_id, 0, False, None),
            None,
            ((turn_id, SimpleNamespace(state=state)),),
        )

    def test_terminal_reconciliation_preserves_unknown_and_late_steering(self):
        for state in ("completed", "failed", "cancelled", "outcome_unknown"):
            with self.subTest(state=state):
                facts = self.facts(state)
                records, changes, pause = PendingInputs._reconciliation(facts)
                self.assertEqual(records, facts.inputs)
                self.assertEqual(
                    changes,
                    [
                        (
                            facts.inputs[0],
                            dict(
                                state="completed" if state == "completed" else "held",
                                reason=None if state == "completed" else "turn_" + state,
                            ),
                        )
                    ],
                )
                self.assertEqual(pause is None, state == "completed")
                steering = self.facts(state, mode="steer", input_state="pending")
                self.assertEqual(
                    PendingInputs._reconciliation(steering)[1],
                    [(steering.inputs[0], dict(state="held", reason="update_not_delivered"))],
                )

    def test_completed_input_is_reconciled_before_its_command_is_loaded(self):
        observed = self.facts()
        final = replace(observed, inputs=(), turns=())
        store = SimpleNamespace(
            snapshot_facts=Mock(side_effect=[observed, observed, final]),
            advance=Mock(),
            set_control=Mock(),
        )
        phases = []

        @contextmanager
        def transaction(*, private_read, readonly=False):
            self.assertEqual(
                private_read,
                PersonalConversationRead(observed.session.conversation_id, queue="inventory"),
            )
            phases.append(readonly)
            yield SimpleNamespace(session=SimpleNamespace(structured_content=None)), store

        inputs = object.__new__(PendingInputs)
        inputs.content_transaction = transaction
        inputs.command = Mock(side_effect=AssertionError("Old command must not be read"))
        self.assertEqual(inputs.snapshot(observed.session.conversation_id)["items"], [])
        self.assertEqual(phases, [True, False])
        store.advance.assert_called_once_with(observed.inputs[0], state="completed", reason=None)
        inputs.command.assert_not_called()

    def test_exact_terminal_offer_requires_current_input_revision_and_receipt(self):
        facts = self.facts()
        item = facts.inputs[0]
        facts = replace(
            facts, turns=((item.turn_id, SimpleNamespace(turn_id=item.turn_id, state="completed")),)
        )
        service = object.__new__(PendingInputs)
        store = SimpleNamespace(snapshot_facts=lambda _: facts, advance=Mock(return_value=item))
        offer = item.input_id, item.revision, item.turn_id
        with self.assertRaisesRegex(PendingInputConflict, "receipt"):
            service.claim(item.session_id, store=store, _terminal_offer=offer)
        store.advance.return_value = item.advance(state="completed", reason=None)
        self.assertIsNone(service.claim(item.session_id, store=store, _terminal_offer=offer))
        self.assertEqual(store.advance.call_count, 2)


class AcquiredInputFactsTests(unittest.TestCase):
    def test_early_committed_answer_retires_the_link_when_dispatch_acknowledges(self):
        from threading import Condition, Event
        from types import SimpleNamespace

        from branespace.app.server.features.agents.agent_sessions import pending_inputs
        from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput

        owner = object.__new__(pending_inputs.AppPendingInputEndpoint)
        owner._condition, owner._stop = Condition(), Event()
        owner._signal, owner._wake_after_command = Mock(), Mock()
        session, turn, identity = str(uuid4()), str(uuid4()), str(uuid4())
        owner._owned_sessions, owner._linked_turns, owner._terminal_inputs = {session}, {}, {}
        owner._early_terminals, owner._offered_sessions, owner._work_poll, owner.service = (
            {},
            {},
            object(),
            object(),
        )
        settled = PendingInput(
            identity, session, "queue", 4, "completed", 1, "a" * 64, "b" * 64, turn_id=turn
        )
        owner.offer_terminal_turn(session, turn, settled=settled)
        owner.offer_terminal_turn(session, turn)
        with patch.object(pending_inputs, "acknowledge_submission", return_value=True):
            owner._acknowledge(
                SimpleNamespace(session_id=session, input_id=identity, revision=2),
                SimpleNamespace(turn=SimpleNamespace(turn_id=turn, state="queued")),
            )
        self.assertFalse(owner._linked_turns)
        self.assertFalse(owner._early_terminals)
        owner._signal.assert_called_once_with()
        owner._wake_after_command.assert_not_called()
