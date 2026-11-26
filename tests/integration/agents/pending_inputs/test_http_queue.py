import asyncio
import json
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
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import (
    PersonalExecutionStorage,
    personal_turn_session,
)
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
    SQLitePersonalPendingInputStore,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.pending_inputs import test_queue
from tests.integration.agents.sessions import http_session_fixtures as http
from tests.support.agents.inputs.reads import (
    assert_owned_queue_stage_acquires_input_graph_once_until_write,
)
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
            with patch.object(
                self.endpoint.service,
                "content_transaction",
                wraps=self.endpoint.service.content_transaction,
            ) as visits:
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
            patch.object(
                self.endpoint.service,
                "content_transaction",
                wraps=self.endpoint.service.content_transaction,
            ) as visits,
            patch.object(self.endpoint._executor, "submit", return_value=Future()) as dispatch,
        ):
            self.endpoint._poll_once()
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

        visits.assert_called_once_with(
            wait_for_locks=False,
            atomic=True,
            private_read=PersonalConversationRead(self.session_id, queue="claim"),
        )
        dispatch.assert_called_once()
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "dispatching"
        )

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service, profile, revision = configured_service(Path(temporary.name))
        self.addCleanup(self.service.close)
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
        def intervene(**options):
            with transaction(**options) as value:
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

        with personal_turn_session(
            self.endpoint.service.execution, admitted_writer=False
        ) as context:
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

    def test_accepted_queue_receipt_settles_without_second_acknowledgement_writer(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        with patch.object(
            self.endpoint.service, "acknowledge", wraps=self.endpoint.service.acknowledge
        ) as acknowledge:
            self.endpoint._poll_once()
            self.endpoint._futures[self.session_id].result(timeout=5)
            acknowledge.assert_not_called()
        with self.endpoint.service.content_transaction(readonly=True) as (_, store):
            record = store.get(self.command["input_id"])
            self.assertEqual(record.state, "running")
            self.assertEqual(store.get_turn(record.turn_id).conversation_id, self.session_id)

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

    def test_acceptance_decodes_the_command_observed_with_the_current_claim(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        claimed = self.endpoint.service.claim(self.session_id)
        self.assertEqual(claimed.state, "dispatching")
        calls = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with self.endpoint.service.content_transaction(atomic=True) as (_, store):
            expected = store.command(claimed)
            with calls.enabled(), calls.measure("claim"):
                observed, command = store.claim_command(claimed)
            self.assertEqual((observed, command), (claimed, expected))
            with self.assertRaises(PendingInputConflict):
                store.claim_command(replace(claimed, revision=claimed.revision + 1))
        sites = {
            site.rsplit(":", 1)[-1]
            for call in calls.calls
            if call["method"] == "execute"
            for site in call["sites"]
        }
        self.assertIn("read_current_intake", sites)
        self.assertNotIn("acquire_command_rows", sites)

    def test_queue_acceptance_finishes_its_reservation_in_the_turn_command(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        claimed = self.endpoint.service.claim(self.session_id)
        calls = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with calls.enabled(), calls.measure("acceptance"):
            self.assertTrue(self.endpoint._dispatch(claimed))
        writers = {
            site.rsplit(":", 1)[-1]
            for call in calls.calls
            if call["method"] == "execute"
            for site in call["sites"]
        }
        self.assertIn("write_document", writers)
        scalar_finishes = [
            row
            for row in calls.calls
            if row["method"] == "execute"
            and any(
                "command_idempotency" in site and site.endswith(":complete")
                for site in row["sites"]
            )
        ]
        self.assertEqual(scalar_finishes, [])
        with self.endpoint.service.transaction(readonly=True) as reader:
            turn_id = reader.get(claimed.input_id).turn_id
            row = reader._connection.execute(
                "SELECT c.state,c.invocation_id,c.trace_event_id,c.trace_event_sequence,t.accepted_event_id,"
                "t.accepted_event_sequence FROM command_idempotency c JOIN conversation_agent_turns t "
                "ON t.turn_id=c.invocation_id WHERE t.turn_id=?",
                (turn_id,),
            ).fetchone()
            self.assertEqual(tuple(row), ("completed", turn_id, row[4], row[5], row[4], row[5]))

    def test_rewritten_acceptance_receipt_rolls_back_turn_and_link(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        claimed = self.endpoint.service.claim(self.session_id)
        from branespace.data_layer.agent_custody.turns.transitions import _GraphTurn

        publish, rewritten = _GraphTurn.write_document, []

        def tamper(turn, writer, graph, event, input_args=()):
            publish(turn, writer, graph, event, input_args)
            if turn.reservation is not None:
                changed = writer.connection.execute(
                    "UPDATE command_idempotency SET request_digest=? WHERE trace_event_id=? AND state='completed'",
                    ("sha256:" + "a" * 64, event[0]),
                )
                rewritten.append(changed.rowcount)
                changed.close()

        with patch.object(_GraphTurn, "write_document", tamper):
            self.endpoint._dispatch(claimed)
        self.assertEqual(rewritten, [1])
        with self.endpoint.service.transaction(readonly=True) as reader:
            self.assertIsNone(reader.get(claimed.input_id).turn_id)
            self.assertEqual(
                reader._connection.execute(
                    "SELECT COUNT(*) FROM conversation_agent_turns WHERE conversation_id=?",
                    (self.session_id,),
                ).fetchone()[0],
                0,
            )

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

    def test_answer_commits_the_exact_running_input_before_notifying_the_scheduler(self):
        self._finish_queued_answer(stale=False)

    def test_stale_queue_locator_allows_answer_and_leaves_ordinary_recovery_available(self):
        self._finish_queued_answer(stale=True)

    def test_restart_uses_the_durable_queue_link_to_settle_with_the_answer(self):
        self._finish_queued_answer(stale=False, restarted=True)

    def test_worker_with_only_the_acceptance_receipt_settles_its_own_input(self):
        from branespace.app.server.features.agents.agent_sessions.worker import AgentSessionWorker
        from tests.support.agents.runs.session_service import _SuccessfulAgentRunCommand

        command = _SuccessfulAgentRunCommand(app_home=self.service.app_home)
        generation = str(uuid4())
        worker = AgentSessionWorker(
            service=self.service,
            command=command,
            authority_scope=AUTHORITY_SCOPE,
            generation_id=generation,
        )
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        item = self.endpoint.service.claim(self.session_id)
        submit = self.service.submit_turn
        receipts = []

        def accepted(**values):
            result = submit(**values)
            receipts.append(result)
            return result

        with patch.object(self.service, "submit_turn", accepted):
            self.assertTrue(self.endpoint._dispatch(item))
        turn = self.service.claim_next_turn(generation_id=generation)
        (receipt,) = receipts
        self.assertEqual(receipt.running_input_for(turn), (item.input_id, 3))
        self.assertIsNone(receipt.running_input_for(replace(turn, turn_id=str(uuid4()))))
        self.service.queued_answer_owner = self.service.terminal_turn_listener = None
        self.service._accepted_submission = receipt
        asyncio.run(worker._execute_claim(turn))
        with self.endpoint.service.transaction(readonly=True) as reader:
            settled = reader.get(item.input_id)
        self.assertEqual(
            (settled.state, settled.revision, settled.turn_id), ("completed", 4, turn.turn_id)
        )
        self.assertEqual(command.invocation_count, 1)

    def _finish_queued_answer(self, *, stale, restarted=False):
        from branespace.app.server.features.agents.agent_sessions.worker import AgentSessionWorker
        from tests.support.agents.runs.session_service import _SuccessfulAgentRunCommand

        command = _SuccessfulAgentRunCommand(app_home=self.service.app_home)
        generation = str(uuid4())
        worker = AgentSessionWorker(
            service=self.service,
            command=command,
            authority_scope=AUTHORITY_SCOPE,
            generation_id=generation,
        )
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        item = self.endpoint.service.claim(self.session_id)
        self.assertTrue(self.endpoint._dispatch(item))
        turn = self.service.claim_next_turn(generation_id=generation)
        key = self.session_id, turn.turn_id
        locator = self.endpoint.linked_input_for_answer(*key)
        self.assertEqual(locator, (item.input_id, 3))
        if restarted:
            del self.endpoint._linked_turns[key]
        if stale:
            self.endpoint._linked_turns[key] = item.input_id, 2
        self.service.queued_answer_owner = self.endpoint
        received = []
        notify = self.endpoint.offer_terminal_turn

        def observe(session_id, turn_id, **values):
            with self.endpoint.service.transaction(readonly=True) as reader:
                received.append((reader.get(item.input_id), values.get("settled")))
            return notify(session_id, turn_id, **values)

        with patch.object(self.endpoint, "offer_terminal_turn", observe):
            self.service.terminal_turn_listener = self.endpoint.offer_terminal_turn
            asyncio.run(worker._execute_claim(turn))
        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(
            self.service.get_turn(session_id=self.session_id, turn_id=turn.turn_id).state,
            "completed",
        )
        self.assertEqual(len(received), 1)
        observed, receipt = received[0]
        if stale:
            self.assertIsNone(receipt)
            self.assertEqual((observed.state, observed.revision), ("running", 3))
            with self.endpoint.service.transaction() as writer:
                recovered, _ = writer.settle_linked_input(self.session_id, *locator, turn.turn_id)
            self.assertEqual((recovered.state, recovered.revision), ("completed", 4))
        else:
            self.assertEqual(
                (observed.state, observed.revision, observed.turn_id),
                ("completed", 4, turn.turn_id),
            )
            self.assertEqual(receipt, observed)
            self.assertNotIn(key, self.endpoint._linked_turns)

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

    def test_queue_refuses_a_live_window_grant_before_capturing_the_prompt(self):
        for family, preset_field in (
            ("function_tools", "preset_id"),
            ("routing", "router_profile_id"),
        ):
            with self.subTest(family=family):
                submission = {
                    preset_field: "preset_" + "a" * 32,
                    "expected_revision": "rev_" + "b" * 32,
                    "goal": [{"type": "text", "text": "hi"}],
                    "computer_allowance": 1,
                    "delegation_lifetime_seconds": 60,
                    "app_document_grant": str(uuid4()),
                }
                command = self.command | {"family": family, "submission": submission}
                response = self.client.post(self.path, json=command, headers=self.headers)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.endpoint.snapshot(session_id=self.session_id)["items"], [])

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


class QueuePromptDomainTests(unittest.TestCase):
    initialize = test_queue.PersonalPendingContract.initialize
    args = test_queue.PersonalPendingContract.args
    conversation = test_queue.PersonalPendingContract.conversation
    record = test_queue.PersonalPendingContract.record
    transaction = test_queue.PersonalPendingContract.transaction

    def setUp(self):
        test_queue.SQLitePersonalPendingTests.setUp(self)
        self.addCleanup(self.storage.connection_owner.close)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = replace(self.storage, expected_history=history)
        for kind in ("history", "catalog", "authorization"):
            self.addCleanup(self.storage.local_changes.track_prompt_dependency(kind))

    def observations(self):
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            result = {
                kind: session.observe_prompt_reads(dependency=kind)
                for kind in ("history", "catalog", "authorization")
            }
        self.assertTrue(all(value is not None for value in result.values()))
        return result

    def test_owned_queue_stage_acquires_input_graph_once_until_write(self):
        assert_owned_queue_stage_acquires_input_graph_once_until_write(self)

    def test_owned_queue_route_uses_one_graph_and_keeps_replacement_reader(self):
        from branespace.data_layer.agent_custody.inputs import routing_reads
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt

        conversation = self.conversation()
        route = RoutingAttempt(
            str(uuid4()),
            conversation,
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "sha256:" + "c" * 64,
            "sha256:" + "d" * 64,
            "e" * 64,
        )
        with self.transaction() as (session, _, scope):
            session.routing_attempts.reserve(route, scope=scope)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution) as current:
            store = current.session.personal_inputs.bound(current.principal_scope, current.scope)
            with patch.object(routing_reads, "_read", wraps=routing_reads._read) as graphs:
                self.assertEqual(store.route_by_request(route.request_key_digest), route)
                self.assertEqual(store.active_route(conversation), route)
                self.assertEqual(store._routing(route.attempt_id)[0], route)
                self.assertEqual(graphs.call_count, 1)
                with (
                    patch.object(store._relations, "get_relation", return_value=None) as replaced,
                    self.assertRaises(PendingInputConflict),
                ):
                    store._routing(route.attempt_id)
                replaced.assert_called()

    def test_owned_queue_graph_refuses_mutation_before_next_read(self):
        import subprocess
        import sys

        from branespace.data_layer.sqlite.database.manager import database_path
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with self.assertRaises(TransactionScopeError), personal_turn_session(execution) as current:
            store = current.session.personal_inputs.bound(current.principal_scope, current.scope)
            self.assertEqual(store.get(record.input_id), record)
            current.session._connection.execute(
                "UPDATE conversation_pending_inputs SET position=2 WHERE input_id=?",
                (record.input_id,),
            )
            with self.assertRaises(PendingInputConflict):
                store.get(record.input_id)
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import sqlite3,sys; "
                "db=sqlite3.connect(sys.argv[1]); "
                "db.execute('UPDATE conversation_pending_inputs SET position=3 WHERE input_id=?', "
                "(sys.argv[2],)); db.commit(); db.close()",
                str(database_path(self.home)),
                record.input_id,
            ],
            check=True,
            capture_output=True,
            timeout=10,
        )
        with (
            self.assertRaises(PendingInputConflict),
            personal_turn_session(execution, readonly=True) as current,
            current.session.personal_inputs.reader(current.principal_scope) as store,
        ):
            store.get(record.input_id)

    def test_closed_queue_inventory_uses_one_admitted_history(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
        from tests.support.agents.performance.timer import StageTimer

        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
            store.advance(record, state="removed")
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        timer = StageTimer()
        timer.watch(SQLiteHistoryReader.fact_history, kind="count", label="history_interval")
        with (
            personal_turn_session(execution, readonly=True) as current,
            current.session.personal_inputs.reader(current.principal_scope) as store,
            timer,
        ):
            self.assertEqual(store.sessions(), ())
            self.assertEqual(store.list(record.session_id), ())
        self.assertFalse(
            any(row["boundary"] == "history_interval" for row in timer.snapshot()["calls"])
        )
        with (
            personal_turn_session(execution, readonly=True) as current,
            current.session.personal_inputs.reader(current.principal_scope) as store,
            patch.object(
                current.session.history, "fact_history", side_effect=ValueError("substituted")
            ),
            self.assertRaisesRegex(ValueError, "substituted"),
        ):
            store.list(record.session_id)

    def test_recovery_audits_readonly_then_rechecks_actual_changes_in_writer(self):
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        inputs = PendingInputs(self.home, execution=execution)
        with patch.object(
            inputs, "content_transaction", wraps=inputs.content_transaction
        ) as visits:
            inputs.recover()
        self.assertEqual(
            [call.kwargs for call in visits.call_args_list],
            [{"readonly": True, "wait_for_locks": True}],
        )
        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
        with patch.object(
            inputs, "content_transaction", wraps=inputs.content_transaction
        ) as visits:
            inputs.recover()
        self.assertEqual([call.kwargs["readonly"] for call in visits.call_args_list], [True, False])
        with inputs.transaction(readonly=True) as store:
            self.assertTrue(store.control(record.session_id)["paused"])
            self.assertEqual(store.get(record.input_id), record)

    def assert_preserved(self, action):
        before = self.observations()
        action()
        after = self.observations()
        self.assertEqual(after["catalog"], before["catalog"])
        self.assertEqual(after["authorization"], before["authorization"])
        self.assertNotEqual(after["history"], before["history"])

    def test_queue_control_retains_unrelated_domains(self):
        conversation = self.conversation()

        def pause():
            with self.transaction() as (_, store, __):
                store.set_control(conversation, expected_revision=0, paused=True)

        self.assert_preserved(pause)

    def test_private_entry_answers_only_its_conversation_at_the_original_cut(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        selected, other = self.conversation(), self.conversation()
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            first = current.session.conversations.get_private_session(
                selected, current.principal_scope
            )
        self.assertIsNotNone(first)
        calls = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with personal_turn_session(
            execution, private_read=PersonalConversationRead(selected)
        ) as current:
            store, principal = current.session.conversations, current.principal_scope
            with calls.enabled(), calls.measure("selected"):
                self.assertEqual(store.get_private_session(selected, principal), first)
            with calls.enabled(), calls.measure("other"):
                self.assertEqual(store.get_private_session(other, principal).conversation_id, other)
            current.session.events.append_in_current_transaction(
                scope=current.scope,
                event_type="scope.changed",
                source="test",
                actor_id=None,
                payload={},
            )
            with calls.enabled(), calls.measure("later"):
                self.assertEqual(store.get_private_session(selected, principal), first)
        reads = [row for row in calls.calls if row["method"] == "execute"]
        self.assertEqual({row["window"] for row in reads}, {"other", "later"})

    def test_queue_admission_uses_complete_rows_once_then_rechecks_after_mutation(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        record = self.record()
        with self.transaction() as (_, store, _scope):
            store.put(record, content=self.input_content)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(
                record.session_id, current.principal_scope
            )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with personal_turn_session(
            execution, private_read=PersonalConversationRead(record.session_id, queue="inventory")
        ) as current:
            store = current.session.personal_inputs.bound(current.principal_scope, current.scope)
            with meter.enabled(), meter.measure("entry"):
                self.assertEqual(tuple(store.list(record.session_id)), (record,))
            store.advance(record, state="removed")
            with meter.enabled(), meter.measure("later"):
                self.assertEqual(tuple(store.list(record.session_id)), ())
        pages = [
            call["window"]
            for call in meter.calls
            if call["method"] == "execute"
            and any(
                "/inputs/personal_reads.py:" in site and site.endswith(":_rows")
                for site in call["sites"]
            )
        ]
        self.assertEqual(pages, ["later"])

    def test_preparation_reads_exact_input_and_fresh_cancellation_in_each_stage(self):
        from threading import Event

        from branespace.app.services.agents.tools.preparation.observations import (
            PendingInputCancellation,
            PreparationObservations,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        record = self.record()
        with self.transaction() as (_, store, _scope):
            store.put(record, content=self.input_content)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(
                record.session_id, current.principal_scope
            )
        check = PendingInputCancellation(
            record.session_id, None, "pending-input-" + record.input_id, Event()
        )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with PreparationObservations(
            provider=self.storage,
            history=self.storage.expected_history,
            require_local=lambda: None,
            read_cancellation=check,
        ) as observations:
            with meter.enabled(), meter.measure("stage"), observations.stage():
                pass
            with self.transaction() as (_, store, _scope):
                store.advance(record, state="removed")
            with (
                self.assertRaisesRegex(ValueError, "preparation_input_unavailable"),
                observations.stage(),
            ):
                self.fail("a removed queued input cannot continue preparation")
        for call in meter.calls:
            if call["method"] == "execute":
                self.assertFalse(
                    any(
                        site.endswith((":_get_owned", ":_rows"))
                        and (
                            "/identity/ownership.py:" in site
                            or "/inputs/personal_reads.py:" in site
                        )
                        for site in call["sites"]
                    )
                )

    def test_routed_preparation_reads_the_selected_route_and_observes_cancellation(self):
        from threading import Event

        from branespace.app.services.agents.tools.preparation.observations import (
            PendingInputCancellation,
            PreparationObservations,
        )
        from branespace.data_layer.agent_custody.inputs import routing_reads
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt

        record = self.record()
        route = RoutingAttempt(
            str(uuid4()),
            record.session_id,
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "sha256:" + "c" * 64,
            "sha256:" + "d" * 64,
            "e" * 64,
        )
        with self.transaction() as (session, store, scope):
            store.put(record, content=self.input_content)
            session.routing_attempts.reserve(route, scope=scope)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(
                record.session_id, current.principal_scope
            )
        check = PendingInputCancellation(
            record.session_id, route.attempt_id, "pending-input-" + record.input_id, Event()
        )
        with PreparationObservations(
            provider=self.storage,
            history=self.storage.expected_history,
            require_local=lambda: None,
            read_cancellation=check,
        ) as observations:
            with (
                patch.object(routing_reads, "_read", wraps=routing_reads._read) as ordinary,
                observations.stage(),
            ):
                ordinary.assert_not_called()
            with self.transaction() as (session, _, scope):
                session.routing_attempts.advance(route, state="cancelled", scope=scope)
            with (
                self.assertRaisesRegex(ValueError, "preparation_route_unavailable"),
                observations.stage(),
            ):
                self.fail("a cancelled route cannot continue preparation")

    def test_large_queue_admission_keeps_the_entire_stream(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

        conversation = self.conversation()
        records = [self.record(conversation) for _ in range(10)]
        with self.transaction() as (_, store, _scope):
            for record in records[:-1]:
                store.put(record, content=self.input_content)
                store.advance(record, state="removed")
            store.put(records[-1], content=self.input_content)
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(conversation, current.principal_scope)
        with (
            personal_turn_session(
                execution,
                readonly=True,
                private_read=PersonalConversationRead(conversation, queue="inventory"),
            ) as current,
            current.session.personal_inputs.reader(current.principal_scope) as store,
        ):
            self.assertEqual(tuple(store.list(conversation)), (records[-1],))

    def test_admitted_model_preset_reads_only_its_selector_until_the_first_write(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        conversation = self.conversation()
        selected, other = ("preset_" + value * 32 for value in ("a", "b"))
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        with personal_turn_session(execution, readonly=True) as current:
            current.session.conversations.get_private_session(conversation, current.principal_scope)
        calls = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with personal_turn_session(
            execution, private_read=PersonalConversationRead(conversation, model_preset_id=selected)
        ) as current:
            presets = current.session.presets
            with calls.enabled(), calls.measure("selected"):
                self.assertIsNone(presets.get(selected))
                self.assertEqual(presets.get_with_latest_event(selected), (None, None))
            with calls.enabled(), calls.measure("other"):
                self.assertIsNone(presets.get(other))
            current.session.events.append_in_current_transaction(
                scope=current.scope,
                event_type="scope.changed",
                source="test",
                actor_id=None,
                payload={},
            )
            with calls.enabled(), calls.measure("after write"):
                self.assertEqual(presets.get_with_latest_event(selected), (None, None))
        self.assertEqual(
            [row["window"] for row in calls.calls if row["method"] == "execute"],
            ["other", "after write"],
        )

    def test_command_receipts_preserve_existing_owner_reads_in_the_same_writer(self):
        from branespace.data_layer.agent_custody.turns.private_owner import read_private_session
        from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
        from tests.support.agents.performance.timer import StageTimer

        conversation = self.conversation()
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        before = self.observations()
        timer = StageTimer()
        timer.watch(read_private_session, kind="count", label="private_session")
        with personal_turn_session(execution) as current, timer:
            session = current.session
            private = session.conversations.get_private_session(
                conversation, current.principal_scope
            )
            self.assertIsNotNone(private)
            key = dict(
                scope=CommandIdempotencyScope("receipt.test", "local.http", "test"),
                idempotency_key="receipt-observation",
            )
            reservation = session.idempotency.reserve(
                **key,
                request_digest="sha256:" + "f" * 64,
                now="2026-01-01T00:00:00Z",
                expires_at="2026-01-02T00:00:00Z",
                selected_provider_id=None,
                invocation_id=None,
            )
            self.assertEqual(
                session.conversations.get_private_session(conversation, current.principal_scope),
                private,
            )
            completed = session.idempotency.complete(
                **key,
                expected_reservation=reservation.record,
                now="2026-01-01T00:00:01Z",
                selected_provider_id=None,
                invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
            )
            self.assertEqual(session.idempotency.get(**key), completed)
            self.assertEqual(
                session.conversations.get_private_session(conversation, current.principal_scope),
                private,
            )
        calls = [row for row in timer.snapshot()["calls"] if row["boundary"] == "private_session"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.observations(), before)

    def test_reservation_uses_its_exact_entry_expiry_and_reclaims_an_expired_key(self):
        from branespace.kernel.domain.governance.command_idempotency import (
            CommandIdempotencyReservationState,
            CommandIdempotencyScope,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        key = dict(
            scope=CommandIdempotencyScope("receipt.expiry", "local.http", "test"),
            idempotency_key="receipt-expiry",
        )
        t0, t1, t2 = (f"2026-01-0{day}T00:00:00Z" for day in (1, 2, 3))

        def reserve(admitted, now, end, digest):
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
            with (
                personal_turn_session(execution, reservation_time=admitted) as current,
                meter.enabled(),
                meter.measure("reserve"),
            ):
                result = current.session.idempotency.reserve(
                    **key,
                    request_digest="sha256:" + digest * 64,
                    now=now,
                    expires_at=end,
                    selected_provider_id=None,
                    invocation_id=None,
                )
            pruned = any(
                call["method"] == "execute"
                and any(site.endswith(":_prune_expired") for site in call["sites"])
                for call in meter.calls
            )
            return result, pruned

        first, pruned = reserve(t0, t0, t1, "a")
        self.assertEqual(first.state, CommandIdempotencyReservationState.RESERVED)
        self.assertFalse(pruned)
        duplicate, pruned = reserve(t0, t0, t1, "a")
        self.assertEqual(duplicate.state, CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS)
        self.assertFalse(pruned)
        fresh, pruned = reserve(t0, t1, t2, "b")
        self.assertEqual(fresh.state, CommandIdempotencyReservationState.RESERVED)
        self.assertTrue(pruned)
        fresh, pruned = reserve(t2, t2, "2026-01-04T00:00:00Z", "c")
        self.assertEqual(fresh.state, CommandIdempotencyReservationState.RESERVED)
        self.assertTrue(pruned)

    def test_queue_reorder_retains_unrelated_domains(self):
        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)

        def reorder():
            with self.transaction() as (_, store, __):
                store.advance(record, position=2)

        self.assert_preserved(reorder)

    def test_enqueue_reads_normalized_command_fields_with_the_publication_receipt(self):
        from branespace.data_layer.agent_custody.inputs.command_rowsets import acquire_command_rows
        from tests.support.agents.performance.timer import StageTimer

        inputs = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(
                self.storage, expected_history=self.storage.expected_history
            ),
        )
        self.addCleanup(inputs.close)
        initial = self.record()
        command = json.loads(self.input_content)
        with self.transaction() as (_, store, __):
            store.put(initial, content=self.input_content)
        timer = StageTimer()
        timer.watch(acquire_command_rows, kind="count", label="standalone_capture")
        with timer:
            another = inputs.enqueue(
                session_id=initial.session_id, input_id=str(uuid4()), mode="queue", command=command
            )
        self.assertEqual(another.command_object_id, initial.command_object_id)
        self.assertFalse(
            any(call["boundary"] == "standalone_capture" for call in timer.snapshot()["calls"])
        )
        self.assertEqual(inputs.command(another), command)

    def test_enqueue_and_claim_keep_checked_connection_and_grant_facts(self):
        record = self.record()
        inputs = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(
                self.storage,
                expected_history=self.storage.expected_history,
            ),
        )
        self.addCleanup(inputs.close)
        observed = self.enterContext(
            PreparationObservations(
                provider=self.storage,
                history=self.storage.expected_history,
                require_local=lambda: None,
            )
        )
        reads = {"catalog": 0, "authorization": 0}

        def checked_facts():
            with (
                self.storage.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):

                def read(kind):
                    reads[kind] += 1
                    return (
                        session.connections.list_records()
                        if kind == "catalog"
                        else session.scoped_permissions.list_grants()
                    )

                return tuple(
                    observed.read_in_session(
                        session,
                        ("queue-domain", kind),
                        lambda kind=kind: read(kind),
                        dependency=kind,
                    )
                    for kind in reads
                )

        before = checked_facts()
        queued = inputs.enqueue(
            session_id=record.session_id,
            input_id=record.input_id,
            mode="queue",
            command=json.loads(self.input_content),
        )
        self.assertEqual(queued.state, "pending")
        self.assertEqual(checked_facts(), before)
        self.assertEqual(reads, {"catalog": 1, "authorization": 1})
        claimed = inputs.claim(record.session_id)
        self.assertEqual(claimed.state, "dispatching")
        self.assertEqual(claimed.input_id, record.input_id)
        self.assertEqual(checked_facts(), before)
        self.assertEqual(reads, {"catalog": 1, "authorization": 1})

    def test_fifo_claim_loads_the_first_command_with_its_validated_input(self):
        from branespace.data_layer.agent_custody.inputs.command_rowsets import acquire_command_rows
        from tests.support.agents.performance.timer import StageTimer

        record = self.record()
        inputs = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(
                self.storage,
                expected_history=self.storage.expected_history,
            ),
        )
        self.addCleanup(inputs.close)
        command = json.loads(self.input_content)
        queued = inputs.enqueue(
            session_id=record.session_id, input_id=record.input_id, mode="queue", command=command
        )
        timer = StageTimer()
        timer.watch(acquire_command_rows, kind="count", label="standalone_command")
        with timer:
            claimed, payload = inputs.claim(queued.session_id, _return_command=True)
        self.assertEqual(
            (claimed.input_id, claimed.state, payload), (queued.input_id, "dispatching", command)
        )
        self.assertFalse(
            any(call["boundary"] == "standalone_command" for call in timer.snapshot()["calls"])
        )

    def test_failed_personal_capture_invalidates_domains_and_rolls_back(self):
        record = self.record()
        before = self.observations()
        with self.storage.session(readonly=True) as session:
            commands = type(session.personal_inputs._commands)
        capture = commands.capture_fields

        def failed(store, *args, **kwargs):
            capture(store, *args, **kwargs)
            raise RuntimeError("synthetic completed capture failure")

        with (
            patch.object(commands, "capture_fields", failed),
            self.assertRaises(RuntimeError),
            self.transaction() as (_, store, __),
        ):
            store.put(record, content=self.input_content)
        after = self.observations()
        self.assertTrue(all(after[kind] != before[kind] for kind in before))
        with self.transaction() as (_, store, __):
            self.assertIsNone(store.get(record.input_id))

    def test_substituted_capture_executes_but_reloads_connection_facts(self):
        from tests.integration.models.context.test_preparation import _catalog_probe

        record, read = self.record(), _catalog_probe(self, self.storage)
        self.assertEqual(read(), (1, 1))
        with self.storage.session(readonly=True) as session:
            commands = type(session.personal_inputs._commands)
        original = commands.capture_fields

        def capture(store, *args, **kwargs):
            result = original(store, *args, **kwargs)
            store._connection.execute("UPDATE connections SET display_name='0'")
            return result

        with (
            patch.object(commands, "capture_fields", capture),
            self.transaction() as (_, store, __),
        ):
            self.assertEqual(store.put(record, content=self.input_content), record)
        self.assertEqual(read(), (0, 0))
