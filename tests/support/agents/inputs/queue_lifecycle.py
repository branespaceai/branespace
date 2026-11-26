"""Queue handoff, shutdown and update holds during live work."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
    SQLitePersonalPendingInputStore,
)
from tests.integration.agents.sessions import http_session_fixtures as http
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE


class QueueLifecycleChecks:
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
            patch.object(
                SQLitePersonalPendingInputStore, "sessions", return_value=(self.session_id, other)
            ),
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
        with patch.object(
            self.endpoint.service, "content_transaction", side_effect=OSError("unavailable")
        ):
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
