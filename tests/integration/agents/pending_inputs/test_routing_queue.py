"""Queue promotion reuses the real routing owner and ordinary acceptance transaction."""

import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.app.services.agents.routing.invocation import RoutingInvocationResult
from branespace.data_layer.sqlite.agents.pending_inputs.commands import PersonalCommandContentStore
from branespace.data_layer.sqlite.agents.pending_inputs.store import SQLitePendingInputStore
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInputConflict,
)
from tests.integration.agents.pending_inputs import test_queue as queue_fixture
from tests.integration.agents.routing import test_submission as routing
from tests.support.agents.inputs.routing import persist_synthetic_router
from tests.unit.substrate.storage.resources.fixture import wait_state


class HeldInputInventoryTests(unittest.TestCase):
    def fixture(self):
        fixture = queue_fixture.SQLitePersonalPendingTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def test_held_input_stays_visible_but_is_not_background_work(self):
        fixture = self.fixture()
        record = fixture.record()
        with fixture.transaction() as (_, store, __):
            store.put(record, content=fixture.input_content)
            held = store.advance(record, state="held", reason="handoff_needs_review")
            self.assertEqual(store.sessions(), ())
            self.assertEqual(store.list(record.session_id), (held,))
            self.assertEqual(store.get(record.input_id), held)
            pending = fixture.record(record.session_id)
            store.put(pending, content=fixture.input_content)
            self.assertEqual(store.sessions(), (record.session_id,))

    def test_forged_held_projection_cannot_hide_pending_work(self):
        fixture = self.fixture()
        record = fixture.record()
        with fixture.transaction() as (session, store, _):
            store.put(record, content=fixture.input_content)
            fixture.fixture_execute(session,
                "UPDATE conversation_pending_inputs SET state='held' WHERE input_id=?",
                (record.input_id,))
            with self.assertRaises(PendingInputConflict):
                store.sessions()

    def test_held_inventory_still_validates_every_canonical_transition(self):
        fixture = self.fixture()
        record = fixture.record()
        with fixture.transaction() as (session, store, _):
            store.put(record, content=fixture.input_content)
            held = record.advance(state="held")
            # A plausible held head cannot conceal an illegal intervening replay.
            for value in (held, replace(held, revision=3, state="pending"),
                          replace(held, revision=4)):
                event = session.events.append(event_type=INPUT_EVENT, source=INPUT_SOURCE,
                    actor_id="local.node.operator", payload=value.payload())
            fixture.fixture_execute(session,
                "UPDATE conversation_pending_inputs SET state='held', revision=4, "
                "latest_event_id=? WHERE input_id=?", (event.id, held.input_id))
            with self.assertRaises(PendingInputConflict):
                store.sessions()

    def test_scoped_inventory_does_not_visit_other_conversations(self):
        from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
        from branespace.kernel.domain.agents.routing.attempts import ROUTING_ATTEMPT_EVENT

        fixture = self.fixture()
        record = fixture.record()
        with fixture.transaction() as (session, store, _):
            store.put(record, content=fixture.input_content)

            def inspect():
                steps = []
                connection = native_sqlite_connection(session._connection)
                connection.set_progress_handler(lambda: steps.append(1) or 0, 100)
                try:
                    self.assertEqual(store.list(record.session_id), (record,))
                    self.assertIsNone(store.active_route(record.session_id))
                finally:
                    connection.set_progress_handler(None, 0)
                return len(steps)

            before = inspect()
            for _ in range(1500):
                other = str(uuid4())
                for kind, field in ((INPUT_EVENT, "input_id"), (ROUTING_ATTEMPT_EVENT, "attempt_id")):
                    session.events.append(event_type=kind, source="fixture.unrelated",
                        actor_id=None, payload={field: str(uuid4()), "session_id": other})
            after = inspect()
            self.assertLessEqual(after, before * 1.1 + 5, (before, after))

    def test_intermediate_foreign_session_membership_is_not_hidden(self):
        fixture = self.fixture()
        record = fixture.record()
        other = fixture.record().session_id
        with fixture.transaction() as (session, store, _):
            store.put(record, content=fixture.input_content)
            for value in (replace(record, session_id=other, revision=2),
                          replace(record, revision=3)):
                session.events.append(event_type=INPUT_EVENT, source=INPUT_SOURCE,
                    actor_id="local.node.operator", payload=value.payload())
            for session_id in (record.session_id, other):
                with self.subTest(session_id=session_id), self.assertRaises(PendingInputConflict):
                    store.list(session_id)


class InputPrefixContract:
    def inventory(self, fixture):
        with (fixture.storage.session(readonly=True) as session, session.read_snapshot(),
              session.personal_inputs.reader(fixture.principal) as store):
            return store.sessions()

    def closed_input(self, fixture):
        record = fixture.record()
        with fixture.transaction() as (_, store, __):
            store.put(record, content=fixture.input_content)
            return store.advance(record, state="removed")

    def prefix(self, fixture):
        return fixture.storage._no_work_proof._inputs._slot.frontier

    def test_input_prefix_requires_both_clean_exits_and_never_publishes_from_writer(self):
        fixture = self.fixture()
        self.closed_input(fixture)
        with fixture.transaction() as (_, store, __):
            self.assertEqual(store.sessions(), ())
        self.assertIsNone(self.prefix(fixture))
        with fixture.storage.session(readonly=True) as session:
            with session.read_snapshot(), session.personal_inputs.reader(fixture.principal) as store:
                self.assertEqual(store.sessions(), ())
                self.assertIsNone(self.prefix(fixture))
            self.assertIsNone(self.prefix(fixture))
        self.assertIsNotNone(self.prefix(fixture))
        with (self.assertRaisesRegex(RuntimeError, "fixture abort"),
              fixture.storage.session(readonly=True) as session, session.read_snapshot(),
              session.personal_inputs.reader(fixture.principal) as store):
            self.assertEqual(store.sessions(), ())
            raise RuntimeError("fixture abort")
        self.assertIsNone(self.prefix(fixture))

    def test_warm_input_prefix_rejects_new_duplicate_terminal_fact(self):
        fixture = self.fixture()
        removed = self.closed_input(fixture)
        self.assertEqual(self.inventory(fixture), ())
        with fixture.transaction() as (session, _, __):
            session.events.append(event_type=INPUT_EVENT, source=INPUT_SOURCE,
                actor_id="local.node.operator", payload=removed.payload())
        with self.assertRaises(PendingInputConflict):
            self.inventory(fixture)
        self.assertIsNone(self.prefix(fixture))

    def test_warm_input_prefix_rejects_projection_only_damage(self):
        fixture = self.fixture()
        removed = self.closed_input(fixture)
        self.assertEqual(self.inventory(fixture), ())
        with fixture.transaction() as (session, _, __):
            fixture.fixture_execute(session,
                "UPDATE conversation_pending_inputs SET revision=revision+1 WHERE input_id=?",
                (removed.input_id,))
        with self.assertRaises(PendingInputConflict):
            self.inventory(fixture)
        self.assertIsNone(self.prefix(fixture))

    def test_warm_input_prefix_includes_new_work_and_rechecks_active_custody(self):
        fixture = self.fixture()
        removed = self.closed_input(fixture)
        self.assertEqual(self.inventory(fixture), ())
        record = fixture.record(removed.session_id)
        with fixture.transaction() as (_, store, __):
            store.put(record, content=fixture.input_content)
        self.assertEqual(self.inventory(fixture), (record.session_id,))
        # The now-warm active candidate still undergoes complete current reads.
        with fixture.transaction() as (session, _, __):
            fixture.fixture_execute(session,
                "DELETE FROM conversation_pending_inputs WHERE input_id=?", (record.input_id,))
        with self.assertRaises(PendingInputConflict):
            self.inventory(fixture)


class SQLiteInputPrefixTests(InputPrefixContract, unittest.TestCase):
    fixture = HeldInputInventoryTests.fixture

    def test_warm_input_inventory_does_not_grow_with_closed_history(self):
        from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection

        fixture = self.fixture()
        base = fixture.record()

        def add_closed(count):
            with fixture.transaction() as (_, store, __):
                for _ in range(count):
                    record = replace(base, input_id=str(uuid4()))
                    store.put(record, content=fixture.input_content)
                    store.advance(record, state="removed")
            self.assertEqual(self.inventory(fixture), ())

        def measured():
            with (fixture.storage.session(readonly=True) as session, session.read_snapshot(),
                  session.personal_inputs.reader(fixture.principal) as store):
                steps = []
                connection = native_sqlite_connection(session._connection)
                connection.set_progress_handler(lambda: steps.append(1) or 0, 100)
                try:
                    self.assertEqual(store.sessions(), ())
                finally:
                    connection.set_progress_handler(None, 0)
                return len(steps)

        add_closed(32)
        small = measured()
        add_closed(288)
        large = measured()
        self.assertLessEqual(large, small * 1.1, (small, large))


class RoutingQueueTests(unittest.TestCase):
    def test_active_route_keeps_custody_without_a_noop_writer(self):
        f, endpoint, item = self.fixture()
        self.addCleanup(self.settle, f)
        endpoint._poll_once()
        endpoint._futures.pop(f.session).result(timeout=5)
        self.assertTrue(f.started.wait(5))
        with patch.object(endpoint.service, "content_transaction",
                          wraps=endpoint.service.content_transaction) as visits:
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "dispatching")
        self.settle(f)
        endpoint._poll_once()
        self.assertEqual(len(f.calls), 1)
        self.assertNotIn(f.session, endpoint._owned_sessions)
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "running")

    def test_paused_queue_does_not_acquire_a_noop_writer(self):
        f, endpoint, _ = self.fixture()
        endpoint.service.control(session_id=f.session, revision=0, paused=True)
        with patch.object(endpoint.service, "content_transaction",
                          wraps=endpoint.service.content_transaction) as visits:
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        self.assertEqual(tuple(f.calls), ())

    def test_busy_handoff_inventory_does_not_acquire_a_noop_writer(self):
        f, endpoint, item = self.fixture()
        self.assertEqual(endpoint.service.claim(f.session).input_id, item.input_id)
        endpoint._owned_sessions.add(f.session)
        endpoint._futures[f.session] = Future()
        with patch.object(endpoint.service, "content_transaction",
                          wraps=endpoint.service.content_transaction) as visits:
            self.assertEqual(endpoint._claim_inventory(), ((), None, None))
        self.assertEqual([call.kwargs for call in visits.call_args_list], [{"readonly": True}])
        self.assertEqual(tuple(f.calls), ())
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "dispatching")

    def test_empty_inventory_does_not_acquire_a_noop_writer(self):
        f, endpoint, item = self.fixture()
        endpoint.service.edit(session_id=f.session, input_id=item.input_id,
                              revision=item.revision, action="remove")
        with patch.object(endpoint.service, "content_transaction",
                          wraps=endpoint.service.content_transaction) as visits:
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

        with patch.object(endpoint.service, "content_transaction", side_effect=transaction) as visits:
            sessions, first, claim = endpoint._claim_inventory()
        self.assertEqual(sessions, (f.session,))
        self.assertEqual(first, f.session)
        self.assertEqual(claim[0].input_id, item.input_id)
        self.assertEqual([call.kwargs for call in visits.call_args_list],
                         [{"readonly": True}, {"wait_for_locks": False}])
        self.assertEqual(tuple(f.calls), ())

    def test_poll_joins_owned_settlement_and_inventory_after_acknowledgement(self):
        f, endpoint, _ = self.fixture()
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        self.settle(f)
        endpoint._work_poll = Mock()
        endpoint._work_poll.read.return_value.pending_inputs = True
        with patch.object(endpoint.service, "content_transaction",
                          wraps=endpoint.service.content_transaction) as visits:
            endpoint._poll_once()
        self.assertEqual(visits.call_count, 2)
        self.assertEqual(visits.call_args_list[0].kwargs, {"readonly": True})
        self.assertEqual(visits.call_args_list[1].kwargs, {"wait_for_locks": False})
        self.assertNotIn(f.session, endpoint._owned_sessions)
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "running")

    def test_unsettled_handoff_retains_custody_without_a_noop_writer(self):
        f, endpoint, item = self.fixture()
        claimed = endpoint.service.claim(f.session)
        self.assertEqual(claimed.input_id, item.input_id)
        endpoint._owned_sessions.add(f.session)
        with patch.object(endpoint.service, "content_transaction",
                          wraps=endpoint.service.content_transaction) as observations:
            endpoint._settle_owned_handoffs()
        self.assertEqual(observations.call_count, 1)
        self.assertEqual(observations.call_args.kwargs, {"readonly": True})
        self.assertIn(f.session, endpoint._owned_sessions)
        self.assertEqual(tuple(f.calls), ())
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "dispatching")

    def fixture(self):
        f = routing.RoutingSubmissionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        persist_synthetic_router(f.service, f.profile)
        endpoint = AppPendingInputEndpoint(
            home=f.service.app_home, session=f.sessions, function_tools=f.tools, routing=f.owner
        )
        self.addCleanup(endpoint.close)
        command = {
            key: value
            for key, value in f.command.items()
            if key not in {"session_id", "idempotency_key", "text_blocks", *f.surface}
        }
        command["goal"] = [dict(type="text", text="task")]
        item = endpoint.service.enqueue(
            session_id=f.session,
            input_id=str(uuid4()),
            mode="queue",
            command=dict(family="routing", submission=command, surface=f.surface),
        )
        return f, endpoint, item

    def settle(self, fixture):
        fixture.release.set()
        with fixture.owner._lock:
            threads = [thread for _, thread, _ in fixture.owner._owners.values()]
        for thread in threads:
            thread.join(5)
            self.assertFalse(thread.is_alive())

    def test_poll_defers_a_busy_writer_without_claiming_or_replaying(self):
        from branespace.app.server.features.agents.agent_sessions.polling import AgentWorkPolling

        f, endpoint, item = self.fixture()
        polling = AgentWorkPolling(endpoint.service.execution.provider)
        self.addCleanup(polling.stop)
        endpoint._work_poll = polling.subscribe("pending")
        polling._observe()
        finished = Event()

        def poll():
            try:
                endpoint._poll_once()
            finally:
                finished.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with (
                closing(connect_existing_database(database_path(f.service.app_home))) as db,
                SQLiteUnitOfWork(db).transaction(),
            ):
                future = pool.submit(poll)
                deferred = finished.wait(0.5)
                calls_while_busy = tuple(f.calls)
            future.result(timeout=5)
        self.assertTrue(deferred, "Background polling held a storage slot waiting for a writer")
        self.assertEqual(calls_while_busy, ())
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "pending")
        self.assertTrue(endpoint._retry_offered_work)
        # No new revision or reconciliation is published after contention.
        # The same offered work must retry without blocking on the subscription.
        with ThreadPoolExecutor(max_workers=1) as pool:
            retry = pool.submit(endpoint._poll_once)
            try:
                retry.result(timeout=2)
            finally:
                polling.stop()
        endpoint._work_poll = None
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        self.settle(f)
        endpoint._poll_once()
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "running")
        self.assertEqual(len(f.calls), 1)

    def test_poll_waits_fairly_for_transport_before_deferring_writer_contention(self):
        f, endpoint, _ = self.fixture()
        provider = endpoint.service.execution.provider
        native = getattr(provider, "native", provider)
        owner = native.connection_owner
        held, release = [Event(), Event()], Event()

        def reader(index):
            with provider.session(readonly=True) as session, session.read_snapshot():
                held[index].set()
                self.assertTrue(release.wait(2))

        with ThreadPoolExecutor(max_workers=3) as pool:
            readers = [pool.submit(reader, index) for index in range(2)]
            try:
                self.assertTrue(all(event.wait(1) for event in held))
                poll = pool.submit(endpoint.service.sessions, wait_for_locks=False)
                wait_state(owner._owner, lambda state: state.root_waiters == 1)
                self.assertFalse(poll.done())
                self.assertEqual(tuple(f.calls), ())
            finally:
                release.set()
            for reader in readers:
                reader.result(timeout=3)
            self.assertIn(f.session, poll.result(timeout=3))
        self.assertEqual(owner.state().root_waiters, 0)
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "pending")

    def test_update_pause_waits_for_routing_receipt_without_claiming_again(self):
        f, endpoint, item = self.fixture()
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        hold = endpoint.pause_for_update()
        endpoint._poll_once()
        self.assertFalse(endpoint.update_pause_settled(hold))
        self.settle(f)
        endpoint._work_poll = Mock()
        endpoint._work_poll.read.side_effect = AssertionError("Shared observations are paused")
        endpoint._poll_once()
        self.assertTrue(endpoint.update_pause_settled(hold))
        endpoint._work_poll.read.assert_not_called()
        endpoint._work_poll = None
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "running")
        self.assertIsNone(f.gate.try_pause_for_update())
        endpoint.resume_after_update(hold)
        endpoint._poll_once()
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(f.service.get_session(session_id=f.session).summary.turn_count, 1)

    def test_paused_routing_uncertainty_preserves_review_after_update_resume(self):
        f, endpoint, item = self.fixture()
        f.result = RoutingInvocationResult("outcome_unknown", reason_code="classifier_unknown")
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        hold = endpoint.pause_for_update()
        self.assertFalse(endpoint.update_pause_settled(hold))
        self.settle(f)
        endpoint._poll_once()
        self.assertTrue(endpoint.update_pause_settled(hold))
        before = endpoint.snapshot(session_id=f.session)
        self.assertEqual(before["items"][0]["state"], "held")
        self.assertTrue(before["control"]["paused"])
        endpoint.resume_after_update(hold)
        endpoint._poll_once()
        self.assertEqual(endpoint.snapshot(session_id=f.session), before)
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(f.service.get_session(session_id=f.session).summary.turn_count, 0)

    def test_routed_handoff_and_restart_keep_one_target(self):
        f, endpoint, item = self.fixture()
        original = PersonalCommandContentStore.read
        reads = []

        def relational_read(store, **kwargs):
            with patch.object(
                store._content, "read", side_effect=AssertionError("Serialized router command read")
            ):
                value = original(store, **kwargs)
            self.assertEqual(value["family"], "routing")
            reads.append(value)
            return value

        self.enterContext(patch.object(PersonalCommandContentStore, "read", relational_read))
        endpoint._dispatch(endpoint.service.claim(f.session))
        self.assertTrue(f.started.wait(5))
        self.settle(f)
        # Simulate process loss before the queue owner observed the routing receipt.
        endpoint.service.recover()
        snapshot = endpoint.snapshot(session_id=f.session)
        self.assertEqual(snapshot["items"][0]["state"], "running")
        self.assertIsNotNone(snapshot["items"][0]["turn_id"])
        self.assertEqual(len(f.calls), 1)
        self.assertIsNone(endpoint.service.claim(f.session))
        self.assertGreater(len(reads), 0)

    def test_routing_uncertainty_pauses_without_fallback_or_retry(self):
        f, endpoint, item = self.fixture()
        f.result = RoutingInvocationResult("outcome_unknown", reason_code="classifier_unknown")
        endpoint._dispatch(endpoint.service.claim(f.session))
        self.assertTrue(f.started.wait(5))
        self.settle(f)
        endpoint._settle_routing(f.session)
        snapshot = endpoint.snapshot(session_id=f.session)
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["items"][0]["state"], "held")
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(f.service.get_session(session_id=f.session).turns, ())

    def test_direct_routing_failure_pauses_queued_followups_until_review(self):
        for state in ("failed", "cancelled", "outcome_unknown"):
            with self.subTest(state=state):
                f, endpoint, item = self.fixture()
                f.result = RoutingInvocationResult(state, reason_code="classifier_stopped")
                receipt = f.owner.submit(**f.command)
                self.assertTrue(f.started.wait(5))
                self.assertIsNone(endpoint.service.claim(f.session))
                # Reviewing while classification is still running must not
                # acknowledge a failure/cancellation that happens afterward.
                endpoint.control(session_id=f.session, surface=f.surface, revision=0, paused=True)
                endpoint.control(session_id=f.session, surface=f.surface, revision=1, paused=False)
                if state == "cancelled":
                    f.owner.cancel(
                        session_id=f.session,
                        attempt_id=receipt["attempt_id"],
                        idempotency_key="cancel-original",
                        **f.surface,
                    )
                self.settle(f)
                self.assertIsNone(endpoint.service.claim(f.session))
                snapshot = endpoint.snapshot(session_id=f.session)
                self.assertTrue(snapshot["control"]["paused"])
                self.assertEqual(snapshot["items"][0]["state"], "pending")
                endpoint.control(
                    session_id=f.session,
                    surface=f.surface,
                    revision=snapshot["control"]["revision"],
                    paused=False,
                )
                with (
                    closing(connect_existing_database(database_path(f.service.app_home))) as db,
                    SQLiteUnitOfWork(db).transaction(),
                ):
                    SQLitePendingInputStore(db).rebuild()
                self.assertEqual(endpoint.service.claim(f.session).input_id, item.input_id)
