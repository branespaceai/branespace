"""Authenticated restored queue executes only a fresh synthetic model request."""

import os
import unittest

from branespace.app.runtime.storage.selection import select_core_storage
from tests.integration.agents.pending_inputs import test_selected_queue as queue_fixture
from tests.integration.agents.session_workers import test_selected_storage as worker_fixture
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore
from tests.integration.substrate.restore.sqlite import test_personal_routing_recovery as routing


@unittest.skipUnless(os.name == "posix", "personal recovery currently requires POSIX custody")
class PersonalQueueWorkerRecoveryTests(unittest.TestCase):
    activate = queue_fixture.SelectedQueueContract.activate
    load_runtime = queue_fixture.SelectedQueueContract.load_runtime
    prepare_runtime = queue_fixture.SelectedQueueContract.prepare
    client = queue_fixture.SelectedQueueContract.client
    create = queue_fixture.SelectedQueueContract.create
    command = queue_fixture.SelectedQueueContract.command
    request = queue_fixture.SelectedQueueContract.request
    dispatch = queue_fixture.SelectedQueueContract.dispatch
    receipt = queue_fixture.SelectedQueueContract.receipt
    wait_for_turn = queue_fixture.SelectedQueueContract.wait_for_turn
    calls = queue_fixture.SelectedQueueContract.calls
    capture = restore.SQLitePersonalRestoreTests.create
    prepare = restore.SQLitePersonalRestoreTests.prepare
    apply = restore.SQLitePersonalRestoreTests.apply

    def setUp(self):
        restore.SQLitePersonalRestoreTests.setUp(self)
        self.provider = self.selected.conversation_storage()
        self.prepare_runtime()

    def test_restored_http_queue_runs_fresh_input_once_without_replaying_old_handoff(self):
        old = self.command("Synthetic request held before backup")
        with self.client(self.provider) as harness:
            session_id = self.create(harness)
            self.request(harness, session_id, "POST", body=old, status=202)
            historical = harness.queue.service.claim(session_id)
            self.assertEqual(historical.input_id, old["input_id"])
            self.assertEqual(historical.state, "dispatching")
        self.capture()
        self.apply(self.prepare())
        self.provider = select_core_storage(self.home).conversation_storage()
        self.grant_current_model()
        fresh = self.command("Synthetic fresh request after restoration")
        with self.client(self.provider) as harness:
            self.assertEqual(self.request(harness, session_id)["items"], [])
            self.request(harness, session_id, "POST", body=fresh, status=202)
            turn_id = self.dispatch(harness, session_id, fresh["input_id"])
            self.wait_for_turn(harness, session_id, turn_id)
            self.assertEqual(self.request(harness, session_id)["items"], [])
            with harness.queue.service.transaction(readonly=True) as store:
                self.assertEqual(store.get(historical.input_id), historical)
        self.assertEqual(len(self.calls()), 1)
        with self.client(select_core_storage(self.home).conversation_storage()) as harness:
            harness.queue.service.recover()
            self.assertEqual(self.request(harness, session_id)["items"], [])
            self.assertEqual(self.receipt(harness, session_id, fresh["input_id"]), turn_id)
            with harness.queue.service.transaction(readonly=True) as store:
                self.assertEqual(store.get(historical.input_id), historical)
        self.assertEqual(len(self.calls()), 1)

    def grant_current_model(self):
        granted = worker_fixture.grant_agent_run_model_authority(
            home=self.home,
            storage_provider=self.provider,
            runtime_snapshot=self.load_runtime(self.provider),
            plugin_source_roots=self.roots,
            command_origin="local.http",
            actor_id="local.node.operator",
            **worker_fixture.PersonalWorkerContract.authority_selection(self),
        )
        self.assertTrue(granted.conjunction_active, granted)

    def test_restored_route_cannot_block_or_replay_during_fresh_http_worker_execution(self):
        with self.client(self.provider) as harness:
            self.session_id = self.create(harness)
        # Seed the exact native receipt of an interrupted routing owner. The
        # subsequent request still uses authenticated HTTP and the real Engine.
        initial = routing.PersonalRoutingRecoveryTests.initial(self)
        self.target = routing.RoutingTarget(
            "basic",
            "agent.run.composition_preset.model_only.v1",
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
        )
        with self.provider.session() as session, session.transaction() as scope:
            historical, created = session.routing_attempts.reserve(initial, scope=scope)
            self.assertTrue(created)
            for changes in (
                dict(state="classifying"),
                dict(state="selected", selected_target=self.target),
                dict(state="dispatching"),
            ):
                historical = session.routing_attempts.advance(historical, scope=scope, **changes)
        self.capture()
        self.apply(self.prepare())
        self.provider = select_core_storage(self.home).conversation_storage()
        routing.PersonalRoutingRecoveryTests.recover_owner(self)
        self.grant_current_model()
        fresh = self.command("Synthetic new request after historical routing")
        with self.client(self.provider) as harness:
            self.request(harness, self.session_id, "POST", body=fresh, status=202)
            turn_id = self.dispatch(harness, self.session_id, fresh["input_id"])
            self.wait_for_turn(harness, self.session_id, turn_id)
            self.assertEqual(self.request(harness, self.session_id)["items"], [])
            with harness.queue.service.transaction(readonly=True) as store:
                self.assertEqual(store.route_by_request(historical.request_key_digest), historical)
        self.assertEqual(len(self.calls()), 1)
        routing.PersonalRoutingRecoveryTests.recover_owner(self)
        with self.client(select_core_storage(self.home).conversation_storage()) as harness:
            harness.queue.service.recover()
            self.assertEqual(self.receipt(harness, self.session_id, fresh["input_id"]), turn_id)
            self.assertEqual(self.request(harness, self.session_id)["items"], [])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_attempts.get(historical.attempt_id), historical)
        self.assertEqual(len(self.calls()), 1)
