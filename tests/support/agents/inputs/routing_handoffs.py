"""Polling, acknowledgements and settlement of routed queue handoffs."""

from concurrent.futures import Future
from unittest.mock import patch
from uuid import uuid4


class RoutingHandoffChecks:
    def shared_poll(self, endpoint):
        from branespace.app.server.features.agents.agent_sessions.polling import AgentWorkPolling

        polling = AgentWorkPolling(endpoint.service.execution.provider)
        self.addCleanup(polling.stop)
        endpoint._work_poll = polling.subscribe("pending")
        self.assertTrue(polling._observe())
        return polling

    def test_new_pending_observation_survives_a_completed_handoff_wake(self):
        f, endpoint, item = self.fixture()
        self.addCleanup(f.settle)
        polling = self.shared_poll(endpoint)
        command = endpoint.service.command(item)
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        other = f.service.create_session(
            command_origin="local.http",
            authority_scope=f.surface["authority_scope"],
            idempotency_key="other-queue",
        ).session.session_id
        pending = endpoint.service.enqueue(
            session_id=other, input_id=str(uuid4()), mode="queue", command=command
        )
        self.assertTrue(polling._observe())
        with patch.object(
            endpoint, "_claim_inventory", wraps=endpoint._claim_inventory
        ) as inventory:
            endpoint._poll_once()
        self.assertEqual(inventory.call_count, 1)
        endpoint._futures[other].result(timeout=5)
        self.assertIn(other, endpoint._owned_sessions)
        self.assertEqual(
            endpoint.snapshot(session_id=other)["items"][0]["input_id"], pending.input_id
        )
        self.assertEqual(endpoint.snapshot(session_id=other)["items"][0]["state"], "dispatching")
        self.assertNotEqual(item.input_id, pending.input_id)

    def test_custody_only_wake_never_replays_a_failed_handoff(self):
        f, endpoint, _ = self.fixture()
        self.shared_poll(endpoint)
        with patch.object(
            endpoint, "_dispatch", side_effect=OSError("fixture lost result")
        ) as dispatch:
            endpoint._poll_once()
            with self.assertRaises(OSError):
                endpoint._futures[f.session].result(timeout=5)
            with patch.object(
                endpoint, "_claim_inventory", wraps=endpoint._claim_inventory
            ) as inventory:
                endpoint._poll_once()
            inventory.assert_not_called()
            self.assertEqual(dispatch.call_count, 1)
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(
            endpoint.snapshot(session_id=f.session)["items"][0]["state"], "dispatching"
        )

    def test_failed_explicit_inventory_read_keeps_its_request(self):
        f, endpoint, _ = self.fixture()
        self.addCleanup(f.settle)
        self.shared_poll(endpoint)
        endpoint._work_poll.read()
        endpoint._command_needs_wake = True
        endpoint._wake_after_command()
        with patch.object(
            endpoint, "_claim_inventory", side_effect=OSError("fixture availability unavailable")
        ):
            self.assertFalse(endpoint._poll_once())
        self.assertTrue(endpoint._inventory_requested)
        with patch.object(
            endpoint, "_claim_inventory", wraps=endpoint._claim_inventory
        ) as inventory:
            endpoint._poll_once()
        self.assertEqual(inventory.call_count, 1)
        self.assertFalse(endpoint._inventory_requested)
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))

    def test_busy_handoff_inventory_does_not_acquire_a_noop_writer(self):
        f, endpoint, item = self.fixture()
        self.assertEqual(endpoint.service.claim(f.session).input_id, item.input_id)
        endpoint._owned_sessions.add(f.session)
        endpoint._futures[f.session] = Future()
        with patch.object(
            endpoint.service, "content_transaction", wraps=endpoint.service.content_transaction
        ) as visits:
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        self.assertEqual(tuple(f.calls), ())
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(
            endpoint.snapshot(session_id=f.session)["items"][0]["state"], "dispatching"
        )

    def test_busy_readback_does_not_get_reoffered_when_other_conversation_needs_a_writer(self):
        f, endpoint, item = self.fixture()
        command = endpoint.service.command(item)
        endpoint._poll_once()
        endpoint._futures.pop(f.session).result(timeout=5)
        self.assertTrue(f.started.wait(5))
        f.settle()
        endpoint._settle_routing(f.session)
        other = f.service.create_session(
            command_origin="local.http",
            authority_scope=f.surface["authority_scope"],
            idempotency_key="other-claim",
        ).session.session_id
        pending = endpoint.service.enqueue(
            session_id=other, input_id=str(uuid4()), mode="queue", command=command
        )
        with patch.object(endpoint.service, "claim", wraps=endpoint.service.claim) as claims:
            sessions, first, (claimed, _) = endpoint._claim_inventory()
        self.assertEqual((sessions, first, claimed.input_id), ((other,), other, pending.input_id))
        self.assertEqual([call.args for call in claims.call_args_list], [(other,)])
        self.assertNotIn(f.session, endpoint._owned_sessions)

    def test_terminal_handoff_allows_next_entry_but_different_unconfirmed_claim_stays_owned(self):
        f, endpoint, item = self.fixture()
        command = endpoint.service.command(item)
        endpoint._poll_once()
        endpoint._futures.pop(f.session).result(timeout=5)
        self.assertTrue(f.started.wait(5))
        f.settle()
        endpoint._settle_routing(f.session)
        second = endpoint.service.enqueue(
            session_id=f.session, input_id=str(uuid4()), mode="queue", command=command
        )
        with patch.object(endpoint.service, "claim", wraps=endpoint.service.claim) as claims:
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        claims.assert_not_called()
        current = f.service.get_session(session_id=f.session).turns[0]
        f.service.cancel_turn(
            session_id=f.session,
            turn_id=current.turn_id,
            command_origin="local.http",
            authority_scope=f.surface["authority_scope"],
            idempotency_key="cancel-first",
        )
        snapshot = endpoint.snapshot(session_id=f.session)
        endpoint.control(
            session_id=f.session,
            surface=f.surface,
            revision=snapshot["control"]["revision"],
            paused=False,
        )
        _, _, (claimed, _) = endpoint._claim_inventory()
        self.assertEqual(claimed.input_id, second.input_id)
        endpoint._settle_owned_handoffs()
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(len(f.calls), 1)
