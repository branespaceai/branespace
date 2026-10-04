import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectNotFoundError
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, configured_service


class PendingInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sessions, self.profile, self.revision = configured_service(Path(self.tmp.name))
        self.session_id = self.sessions.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="queue-session",
        ).session.session_id
        self.inputs = PendingInputs(self.sessions.app_home)

    def enqueue(self, text="Next prompt", input_id=None):
        return self.inputs.enqueue(
            session_id=self.session_id,
            input_id=input_id or str(uuid4()),
            mode="queue",
            command=dict(
                family="ordinary",
                surface={},
                submission=dict(
                    preset_id=self.profile,
                    preset_revision=self.revision,
                    model_id=None,
                    goal=[dict(type="text", text=text)],
                ),
            ),
        )

    def test_durable_fifo_edit_reorder_and_exact_revision(self):
        first, second = self.enqueue(), self.enqueue("Second")
        self.inputs.edit(
            session_id=self.session_id,
            input_id=second.input_id,
            revision=second.revision,
            action="earlier",
        )
        snapshot = PendingInputs(self.sessions.app_home).snapshot(self.session_id)
        self.assertEqual(snapshot["items"][0]["input_id"], second.input_id)
        with self.assertRaises(PendingInputConflict):
            self.inputs.edit(
                session_id=self.session_id,
                input_id=first.input_id,
                revision=first.revision,
                action="edit",
                text="Stale",
            )
        claimed = self.inputs.claim(self.session_id)
        self.assertEqual(claimed.input_id, second.input_id)
        self.assertIsNone(self.inputs.claim(self.session_id))
        with self.assertRaises(PendingInputConflict):
            self.inputs.edit(
                session_id=self.session_id,
                input_id=second.input_id,
                revision=claimed.revision,
                action="remove",
            )

    def test_idempotent_enqueue_and_projection_rebuild(self):
        key = str(uuid4())
        first = self.enqueue(input_id=key)
        self.assertEqual(first, self.enqueue(input_id=key))
        with self.assertRaises(PendingInputConflict):
            self.enqueue("Changed", input_id=key)
        before = self.inputs.snapshot(self.session_id)
        with self.inputs.transaction() as store:
            store.rebuild()
        self.assertEqual(before, self.inputs.snapshot(self.session_id))

    def test_concurrent_claim_only_one_dispatch(self):
        self.enqueue()
        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(lambda _: self.inputs.claim(self.session_id), range(4)))
        self.assertEqual(sum(value is not None for value in claims), 1)

    def test_unknown_handoff_pauses_and_is_never_retried(self):
        self.enqueue()
        self.enqueue("Later")
        self.inputs.claim(self.session_id)
        PendingInputs(self.sessions.app_home).recover()
        snapshot = self.inputs.snapshot(self.session_id)
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["items"][0]["state"], "held")
        self.assertIsNone(self.inputs.claim(self.session_id))

    def test_restart_requires_review_and_resume_only_refreshes_presenter_liveness(self):
        command = dict(
            family="ordinary",
            surface=dict(
                authority_scope=AUTHORITY_SCOPE,
                shell_origin="http://localhost:5173",
                presenter_session_id=str(uuid4()),
            ),
            submission=dict(
                preset_id=self.profile,
                preset_revision=self.revision,
                model_id=None,
                goal=[dict(type="text", text="Keep my exact selection")],
                run_defaults=dict(response_operators=None),
            ),
        )
        key = str(uuid4())
        item = self.inputs.enqueue(
            session_id=self.session_id, input_id=key, mode="queue", command=command
        )
        restarted = PendingInputs(self.sessions.app_home)
        restarted.recover()
        snapshot = restarted.snapshot(self.session_id)
        self.assertTrue(snapshot["control"]["paused"])
        self.assertIsNone(restarted.claim(self.session_id))
        surface = {**command["surface"], "presenter_session_id": str(uuid4())}
        with self.assertRaises(PendingInputConflict):
            restarted.control(
                session_id=self.session_id,
                revision=snapshot["control"]["revision"],
                paused=False,
                presenter_surface={**surface, "shell_origin": "http://localhost:9999"},
            )
        restarted.control(
            session_id=self.session_id,
            revision=snapshot["control"]["revision"],
            paused=False,
            presenter_surface=surface,
        )
        claimed = restarted.claim(self.session_id)
        self.assertEqual(claimed.input_id, item.input_id)
        self.assertEqual(restarted.command(claimed), {**command, "surface": surface})
        self.assertEqual(claimed.request_digest, item.request_digest)
        # A lost enqueue acknowledgement still resolves to the same intent after rotation.
        self.assertEqual(
            restarted.enqueue(
                session_id=self.session_id,
                input_id=key,
                mode="queue",
                command={**command, "surface": surface},
            ),
            claimed,
        )

    def test_acceptance_links_in_same_transaction_and_cancel_pauses_remaining(self):
        first = self.enqueue()
        self.enqueue("Later")
        claimed = self.inputs.claim(self.session_id)
        result = self.sessions.submit_turn(
            session_id=self.session_id,
            preset_id=self.profile,
            preset_revision=self.revision,
            model_id=None,
            text_blocks=("Next prompt",),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="pending-input-" + first.input_id,
        )
        self.inputs.hold(claimed, "lost_response")
        snapshot = self.inputs.snapshot(self.session_id)
        self.assertEqual(snapshot["items"][0]["turn_id"], result.turn.turn_id)
        self.assertEqual(snapshot["items"][0]["state"], "running")
        self.sessions.cancel_turn(
            session_id=self.session_id,
            turn_id=result.turn.turn_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="cancel-queue",
        )
        snapshot = self.inputs.snapshot(self.session_id)
        self.assertTrue(snapshot["control"]["paused"])
        self.assertIsNone(self.inputs.claim(self.session_id))
        self.inputs.control(
            session_id=self.session_id, revision=snapshot["control"]["revision"], paused=False
        )
        self.assertIsNotNone(self.inputs.claim(self.session_id))

    def test_basic_inference_cannot_be_steered(self):
        self.assertIsNone(self.inputs.snapshot(self.session_id)["steering_turn_id"])
        with self.assertRaises(PendingInputConflict):
            self.inputs.enqueue(
                session_id=self.session_id,
                input_id=str(uuid4()),
                mode="steer",
                target_turn_id=str(uuid4()),
                command=dict(family="steer", submission=dict(text="Update")),
            )

    def test_deleting_conversation_removes_all_queued_content_revisions(self):
        first = self.enqueue("Original pending content")
        edited = self.inputs.edit(
            session_id=self.session_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Edited pending content",
        )
        self.inputs.control(session_id=self.session_id, revision=0, paused=True)
        self.sessions.archive_session(
            session_id=self.session_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="archive-with-queue",
        )
        result = self.sessions.delete_archived_session(
            session_id=self.session_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="delete-with-queue",
        )
        self.assertFalse(result.content_cleanup_pending)
        for item in (first, edited):
            with self.assertRaises(ObjectNotFoundError):
                self.inputs.objects.get_bounded(
                    ObjectId(item.command_object_id),
                    max_bytes=2_000_000,
                )
        with self.inputs.transaction() as store:
            self.assertIsNone(store.get(first.input_id))
            store.rebuild()
            self.assertIsNone(store.get(first.input_id))

    def test_resume_before_a_running_turn_ends_does_not_acknowledge_future_failure(self):
        self.enqueue()
        claimed = self.inputs.claim(self.session_id)
        result = self.sessions.submit_turn(
            session_id=self.session_id,
            preset_id=self.profile,
            preset_revision=self.revision,
            model_id=None,
            text_blocks=("Next prompt",),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="pending-input-" + claimed.input_id,
        )
        self.enqueue("Later")
        self.inputs.control(session_id=self.session_id, revision=0, paused=True)
        self.inputs.control(session_id=self.session_id, revision=1, paused=False)
        self.sessions.cancel_turn(
            session_id=self.session_id,
            turn_id=result.turn.turn_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="future-cancel",
        )
        self.assertTrue(self.inputs.snapshot(self.session_id)["control"]["paused"])
        self.assertIsNone(self.inputs.claim(self.session_id))

    def test_prompt_bytes_are_bounded_and_never_written_to_events(self):
        secret_text = "private queued message only in object storage"
        self.enqueue(secret_text)
        with self.inputs.transaction() as store:
            events = store.events.list_events()
        self.assertNotIn(secret_text, repr(events))
        with self.assertRaises(PendingInputConflict):
            self.enqueue("🙂" * 4097)
