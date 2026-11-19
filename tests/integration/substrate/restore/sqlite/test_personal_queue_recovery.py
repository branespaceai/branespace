"""Personal queued intent stays historical across native SQLite restoration."""

import os
import unittest
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.persistence import test_personal_turn_storage as turns
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore
from tests.integration.substrate.restore.sqlite import test_personal_turn_recovery as turn_restore
from tests.support.substrate.structured_content import create_managed_command


@unittest.skipUnless(os.name == "posix", "personal recovery currently requires POSIX custody")
class PersonalQueueRecoveryTests(unittest.TestCase):
    new_turn = turn_restore.PersonalTurnRecoveryTests.new_turn
    initialize = turns.PersonalTurnContract.initialize
    args = turns.PersonalTurnContract.args
    cancel_turn = turns.PersonalTurnContract._cancel_for_history
    capture = restore.SQLitePersonalRestoreTests.create
    prepare = restore.SQLitePersonalRestoreTests.prepare
    apply = restore.SQLitePersonalRestoreTests.apply

    def setUp(self):
        restore.SQLitePersonalRestoreTests.setUp(self)
        self.storage = self.selected.conversation_storage()
        with self.storage.session() as session, session.transaction() as scope:
            self.profile = create_managed_command(session, scope)
        self.session_id = self.message.conversation_id
        self.queue = self.reopen()

    def reopen(self):
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        return PendingInputs(self.home, execution=PersonalExecutionStorage(self.storage))

    def enqueue(self, text="Synthetic queued request"):
        return self.queue.enqueue(
            session_id=self.session_id,
            input_id=str(uuid4()),
            mode="queue",
            command={
                "family": "ordinary",
                "submission": {
                    "preset_id": self.profile.preset_id,
                    "preset_revision": self.profile.preset_revision,
                    "goal": [{"type": "text", "text": text}],
                },
            },
        )

    def restore(self):
        self.capture()
        self.apply(self.prepare())
        self.queue = self.reopen()

    def test_restore_preserves_old_prompt_and_allows_fresh_queue_claim(self):
        historical = self.enqueue()
        old_command = self.queue.command(historical)
        self.queue.control(session_id=self.session_id, revision=0, paused=True)
        self.restore()
        snapshot = self.queue.snapshot(self.session_id)
        self.assertEqual(snapshot["items"], [])
        self.assertEqual(
            snapshot["control"],
            dict(session_id=self.session_id, revision=0, paused=False, reviewed_turn_id=None),
        )
        self.assertEqual(self.queue.sessions(), ())
        self.queue.recover()
        with self.queue.transaction(readonly=True) as store:
            self.assertEqual(store.get(historical.input_id), historical)
            self.assertEqual(store.list(self.session_id, active=False), (historical,))
        self.assertEqual(self.queue.command(historical), old_command)
        with self.assertRaises(PendingInputConflict):
            self.queue.edit(
                session_id=self.session_id,
                input_id=historical.input_id,
                revision=historical.revision,
                action="remove",
            )
        fresh = self.enqueue("Fresh request after restoration")
        claimed = self.queue.claim(self.session_id)
        self.assertEqual(claimed.input_id, fresh.input_id)
        self.assertEqual(claimed.state, "dispatching")
        with self.queue.transaction() as store:
            self.assertEqual(store.require_claim(claimed), claimed)
            self.assertEqual(store.get(historical.input_id), historical)
        self.assertEqual(self.queue.sessions(), (self.session_id,))

    def test_interrupted_old_handoff_does_not_block_new_admission(self):
        self.enqueue()
        historical = self.queue.claim(self.session_id)
        self.assertEqual(historical.state, "dispatching")
        self.restore()
        self.queue.recover()
        with self.queue.transaction() as store:
            store._intake.require_direct_submission_available(
                self.session_id, "fresh-direct-request", scope=store._scope
            )
        fresh = self.enqueue("Fresh request beside an uncertain historical handoff")
        claimed = self.queue.claim(self.session_id)
        self.assertEqual(claimed.input_id, fresh.input_id)
        with self.queue.transaction() as store:
            self.assertEqual(store.require_claim(claimed), claimed)
            self.assertEqual(store.get(historical.input_id), historical)
            with self.assertRaises(PendingInputConflict):
                store.require_claim(historical)
            with self.assertRaises(AgentSessionTurnValidationError):
                store._intake.require_direct_submission_available(
                    self.session_id, "conflicting-current-request", scope=store._scope
                )

    def test_historical_capacity_does_not_consume_the_new_queue(self):
        historical = tuple(self.enqueue(f"Retained {index}") for index in range(16))
        self.restore()
        fresh = tuple(self.enqueue(f"Current {index}") for index in range(16))
        with self.assertRaises(PendingInputConflict):
            self.enqueue("Seventeenth current input")
        with self.queue.transaction(readonly=True) as store:
            self.assertEqual(
                {r.input_id for r in store.list(self.session_id)}, {r.input_id for r in fresh}
            )
            self.assertEqual(len(store.list(self.session_id, active=False)), 32)
            self.assertEqual(tuple(store.get(r.input_id) for r in historical), historical)

    def test_current_controls_survive_restart_and_reset_only_on_another_restore(self):
        historical = self.enqueue()
        self.queue.control(session_id=self.session_id, revision=0, paused=True)
        self.restore()
        fresh = self.enqueue("Current request before ordinary restart")
        self.queue = self.reopen()
        self.queue.recover()
        control = self.queue.snapshot(self.session_id)["control"]
        self.assertEqual((control["revision"], control["paused"]), (1, True))
        self.queue.control(session_id=self.session_id, revision=1, paused=False)
        self.assertEqual(self.queue.snapshot(self.session_id)["control"]["revision"], 2)
        self.directory = self.root / "second-archive"
        self.capture()
        intent = restore.prepare_personal_restore(
            home=self.home,
            backup_directory=self.directory,
            safety_directory=self.root / "second-safety",
            clock=lambda: 1792340001,
        )
        self.apply(intent)
        self.queue = self.reopen()
        snapshot = self.queue.snapshot(self.session_id)
        self.assertEqual(snapshot["items"], [])
        self.assertEqual(
            (snapshot["control"]["revision"], snapshot["control"]["paused"]), (0, False)
        )
        with self.queue.transaction(readonly=True) as store:
            self.assertEqual(store.get(historical.input_id), historical)
            self.assertEqual(store.get(fresh.input_id), fresh)
        current = self.enqueue("Third history")
        self.assertEqual(self.queue.claim(self.session_id).input_id, current.input_id)

    def test_prior_cancelled_turn_does_not_pause_new_queue(self):
        self.initialize()
        historical = self.cancel_turn(self.new_turn(self.session_id))
        self.restore()
        self.assertFalse(self.queue.snapshot(self.session_id)["control"]["paused"])
        fresh = self.enqueue()
        self.assertEqual(self.queue.claim(self.session_id).input_id, fresh.input_id)
        with self.queue.transaction(readonly=True) as store:
            self.assertEqual(store.get_turn(historical.turn_id), historical)

    def test_missing_historical_projection_is_not_hidden_from_admission(self):
        self.enqueue()
        historical = self.queue.claim(self.session_id)
        self.restore()
        self.enqueue("Fresh input")
        fresh = self.queue.claim(self.session_id)
        with self.queue.transaction() as store:
            store._connection.execute(
                "DELETE FROM conversation_pending_inputs WHERE input_id = ?", (historical.input_id,)
            )
        with self.queue.transaction() as store:
            with self.assertRaises(PendingInputConflict):
                store.require_claim(fresh)
            with self.assertRaises(PendingInputConflict):
                store.list(self.session_id)

    def test_cross_history_input_change_is_rejected_before_dispatch(self):
        self.enqueue()
        historical = self.queue.claim(self.session_id)
        self.restore()
        self.enqueue("Fresh input")
        fresh = self.queue.claim(self.session_id)
        changed = historical.advance(state="held", reason="handoff_interrupted")
        with self.queue.transaction() as store:
            event = store._events.append(
                event_type=INPUT_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload=changed.payload(),
            )
            store._connection.execute(
                "UPDATE conversation_pending_inputs SET state=?, revision=?, reason=?, latest_event_id=? "
                "WHERE input_id=?",
                (changed.state, changed.revision, changed.reason, event.id, changed.input_id),
            )
        with self.queue.transaction() as store:
            with self.assertRaises(CoreStorageUnavailable):
                store.get(historical.input_id)
            with self.assertRaises(CoreStorageUnavailable):
                store.require_claim(fresh)

        removed = changed.advance(state="removed", reason=None)
        with self.queue.transaction() as store:
            event = store._events.append(
                event_type=INPUT_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload=removed.payload(),
            )
            store._connection.execute(
                "UPDATE conversation_pending_inputs SET state=?, revision=?, reason=?, latest_event_id=? "
                "WHERE input_id=?",
                (removed.state, removed.revision, removed.reason, event.id, removed.input_id),
            )
        with (
            self.queue.transaction(readonly=True) as store,
            self.assertRaises(CoreStorageUnavailable),
        ):
            store.list(self.session_id)
