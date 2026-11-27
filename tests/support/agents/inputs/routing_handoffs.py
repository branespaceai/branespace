"""Polling, acknowledgements and settlement of routed queue handoffs."""

from concurrent.futures import Future
from contextlib import contextmanager
from unittest.mock import Mock, patch
from uuid import uuid4


class RoutingHandoffChecks:
    def shared_poll(self, endpoint):
        from branespace.app.server.features.agents.agent_sessions.polling import AgentWorkPolling

        polling = AgentWorkPolling(endpoint.service.execution.provider)
        self.addCleanup(polling.stop)
        endpoint._work_poll = polling.subscribe("pending")
        self.assertTrue(polling._observe())
        return polling

    def test_completed_handoff_wake_reads_only_owned_settlement(self):
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from tests.support.agents.performance.budgets import statement_executions
        from tests.support.agents.performance.timer import StageTimer

        f, endpoint, _ = self.fixture()
        self.addCleanup(self.settle, f)
        self.shared_poll(endpoint)
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        timer = StageTimer(capture_statement_callsites=True)
        timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
        with (
            patch.object(
                endpoint, "_claim_inventory", wraps=endpoint._claim_inventory
            ) as inventory,
            patch.object(
                endpoint.service, "content_transaction", wraps=endpoint.service.content_transaction
            ) as visits,
            timer,
        ):
            endpoint._poll_once()
        inventory.assert_not_called()
        counts = timer.snapshot()
        self.assertEqual(
            statement_executions(
                counts,
                source_sites=(
                    "branespace.data_layer.common.agent_custody.inputs.personal_reads:recovery_sessions",
                ),
            ),
            0,
        )
        self.assertGreater(
            statement_executions(
                counts,
                source_sites=(
                    "branespace.app.server.features.agents.agent_sessions.pending_inputs:_settlement_needed",
                ),
            ),
            0,
        )
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(
            endpoint.snapshot(session_id=f.session)["items"][0]["state"], "dispatching"
        )

    def test_new_pending_observation_survives_a_completed_handoff_wake(self):
        f, endpoint, item = self.fixture()
        self.addCleanup(self.settle, f)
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

    def test_explicit_resume_and_fallback_command_request_inventory(self):
        for reason in ("resume", "fallback_command"):
            with self.subTest(reason=reason):
                f, endpoint, _ = self.fixture()
                self.addCleanup(self.settle, f)
                self.shared_poll(endpoint)
                endpoint._work_poll.read()
                if reason == "resume":
                    hold = endpoint.pause_for_update()
                    endpoint.resume_after_update(hold)
                else:
                    endpoint._command_needs_wake = True
                    endpoint._wake_after_command()
                with patch.object(
                    endpoint, "_claim_inventory", wraps=endpoint._claim_inventory
                ) as inventory:
                    endpoint._poll_once()
                self.assertEqual(inventory.call_count, 1)
                endpoint._futures[f.session].result(timeout=5)
                self.assertTrue(f.started.wait(5))

    def test_failed_explicit_inventory_read_keeps_its_request(self):
        f, endpoint, _ = self.fixture()
        self.addCleanup(self.settle, f)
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

    def test_active_route_keeps_custody_without_a_noop_writer(self):
        f, endpoint, item = self.fixture()
        self.addCleanup(self.settle, f)
        endpoint._poll_once()
        endpoint._futures.pop(f.session).result(timeout=5)
        self.assertTrue(f.started.wait(5))
        with patch.object(
            endpoint.service, "content_transaction", wraps=endpoint.service.content_transaction
        ) as visits:
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(
            endpoint.snapshot(session_id=f.session)["items"][0]["state"], "dispatching"
        )
        self.settle(f)
        endpoint._poll_once()
        self.assertEqual(len(f.calls), 1)
        self.assertNotIn(f.session, endpoint._owned_sessions)
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "running")

    def test_paused_queue_does_not_acquire_a_noop_writer(self):
        f, endpoint, _ = self.fixture()
        endpoint.service.control(session_id=f.session, revision=0, paused=True)
        with patch.object(
            endpoint.service, "content_transaction", wraps=endpoint.service.content_transaction
        ) as visits:
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        self.assertEqual(tuple(f.calls), ())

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

    def test_empty_inventory_does_not_acquire_a_noop_writer(self):
        f, endpoint, item = self.fixture()
        endpoint.service.edit(
            session_id=f.session, input_id=item.input_id, revision=item.revision, action="remove"
        )
        with patch.object(
            endpoint.service, "content_transaction", wraps=endpoint.service.content_transaction
        ) as visits:
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        self.assertEqual(tuple(f.calls), ())

    def test_unavailable_readonly_inventory_still_uses_current_writer(self):
        f, endpoint, item = self.fixture()
        original = endpoint.service.content_transaction

        def transaction(**options):
            if options.get("readonly"):
                raise RuntimeError("fixture unavailable readonly inventory")
            return original(**options)

        with patch.object(
            endpoint.service, "content_transaction", side_effect=transaction
        ) as visits:
            sessions, first, claim = endpoint._claim_inventory()
        self.assertEqual(sessions, (f.session,))
        self.assertEqual(first, f.session)
        self.assertEqual(claim[0].input_id, item.input_id)
        self.assertEqual(
            [call.kwargs for call in visits.call_args_list],
            [{"readonly": True}, {"wait_for_locks": False, "atomic": True}],
        )
        self.assertEqual(tuple(f.calls), ())

    def test_poll_joins_owned_settlement_and_inventory_after_acknowledgement(self):
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from tests.support.agents.performance.budgets import statement_executions
        from tests.support.agents.performance.timer import StageTimer

        f, endpoint, _ = self.fixture()
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        self.settle(f)
        endpoint._work_poll = Mock()
        endpoint._work_poll.read.return_value.pending_inputs = True
        timer = StageTimer(capture_statement_callsites=True)
        timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
        with (
            timer,
            patch.object(
                endpoint.service, "content_transaction", wraps=endpoint.service.content_transaction
            ) as visits,
            patch.object(endpoint.service, "claim", wraps=endpoint.service.claim) as claims,
        ):
            endpoint._poll_once()
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        claims.assert_not_called()
        self.assertEqual(
            statement_executions(
                timer.snapshot(),
                source_sites=("branespace.app.services.agents.sessions.inputs.service:claim",),
            ),
            0,
        )
        self.assertNotIn(f.session, endpoint._owned_sessions)
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "running")

    def test_busy_readback_does_not_get_reoffered_when_other_conversation_needs_a_writer(self):
        f, endpoint, item = self.fixture()
        command = endpoint.service.command(item)
        endpoint._poll_once()
        endpoint._futures.pop(f.session).result(timeout=5)
        self.assertTrue(f.started.wait(5))
        self.settle(f)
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

    def test_acknowledged_enqueue_coalesces_old_negative_without_losing_later_enqueue(self):
        f, endpoint, item = self.fixture()
        command = endpoint.service.command(item)
        endpoint.service.edit(
            session_id=f.session, input_id=item.input_id, revision=item.revision, action="remove"
        )
        polling = self.shared_poll(endpoint)
        self.assertFalse(polling._value.pending_inputs)
        identity = str(uuid4())
        endpoint.enqueue(
            session_id=f.session,
            input_id=identity,
            mode="queue",
            family="routing",
            submission=command["submission"],
            target_turn_id=None,
            surface=command["surface"],
        )
        original = endpoint._work_poll.read_nowait
        other = f.service.create_session(
            command_origin="local.http",
            authority_scope=f.surface["authority_scope"],
            idempotency_key="during-consume",
        ).session.session_id
        pending = None

        def consume():
            nonlocal pending
            observed = original()
            # A second commit while consuming the first hint must get its own turn.
            pending = endpoint.service.enqueue(
                session_id=other, input_id=str(uuid4()), mode="queue", command=command
            )
            self.assertTrue(polling._observe())
            return observed

        with (
            patch.object(endpoint._work_poll, "read_nowait", side_effect=consume),
            patch.object(
                endpoint._executor, "submit", side_effect=lambda *_a, **_k: Future()
            ) as dispatched,
            patch.object(endpoint.service, "claim", wraps=endpoint.service.claim) as claims,
        ):
            endpoint._poll_once()
            self.assertEqual(dispatched.call_count, 1)
            self.assertEqual(claims.call_count, 1)
            endpoint._poll_once()
        self.assertEqual(dispatched.call_count, 2)
        self.assertEqual(claims.call_count, 2)
        self.assertIsNone(endpoint._work_poll.read_nowait())
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["input_id"], identity)
        self.assertEqual(
            endpoint.snapshot(session_id=other)["items"][0]["input_id"], pending.input_id
        )
        endpoint._futures.clear()

    def test_linked_handoff_releases_only_after_confirmed_read_cleanup(self):
        f, endpoint, _ = self.fixture()
        endpoint._poll_once()
        endpoint._futures.pop(f.session).result(timeout=5)
        self.assertTrue(f.started.wait(5))
        self.settle(f)
        endpoint._settle_routing(f.session)
        original = endpoint.service.content_transaction

        @contextmanager
        def unavailable(**options):
            if not options.get("readonly"):
                raise OSError("writer unavailable")
            with original(**options) as current:
                yield current
            raise OSError("read cleanup not confirmed")

        with patch.object(endpoint.service, "content_transaction", side_effect=unavailable):
            endpoint._settle_owned_handoffs()
        self.assertIn(f.session, endpoint._owned_sessions)
        with (
            patch.object(endpoint.service, "content_transaction", wraps=original) as visits,
            patch.object(endpoint.service, "claim", wraps=endpoint.service.claim) as claims,
        ):
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        claims.assert_not_called()
        self.assertNotIn(f.session, endpoint._owned_sessions)
        self.assertEqual(len(f.calls), 1)

    def test_terminal_handoff_allows_next_entry_but_different_unconfirmed_claim_stays_owned(self):
        f, endpoint, item = self.fixture()
        command = endpoint.service.command(item)
        endpoint._poll_once()
        endpoint._futures.pop(f.session).result(timeout=5)
        self.assertTrue(f.started.wait(5))
        self.settle(f)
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

    def test_unsettled_handoff_retains_custody_without_a_noop_writer(self):
        f, endpoint, item = self.fixture()
        claimed = endpoint.service.claim(f.session)
        self.assertEqual(claimed.input_id, item.input_id)
        endpoint._owned_sessions.add(f.session)
        with patch.object(
            endpoint.service, "content_transaction", wraps=endpoint.service.content_transaction
        ) as observations:
            endpoint._settle_owned_handoffs()
        self.assertEqual(observations.call_count, 1)
        self.assertEqual(observations.call_args.kwargs, {"readonly": True})
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(tuple(f.calls), ())
        self.assertEqual(
            endpoint.snapshot(session_id=f.session)["items"][0]["state"], "dispatching"
        )
