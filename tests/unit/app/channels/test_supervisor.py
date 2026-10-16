"""Managed listeners preserve local enablement and never replay failed work."""

import threading
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.remote_channels.supervisor import ChannelHostSupervisor
from branespace.kernel.domain.governance.remote_channels import (
    ChannelHostPolicy,
    ChannelRoute,
    ChannelRouteConfiguration,
    RemoteChannelUnavailable,
)


def policy():
    return ChannelHostPolicy(
        (
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "per_operation",
                "predicate_kind": "exact_executable",
                "executable": "/bin/echo",
            },
        ),
        16,
        900,
    )


class _Host:
    def __init__(self, transport, **kwargs):
        self.transport, self.configuration = transport, kwargs
        self.wakeup, self.started = threading.Event(), threading.Event()
        self.fail = self.incomplete = False
        self._closed, self._stop = False, self.wakeup
        self.update_hold = None
        self.update_busy = self.pause_error = self.resume_error = False
        self.resumes = 0

    def run(self, **kwargs):
        self.started.set()
        self.wakeup.wait(5)
        if self.fail:
            raise RuntimeError("provider-private-detail")

    def request_stop(self):
        self.wakeup.set()

    def close(self):
        if self.incomplete:
            raise RemoteChannelUnavailable("channel_shutdown_unconfirmed")
        self._closed = True

    def pause_for_update(self):
        if self.pause_error:
            raise RemoteChannelUnavailable("channel_update_pause_unavailable")
        self.update_hold = object()
        return self.update_hold

    def update_pause_settled(self, hold):
        assert hold is not None and hold is self.update_hold
        return not self.update_busy

    def resume_after_update(self, hold):
        assert hold is not None and hold is self.update_hold
        if self.resume_error:
            raise RemoteChannelUnavailable("channel_listener_stop_unconfirmed")
        self.update_hold = None
        self.resumes += 1


class ChannelHostPolicyTests(unittest.TestCase):
    def test_closed_frozen_per_operation_policy_roundtrip(self):
        selected = policy()
        self.assertEqual(ChannelHostPolicy.from_payload(selected.payload()), selected)
        with self.assertRaises(TypeError):
            selected.computer_predicates[0]["executable"] = "/bin/sh"
        for changes in (
            {"computer_allowance": True},
            {"lifetime_seconds": 0},
            {"schema_version": True},
            {"extra": 1},
            {"computer_predicates": []},
            {
                "computer_predicates": [
                    {
                        **selected.payload()["computer_predicates"][0],
                        "approval_requirement": "run_delegated",
                    }
                ]
            },
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ChannelHostPolicy.from_payload(selected.payload() | changes)


class ChannelHostSupervisorTests(unittest.TestCase):
    def setUp(self):
        configuration = ChannelRouteConfiguration(
            "route",
            "provider",
            "plugin",
            "release",
            "account",
            "chat",
            "participant",
            "session",
            "profile",
            "revision",
            {},
            True,
            True,
            True,
            direction="incoming",
            host_policy=policy(),
        )
        self.record = ChannelRoute(configuration, 2, "enabled", "event")
        self.pauses = 0
        self.hosts = []
        self.calls = SimpleNamespace(require_current=lambda name: True)

        @contextmanager
        def records(storage_provider, *, readonly=True):
            yield self, self

        @contextmanager
        def transaction():
            yield object()

        self.transaction = transaction
        self.events = SimpleNamespace(get_event=lambda identity: SimpleNamespace(sequence=10))
        namespace = "branespace.app.services.governance.remote_channels.supervisor."
        for name, value in (
            ("_channel_records", records),
            ("channel_provider_calls", lambda **kw: self.calls),
            (
                "_ChannelRouteTransport",
                lambda calls, route_id: SimpleNamespace(route=self.record, close=lambda: None),
            ),
            ("ChannelConversationHost", self.make_host),
        ):
            patcher = patch(namespace + name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.supervisor = ChannelHostSupervisor(
            home="/tmp", roots=(), mounted=object(), storage_provider=object()
        )
        self.supervisor._require_profile_current = lambda route: None
        self.addCleanup(self.supervisor.stop)

    def make_host(self, *args, **kwargs):
        host = _Host(*args, **kwargs)
        self.hosts.append(host)
        return host

    def routes(self, *, limit, before):
        return () if before is not None else (self.record,)

    def route(self, identity):
        return self.record

    def require_active(self, identity, revision):
        if self.record.state != "enabled" or self.record.revision != revision:
            raise RemoteChannelUnavailable("channel_route_not_current")
        return self.record

    def pause_failed_route(self, identity, *, expected_revision, scope):
        if self.record.state == "enabled" and self.record.revision == expected_revision:
            self.pauses += 1
            self.record = replace(self.record, state="paused", revision=self.record.revision + 1)

    def test_startup_and_duplicate_enable_keep_one_host(self):
        self.supervisor.start()
        self.assertTrue(self.hosts[0].started.wait(1))
        result = self.supervisor.start_route("route", expected_revision=2)
        self.assertEqual(result.state, "listening")
        self.assertEqual(len(self.hosts), 1)
        self.supervisor.stop()
        self.assertEqual(self.record.state, "enabled")

    def test_failure_pauses_once_without_retry_or_native_error_disclosure(self):
        self.supervisor.start()
        self.assertTrue(self.hosts[0].started.wait(1))
        self.hosts[0].fail = True
        self.hosts[0].wakeup.set()
        self.supervisor._hosts["route"].thread.join(1)
        self.assertEqual(self.record.state, "paused")
        self.supervisor.start()
        self.assertEqual(len(self.hosts), 1)
        self.assertEqual(self.pauses, 1)
        self.assertEqual(self.supervisor.status("route").reason_code, "channel_listener_stopped")

    def test_legacy_enabled_route_does_not_infer_a_host_policy(self):
        self.record = replace(
            self.record, configuration=replace(self.record.configuration, host_policy=None)
        )
        self.supervisor.start()
        self.assertEqual(self.hosts, [])
        result = self.supervisor.start_route("route", expected_revision=2)
        self.assertEqual(result.state, "needs_setup")

    def test_pause_must_commit_before_stop_and_resume_uses_a_new_host(self):
        self.supervisor.start()
        with self.assertRaisesRegex(RemoteChannelUnavailable, "channel_pause_required"):
            self.supervisor.stop_route("route")
        self.record = replace(self.record, state="paused", revision=3)
        self.assertEqual(self.supervisor.stop_route("route").state, "stopped")
        self.record = replace(self.record, state="enabled", revision=4)
        self.assertEqual(
            self.supervisor.start_route("route", expected_revision=4).state, "listening"
        )
        self.assertEqual(len(self.hosts), 2)

    def test_stale_profile_fails_before_any_listener_is_created(self):
        def unavailable(route):
            raise RemoteChannelUnavailable("private_profile_details")

        self.supervisor._require_profile_current = unavailable
        self.supervisor.start()
        self.assertEqual(self.hosts, [])
        self.assertEqual(self.record.state, "paused")
        self.assertEqual(self.supervisor.status("route").reason_code, "channel_host_unavailable")

    def test_incomplete_cleanup_cannot_complete_shutdown(self):
        self.supervisor.start()
        self.assertTrue(self.hosts[0].started.wait(1))
        self.hosts[0].incomplete = True
        with self.assertRaisesRegex(RemoteChannelUnavailable, "channel_shutdown_unconfirmed"):
            self.supervisor.stop()
        self.hosts[0].incomplete = False
        self.supervisor.stop()

    def test_update_hold_blocks_route_start_and_resumes_original_host_once(self):
        self.supervisor.start()
        host = self.hosts[0]
        host.update_busy = True
        hold = self.supervisor.pause_for_update()
        self.assertFalse(self.supervisor.update_pause_settled(hold))
        with self.assertRaisesRegex(RemoteChannelUnavailable, "channel_update_pending"):
            self.supervisor.start_route("route", expected_revision=2)
        with self.assertRaises(RemoteChannelUnavailable):
            self.supervisor.pause_for_update()
        with self.assertRaises(RemoteChannelUnavailable):
            self.supervisor.resume_after_update(object())
        host.update_busy = False
        self.assertTrue(self.supervisor.update_pause_settled(hold))
        self.supervisor.resume_after_update(hold)
        self.assertEqual(host.resumes, 1)
        self.assertEqual(self.record.state, "enabled")
        self.assertEqual(
            self.supervisor.start_route("route", expected_revision=2).state, "listening"
        )
        self.assertEqual(len(self.hosts), 1)
        with self.assertRaises(RemoteChannelUnavailable):
            self.supervisor.resume_after_update(hold)

    def add_second_host(self):
        entry = self.supervisor._hosts["route"]
        second = _Host(entry.host.transport)
        self.supervisor._hosts["second"] = type(entry)(second)
        return second

    def test_partial_pause_failure_remains_busy_and_releases_acquired_holds(self):
        self.supervisor.start()
        second = self.add_second_host()
        second.pause_error = True
        hold = self.supervisor.pause_for_update()
        self.assertFalse(self.supervisor.update_pause_settled(hold))
        self.supervisor.resume_after_update(hold)
        self.assertEqual(self.hosts[0].resumes, 1)
        self.assertEqual(second.resumes, 0)

    def test_partial_resume_preserves_fence_without_resuming_successful_host_twice(self):
        self.supervisor.start()
        second = self.add_second_host()
        hold = self.supervisor.pause_for_update()
        second.resume_error = True
        with self.assertRaisesRegex(RemoteChannelUnavailable, "channel_update_resume_unconfirmed"):
            self.supervisor.resume_after_update(hold)
        self.assertFalse(self.supervisor.update_pause_settled(hold))
        with self.assertRaisesRegex(RemoteChannelUnavailable, "channel_update_pending"):
            self.supervisor.start_route("route", expected_revision=2)
        second.resume_error = False
        self.supervisor.resume_after_update(hold)
        self.assertEqual(self.hosts[0].resumes, 1)
        self.assertEqual(second.resumes, 1)

    def test_update_hold_cannot_reverse_permanent_shutdown_or_local_route_stop(self):
        self.supervisor.start()
        hold = self.supervisor.pause_for_update()
        self.record = replace(self.record, state="paused", revision=3)
        self.supervisor.stop_route("route")
        self.assertTrue(self.supervisor.update_pause_settled(hold))
        self.supervisor.resume_after_update(hold)
        self.assertEqual(self.hosts[0].resumes, 0)
        hold = self.supervisor.pause_for_update()
        self.supervisor.begin_shutdown()
        for call in (self.supervisor.update_pause_settled, self.supervisor.resume_after_update):
            with self.assertRaises(RemoteChannelUnavailable):
                call(hold)

    def test_startup_scan_cannot_be_mistaken_for_settled_intake(self):
        from concurrent.futures import ThreadPoolExecutor

        entered, release = threading.Event(), threading.Event()
        original = self.routes

        def routes(**kwargs):
            entered.set()
            self.assertTrue(release.wait(4))
            return original(**kwargs)

        self.routes = routes
        with ThreadPoolExecutor(max_workers=1) as pool:
            starting = pool.submit(self.supervisor.start)
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises(RemoteChannelUnavailable):
                    self.supervisor.pause_for_update()
            finally:
                release.set()
            starting.result(timeout=3)
        hold = self.supervisor.pause_for_update()
        self.assertTrue(self.supervisor.update_pause_settled(hold))
        self.supervisor.resume_after_update(hold)


class ChannelWorkerLifecycleTests(unittest.TestCase):
    def test_remote_pre_admission_holds_the_plugin_lifecycle_fence(self):
        from branespace.app.services.extensions.management.lifecycle.admission import (
            PluginLifecycleAdmission,
            PluginLifecycleAgentActivity,
        )
        from branespace.app.services.governance.remote_channels.worker import (
            ChannelConversationHost,
        )

        admission = PluginLifecycleAdmission()
        host = object.__new__(ChannelConversationHost)
        host._stop = threading.Event()
        host._lifecycle_admission = admission
        calls = []

        def execute(message):
            calls.append(message)
            try:
                with admission.plugin_change():
                    calls.append("unsafe-plugin-change")
            except PluginLifecycleAgentActivity:
                calls.append("plugin-change-refused")

        host._execute_message = execute
        host._run_message("message")
        self.assertEqual(calls, ["message", "plugin-change-refused"])
        with admission.plugin_change():
            pass

    def test_thread_exit_does_not_hide_incomplete_computer_settlement(self):
        from branespace.app.services.computer_executions.custody.gates import (
            ComputerExecutionProcessGateShutdownResult,
            ComputerExecutionProcessGateShutdownState,
        )
        from branespace.app.services.governance.remote_channels.worker import (
            ChannelConversationHost,
        )

        host = object.__new__(ChannelConversationHost)
        host._stop, host._close_lock, host._closed = threading.Event(), threading.Lock(), False
        host._listener = host._worker = None
        host.transport = host.controls = SimpleNamespace(close=lambda: None)
        result = ComputerExecutionProcessGateShutdownResult(
            state=ComputerExecutionProcessGateShutdownState.INCOMPLETE,
            active_http_leases=1,
            active_physical_leases=0,
            newly_quarantined_physical_resources=0,
        )
        host._gates = SimpleNamespace(
            begin_shutdown=lambda: None, finish_shutdown=lambda **kw: result
        )
        with self.assertRaisesRegex(RemoteChannelUnavailable, "channel_shutdown_unconfirmed"):
            host.close()
        self.assertFalse(host._closed)
        result = ComputerExecutionProcessGateShutdownResult(
            state=ComputerExecutionProcessGateShutdownState.COMPLETE,
            active_http_leases=0,
            active_physical_leases=0,
            newly_quarantined_physical_resources=0,
        )
        # A failed Thread.start() leaves no execution owner to join.
        host._listener = threading.Thread(target=lambda: None)
        host.close()
        self.assertTrue(host._closed)


class ChannelUpdateHoldTests(unittest.TestCase):
    def fixture(self):
        from unittest.mock import Mock

        from branespace.app.services.computer_executions.custody.gates import (
            ComputerExecutionProcessGates,
        )
        from branespace.app.services.governance.remote_channels.commands import (
            _ChannelRouteTransport,
        )
        from branespace.app.services.governance.remote_channels.worker import (
            ChannelConversationHost,
        )
        from tests.unit.app.channels.test_approvals import ChannelReceiverTests

        receiver = ChannelReceiverTests()
        receiver.setUp()
        transport = object.__new__(_ChannelRouteTransport)
        transport.receiver = receiver.receiver
        transport._closed = False
        transport.binding = receiver.route
        transport.route = SimpleNamespace(configuration=SimpleNamespace(route_id="route-a"))
        transport.calls = object()
        transport.listen = lambda: self.listen(transport)
        host = object.__new__(ChannelConversationHost)
        host.transport = transport
        host._lock, host._stop = threading.RLock(), threading.Event()
        host._close_lock, host._closed = threading.Lock(), False
        host._update_pause, host._update_quiesced, host._dispatches = None, False, 0
        host._receiving = False
        host._worker = host._listener = host._remote = host._claimed = host._live = None
        host._pending_cancel = None
        host._lifecycle_admission = None
        host._gates = ComputerExecutionProcessGates()
        host.sessions = SimpleNamespace(
            get_session=Mock(
                return_value=SimpleNamespace(summary=SimpleNamespace(active_turn_id=None))
            )
        )
        host.controls = SimpleNamespace(close=Mock(), receive_decision=Mock())
        host._notice, host._execute_message = Mock(), Mock()
        self.addCleanup(host.close)
        return host, receiver

    @staticmethod
    def listen(transport):
        while transport.receiver.active:
            threading.Event().wait(0.01)

    def settle_listener(self, host, hold):
        import time

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if host.update_pause_settled(hold):
                return
            threading.Event().wait(0.01)
        self.fail("channel update hold did not settle")

    def test_receiver_offer_and_retirement_share_one_exclusion(self):
        from concurrent.futures import ThreadPoolExecutor

        host, receiver = self.fixture()
        entered, release = threading.Event(), threading.Event()
        original = receiver.receiver._queue.empty

        def empty():
            entered.set()
            self.assertTrue(release.wait(3))
            return original()

        with (
            patch.object(receiver.receiver._queue, "empty", side_effect=empty),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            retiring = pool.submit(host.transport.close_if_drained)
            try:
                self.assertTrue(entered.wait(1))
                offered = pool.submit(receiver.receiver.offer, receiver.message)
            finally:
                release.set()
            self.assertTrue(retiring.result(timeout=2))
            with self.assertRaises(RemoteChannelUnavailable):
                offered.result(timeout=2)
        self.assertFalse(receiver.receiver.active)

    def test_failed_receiver_is_not_reconnected_by_releasing_hold(self):
        host, receiver = self.fixture()
        host._start_listener()
        receiver.receiver.close()
        host._listener.join(1)
        hold = host.pause_for_update()
        self.assertFalse(host.update_pause_settled(hold))
        with patch.object(host, "_start_listener") as start:
            host.resume_after_update(hold)
        start.assert_not_called()
        self.assertFalse(receiver.receiver.active)

    def test_idle_pause_retires_listener_and_can_reopen_exact_route(self):
        from branespace.app.services.governance.remote_channels import worker

        host, first = self.fixture()
        host._start_listener()
        hold = host.pause_for_update()
        self.settle_listener(host, hold)
        self.assertFalse(first.receiver.active)
        self.assertFalse(host._listener.is_alive())
        replacement, second = self.fixture()
        replacement.transport.route = host.transport.route
        with (
            patch.object(worker, "_ChannelRouteTransport", return_value=replacement.transport),
            patch.object(worker, "_ChannelRouteControls", return_value=replacement.controls),
        ):
            host.resume_after_update(hold)
        self.assertTrue(second.receiver.active)
        self.assertTrue(host._listener.is_alive())
        host.handle(second.message)
        host._worker.join(2)
        host._execute_message.assert_called_once_with(second.message)
        self.assertFalse(first.receiver.active)

    def test_busy_pause_preserves_approval_and_cancel_but_refuses_fresh_work(self):
        host, receiver = self.fixture()
        entered, release = threading.Event(), threading.Event()

        def execute(message):
            entered.set()
            self.assertTrue(release.wait(4))

        host._execute_message.side_effect = execute
        host.handle(receiver.message)
        try:
            self.assertTrue(entered.wait(2))
            hold = host.pause_for_update()
            self.assertFalse(host.update_pause_settled(hold))
            for text in ("new task", "/new"):
                host.handle(replace(receiver.message, text=text))
            self.assertEqual(host._notice.call_count, 2)
            host.handle(replace(receiver.message, text="/approve ABCDEFGH"))
            host.controls.receive_decision.assert_called_once()
            cancel = replace(receiver.message, text="/cancel")
            host.handle(cancel)
            self.assertIs(host._pending_cancel, cancel)
            self.assertEqual(host._execute_message.call_count, 1)
            self.assertTrue(receiver.receiver.active)
            host.resume_after_update(hold)
            self.assertTrue(receiver.receiver.active)
        finally:
            release.set()
            host._worker.join(3)

    def test_received_message_is_refused_before_listener_retirement_not_discarded(self):
        host, receiver = self.fixture()
        receiver.receiver.offer(receiver.message)
        hold = host.pause_for_update()
        self.assertFalse(host.update_pause_settled(hold))
        running = threading.Thread(target=host.run)
        running.start()
        self.addCleanup(lambda: (host.request_stop(), running.join(3)))
        self.settle_listener(host, hold)
        host._notice.assert_called_once()
        host._execute_message.assert_not_called()
        self.assertIn("not started", host._notice.call_args.args[1])

    def test_active_control_callback_keeps_hold_busy(self):
        from concurrent.futures import ThreadPoolExecutor

        host, receiver = self.fixture()
        entered, release = threading.Event(), threading.Event()

        def receive(message):
            entered.set()
            self.assertTrue(release.wait(4))

        host.controls.receive_decision.side_effect = receive
        with ThreadPoolExecutor(max_workers=1) as pool:
            handling = pool.submit(host.handle, replace(receiver.message, text="/deny ABCDEFGH"))
            try:
                self.assertTrue(entered.wait(2))
                hold = host.pause_for_update()
                self.assertFalse(host.update_pause_settled(hold))
                self.assertTrue(receiver.receiver.active)
            finally:
                release.set()
            handling.result(timeout=3)
        self.assertTrue(host.update_pause_settled(hold))

    def test_unsettled_canonical_turn_or_unreadable_storage_prevents_retirement(self):
        host, receiver = self.fixture()
        hold = host.pause_for_update()
        host.sessions.get_session.return_value.summary.active_turn_id = "unfinished"
        self.assertFalse(host.update_pause_settled(hold))
        self.assertTrue(receiver.receiver.active)
        host.sessions.get_session.side_effect = OSError("private fixture")
        self.assertFalse(host.update_pause_settled(hold))
        self.assertTrue(receiver.receiver.active)
        host.sessions.get_session.side_effect = None
        host.sessions.get_session.return_value.summary.active_turn_id = None
        self.assertTrue(host.update_pause_settled(hold))

    def test_foreign_stale_and_stopped_holds_cannot_resume(self):
        host, _ = self.fixture()
        hold = host.pause_for_update()
        with self.assertRaises(RemoteChannelUnavailable):
            host.pause_for_update()
        for invalid in (None, object()):
            with self.assertRaises(RemoteChannelUnavailable):
                host.resume_after_update(invalid)
            with self.assertRaises(RemoteChannelUnavailable):
                host.update_pause_settled(invalid)
        host.resume_after_update(hold)
        later = host.pause_for_update()
        with self.assertRaises(RemoteChannelUnavailable):
            host.resume_after_update(hold)
        host.request_stop()
        with self.assertRaises(RemoteChannelUnavailable):
            host.resume_after_update(later)

    def test_resume_rejects_changed_route_without_starting_listener(self):
        from branespace.app.services.governance.remote_channels import worker

        for changed in ("route", "host_generation"):
            with self.subTest(changed=changed):
                host, _ = self.fixture()
                hold = host.pause_for_update()
                self.assertTrue(host.update_pause_settled(hold))
                replacement, second = self.fixture()
                replacement.transport.route = host.transport.route
                if changed == "route":
                    replacement.transport.route = SimpleNamespace(configuration="changed")
                else:
                    replacement.transport.binding = replace(
                        host.transport.binding, host_generation="changed-generation"
                    )
                with (
                    patch.object(
                        worker, "_ChannelRouteTransport", return_value=replacement.transport
                    ),
                    self.assertRaises(RemoteChannelUnavailable),
                ):
                    host.resume_after_update(hold)
                self.assertIsNone(host._listener)
                self.assertFalse(second.receiver.active)
                self.assertTrue(host.update_pause_settled(hold))

    def test_listener_must_actually_return_before_resume(self):
        host, receiver = self.fixture()
        entered, release = threading.Event(), threading.Event()
        host.transport.listen = lambda: (entered.set(), release.wait(4))
        host._start_listener()
        try:
            self.assertTrue(entered.wait(2))
            hold = host.pause_for_update()
            self.assertFalse(host.update_pause_settled(hold))
            self.assertFalse(receiver.receiver.active)
            with self.assertRaises(RemoteChannelUnavailable):
                host.resume_after_update(hold)
        finally:
            release.set()
            host._listener.join(3)
        self.assertTrue(host.update_pause_settled(hold))
