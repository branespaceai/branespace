"""Foreground channel host: one bounded listener and one original Run at a time."""

from contextlib import ExitStack, nullcontext, suppress
from threading import Event, Lock, RLock, Thread
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    function_tool_initial_preparation_transition,
    prepare_function_tool_remote_initial_run,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_remote_turn,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_remote_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_remote_turn,
    fail_unpublished_function_tool_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_remote_roles,
)
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.governance.remote_channels import (
    RemoteChannelUnavailable,
    parse_remote_input,
)

from .commands import _ChannelRouteTransport
from .control import cancel_channel_turn, new_channel_session, record_channel_notice
from .presenter import _ChannelRouteControls
from .readiness import (
    ChannelCatalogPreflightUnavailable,
    preflight_failure_message,
    refresh_channel_catalogs,
)
from .run import _RemoteTurnAuthority


class ChannelConversationHost:
    def __init__(
        self,
        transport,
        *,
        computer_predicates,
        computer_allowance,
        lifetime_seconds,
        lifecycle_admission=None,
    ):
        if type(transport) is not _ChannelRouteTransport:
            raise RemoteChannelUnavailable("channel_host_unavailable")
        # An exact local policy selection; no incoming text chooses these values.
        predicates = tuple(dict(p) for p in computer_predicates)
        if not 1 <= len(predicates) <= 16 or any(
            p.get("approval_requirement") != "per_operation" for p in predicates
        ):
            raise RemoteChannelUnavailable("channel_policy_unavailable")
        if any(
            type(v) is not int or not 1 <= v <= 86_400
            for v in (computer_allowance, lifetime_seconds)
        ):
            raise RemoteChannelUnavailable("channel_policy_unavailable")
        self.transport, self.predicates = transport, predicates
        self.allowance, self.lifetime = computer_allowance, lifetime_seconds
        self.controls = _ChannelRouteControls(transport)
        self.sessions = AgentSessionService(
            app_home=transport.calls.home,
            plugin_source_roots=transport.calls.roots,
            storage_provider=transport.calls._storage_provider,
        )
        self._lock, self._stop = RLock(), Event()
        self._close_lock, self._closed = Lock(), False
        self._update_pause, self._update_quiesced = None, False
        self._dispatches, self._receiving = 0, False
        self._lifecycle_admission = lifecycle_admission
        self._worker = self._listener = self._remote = self._claimed = self._live = None
        self._pending_cancel = None
        self._gates = ComputerExecutionProcessGates()
        self._generation = str(uuid4())
        self.last_terminal = None

    def run(self, *, stop=None):
        """Listen only for fresh messages. A failed listener is never restarted."""
        self._start_listener()
        try:
            while not self._stop.is_set() and (stop is None or not stop.is_set()):
                if self._drive_update_pause():
                    self._stop.wait(0.05)
                    continue
                with self._lock:
                    if self._update_quiesced:
                        continue
                    self._receiving = True
                try:
                    message = self.transport.receiver.take(timeout=0.25)
                    if message is not None:
                        try:
                            self.handle(message)
                        except RemoteChannelUnavailable:
                            if not self.transport.receiver.active:
                                raise
                finally:
                    with self._lock:
                        self._receiving = False
        finally:
            self.close()

    def _start_listener(self):
        with self._lock:
            if self._stop.is_set() or self._update_quiesced:
                return

            def listen():
                # Native error text is never forwarded or logged.
                with suppress(Exception):
                    self.transport.listen()

            self._listener = Thread(target=listen, name="channel-listener", daemon=True)
            self._listener.start()

    def pause_for_update(self):
        """Fence fresh tasks while retaining controls for the original owner."""
        with self._lock:
            if self._stop.is_set() or self._closed or self._update_pause is not None:
                raise RemoteChannelUnavailable("channel_update_pause_unavailable")
            self._update_pause = hold = object()
            return hold

    def update_pause_settled(self, hold):
        with self._lock:
            self._require_update_pause(hold)
            return (
                self._drive_update_pause()
                and (self._listener is None or not self._listener.is_alive())
                and not self._gates.has_active_work()
            )

    def _drive_update_pause(self):
        with self._lock:
            if self._update_pause is None or self._stop.is_set():
                return False
            if self._update_quiesced:
                return True
            if (
                self._dispatches
                or self._receiving
                or (self._worker is not None and self._worker.is_alive())
            ):
                return False
            try:
                if self._gates.has_active_work():
                    return False
                summary = self.sessions.get_session(
                    session_id=self.transport.binding.session_id, limit=1
                ).summary
                if summary.active_turn_id is not None or not self.transport.close_if_drained():
                    return False
                self.controls.close()
                self._update_quiesced = True
                return True
            except Exception:
                return False  # Unreadable/unconfirmed custody remains busy.

    def resume_after_update(self, hold):
        with self._lock:
            self._require_update_pause(hold)
            if self._update_quiesced:
                if self._listener is not None and self._listener.is_alive():
                    raise RemoteChannelUnavailable("channel_listener_stop_unconfirmed")
                # Only a deliberately retired listener may be reopened. Preserve
                # the exact route and new callback scope; never revive a failed one.
                previous = self.transport
                replacement = _ChannelRouteTransport(
                    previous.calls, previous.route.configuration.route_id
                )
                if replacement.route != previous.route or replacement.binding != previous.binding:
                    replacement.close()
                    raise RemoteChannelUnavailable("channel_route_changed")
                try:
                    controls = _ChannelRouteControls(replacement)
                except BaseException:
                    replacement.close()
                    raise
                self.transport, self.controls = replacement, controls
                self._update_quiesced = False
                try:
                    self._start_listener()
                except BaseException:
                    self.request_stop()
                    raise
            self._update_pause = None

    def _require_update_pause(self, hold):
        if self._stop.is_set() or self._closed or hold is None or hold is not self._update_pause:
            raise RemoteChannelUnavailable("channel_update_pause_unavailable")

    def handle(self, message):
        """Dispatcher remains available while the Run owner waits for phone consent."""
        try:
            control = parse_remote_input(message.text)
        except ValueError:
            return  # A malformed command cannot stop listening or become model input.
        with self._lock:
            if self._stop.is_set() or self._update_quiesced:
                raise RemoteChannelUnavailable("channel_host_stopped")
            self._dispatches += 1
            paused = self._update_pause is not None
        try:
            if paused and control.kind in ("message", "new"):
                self._notice(
                    message,
                    "Branespace is preparing an update. This request was not started. "
                    "Please send a new message after it reconnects.",
                    rejection="unavailable",
                )
                return
            self._handle(message, control)
        finally:
            with self._lock:
                self._dispatches -= 1

    def _handle(self, message, control):
        if control.kind in ("approve", "deny"):
            # Stale or unsolicited approvals never enter model context.
            with suppress(RemoteChannelUnavailable):
                self.controls.receive_decision(message)
            return
        with self._lock:
            busy = self._worker is not None and self._worker.is_alive()
            claimed, live = self._claimed, self._live
        if control.kind == "message":
            if busy:
                self._notice(
                    message,
                    "A task is running. Use /status or /cancel, then send your next message.",
                    rejection="busy",
                )
                return
            with self._lock:
                self._claimed = self._remote = self._live = self._pending_cancel = None
                self._worker = Thread(
                    target=self._run_message, args=(message,), name="channel-agent-run", daemon=True
                )
                self._worker.start()
            return
        if control.kind == "cancel" and busy:
            with self._lock:
                claimed, live = self._claimed, self._live
                if claimed is None:
                    self._pending_cancel = message
                    return
            try:
                result = cancel_channel_turn(self.transport, message, turn_id=claimed.turn_id)
                with self._lock:
                    remote = self._remote
                if remote is not None:
                    remote.notify_cancellation()
                if not result.duplicate and live is not None:
                    live.cancel(reason_code="operator_cancelled")
                self._notice(
                    message,
                    "Cancellation requested. An action already sent may still finish.",
                    recorded=True,
                )
            except Exception:
                self._notice(
                    message,
                    "Cancellation could not be confirmed. Check the conversation on your Mac.",
                )
            return
        if control.kind == "new" and not busy:
            try:
                new_channel_session(self.transport, message)
            except Exception:
                self._notice(
                    message,
                    "A new conversation could not be started. Finish the current task or check your Mac.",
                )
                return
            self._replace_transport()
            self.transport.send(
                source_event_id=self.transport.route.source_event_id,
                purpose="status",
                text="[Branespace] New conversation ready. Send your next message.",
            )
            return
        if control.kind == "status":
            if not busy and self._update_pause is not None:
                status = "Branespace is preparing an update. New tasks are paused."
            elif busy:
                try:
                    pending = self.controls.approvals.pending_action()
                except RemoteChannelUnavailable:
                    pending = None
                status = (
                    "Waiting for your approval." if pending is not None else "Your task is running."
                )
            else:
                summary = self.sessions.get_session(
                    session_id=self.transport.binding.session_id, limit=1
                ).summary
                status = (
                    "This conversation has an unfinished task. Check its status on your Mac."
                    if summary.active_turn_id is not None
                    else "Ready for your next message."
                )
            self._notice(message, status)
            return
        self._notice(message, "Finish the current task first." if busy else "No task is running.")

    def _notice(self, message, text, *, rejection=None, recorded=False):
        event, fresh = record_channel_notice(self.transport, message, rejection=rejection)
        if fresh or recorded:
            self.transport.send(
                source_event_id=event.id, purpose="status", text="[Branespace] " + text
            )

    def _replace_transport(self):
        previous = self.transport
        previous.close()
        self.controls.close()
        if self._listener is not None:
            self._listener.join(timeout=5)
            if self._listener.is_alive():
                raise RemoteChannelUnavailable("channel_listener_stop_unconfirmed")
        if self._stop.is_set():
            raise RemoteChannelUnavailable("channel_host_stopped")
        self.transport = _ChannelRouteTransport(previous.calls, previous.binding.route_id)
        self.controls = _ChannelRouteControls(self.transport)
        self._start_listener()

    def _run_message(self, message):
        # Fence the pre-persistence window against plugin mutation as well as
        # retaining the existing durable turn fence once admission succeeds.
        activity = (
            nullcontext()
            if self._lifecycle_admission is None
            else self._lifecycle_admission.agent_activity()
        )
        with suppress(Exception), activity:
            if not self._stop.is_set():
                self._execute_message(message)

    def _execute_message(self, message):
        claimed = owner = None
        try:
            with ExitStack() as resources:
                calls, config = self.transport.calls, self.transport.route.configuration
                admission = self.transport.turn_admission(message)
                authority = RemoteCatalogAuthority(
                    storage_provider=runtime_storage_provider(calls.home, calls.runtime),
                    home=calls.home,
                    plugin_source_roots=calls.roots,
                    mounted_runtime=calls.mounted,
                )
                resources.callback(authority.close)
                catalog = RemoteCatalogDiscovery(
                    authority=authority, vault=default_secret_vault_registry()
                )
                resources.callback(catalog.close)
                if not refresh_channel_catalogs(
                    catalog, admission, require_active=self._require_preflight_active
                ):
                    return
                selectors = dict(
                    home=calls.home,
                    plugin_source_roots=calls.roots,
                    mounted_runtime=calls.mounted,
                    preset_id=config.profile_id,
                    expected_revision=config.profile_revision,
                    remote_catalog=catalog,
                )
                profile = prepare_function_tool_profile(**selectors)
                self._require_preflight_active()
                _, claimed = submit_function_tool_remote_turn(
                    service=self.sessions,
                    profile=profile,
                    admission=admission,
                    generation_id=self._generation,
                )
                if claimed is None:
                    return  # Durable duplicate: never replay a Run or an outbound attempt.
                with self._lock:
                    self._claimed = claimed
                    pending = self._pending_cancel
                if pending is not None:
                    cancel_channel_turn(self.transport, pending, turn_id=claimed.turn_id)
                    raise RemoteChannelUnavailable("channel_turn_cancelled_before_start")
                remote = _RemoteTurnAuthority(
                    admission, claimed, self.controls, lifetime_seconds=self.lifetime
                )
                resources.callback(remote.close)
                with self._lock:
                    self._remote = remote
                roles = resources.enter_context(
                    prepare_function_tool_remote_roles(
                        **selectors,
                        remote=remote,
                        predicate_count=len(self.predicates),
                        computer_allowance=self.allowance,
                        delegation_lifetime_seconds=self.lifetime,
                    )
                )
                prepared = prepare_function_tool_remote_turn(
                    roles=roles, claimed=claimed, computer_predicates=list(self.predicates)
                )
                if prepared.memory_owner is not None:
                    resources.callback(prepared.memory_owner.revoke)
                if roles._observations is not None:
                    roles._observations.close()
                with function_tool_initial_preparation_transition(prepared):
                    owner = prepare_function_tool_remote_initial_run(prepared)
                    resources.callback(owner.close)
                    initialized = owner.consume_remote_without_effect_delegation()
                if initialized.state.value == "initialized":
                    resources.callback(initialized.custody.close)
                    terminal = execute_function_tool_remote_turn(
                        initialized.custody,
                        computer_process_gates=self._gates,
                        live_control_ready=self._control_ready,
                    )
                else:
                    terminal = fail_unpublished_function_tool_turn(
                        self.sessions, claimed, unknown=initialized.state.value == "outcome_unknown"
                    )
                self._publish(terminal)
        except Exception as error:
            if claimed is not None:
                try:
                    terminal = fail_unpublished_function_tool_turn(
                        self.sessions,
                        claimed,
                        unknown=owner is not None and owner._consumption_attempted,
                    )
                    self._publish(terminal)
                except Exception:
                    pass  # Durable Run/delivery uncertainty remains local; no retries.
            else:
                with suppress(Exception):
                    self._notice(
                        message,
                        preflight_failure_message(error),
                        rejection="unavailable",
                    )

    def _require_preflight_active(self):
        with self._lock:
            if self._stop.is_set() or self._pending_cancel is not None:
                raise ChannelCatalogPreflightUnavailable("cancelled")

    def _control_ready(self, control):
        with self._lock:
            self._live = control

    def _publish(self, terminal):
        # Read only the original conversation owner's canonical output.
        self.last_terminal = terminal
        if terminal.conversation_id != self.transport.binding.session_id:
            raise RemoteChannelUnavailable("channel_reply_unavailable")
        view = self.sessions.get_turn(session_id=terminal.conversation_id, turn_id=terminal.turn_id)
        if (view.revision, view.latest_event_sequence, view.state) != (
            terminal.revision,
            terminal.latest_event_sequence,
            terminal.state,
        ):
            raise RemoteChannelUnavailable("channel_reply_unavailable")
        if terminal.state.value != "completed":
            text = {
                "cancelled": "Task cancelled. An action already sent may have finished.",
                "failed": "The task failed. Check the conversation on your Mac for details.",
                "outcome_unknown": "The task outcome is uncertain. Check your Mac before retrying.",
            }[terminal.state.value]
            self.transport.send(
                source_event_id=terminal.latest_event_id,
                purpose="status",
                text="[Branespace] " + text,
            )
            return
        text = "\n\n".join(view.output_text_blocks) or "Task completed."
        if view.output_artifacts:
            text += "\n\nFiles are available in this conversation on your Mac."
        chunks = tuple(text[i : i + 3500] for i in range(0, len(text), 3500))
        if len(chunks) > 64:
            self.transport.send(
                source_event_id=terminal.latest_event_id,
                purpose="status",
                text="[Branespace] The reply is too long for this channel. Read it on your Mac.",
            )
            return
        for index, chunk in enumerate(chunks):
            prefix = (
                "[Branespace] " if len(chunks) == 1 else f"[Branespace] {index + 1}/{len(chunks)}\n"
            )
            receipt = self.transport.send(
                source_event_id=terminal.latest_event_id,
                purpose="answer",
                text=prefix + chunk,
                chunk=index,
            )
            if receipt.state != "accepted":
                break

    def request_stop(self):
        """Withdraw intake and pending decisions before waiting for effect settlement."""
        self._stop.set()
        self.transport.close()
        self.controls.close()
        self._gates.begin_shutdown()

    def close(self):
        self.request_stop()
        with self._close_lock:
            if self._closed:
                return
            for thread in (self._listener, self._worker):
                if thread is not None and thread.ident is not None:
                    thread.join(timeout=5)
            result = self._gates.finish_shutdown(timeout_seconds=1)
            if (
                type(result) is not ComputerExecutionProcessGateShutdownResult
                or result.state is not ComputerExecutionProcessGateShutdownState.COMPLETE
                or result.active_http_leases != 0
                or result.active_physical_leases != 0
                or any(t is not None and t.is_alive() for t in (self._listener, self._worker))
            ):
                raise RemoteChannelUnavailable("channel_shutdown_unconfirmed")
            self._closed = True
