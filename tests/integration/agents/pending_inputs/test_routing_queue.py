"""Queue promotion reuses the real routing owner and ordinary acceptance transaction."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.app.services.agents.routing.invocation import RoutingInvocationResult
from branespace.data_layer.sqlite.agents.pending_inputs.commands import PersonalCommandContentStore
from branespace.data_layer.sqlite.agents.pending_inputs.store import SQLitePendingInputStore
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.pending_inputs import test_queue as queue_fixture
from tests.integration.agents.routing import test_submission as routing
from tests.support.agents.inputs.routing import persist_synthetic_router
from tests.support.agents.inputs.routing_handoffs import (
    RoutingHandoffChecks,
)
from tests.unit.substrate.storage.resources.fixture import wait_state


class HeldInputInventoryTests(unittest.TestCase):
    def fixture(self):
        fixture = queue_fixture.SQLitePersonalPendingTests()
        fixture.addCleanup = self.addCleanup
        fixture.setUp()
        return fixture


class InputPrefixContract:
    def inventory(self, fixture):
        with (
            fixture.storage.session(readonly=True) as session,
            session.read_snapshot(),
            session.personal_inputs.reader(fixture.principal) as store,
        ):
            return store.sessions()

    def closed_input(self, fixture):
        record = fixture.record()
        with fixture.transaction() as (_, store, __):
            store.put(record, content=fixture.input_content)
            return store.advance(record, state="removed")

    def prefix(self, fixture):
        return fixture.storage._no_work_proof._inputs._slot.frontier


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
            with (
                fixture.storage.session(readonly=True) as session,
                session.read_snapshot(),
                session.personal_inputs.reader(fixture.principal) as store,
            ):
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


class RoutingQueueTests(RoutingHandoffChecks, unittest.TestCase):
    def offered_fixture(self):
        fixture, endpoint, previous = self.fixture()
        command = endpoint.service.command(previous)
        endpoint.service.edit(
            session_id=fixture.session,
            input_id=previous.input_id,
            revision=previous.revision,
            action="remove",
        )
        identity = str(uuid4())
        endpoint.enqueue(
            session_id=fixture.session,
            input_id=identity,
            mode="queue",
            family="routing",
            submission=command["submission"],
            target_turn_id=None,
            surface=command["surface"],
        )
        return fixture, endpoint, identity

    def damage_input(self, fixture, record, *, fact, foreign):
        import json
        import subprocess
        import sys
        from uuid import UUID, uuid5

        if fact == "command":
            statement = (
                "UPDATE personal_command_text_blocks SET block_text='changed' WHERE object_id=?"
            )
            parameters = (record.command_object_id,)
        else:
            other = fixture.service.create_session(
                command_origin="local.http",
                authority_scope=fixture.surface["authority_scope"],
                idempotency_key="foreign-queue-" + str(uuid4()),
            ).session.session_id
            statement = (
                "UPDATE relation_participants SET target_id=? WHERE relation_id=? "
                "AND role='conversation'"
            )
            parameters = (other, str(uuid5(UUID(record.input_id), "conversation")))
        path = database_path(fixture.service.app_home)
        if foreign:
            child = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; "
                    "db=sqlite3.connect(sys.argv[1]); "
                    "assert db.execute(sys.argv[2],json.loads(sys.argv[3])).rowcount==1; "
                    "db.commit(); db.close()",
                    str(path),
                    statement,
                    json.dumps(parameters),
                ],
                capture_output=True,
                timeout=10,
                text=True,
            )
            self.assertEqual(child.returncode, 0, child.stderr)
        else:
            with closing(connect_existing_database(path)) as db:
                self.assertEqual(db.execute(statement, parameters).rowcount, 1)
                db.commit()

    def test_enqueue_hint_never_admits_foreign_command_or_relation_damage(self):
        for fact in ("command", "relation"):
            with self.subTest(fact=fact):
                fixture, endpoint, identity = self.offered_fixture()
                with endpoint.service.transaction(readonly=True) as store:
                    record = store.get(identity)
                self.damage_input(fixture, record, fact=fact, foreign=True)
                with patch.object(endpoint._executor, "submit") as dispatch:
                    endpoint._poll_once()
                dispatch.assert_not_called()
                self.assertTrue(endpoint._retry_offered_work)
                self.assertTrue(endpoint._claim_requested)
                self.assertEqual(tuple(fixture.calls), ())

    def fixture(self):
        f = routing.RoutingSubmissionTests()
        f.addCleanup = self.addCleanup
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
        f.settle()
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

    def test_paused_routing_uncertainty_preserves_review_after_update_resume(self):
        f, endpoint, item = self.fixture()
        f.result = RoutingInvocationResult("outcome_unknown", reason_code="classifier_unknown")
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        hold = endpoint.pause_for_update()
        self.assertFalse(endpoint.update_pause_settled(hold))
        f.settle()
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
        f.settle()
        # Simulate process loss before the queue owner observed the routing receipt.
        endpoint.service.recover()
        snapshot = endpoint.snapshot(session_id=f.session)
        self.assertEqual(snapshot["items"][0]["state"], "running")
        self.assertIsNotNone(snapshot["items"][0]["turn_id"])
        self.assertEqual(len(f.calls), 1)
        self.assertIsNone(endpoint.service.claim(f.session))
        self.assertGreater(len(reads), 0)

    def test_routing_failure_keeps_its_specific_reason_without_retry(self):
        f, endpoint, _ = self.fixture()
        f.result = RoutingInvocationResult("failed", reason_code="routing_catalog_tools_changed")
        endpoint._dispatch(endpoint.service.claim(f.session))
        self.assertTrue(f.started.wait(5))
        f.settle()
        endpoint._settle_routing(f.session)
        snapshot = endpoint.snapshot(session_id=f.session)
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["items"][0]["reason"], "routing_catalog_tools_changed")
        self.assertIsNone(endpoint.service.claim(f.session))
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(f.service.get_session(session_id=f.session).turns, ())

    def test_old_router_unavailable_hold_shows_which_stage_stopped(self):
        for reason in ("routing_unavailable", "routing_classifier_unavailable"):
            with self.subTest(reason=reason):
                self.check_generic_hold("failed", reason)

    def test_old_unknown_hold_projects_the_exact_catalog_outcome_without_rewriting_it(self):
        self.check_generic_hold("outcome_unknown", "routing_catalog_outcome_unknown")

    def check_generic_hold(self, state, reason):
        f, endpoint, _ = self.fixture()
        f.result = RoutingInvocationResult(state, reason_code=reason)
        claimed = endpoint.service.claim(f.session)
        endpoint._dispatch(claimed)
        self.assertTrue(f.started.wait(5))
        f.settle()
        generic = "routing_" + state
        endpoint.service.hold(claimed, generic)
        with endpoint.service.transaction(readonly=True) as store:
            held = store.get(claimed.input_id)
        snapshot = endpoint.snapshot(session_id=f.session)
        self.assertEqual(snapshot["items"][0]["reason"], reason)
        with endpoint.service.transaction(readonly=True) as store:
            self.assertEqual(store.get(claimed.input_id), held)
        self.assertEqual(held.reason, generic)
        self.assertEqual(len(f.calls), 1)
        with endpoint.service.content_transaction(readonly=True) as (context, store):
            route = store.snapshot_facts(f.session).latest_route
            self.assertIsNotNone(route)
            for changes in (
                dict(session_id=str(uuid4())),
                dict(request_key_digest="sha256:" + "1" * 64),
                dict(state="cancelled"),
                dict(router_profile_id="preset_" + "f" * 32),
                dict(router_profile_revision="rev_" + "1" * 32),
            ):
                with self.subTest(changes=changes):
                    self.assertEqual(
                        endpoint.service._project_input(
                            context, store, held, replace(route, **changes)
                        )["reason"],
                        generic,
                    )
            with patch.object(
                type(store), "route_by_request", side_effect=AssertionError("Per-item read")
            ):
                self.assertEqual(
                    endpoint.service._project_input(context, store, held, route)["reason"], reason
                )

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
                f.settle()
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
