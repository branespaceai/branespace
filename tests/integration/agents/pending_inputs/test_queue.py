import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    ROUTING_ATTEMPT_SOURCE,
    RoutingAttempt,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    CAPTURE_EVENT,
    CONTROL_EVENT,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PERSONAL_INPUT_CONTENT_SCHEMA_ID,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectNotFoundError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.persistence import test_personal_turn_storage as turn_fixture
from tests.integration.substrate.restore.native import fixture as restore_fixture
from tests.support.agents.inputs.presenter import (
    assert_presented_queue_reconciliation_allows_tool_readback,
)
from tests.support.agents.inputs.reads import (
    assert_direct_intake_acquires_routing_queue_and_schedule_in_a_single_call,
    assert_input_graph_event_and_projection_are_atomic,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    _create_qwen_sequential_preset,
    configured_service,
)

from .test_selected_queue import (
    assert_checked_command_batch,
    assert_idle_pending_work_observation,
    assert_pending_work_observation_rejects_corruption,
)


class PendingInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sessions, self.profile, self.revision = configured_service(Path(self.tmp.name))
        self.addCleanup(self.sessions.close)
        self.session_id = self.sessions.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="queue-session",
        ).session.session_id
        self.inputs = PendingInputs(self.sessions.app_home, execution=self.sessions._execution)

    def reopen_inputs(self):
        return self.enterContext(closing(PendingInputs(self.sessions.app_home)))

    def enqueue(self, text="Next prompt", input_id=None):
        return self.inputs.enqueue(
            session_id=self.session_id,
            input_id=input_id or str(uuid4()),
            mode="queue",
            command=dict(
                family="ordinary",
                surface={"authority_scope": AUTHORITY_SCOPE},
                submission=dict(
                    preset_id=self.profile,
                    preset_revision=self.revision,
                    model_id=None,
                    goal=[dict(type="text", text=text)],
                ),
            ),
        )

    def admission(self, record):
        from branespace.app.services.agents.sessions.inputs.admission import (
            PersonalPendingInputAdmission,
        )

        def presenter(storage):
            storage.require_coherent_read()
            self.assertIsNotNone(storage.transactions._scope)
            return {"authority_scope": AUTHORITY_SCOPE}

        return PersonalPendingInputAdmission(self.sessions._execution, record, presenter)

    def test_durable_fifo_edit_reorder_and_exact_revision(self):
        first, second = self.enqueue(), self.enqueue("Second")
        self.inputs.edit(
            session_id=self.session_id,
            input_id=second.input_id,
            revision=second.revision,
            action="earlier",
        )
        snapshot = self.reopen_inputs().snapshot(self.session_id)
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
        with self.inputs.execution.provider.session() as session, session.transaction():
            from branespace.data_layer.sqlite.agents.pending_inputs.store import (
                SQLitePendingInputStore,
            )

            SQLitePendingInputStore(session._connection).rebuild()
        self.assertEqual(before, self.inputs.snapshot(self.session_id))

    def test_concurrent_claim_only_one_dispatch(self):
        self.enqueue()
        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(lambda _: self.inputs.claim(self.session_id), range(4)))
        self.assertEqual(sum(value is not None for value in claims), 1)

    def test_held_input_needs_user_action_not_worker_polling(self):
        self.enqueue()
        self.inputs.claim(self.session_id)
        self.reopen_inputs().recover()
        self.assertEqual(self.inputs.snapshot(self.session_id)["items"][0]["state"], "held")
        self.assertFalse(self.sessions._execution.provider.pending_input_work_available())

    def test_unknown_handoff_pauses_and_is_never_retried(self):
        self.enqueue()
        self.enqueue("Later")
        self.inputs.claim(self.session_id)
        self.reopen_inputs().recover()
        snapshot = self.inputs.snapshot(self.session_id)
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["items"][0]["state"], "held")
        self.assertIsNone(self.inputs.claim(self.session_id))

    def test_restart_requires_review_and_resume_only_refreshes_presenter_liveness(self):
        profile = _create_qwen_sequential_preset(self.sessions)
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
                sequential_preset_id=profile.preset_id,
                sequential_preset_revision=profile.revision,
                run_defaults=dict(
                    computer_allowance=3, delegation_lifetime_seconds=600, response_operators=None
                ),
            ),
        )
        key = str(uuid4())
        item = self.inputs.enqueue(
            session_id=self.session_id, input_id=key, mode="queue", command=command
        )
        restarted = self.reopen_inputs()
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

    def test_held_queue_projects_approval_expiry_from_its_linked_turn(self):
        first = self.enqueue()
        self.enqueue("Next in line")
        claimed = self.inputs.claim(self.session_id)
        accepted = self.sessions.submit_turn(
            session_id=self.session_id,
            preset_id=self.profile,
            preset_revision=self.revision,
            model_id=None,
            text_blocks=("Next prompt",),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="pending-input-" + first.input_id,
            _pending_input_admission=self.admission(claimed),
        )
        generation = str(uuid4())
        turn = self.sessions.claim_next_turn(generation_id=generation)
        self.assertEqual(turn.turn_id, accepted.turn.turn_id)
        self.sessions.fail_turn(
            claimed=turn,
            generation_id=generation,
            outcome_unknown=False,
            reason_code="computer_operation_approval_expired",
            reason="The approval expired.",
        )
        snapshot = self.inputs.snapshot(self.session_id)
        self.assertTrue(snapshot["control"]["paused"])
        self.assertIsNone(self.inputs.claim(self.session_id))
        items = {item["input_id"]: item for item in snapshot["items"]}
        self.assertEqual(items[first.input_id]["state"], "held")
        self.assertEqual(items[first.input_id]["reason"], "computer_operation_approval_expired")
        self.assertEqual(
            [item["reason"] for item in items.values()].count(
                "computer_operation_approval_expired"
            ),
            1,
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
            _pending_input_admission=self.admission(claimed),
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

    def test_snapshot_rechecks_explicit_resume_and_edit_before_reconciliation(self):
        first, later = self.enqueue(), self.enqueue("Before edit")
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
            _pending_input_admission=self.admission(claimed),
        )
        self.sessions.cancel_turn(
            session_id=self.session_id,
            turn_id=result.turn.turn_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="cancel-before-snapshot",
        )
        transaction = self.inputs.content_transaction
        concurrent = PendingInputs(self.sessions.app_home, execution=self.sessions._execution)
        intervened = []

        @contextmanager
        def intervene(*, readonly=False, **options):
            with transaction(readonly=readonly, **options) as store:
                yield store
            if readonly:
                # The cancelled turn initially needs reconciliation. A real
                # operator reviews it and changes the queued intent before the
                # first reader can acquire a writer; these facts must win.
                concurrent.control(session_id=self.session_id, revision=0, paused=False)
                concurrent.edit(
                    session_id=self.session_id,
                    input_id=later.input_id,
                    revision=later.revision,
                    action="edit",
                    text="After explicit review",
                )
                intervened.append(True)

        with patch.object(self.inputs, "content_transaction", side_effect=intervene):
            snapshot = self.inputs.snapshot(self.session_id)
        self.assertEqual(intervened, [True])
        self.assertFalse(snapshot["control"]["paused"])
        self.assertEqual(snapshot["control"]["reviewed_turn_id"], result.turn.turn_id)
        items = {item["input_id"]: item for item in snapshot["items"]}
        self.assertEqual(items[first.input_id]["state"], "held")
        self.assertEqual(items[first.input_id]["reason"], "turn_cancelled")
        self.assertEqual(
            items[later.input_id]["command"]["goal"][0]["text"], "After explicit review"
        )
        self.assertEqual(self.inputs.claim(self.session_id).input_id, later.input_id)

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
        with self.inputs.content_transaction(readonly=True) as (context, _store):
            for item in (first, edited):
                with self.assertRaises(ObjectNotFoundError):
                    context.session.structured_content.read(
                        brane_id=item.input_id,
                        schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
                        object_id=ObjectId(item.command_object_id),
                        max_bytes=2_000_000,
                    )
        with self.inputs.transaction() as store:
            self.assertIsNone(store.get(first.input_id))
            from branespace.data_layer.sqlite.agents.pending_inputs.store import (
                SQLitePendingInputStore,
            )

            SQLitePendingInputStore(store._connection).rebuild()
            self.assertIsNone(store.get(first.input_id))

    def test_command_revisions_reopen_from_database_without_file_writes(self):
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore

        with patch.object(LocalObjectStore, "put", side_effect=AssertionError("file write")):
            first = self.enqueue("Original database command")
            edited = self.inputs.edit(
                session_id=self.session_id,
                input_id=first.input_id,
                revision=first.revision,
                action="edit",
                text="Edited database command",
            )
            reopened = self.reopen_inputs()
            self.assertEqual(
                reopened.command(edited)["submission"]["goal"][0]["text"],
                "Edited database command",
            )
        with reopened.content_transaction(readonly=True) as (context, _store):
            for item, text in (
                (first, "Original database command"),
                (edited, "Edited database command"),
            ):
                raw = context.session.structured_content.read(
                    brane_id=item.input_id,
                    schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
                    object_id=ObjectId(item.command_object_id),
                    max_bytes=2_000_000,
                )
                self.assertEqual(json.loads(raw)["submission"]["goal"][0]["text"], text)

    def test_failed_content_publication_rolls_back_enqueue_and_edit(self):
        from branespace.data_layer.sqlite.substrate.content.store import (
            SQLiteStructuredContentStore,
        )

        original = SQLiteStructuredContentStore.publish

        def fail(store, **kwargs):
            original(store, **kwargs)
            raise RuntimeError("Synthetic failure after database body insertion")

        input_id = str(uuid4())
        with (
            patch.object(SQLiteStructuredContentStore, "publish", fail),
            self.assertRaises(RuntimeError),
        ):
            self.enqueue(input_id=input_id)
        with self.inputs.content_transaction(readonly=True) as (context, store):
            self.assertIsNone(store.get(input_id))
            self.assertIsNone(context.session.branes.get_brane(input_id))
            self.assertEqual(
                context.session._connection.execute(
                    "SELECT COUNT(*) FROM structured_content_references WHERE brane_id=?",
                    (input_id,),
                ).fetchone()[0],
                0,
            )
        first = self.enqueue("Keep original")
        with (
            patch.object(SQLiteStructuredContentStore, "publish", fail),
            self.assertRaises(RuntimeError),
        ):
            self.inputs.edit(
                session_id=self.session_id,
                input_id=first.input_id,
                revision=first.revision,
                action="edit",
                text="Must roll back",
            )
        self.assertEqual(
            self.inputs.command(first)["submission"]["goal"][0]["text"], "Keep original"
        )

    def test_missing_command_reference_does_not_fall_back_to_legacy_file(self):
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        item = self.enqueue()
        raw = canonical_json_bytes(self.inputs.command(item))
        LocalObjectStore(root=self.sessions.app_home / "objects").put(raw)
        with (
            self.assertRaises(ConversationStorageError),
            self.inputs.content_transaction() as (context, _store),
        ):
            context.session.structured_content.remove_references(
                brane_id=item.input_id,
                scope=context.scope,
            )
        self.assertEqual(self.inputs.command(item), json.loads(raw))
        # Intact JSON and a legacy file cannot conceal missing normalized fields.
        with self.inputs.execution.provider.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM personal_ordinary_commands WHERE object_id=?",
                (item.command_object_id,),
            )
        from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

        with self.assertRaises(ObjectStoreIntegrityError):
            self.inputs.command(item)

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
            _pending_input_admission=self.admission(claimed),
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
        with self.inputs.execution.provider.session() as session, session.read_snapshot():
            events = session.events.list_events()
        self.assertNotIn(secret_text, repr(events))
        with self.assertRaises(PendingInputConflict):
            self.enqueue("🙂" * 4097)


class PersonalPendingContract:
    test_presented_queue_reconciliation_allows_tool_readback = (
        assert_presented_queue_reconciliation_allows_tool_readback
    )

    def test_presenter_revoked_after_queue_read_blocks_reconciliation(self):
        turn = self._cancel_for_history(self.create())
        inputs = PendingInputs(self.home, execution=PersonalExecutionStorage(self.storage))
        checks = []

        def require_surface(session):
            session.require_coherent_read()
            checks.append(session)
            if len(checks) == 2:
                raise PermissionError("Presenter retired")

        with self.assertRaisesRegex(PermissionError, "Presenter retired"):
            inputs.snapshot(turn.conversation_id, require_surface=require_surface)
        self.assertEqual(len(checks), 2)
        with self.transaction() as (_, store, __):
            self.assertFalse(store.control(turn.conversation_id)["paused"])

    def test_direct_intake_acquires_routing_queue_and_schedule_in_a_single_call(self):
        assert_direct_intake_acquires_routing_queue_and_schedule_in_a_single_call(
            self, root=Path(__file__).resolve().parents[4]
        )

    test_checked_commands_preserve_order_across_batches_and_reject_stale_custody = (
        assert_checked_command_batch
    )
    test_idle_pending_work_observation_avoids_writer_and_sees_new_work = (
        assert_idle_pending_work_observation
    )
    test_pending_work_observation_cannot_hide_malformed_inventory = (
        assert_pending_work_observation_rejects_corruption
    )

    def fixture_execute(self, session, statement, values=()):
        return session._connection.execute(statement, values)

    initialize = turn_fixture.PersonalTurnContract.initialize
    args = turn_fixture.PersonalTurnContract.args
    create = turn_fixture.PersonalTurnContract.create
    _cancel_for_history = turn_fixture.PersonalTurnContract._cancel_for_history

    def conversation(self):
        return turn_fixture.create_session(
            app_home=self.home,
            clock=lambda: datetime(2026, 10, 6, tzinfo=UTC),
            storage_provider=self.storage,
            authority_scope="personal-native-proof",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
        ).session.session_id

    def record(self, session_id=None):
        if "input_content" not in self.__dict__:
            from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
            from tests.support.substrate.structured_content import create_managed_command

            with self.storage.session() as session, session.transaction() as scope:
                command = create_managed_command(session, scope)
            self.input_content = canonical_json_bytes(
                dict(
                    family="ordinary",
                    submission=dict(
                        preset_id=command.preset_id,
                        preset_revision=command.preset_revision,
                        goal=[dict(type="text", text="Synthetic pending input")],
                    ),
                )
            )
        return PendingInput(
            str(uuid4()),
            session_id or self.conversation(),
            "queue",
            1,
            "pending",
            1,
            ObjectId.from_bytes(self.input_content).value,
            "b" * 64,
        )

    @contextmanager
    def transaction(self):
        with self.storage.session() as session, session.transaction() as scope:
            yield session, session.personal_inputs.bound(self.principal, scope), scope

    def test_unchanged_snapshot_does_not_wait_for_an_unrelated_writer(self):
        conversation = self.conversation()
        inputs = PendingInputs(
            self.home, execution=PersonalExecutionStorage(self.storage, _legacy_allowed=True)
        )
        finished, results, errors = Event(), [], []

        def read():
            try:
                results.append(inputs.snapshot(conversation))
            except BaseException as error:
                errors.append(error)
            finally:
                finished.set()

        thread = Thread(target=read)
        try:
            with self.storage.session() as session, session.transaction():
                thread.start()
                read_during_writer = finished.wait(1)
        finally:
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertTrue(read_during_writer, "A queue read waited for unrelated write admission.")
        self.assertEqual(errors, [])
        self.assertEqual(results[0]["items"], [])
        self.assertFalse(results[0]["control"]["paused"])

    def test_reader_has_no_write_authority_and_expires_with_its_context(self):
        record = self.record()
        with self.transaction() as (_, writer, __):
            writer.put(record, content=self.input_content)
        from .test_selected_queue import assert_pending_reader_requires_snapshot

        assert_pending_reader_requires_snapshot(self)
        # A refused native observation may retire its participant irreversibly.
        with self.storage.session() as session, session.read_snapshot():
            before = session.events.list_events()
            with session.personal_inputs.reader(self.principal) as reader:
                self.assertEqual(reader.get(record.input_id), record)
                self.assertEqual(reader.list(record.session_id), (record,))
                facts = reader.snapshot_facts(record.session_id)
                self.assertEqual(facts.inputs, (record,))
                self.assertEqual(facts.control.payload(), reader.control(record.session_id))
                self.assertFalse(reader.ledger_is_empty())
                self.assertTrue(reader.has_work_candidates())
                self.assertIsNone(reader._operation_admission)
                with patch.object(
                    reader._history, "require_current", wraps=reader._history.require_current
                ) as current:
                    reader.control(record.session_id)
                    current.assert_called()
                with self.assertRaises(AttributeError):
                    facts.control.paused = True
                mutations = (
                    lambda: reader.put(
                        replace(record, input_id=str(uuid4())), content=self.input_content
                    ),
                    lambda: reader.advance(record, position=2),
                    lambda: reader.set_control(record.session_id, expected_revision=0, paused=True),
                    lambda: reader.record_model_context(
                        turn_id=str(uuid4()),
                        run_id=str(uuid4()),
                        invocation_id=str(uuid4()),
                        input_ids=(record.input_id,),
                    ),
                )
                for mutation in mutations:
                    with self.assertRaises(TransactionScopeError):
                        mutation()
                self.assertFalse(reader.control(record.session_id)["paused"])
            with self.assertRaises(TransactionScopeError):
                reader.get(record.input_id)
            for read in (
                reader.ledger_is_empty,
                reader.has_work_candidates,
                lambda: reader.snapshot_facts(record.session_id),
            ):
                with self.assertRaises(TransactionScopeError):
                    read()
            self.assertEqual(session.events.list_events(), before)

    def test_reader_rejects_foreign_principal_participants_and_thread(self):
        conversation = self.conversation()
        with self.storage.session() as session, session.read_snapshot():
            with (
                self.assertRaises(ValueError),
                session.personal_inputs.reader(PrincipalScope(str(uuid4()), str(uuid4()))),
            ):
                self.fail("A foreign principal was admitted.")
            with session.personal_inputs.reader(self.principal) as reader:
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(reader.control, conversation)
                    with self.assertRaises(TransactionScopeError):
                        future.result(timeout=2)
                with (
                    patch.object(reader._intake, "_connection", object()),
                    self.assertRaises(TransactionScopeError),
                ):
                    reader.control(conversation)
                self.assertFalse(reader.control(conversation)["paused"])

    def test_exact_scope_foreign_principal_and_closed_scope_are_refused(self):
        with self.transaction() as (session, store, scope):
            foreign = PrincipalScope(str(uuid4()), str(uuid4()))
            with self.assertRaises(ValueError):
                session.personal_inputs.bound(foreign, scope)
            with (
                patch.object(store._intake, "_connection", object()),
                self.assertRaises(TransactionScopeError),
            ):
                store.sessions()
        with self.assertRaises(TransactionScopeError):
            store.sessions()

    def test_control_cas_records_current_history_without_changing_dto(self):
        conversation = self.conversation()
        with self.transaction() as (session, store, _):
            paused = store.set_control(conversation, expected_revision=0, paused=True)
            self.assertEqual(set(paused), {"session_id", "revision", "paused", "reviewed_turn_id"})
            self.assertTrue(paused["paused"])
            _, latest = store._history_pair(CONTROL_EVENT, "session_id", conversation)
            self.assertEqual(latest.payload["history_id"], session.history.current().history_id)
            with self.assertRaises(PendingInputConflict):
                store.set_control(conversation, expected_revision=0, paused=False)
            self.assertFalse(
                store.set_control(conversation, expected_revision=1, paused=False)["paused"]
            )

    def test_foreign_control_history_is_never_current(self):
        conversation = self.conversation()
        with self.transaction() as (session, store, _):
            control = store.set_control(conversation, expected_revision=0, paused=True)
            session.events.append(
                event_type=CONTROL_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload={**control, "revision": 2, "history_id": str(uuid4())},
            )
            with self.assertRaises(PendingInputConflict):
                store.control(conversation)

    def test_input_graph_event_and_projection_are_atomic(self):
        assert_input_graph_event_and_projection_are_atomic(self)

    def test_stale_revision_immutable_identity_and_missing_relation_refused(self):
        record = self.record()
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            changed = store.advance(record, position=2)
            with self.assertRaises(PendingInputConflict):
                store.advance(record, position=3)
            with self.assertRaises(PendingInputConflict):
                store.put(replace(changed, revision=3, request_digest="c" * 64), previous=changed)
            with (
                patch.object(session.relations, "get_relation", return_value=None),
                self.assertRaises(PendingInputConflict),
            ):
                store.get(record.input_id)

    def test_missing_terminal_projection_cannot_hide_live_inventory(self):
        record = self.record()
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            session.events.append(
                event_type=INPUT_EVENT,
                source="wrong.owner",
                actor_id="local.node.operator",
                payload=record.advance(state="removed").payload(),
            )
            self.fixture_execute(
                session,
                "DELETE FROM conversation_pending_inputs WHERE input_id = " + self.placeholder,
                (record.input_id,),
            )
            for read in (lambda: store.list(record.session_id), store.sessions):
                with self.assertRaises(PendingInputConflict):
                    read()

    def test_claim_survives_pause_but_not_another_dispatch(self):
        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
            claimed = store.advance(record, state="dispatching")
            store.set_control(record.session_id, expected_revision=0, paused=True)
            self.assertEqual(store.require_claim(claimed), claimed)
            other = self.record(record.session_id)
            store.put(other, content=self.input_content)
            store.advance(other, state="dispatching")
            with self.assertRaises(ValueError):
                store.require_claim(claimed)

    def test_managed_capture_is_not_local_queue_authority(self):
        record = self.record()
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            session.events.append(
                event_type=CAPTURE_EVENT,
                source=INPUT_SOURCE,
                actor_id="foreign.managed",
                payload={"input_id": record.input_id},
            )
            with self.assertRaises(PendingInputConflict):
                store.get(record.input_id)

    def test_older_malformed_terminal_route_cannot_hide_behind_newer_route(self):
        conversation = self.conversation()
        with self.transaction() as (session, store, _):
            # No route projection is permitted to erase a canonical reservation.
            # A newer unrelated route used to hide this older invalid closure.
            for position in range(2):
                route = RoutingAttempt(
                    str(uuid4()),
                    conversation,
                    "preset_" + "a" * 32,
                    "rev_" + "b" * 32,
                    "sha256:" + str(position) * 64,
                    "sha256:" + "c" * 64,
                    "d" * 64,
                )
                session.events.append(
                    event_type=ROUTING_ATTEMPT_EVENT,
                    source=ROUTING_ATTEMPT_SOURCE,
                    actor_id="local.node.operator",
                    payload=route.payload(),
                )
                session.events.append(
                    event_type=ROUTING_ATTEMPT_EVENT,
                    source="wrong.owner" if position == 0 else ROUTING_ATTEMPT_SOURCE,
                    actor_id="local.node.operator",
                    payload=route.advance(state="cancelled").payload(),
                )
            with self.assertRaises(PendingInputConflict):
                store.active_route(conversation)

    def test_missing_owner_projection_cannot_erase_recovery_or_reuse_previous_authority(self):
        record = self.record()
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            self.assertEqual(store.sessions(), (record.session_id,))
            self.assertEqual(store.get(record.input_id), record)
            self.fixture_execute(
                session,
                "DELETE FROM resource_ownerships WHERE resource_id = " + self.placeholder,
                (record.session_id,),
            )
            for read in (store.sessions, lambda: store.get(record.input_id)):
                with self.assertRaises(PendingInputConflict):
                    read()

    def poison_terminal_input(self, *, move=False, completed=False, invalid_interior=False):
        record = self.record()
        other = self.conversation() if move else record.session_id
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            if invalid_interior:
                held = record.advance(state="held")
                for intermediate in (held, replace(held, revision=3, state="pending")):
                    session.events.append(
                        event_type=INPUT_EVENT,
                        source=INPUT_SOURCE,
                        actor_id="local.node.operator",
                        payload=intermediate.payload(),
                    )
            changed = replace(
                record,
                revision=4 if invalid_interior else 2,
                state="completed" if completed else "removed",
                session_id=other,
                request_digest=record.request_digest
                if move or completed or invalid_interior
                else "c" * 64,
            )
            event = session.events.append(
                event_type=INPUT_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload=changed.payload(),
            )
            fields = changed.payload()
            self.fixture_execute(
                session,
                "UPDATE conversation_pending_inputs SET "
                + ", ".join(field + " = " + self.placeholder for field in fields)
                + ", latest_event_id = "
                + self.placeholder
                + " WHERE input_id = "
                + self.placeholder,
                (*fields.values(), event.id, record.input_id),
            )
            for read in (
                lambda: store.get(record.input_id),
                lambda: store.list(record.session_id),
                store.sessions,
            ):
                with self.assertRaises(PendingInputConflict):
                    read()

    def test_terminal_input_cannot_change_immutable_identity_and_disappear(self):
        self.poison_terminal_input()

    def test_moved_terminal_input_cannot_disappear_from_its_original_session(self):
        self.poison_terminal_input(move=True)

    def test_pending_input_cannot_become_completed_without_admission(self):
        self.poison_terminal_input(completed=True)

    def test_valid_terminal_head_cannot_hide_an_invalid_intermediate_transition(self):
        self.poison_terminal_input(invalid_interior=True)

    def test_missing_latest_cancelled_turn_cannot_bypass_queue_review(self):
        turn = self._cancel_for_history(self.create())
        record = self.record(turn.conversation_id)
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            self.fixture_execute(
                session,
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + self.placeholder,
                (turn.turn_id,),
            )
        pending = PendingInputs(self.home, execution=PersonalExecutionStorage(self.storage))
        with self.assertRaises(PendingInputConflict):
            pending.claim(record.session_id)
        with self.transaction() as (_, store, __):
            self.assertEqual(store.get(record.input_id), record)

    def test_terminal_route_cannot_change_immutable_identity_and_disappear(self):
        conversation = self.conversation()
        route = RoutingAttempt(
            str(uuid4()),
            conversation,
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "sha256:" + "a" * 64,
            "sha256:" + "c" * 64,
            "d" * 64,
        )
        with self.transaction() as (session, store, _):
            first = session.events.append(
                event_type=ROUTING_ATTEMPT_EVENT,
                source=ROUTING_ATTEMPT_SOURCE,
                actor_id="local.node.operator",
                payload=route.payload(),
            )
            session.branes.create_brane(
                brane_id=route.attempt_id,
                brane_type=ROUTING_ATTEMPT_BRANE,
                source_event_id=first.id,
            )
            changed = replace(
                route, revision=2, state="cancelled", request_digest="sha256:" + "b" * 64
            )
            latest = session.events.append(
                event_type=ROUTING_ATTEMPT_EVENT,
                source=ROUTING_ATTEMPT_SOURCE,
                actor_id="local.node.operator",
                payload=changed.payload(),
            )
            fields = dict(
                attempt_id=route.attempt_id,
                conversation_id=conversation,
                request_key_digest=route.request_key_digest,
                state=route.state,
                revision=route.revision,
                turn_id=None,
                latest_event_id=first.id,
                payload_json=json.dumps(route.payload(), sort_keys=True, separators=(",", ":")),
            )
            self.fixture_execute(
                session,
                "INSERT INTO conversation_routing_attempts ("
                + ", ".join(fields)
                + ") VALUES ("
                + ", ".join(self.placeholder for _ in fields)
                + ")",
                tuple(fields.values()),
            )
            self.fixture_execute(
                session,
                "UPDATE conversation_routing_attempts SET state = "
                + self.placeholder
                + ", revision = 2, latest_event_id = "
                + self.placeholder
                + ", payload_json = "
                + self.placeholder
                + " WHERE attempt_id = "
                + self.placeholder,
                (changed.state, latest.id, json.dumps(changed.payload()), route.attempt_id),
            )
            with self.assertRaises(PendingInputConflict):
                store.active_route(conversation)

    def test_routing_digest_uses_its_registered_digest_contract(self):
        with self.transaction() as (_, store, __):
            self.assertIsNone(store.route_by_request("sha256:" + "a" * 64))
            with self.assertRaises(ValueError):
                store.route_by_request("a" * 64)


class SQLitePersonalPendingTests(PersonalPendingContract, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        turn_fixture.SQLitePersonalTurnTests.setUp(self)
        self.addCleanup(self.storage.connection_owner.close)


class PostgreSQLPersonalPendingTests(
    PersonalPendingContract, restore_fixture.PostgreSQLRestoreFixture
):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected-home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            initial = session.history.current()
        self.storage = self.provider(initial)
        self.initialize()

    def test_restored_history_cannot_reinterpret_personal_queue_control(self):
        conversation = self.conversation()
        with self.transaction() as (_, store, __):
            store.set_control(conversation, expected_revision=0, paused=True)
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        transition = self.transition(history, departed)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            lease.transaction() as (_, scope),
        ):
            current = lease.publish_history(transition, scope=scope)
        self.storage = self.provider(current)
        with (
            self.storage.session() as session,
            session.transaction() as scope,
            self.assertRaises(PendingInputConflict),
        ):
            session.personal_inputs.bound(self.principal, scope)
