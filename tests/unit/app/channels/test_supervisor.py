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
