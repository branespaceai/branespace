import sqlite3
import tempfile
import unittest
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.app.services.agents.sessions.personal.storage import personal_turn_session
from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
    SQLitePersonalPendingInputStore,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.sessions import http_session_fixtures as http
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, configured_service


class Surface:
    def require_surface(self, **surface):
        if surface["presenter_session_id"] != http.PRESENTER_SESSION_ID:
            raise ValueError("unavailable")
        return surface


class HttpQueueTests(unittest.TestCase):
    def test_enqueue_and_duplicate_return_the_acknowledged_writer_snapshot(self):
        responses = []
        for _ in range(2):
            with patch.object(self.endpoint.service, "content_transaction",
                              wraps=self.endpoint.service.content_transaction) as visits:
                response = self.client.post(self.path, json=self.command, headers=self.headers)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(visits.call_count, 1)
            self.assertFalse(visits.call_args.kwargs.get("readonly", False))
            responses.append(response.json())
        self.assertEqual(responses[0], responses[1])
        self.assertEqual(len(responses[0]["items"]), 1)
        self.assertEqual(responses[0]["items"][0]["state"], "pending")

    def test_inventory_and_first_claim_share_one_acknowledged_writer(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        self.endpoint._work_poll = Mock()
        self.endpoint._work_poll.read.return_value.pending_inputs = True
        with (
            patch.object(self.endpoint.service, "content_transaction",
                         wraps=self.endpoint.service.content_transaction) as visits,
            patch.object(self.endpoint._executor, "submit", return_value=Future()) as dispatch,
        ):
            self.endpoint._poll_once()
        self.assertEqual([call.kwargs for call in visits.call_args_list],
                         [{"readonly": True}, {"wait_for_locks": False}])
        dispatch.assert_called_once()
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "dispatching"
        )

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service, profile, revision = configured_service(Path(temporary.name))
        self.session_id = self.service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="http-queue",
        ).session.session_id
        self.session = AppAgentSessionEndpoint(service=self.service, worker=None)
        self.endpoint = AppPendingInputEndpoint(
            home=self.service.app_home, session=self.session, function_tools=Surface(), routing=None
        )
        self.addCleanup(self.endpoint.close)
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    http.route_services(self.session), pending_input_endpoint=self.endpoint
                )
            )
        )
        self.addCleanup(self.client.close)
        self.path = f"{http.PATH}/{self.session_id}/inputs"
        self.headers = {
            **http.AUTHORIZATION,
            "Branespace-Presenter-Session-Id": http.PRESENTER_SESSION_ID,
            "Origin": http.SHELL_ORIGIN,
        }
        self.command = dict(
            input_id=str(uuid4()),
            mode="queue",
            family="ordinary",
            submission=dict(
                preset_id=profile,
                preset_revision=revision,
                model_id=None,
                goal=[dict(type="text", text="Work after this turn")],
            ),
        )

    def test_empty_snapshot_and_idle_tick_keep_bounded_reads_without_writer_commit(self):
        def observed(action):
            counts = Counter()
            original = sqlite3.connect

            def connect(*args, **kwargs):
                connection = original(*args, **kwargs)
                connection.set_trace_callback(lambda sql: counts.update([sql.split(None, 1)[0]]))
                return connection

            with patch.object(sqlite3, "connect", connect):
                result = action()
            self.assertEqual(counts["COMMIT"], 0)
            return result, counts["SELECT"] + counts["WITH"]

        for _ in range(2):
            result, reads = observed(lambda: self.endpoint.snapshot(session_id=self.session_id))
            self.assertEqual(result["items"], [])
            self.assertLessEqual(reads, 66)
            _, reads = observed(self.endpoint._poll_once)
            self.assertLessEqual(reads, 13)
            self.assertFalse(self.endpoint._futures)

    def test_canonical_input_without_projection_cannot_be_treated_as_empty(self):
        result = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(result.status_code, 202, result.text)
        # Corrupt the projection in a separate fixture writer. An admitted
        # operation correctly rejects unregistered raw mutation before commit.
        with self.endpoint.service.execution.provider.session() as writer, writer.transaction():
            writer._connection.execute("DELETE FROM conversation_pending_inputs")
        with self.endpoint.service.transaction(readonly=True) as reader:
            self.assertFalse(reader.ledger_is_empty())
        with self.assertRaises(PendingInputConflict):
            self.endpoint.service.sessions()

    def test_enqueue_after_empty_observation_is_found_by_the_next_tick(self):
        queues = self.endpoint.service
        transaction = queues.content_transaction
        inserted = []

        @contextmanager
        def intervene(*, readonly=False, wait_for_locks=True):
            with transaction(readonly=readonly, wait_for_locks=wait_for_locks) as value:
                yield value
            if not inserted:
                inserted.append(True)
                queues.enqueue(
                    session_id=self.session_id,
                    input_id=str(uuid4()),
                    mode="queue",
                    command=dict(
                        family="ordinary",
                        surface={"authority_scope": AUTHORITY_SCOPE},
                        submission=self.command["submission"],
                    ),
                )

        with patch.object(queues, "content_transaction", side_effect=intervene):
            self.assertEqual(queues.sessions(), ())
        self.assertEqual(queues.sessions(), (self.session_id,))

    def test_failed_fixed_read_does_not_leave_an_admission_for_later_getters(self):
        with self.endpoint.service.transaction(readonly=True) as reader:
            with (
                patch.object(reader, "_route_candidates", side_effect=ValueError("synthetic")),
                self.assertRaises(ValueError),
            ):
                reader.snapshot_facts(self.session_id)
            self.assertIsNone(reader._operation_admission)
            with patch.object(
                reader._history, "require_current", wraps=reader._history.require_current
            ) as current:
                self.assertFalse(reader.control(self.session_id)["paused"])
                current.assert_called()

    def test_projection_input_without_canonical_fact_cannot_be_treated_as_empty(self):
        from branespace.kernel.domain.agents.sessions.pending_inputs import (
            INPUT_BRANE,
            PendingInput,
        )
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.substrate.objects import ObjectId

        with personal_turn_session(self.endpoint.service.execution, admitted_writer=False) as context:
            store = context.session.personal_inputs.bound(context.principal_scope, context.scope)
            event_id = store.latest_turn(self.session_id).source_event_id
            raw = canonical_json_bytes(
                dict(
                    family="ordinary",
                    surface={"authority_scope": AUTHORITY_SCOPE},
                    submission=self.command["submission"],
                )
            )
            record = PendingInput(
                str(uuid4()),
                self.session_id,
                "queue",
                1,
                "pending",
                1,
                ObjectId.from_bytes(raw).value,
                "b" * 64,
            )
            store._branes.create_brane(
                brane_id=record.input_id, brane_type=INPUT_BRANE, source_event_id=event_id
            )
            store._commands.publish(brane_id=record.input_id, raw=raw, scope=store._scope)
            values = record.payload()
            columns = (*values, "latest_event_id")
            store._connection.execute(
                f"INSERT INTO conversation_pending_inputs ({','.join(columns)}) "
                f"VALUES ({','.join('?' for _ in columns)})",
                (*values.values(), event_id),
            )
        with self.endpoint.service.transaction(readonly=True) as reader:
            self.assertFalse(reader.ledger_is_empty())
        with self.assertRaises(PendingInputConflict):
            self.endpoint.service.sessions()

    def test_pause_only_reconciliation_returns_updated_control(self):
        submission = self.command["submission"]
        result = self.service.submit_turn(
            session_id=self.session_id,
            preset_id=submission["preset_id"],
            preset_revision=submission["preset_revision"],
            model_id=None,
            text_blocks=("Synthetic pending turn",),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="queue-pause-only",
        )
        self.service.cancel_turn(
            session_id=self.session_id,
            turn_id=result.turn.turn_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="queue-pause-only-cancel",
        )
        snapshot = self.endpoint.snapshot(session_id=self.session_id)
        self.assertEqual(snapshot["items"], [])
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["control"]["revision"], 1)

    def test_update_hold_leaves_pending_prompt_unchanged_then_hands_off_once(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        before = self.endpoint.snapshot(session_id=self.session_id)
        hold = self.endpoint.pause_for_update()
        self.assertTrue(self.endpoint.update_pause_settled(hold))
        with patch.object(self.endpoint.service, "sessions") as sessions:
            self.endpoint._poll_once()
            sessions.assert_not_called()
        self.assertEqual(self.endpoint.snapshot(session_id=self.session_id), before)
        self.endpoint.resume_after_update(hold)
        self.endpoint._poll_once()
        self.endpoint._futures[self.session_id].result(timeout=5)
        later = self.endpoint.pause_for_update()
        self.endpoint._poll_once()
        self.assertTrue(self.endpoint.update_pause_settled(later))
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "running"
        )
        self.endpoint.resume_after_update(later)
        self.endpoint._poll_once()
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)

    def test_claim_carries_command_without_a_second_content_visit(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        original, reads = self.endpoint.service.command, []

        def read(record, *, store=None, content=None):
            self.assertIsNotNone(store)
            self.assertIsNotNone(content)
            reads.append(record.input_id)
            return original(record, store=store, content=content)

        with patch.object(self.endpoint.service, "command", read):
            self.endpoint._poll_once()
            self.endpoint._futures[self.session_id].result(timeout=5)
        self.assertEqual(reads, [self.command["input_id"]])
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)

    def test_pause_during_claim_keeps_owned_handoff_and_stops_next_conversation(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        other = self.service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="other-update-queue",
        ).session.session_id
        self.assertEqual(
            self.client.post(
                f"{http.PATH}/{other}/inputs",
                headers=self.headers,
                json={**self.command, "input_id": str(uuid4())},
            ).status_code,
            202,
        )
        entered, release = Event(), Event()
        claim = self.endpoint.service.claim

        def blocked_claim(session_id, **options):
            entered.set()
            self.assertTrue(release.wait(5))
            return claim(session_id, **options)

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.endpoint.service, "claim", side_effect=blocked_claim),
            patch.object(SQLitePersonalPendingInputStore, "sessions",
                         return_value=(self.session_id, other)),
        ):
            polling = pool.submit(self.endpoint._poll_once)
            try:
                self.assertTrue(entered.wait(2))
                hold = self.endpoint.pause_for_update()
                self.assertFalse(self.endpoint.update_pause_settled(hold))
            finally:
                release.set()
            polling.result(timeout=5)
            self.endpoint._futures[self.session_id].result(timeout=5)
        self.endpoint._poll_once()
        self.assertTrue(self.endpoint.update_pause_settled(hold))
        self.assertEqual(self.endpoint.snapshot(session_id=other)["items"][0]["state"], "pending")
        self.assertFalse(self.endpoint.snapshot(session_id=other)["control"]["paused"])
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)
        self.assertEqual(self.service.get_session(session_id=other).summary.turn_count, 0)
        self.endpoint.resume_after_update(hold)

    def test_update_waits_for_handoff_response_and_acknowledgement(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        entered, release = Event(), Event()
        submit = self.session.submit_turn

        def blocked_submit(**command):
            result = submit(**command)
            entered.set()
            self.assertTrue(release.wait(5))
            return result

        with patch.object(self.session, "submit_turn", side_effect=blocked_submit):
            try:
                self.endpoint._poll_once()
                self.assertTrue(entered.wait(2))
                hold = self.endpoint.pause_for_update()
                self.endpoint._poll_once()
                self.assertFalse(self.endpoint.update_pause_settled(hold))
            finally:
                release.set()
            self.endpoint._futures[self.session_id].result(timeout=5)
        self.endpoint._poll_once()
        self.assertTrue(self.endpoint.update_pause_settled(hold))
        self.endpoint.resume_after_update(hold)
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)

    def test_lost_claim_acknowledgement_keeps_update_busy_without_replay(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        claim_inventory = self.endpoint._claim_inventory

        def lose_acknowledgement():
            claim_inventory()
            # Lose the result after the owning writer has committed.
            raise OSError("private fixture detail")

        with patch.object(self.endpoint, "_claim_inventory", side_effect=lose_acknowledgement):
            self.endpoint._poll_once()
        hold = self.endpoint.pause_for_update()
        for _ in range(2):
            self.endpoint._poll_once()
            self.assertFalse(self.endpoint.update_pause_settled(hold))
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "dispatching"
        )
        self.endpoint.resume_after_update(hold)
        self.endpoint._poll_once()
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)

    def test_unconfirmed_failure_receipt_stays_busy_after_future_returns(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        with (
            patch.object(self.session, "submit_turn", side_effect=RuntimeError("fixture refusal")),
            patch.object(
                self.endpoint.service, "hold", side_effect=OSError("fixture lost receipt")
            ),
        ):
            self.endpoint._poll_once()
            with self.assertRaises(OSError):
                self.endpoint._futures[self.session_id].result(timeout=5)
        hold = self.endpoint.pause_for_update()
        self.endpoint._poll_once()
        self.assertFalse(self.endpoint.update_pause_settled(hold))
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)
        # Explicit existing recovery in this disposable fixture is not an update action.
        self.endpoint.service.recover()
        self.endpoint._poll_once()
        self.assertTrue(self.endpoint.update_pause_settled(hold))
        self.endpoint.resume_after_update(hold)
        self.endpoint._poll_once()
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "held"
        )

    def test_update_hold_is_exact_and_cannot_reverse_shutdown(self):
        hold = self.endpoint.pause_for_update()
        with self.assertRaises(RuntimeError):
            self.endpoint.pause_for_update()
        for invalid in (None, object()):
            with self.assertRaises(RuntimeError):
                self.endpoint.resume_after_update(invalid)
            with self.assertRaises(RuntimeError):
                self.endpoint.update_pause_settled(invalid)
        self.endpoint.resume_after_update(hold)
        later = self.endpoint.pause_for_update()
        with self.assertRaises(RuntimeError):
            self.endpoint.resume_after_update(hold)
        self.assertTrue(self.endpoint.update_pause_settled(later))
        self.endpoint.close()
        with self.assertRaises(RuntimeError):
            self.endpoint.resume_after_update(later)
        with self.assertRaises(RuntimeError):
            self.endpoint.pause_for_update()

    def test_pause_during_startup_waits_for_recovery_without_new_claims(self):
        entered, release = Event(), Event()
        recover = self.endpoint.service.recover

        def blocked_recovery():
            entered.set()
            self.assertTrue(release.wait(5))
            recover()

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.endpoint.service, "recover", side_effect=blocked_recovery),
        ):
            starting = pool.submit(self.endpoint.start)
            try:
                self.assertTrue(entered.wait(2))
                hold = self.endpoint.pause_for_update()
                self.assertFalse(self.endpoint.update_pause_settled(hold))
            finally:
                release.set()
            starting.result(timeout=5)
        self.assertTrue(self.endpoint.update_pause_settled(hold))
        self.endpoint.resume_after_update(hold)

    def test_failed_startup_recovery_cannot_look_idle_for_update(self):
        with (
            patch.object(self.endpoint.service, "recover", side_effect=OSError("fixture failure")),
            self.assertRaises(OSError),
        ):
            self.endpoint.start()
        hold = self.endpoint.pause_for_update()
        self.assertFalse(self.endpoint.update_pause_settled(hold))
        self.endpoint.resume_after_update(hold)

    def test_update_cannot_assume_settlement_when_readback_is_unavailable(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        self.endpoint._poll_once()
        self.endpoint._futures[self.session_id].result(timeout=5)
        hold = self.endpoint.pause_for_update()
        with patch.object(self.endpoint.service, "content_transaction", side_effect=OSError("unavailable")):
            self.endpoint._poll_once()
            self.assertFalse(self.endpoint.update_pause_settled(hold))
        self.endpoint._poll_once()
        self.assertTrue(self.endpoint.update_pause_settled(hold))
        self.endpoint.resume_after_update(hold)
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)

    def test_executor_failure_retains_unstarted_claim_for_inspection(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        with patch.object(self.endpoint._executor, "submit", side_effect=RuntimeError("fixture")):
            self.endpoint._poll_once()
        hold = self.endpoint.pause_for_update()
        self.endpoint._poll_once()
        self.assertFalse(self.endpoint.update_pause_settled(hold))
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)
        self.endpoint.resume_after_update(hold)
        self.endpoint._poll_once()
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)

    def test_close_waits_for_startup_recovery_before_retiring_executor(self):
        entered, release, closing = Event(), Event(), Event()
        recover = self.endpoint.service.recover

        def blocked_recovery():
            entered.set()
            self.assertTrue(release.wait(5))
            recover()

        def close():
            closing.set()
            self.endpoint.close()

        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch.object(self.endpoint.service, "recover", side_effect=blocked_recovery),
        ):
            starting = pool.submit(self.endpoint.start)
            try:
                self.assertTrue(entered.wait(2))
                closed = pool.submit(close)
                self.assertTrue(closing.wait(2))
                self.assertTrue(self.endpoint._stop.wait(2))
                self.assertFalse(closed.done())
            finally:
                release.set()
            starting.result(timeout=5)
            closed.result(timeout=5)
        self.assertIsNone(self.endpoint._thread)

    def test_http_enqueue_then_actual_ordinary_handoff_and_receipt(self):
        result = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.json()["items"][0]["state"], "pending")
        self.assertNotIn("surface", result.json()["items"][0]["command"])
        claimed = self.endpoint.service.claim(self.session_id)
        self.endpoint._dispatch(claimed)
        read = self.client.get(self.path, headers=self.headers)
        self.assertEqual(read.status_code, 200, read.text)
        item = read.json()["items"][0]
        self.assertEqual(item["state"], "running", item)
        turn = self.service.get_turn(session_id=self.session_id, turn_id=item["turn_id"])
        self.assertEqual(turn.submitted_text_blocks, ("Work after this turn",))
        duplicate = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)

    def test_missing_origin_and_presenter_are_rejected_before_admission(self):
        for missing in ("Origin", "Branespace-Presenter-Session-Id"):
            headers = {k: v for k, v in self.headers.items() if k != missing}
            result = self.client.post(self.path, json=self.command, headers=headers)
            self.assertGreaterEqual(result.status_code, 400)
        self.assertEqual(self.endpoint.snapshot(session_id=self.session_id)["items"], [])

    def test_closed_submission_and_unsupported_steering(self):
        self.command["submission"]["grant_permissions"] = True
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 422
        )
        command = dict(
            input_id=str(uuid4()),
            mode="steer",
            family="steer",
            submission=dict(text="Change this"),
            target_turn_id=str(uuid4()),
        )
        self.assertEqual(
            self.client.post(self.path, json=command, headers=self.headers).status_code, 409
        )

    def test_capture_preserves_explicit_nullable_run_controls(self):
        from tests.support.agents.runs.session_service import _create_qwen_sequential_preset

        profile = _create_qwen_sequential_preset(self.service)
        self.command["submission"].update(
            sequential_preset_id=profile.preset_id,
            sequential_preset_revision=profile.revision,
        )
        self.command["submission"]["run_defaults"] = dict(
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            response_operators=None,
        )
        result = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(
            result.json()["items"][0]["command"]["run_defaults"],
            self.command["submission"]["run_defaults"],
        )

    def test_archived_queue_cannot_block_another_conversation(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        self.service.archive_session(
            session_id=self.session_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="archive-queued-session",
        )
        other = self.service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="other-queued-session",
        ).session.session_id
        response = self.client.post(
            f"{http.PATH}/{other}/inputs",
            json={**self.command, "input_id": str(uuid4())},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 202, response.text)
        # One poll pass, with the unavailable conversation deliberately first.
        with (
            patch.object(self.endpoint.service, "sessions", return_value=(self.session_id, other)),
        ):
            self.endpoint._poll_once()
        self.assertIn(other, self.endpoint._futures)
        self.endpoint._futures[other].result(timeout=5)
        self.assertEqual(self.endpoint.snapshot(session_id=other)["items"][0]["state"], "running")

    def test_shutdown_drains_an_admitted_handoff_before_returning(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        entered, release, closed = Event(), Event(), Event()
        submit = self.session.submit_turn

        def blocked_submit(**command):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test handoff timed out")
            return submit(**command)

        with patch.object(self.session, "submit_turn", side_effect=blocked_submit):
            item = self.endpoint.service.claim(self.session_id)
            future = self.endpoint._executor.submit(self.endpoint._dispatch, item)
            self.assertTrue(entered.wait(5))
            closing = Thread(target=lambda: (self.endpoint.close(), closed.set()))
            closing.start()
            try:
                self.assertFalse(closed.wait(0.05), "Shutdown returned with live admission custody")
            finally:
                release.set()
                closing.join(5)
                future.result(timeout=5)
            self.assertTrue(closed.is_set())
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "running"
        )

    def test_pause_after_claim_does_not_cancel_owned_handoff(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        claim = self.endpoint.service.claim(self.session_id)
        paused = self.client.post(
            self.path + "/control", json={"revision": 0, "paused": True}, headers=self.headers
        )
        self.assertEqual(paused.status_code, 200, paused.text)
        self.endpoint._dispatch(claim)
        snapshot = self.client.get(self.path, headers=self.headers).json()
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["items"][0]["state"], "running")
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)

    def test_presenter_is_rechecked_inside_selected_acceptance(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        claim = self.endpoint.service.claim(self.session_id)
        surface = self.endpoint.require_surface
        calls = []

        def expire_after_dispatch_check(**arguments):
            calls.append(True)
            if len(calls) > 1:
                raise ValueError("presenter expired")
            return surface(**arguments)

        with patch.object(
            self.endpoint, "require_surface", side_effect=expire_after_dispatch_check
        ):
            self.endpoint._dispatch(claim)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "held"
        )

    def test_admission_cannot_change_captured_ordinary_prompt(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        claim = self.endpoint.service.claim(self.session_id)
        submit = self.session.submit_turn

        def changed_submission(**arguments):
            return submit(**{**arguments, "text_blocks": ("different captured prompt",)})

        with patch.object(self.session, "submit_turn", side_effect=changed_submission):
            self.endpoint._dispatch(claim)
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "held"
        )

    def test_acknowledged_queue_write_with_close_fault_requires_inspection(self):
        from contextlib import contextmanager

        provider = self.endpoint.service.execution.provider
        provider_type = type(provider)
        original, exited_writers = provider_type.phase_session, []

        @contextmanager
        def lost_close(selected, **kwargs):
            with original(selected, **kwargs) as owner:
                yield owner
            if not kwargs.get("readonly", False):
                exited_writers.append(owner)
                raise OSError("synthetic private native detail")

        with patch.object(provider_type, "phase_session", lost_close):
            response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(len(exited_writers), 1)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("Inspect the queue", response.text)
        self.assertNotIn("synthetic private native detail", response.text)
        snapshot = self.client.get(self.path, headers=self.headers)
        self.assertEqual(snapshot.status_code, 200, snapshot.text)
        self.assertEqual(len(snapshot.json()["items"]), 1)
        self.assertEqual(snapshot.json()["items"][0]["input_id"], self.command["input_id"])
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)

    def test_pending_endpoint_cannot_pair_foreign_object_home_or_execution(self):
        with self.assertRaises(ValueError):
            AppPendingInputEndpoint(
                home=self.service.app_home / "other",
                session=self.session,
                function_tools=Surface(),
                routing=None,
            )
        with self.assertRaises(ValueError):
            AppPendingInputEndpoint(
                home=self.service.app_home,
                session=self.session,
                function_tools=Surface(),
                routing=None,
                execution=replace(self.service._execution),
            )
