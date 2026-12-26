"""Atomic acceptance of a queue link and its routed destination."""

from unittest.mock import patch

from branespace.app.services.agents.routing.request import routing_digest
from branespace.app.services.agents.routing.storage import routing_session


class QueuedRoutingAcceptanceChecks:
    def fixture(self, *, legacy):
        from dataclasses import replace

        from tests.integration.agents.pending_inputs.test_routing_queue import RoutingQueueTests

        fixture = RoutingQueueTests()
        fixture.addCleanup = self.addCleanup
        host, queue, item = fixture.fixture()
        host.service._execution_storage = replace(host.service._execution, _legacy_allowed=legacy)
        self.addCleanup(fixture.settle, host)
        return fixture, host, queue, item

    def dispatch(self, host, queue):
        queue._dispatch(queue.service.claim(host.session))
        self.assertTrue(host.started.wait(5))

    def receipt(self, queue, item):
        # A direct canonical read cannot repair a missing acceptance link.
        digest = routing_digest("pending-input-" + item.input_id)
        with queue.service.transaction(readonly=True) as store:
            current = store.get(item.input_id)
            route = store.route_by_request(digest)
        return current, route

    def test_destination_links_queue_before_any_settlement_visit(self):
        from branespace.app.services.agents.scheduling.storage import PrivateSchedules
        from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
            SQLitePersonalPendingInputStore,
        )

        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                fixture, host, queue, item = self.fixture(legacy=legacy)
                self.dispatch(host, queue)
                with (
                    patch.object(
                        PrivateSchedules,
                        "occurrences",
                        side_effect=AssertionError("schedule inventory"),
                    ),
                    patch.object(
                        SQLitePersonalPendingInputStore,
                        "list",
                        side_effect=AssertionError("queue inventory"),
                    ),
                ):
                    fixture.settle(host)
                current, route = self.receipt(queue, item)
                self.assertEqual((current.state, route.state), ("running", "submitted"))
                self.assertEqual(current.turn_id, route.turn_id)
                self.assertEqual(
                    host.service.get_session(session_id=host.session).summary.turn_count, 1
                )
                queue._owned_sessions.add(host.session)
                with patch.object(
                    queue.service, "content_transaction", wraps=queue.service.content_transaction
                ) as visits:
                    queue._settle_owned_handoffs()
                self.assertTrue(all(call.kwargs.get("readonly") for call in visits.call_args_list))
                self.assertNotIn(host.session, queue._owned_sessions)
                self.assertEqual(len(host.calls), 1)

    def test_destination_rechecks_changed_command_and_relation(self):
        for legacy in (False, True):
            for foreign in (False, True):
                for fact in ("command", "relation"):
                    with self.subTest(legacy=legacy, foreign=foreign, fact=fact):
                        fixture, host, queue, item = self.fixture(legacy=legacy)
                        self.dispatch(host, queue)
                        fixture.damage_input(host, item, fact=fact, foreign=foreign)
                        fixture.settle(host)
                        with routing_session(host.owner._execution, readonly=True) as (store, _):
                            route = store.by_request(
                                routing_digest("pending-input-" + item.input_id)
                            )
                        self.assertNotEqual(route.state, "submitted")
                        self.assertIsNone(route.turn_id)
                        self.assertEqual(
                            host.service.get_session(session_id=host.session).turns, ()
                        )
                        self.assertEqual(len(host.calls), 1)

    def test_failed_queue_link_rolls_back_turn_and_route_acceptance(self):
        from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
            SQLitePersonalPendingInputStore,
        )

        original = SQLitePersonalPendingInputStore.advance
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                fixture, host, queue, item = self.fixture(legacy=legacy)
                self.dispatch(host, queue)
                linked = []

                def fail_link(store, record, *, _identity=item.input_id, _linked=linked, **changes):
                    result = original(store, record, **changes)
                    if record.input_id == _identity and changes.get("state") == "running":
                        _linked.append(result.turn_id)
                        raise RuntimeError("queue linkage acknowledgment unavailable")
                    return result

                with patch.object(SQLitePersonalPendingInputStore, "advance", fail_link):
                    fixture.settle(host)
                current, route = self.receipt(queue, item)
                self.assertEqual(len(linked), 1)
                self.assertEqual(current.state, "dispatching")
                self.assertIsNone(current.turn_id)
                self.assertNotEqual(route.state, "submitted")
                self.assertIsNone(route.turn_id)
                self.assertEqual(host.service.get_session(session_id=host.session).turns, ())
                self.assertEqual(len(host.calls), 1)

    def test_lost_destination_reply_preserves_atomic_receipt_without_replay(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                fixture, host, queue, item = self.fixture(legacy=legacy)
                self.dispatch(host, queue)
                submit = host.sessions.submit_turn

                def lose_reply(*, _submit=submit, **request):
                    _submit(**request)
                    raise OSError("destination reply was lost")

                with patch.object(host.sessions, "submit_turn", side_effect=lose_reply):
                    fixture.settle(host)
                current, route = self.receipt(queue, item)
                self.assertEqual((current.state, route.state), ("running", "submitted"))
                self.assertEqual(current.turn_id, route.turn_id)
                queue._settle_routing(host.session)
                self.assertIsNone(queue.service.claim(host.session))
                self.assertEqual(
                    host.service.get_session(session_id=host.session).summary.turn_count, 1
                )
                self.assertEqual(len(host.calls), 1)
