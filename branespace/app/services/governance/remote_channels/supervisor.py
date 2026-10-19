"""One Core generation's bounded channel hosts; no retries or effect recovery."""

from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Event, RLock, Thread

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.channel_transport import CHANNEL_SEND_CAPABILITY
from branespace.kernel.domain.governance.remote_channels import RemoteChannelUnavailable

from .commands import _ChannelRouteTransport
from .queries import _channel_records
from .setup import channel_provider_calls
from .worker import ChannelConversationHost

_MAX_HOSTS = 16


@dataclass(frozen=True, slots=True)
class ChannelHostStatus:
    route_id: str
    state: str
    reason_code: str | None = None


@dataclass(slots=True)
class _Host:
    host: ChannelConversationHost
    thread: Thread | None = None
    stopping: bool = False


class ChannelHostSupervisor:
    def __init__(self, *, home, roots, mounted, storage_provider, lifecycle_admission=None):
        self.home, self.roots, self.mounted = resolve_home(Path(home)), tuple(roots), mounted
        self.storage_provider = storage_provider
        self._admission = lifecycle_admission
        self._lock = RLock()
        self._hosts: dict[str, _Host] = {}
        self._failures: dict[str, str] = {}
        self._started, self._starting, self._stopping = False, False, Event()
        self._update_pause, self._update_resuming = None, False
        self._update_holds = {}

    def start(self):
        """Called once, after the original session owner completes startup recovery."""
        with self._lock:
            if self._stopping.is_set():
                raise RemoteChannelUnavailable("channel_host_stopped")
            if self._started:
                return
            self._started, self._starting = True, True
        try:
            self._start_routes()
        finally:
            with self._lock:
                self._starting = False

    def _start_routes(self):
        before = None
        while True:
            with _channel_records(self.storage_provider) as (authority, _):
                routes = authority.routes(limit=100, before=before)
                if not routes:
                    return
                event = authority.events.get_event(routes[-1].source_event_id)
                if event is None:
                    raise RemoteChannelUnavailable("channel_routes_unavailable")
                before = event.sequence
            for route in routes:
                if route.state == "enabled" and route.configuration.host_policy is not None:
                    self.start_route(route.configuration.route_id, expected_revision=route.revision)

    def start_route(self, route_id, *, expected_revision):
        """Start new work only after local enablement. No old operation is restored."""
        with self._lock:
            if not self._started or self._stopping.is_set():
                raise RemoteChannelUnavailable("channel_host_stopped")
            if self._update_pause is not None:
                raise RemoteChannelUnavailable("channel_update_pending")
            with _channel_records(self.storage_provider) as (authority, _):
                route = authority.require_active(route_id, expected_revision)
            policy = route.configuration.host_policy
            if policy is None:
                return ChannelHostStatus(route_id, "needs_setup", "channel_host_policy_required")
            previous = self._hosts.get(route_id)
            if previous is not None:
                if previous.thread is not None and previous.thread.is_alive():
                    if (
                        previous.host.transport.route.revision != expected_revision
                        or previous.stopping
                    ):
                        raise RemoteChannelUnavailable("channel_host_still_stopping")
                    return self.status(route_id)
                # Cleanup must be confirmed before another host borrows this route.
                previous.host.close()
                del self._hosts[route_id]
            active = sum(
                item.thread is not None and item.thread.is_alive() for item in self._hosts.values()
            )
            if active >= _MAX_HOSTS:
                self._fail(route_id, expected_revision, "channel_host_capacity")
                return self.status(route_id)
            transport = None
            try:
                calls = channel_provider_calls(
                    home=self.home,
                    roots=self.roots,
                    mounted=self.mounted,
                    plugin_id=route.configuration.plugin_id,
                )
                calls.require_current(CHANNEL_SEND_CAPABILITY)
                self._require_profile_current(route)
                transport = _ChannelRouteTransport(calls, route_id)
                if transport.route.revision != expected_revision:
                    raise RemoteChannelUnavailable("channel_route_changed")
                host = ChannelConversationHost(
                    transport,
                    computer_predicates=policy.computer_predicates,
                    computer_allowance=policy.computer_allowance,
                    lifetime_seconds=policy.lifetime_seconds,
                    lifecycle_admission=self._admission,
                )
                entry = _Host(host)
                entry.thread = Thread(
                    target=self._run,
                    args=(route_id, entry),
                    name="branespace-channel-host",
                    daemon=True,
                )
                self._hosts[route_id] = entry
                self._failures.pop(route_id, None)
                entry.thread.start()
            except Exception:
                if transport is not None:
                    transport.close()
                self._fail(route_id, expected_revision, "channel_host_unavailable")
            return self.status(route_id)

    def _require_profile_current(self, route):
        """Read current saved configuration/resource only; never prepare or grant a Run."""
        from branespace.app.services.agents.tools.preparation.profile import (
            warm_function_tool_profile_configuration,
        )
        from branespace.app.services.computer_executions.direct.queries import (
            durable_quarantined_computer_resource_lock_ids,
        )
        from branespace.app.services.governance.computer_delegation_policy import (
            inspect_computer_delegation_policy,
        )

        config, catalog = route.configuration, self.mounted.computer_resources
        policy = config.host_policy
        inspect_computer_delegation_policy(
            storage_provider=self.storage_provider
        ).policy.require_permits(
            computer_allowance=policy.computer_allowance,
            delegation_lifetime_seconds=policy.lifetime_seconds,
        )
        with self.mounted.open_operation_scope() as scope:
            prepared = warm_function_tool_profile_configuration(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                preset_id=config.profile_id,
                expected_revision=config.profile_revision,
            )
            prepared.lease.require_configuration(prepared)
            values = prepared.metadata.materialize()
            record, expected_resource = values[0], values[3]
            quarantine = durable_quarantined_computer_resource_lock_ids(
                home=self.home, storage_provider=self.storage_provider
            )
            resource = catalog.resolve_current_resource_reference_for_selection(
                selection_id=record.document.computer_selection_id,
                durable_quarantined_physical_resource_lock_ids=quarantine,
            )
            records = tuple(
                item
                for item in catalog.inspection_records(
                    durable_quarantined_physical_resource_lock_ids=quarantine,
                )
                if item.descriptor.resource_reference == resource and item.execution_ready
            )
            if resource != expected_resource or len(records) != 1:
                raise RemoteChannelUnavailable("channel_profile_computer_changed")
            for predicate in policy.computer_predicates:
                if predicate["predicate_kind"] == "advertised_shell" and not any(
                    all(
                        getattr(shell, key) == predicate[key]
                        for key in (
                            "shell_profile_id",
                            "executable",
                            "executable_revision",
                            "dialect_id",
                        )
                    )
                    for shell in records[0].descriptor.shell_profiles
                ):
                    raise RemoteChannelUnavailable("channel_profile_shell_changed")
            scope.ensure_active()
            prepared.lease.require_configuration(prepared)

    def _run(self, route_id, entry):
        try:
            entry.host.run(stop=self._stopping)
        except Exception:
            pass  # Publish only the bounded host failure below, never provider error text.
        finally:
            with self._lock:
                if not entry.stopping and not self._stopping.is_set():
                    self._fail(
                        route_id, entry.host.transport.route.revision, "channel_listener_stopped"
                    )

    def _fail(self, route_id, revision, reason):
        self._failures[route_id] = reason
        with (
            _channel_records(self.storage_provider, readonly=False) as (authority, transactions),
            transactions.transaction() as scope,
        ):
            authority.pause_failed_route(route_id, expected_revision=revision, scope=scope)

    def status(self, route_id):
        with self._lock:
            entry = self._hosts.get(route_id)
            if entry is not None and entry.thread is not None and entry.thread.is_alive():
                return ChannelHostStatus(route_id, "stopping" if entry.stopping else "listening")
            if route_id in self._failures:
                return ChannelHostStatus(route_id, "needs_attention", self._failures[route_id])
            with _channel_records(self.storage_provider) as (authority, _):
                route = authority.route(route_id)
            if route.configuration.host_policy is None and route.state != "revoked":
                return ChannelHostStatus(route_id, "needs_setup", "channel_host_policy_required")
            return ChannelHostStatus(route_id, "stopped")

    def stop_route(self, route_id):
        """Local pause/revoke must commit before stopping its process-owned listener."""
        with _channel_records(self.storage_provider) as (authority, _):
            if authority.route(route_id).state == "enabled":
                raise RemoteChannelUnavailable("channel_pause_required")
        with self._lock:
            entry = self._hosts.get(route_id)
            if entry is None:
                return self.status(route_id)
            entry.stopping = True
            entry.host.request_stop()
        self._settle(entry)
        return self.status(route_id)

    def pause_for_update(self):
        """Fence route starts and retain every original host's reversible hold."""
        with self._lock:
            if (
                not self._started
                or self._starting
                or self._stopping.is_set()
                or self._update_pause is not None
            ):
                raise RemoteChannelUnavailable("channel_update_pause_unavailable")
            self._update_pause = hold = object()
            self._update_resuming = False
            for route_id, entry in self._hosts.items():
                self._update_holds[route_id] = None
                if not entry.host._closed:
                    # Retain the fence; unconfirmed intake cannot settle.
                    with suppress(Exception):
                        self._update_holds[route_id] = entry.host.pause_for_update()
            return hold

    def update_pause_settled(self, hold):
        with self._lock:
            self._require_update_pause(hold)
            if self._update_resuming:
                return False
            settled = True
            for route_id, child_hold in self._update_holds.items():
                entry = self._hosts[route_id]
                if entry.host._closed:
                    settled &= entry.thread is None or not entry.thread.is_alive()
                    continue
                try:
                    settled &= child_hold is not None and entry.host.update_pause_settled(
                        child_hold
                    )
                except Exception:
                    settled = False
            return settled

    def resume_after_update(self, hold):
        """Release successful holds once; never recreate a failed/stopped host."""
        with self._lock:
            self._require_update_pause(hold)
            self._update_resuming = True
            incomplete = False
            for route_id, child_hold in tuple(self._update_holds.items()):
                entry = self._hosts[route_id]
                try:
                    if (
                        child_hold is not None
                        and not entry.stopping
                        and not entry.host._closed
                        and not entry.host._stop.is_set()
                    ):
                        entry.host.resume_after_update(child_hold)
                except Exception:
                    incomplete = True
                else:
                    del self._update_holds[route_id]
            if incomplete:
                raise RemoteChannelUnavailable("channel_update_resume_unconfirmed")
            self._update_pause, self._update_resuming = None, False

    def _require_update_pause(self, hold):
        if self._stopping.is_set() or hold is None or hold is not self._update_pause:
            raise RemoteChannelUnavailable("channel_update_pause_unavailable")

    def begin_shutdown(self):
        """Withdraw every listener before other server lifecycle lanes settle."""
        self._stopping.set()
        with self._lock:
            for entry in self._hosts.values():
                entry.stopping = True
                entry.host.request_stop()

    def stop(self):
        """Fence all intake first; incomplete cleanup prevents runtime teardown."""
        self.begin_shutdown()
        with self._lock:
            entries = tuple(self._hosts.values())
        incomplete = False
        for entry in entries:
            try:
                self._settle(entry)
            except Exception:
                incomplete = True
        if incomplete:
            raise RemoteChannelUnavailable("channel_shutdown_unconfirmed")

    @staticmethod
    def _settle(entry):
        if entry.thread is not None and entry.thread.ident is not None:
            entry.thread.join(timeout=12)
            if entry.thread.is_alive():
                raise RemoteChannelUnavailable("channel_shutdown_unconfirmed")
        entry.host.close()
