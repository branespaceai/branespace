"""Core-owned process coordination for one exact production Web Shell launch."""

from __future__ import annotations

import errno
import os
import socket
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack, suppress
from dataclasses import replace
from functools import partial
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.custody.adoption import NativeRuntimeCustody, adopt_native_runtime
from branespace.app.runtime.custody.application import ApplicationCustodyError
from branespace.app.runtime.custody.handoff import (
    WINDOWS_LISTENER_SCHEMA,
    WINDOWS_RETIREMENT_SCHEMA,
    WindowsUpdateHandoff,
    prepare_update_handoff,
)
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.web_shell.control import (
    RuntimeControlListener,
    WebShellControlError,
    WebShellControlRequest,
    WebShellControlResult,
    WebShellCoreControlRequest,
    WebShellCoreControlResult,
    WebShellUpdateRequest,
    WebShellUpdateResult,
    bind_installed_runtime_control,
    decode_control_request,
    receive_control_payload,
    send_control_payload,
)
from branespace.app.runtime.web_shell.protocol import (
    CORE_RECORD_PREPARATION_EXIT_CODE,
    TrustedWebShellLaunch,
    WebShellProtocolError,
    receive_core_ready_v2_frame,
    receive_record_preparation,
    receive_shell_ready_frame,
)
from branespace.app.runtime.web_shell.release_custody import (
    MaterializedWebShell,
    VerifiedWebShellRelease,
    WebShellReleaseError,
    create_runtime_parent,
    materialize_verified_web_shell,
    verify_web_shell_release,
)
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    InstalledRuntimeMetadataError,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
    replace_installed_runtime_metadata,
)
from branespace.bootstrap.storage.runtime import personal_storage_runtime
from branespace.kernel.domain.domain_records.storage import RecordSchemaPreparationStopped
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .core_child import (
    _CORE_OPERATOR_RESTART_EXIT_CODE,
    _CORE_RUNTIME_ROLLOVER_EXIT_CODE,
    _core_child_main,
)
from .installed_endpoints import (
    WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
    _acquire_installed_runtime_lock,
    _probe_shell,
    _reserve_different_loopback_listener,
    _reserve_loopback_listener,
    wait_for_web_shell_runtime_exit,
)
from .processes import (
    CORE_SHUTDOWN_SECONDS,
    WEB_SHELL_PROCESS_POLL_SECONDS,
    WEB_SHELL_SHUTDOWN_SECONDS,
    PreparedUpdateShutdown,
    WebShellLaunchError,
    WebShellLaunchSpec,
    WebShellOriginInUseError,
    WebShellRuntimeAlreadyActiveError,
    _Child,
    _shutdown_children,
    _spawn_core,
    _spawn_shell,
    complete_record_preparation,
    pending_record_preparation,
)

__all__ = [
    "CORE_SHUTDOWN_SECONDS",
    "WEB_SHELL_CHILD_RESTART_LIMIT",
    "WEB_SHELL_CHILD_RESTART_WINDOW_SECONDS",
    "WEB_SHELL_SHUTDOWN_SECONDS",
    "WebShellLaunchError",
    "WebShellLaunchSpec",
    "WebShellOriginInUseError",
    "WebShellRuntimeAlreadyActiveError",
    "WebShellSession",
    "launch_web_shell",
    "start_web_shell",
    "wait_for_web_shell_runtime_exit",
]

# Installed Open waits for a new Core to import and compose its full server before READY.
_INSTALLED_CORE_INITIAL_READY_TIMEOUT_SECONDS = 60.0
WEB_SHELL_CHILD_RESTART_LIMIT = 3
WEB_SHELL_CHILD_RESTART_WINDOW_SECONDS = 60.0


def _start_shell_proxy(
    children, *, release, materialized, listener, core_origin, shell_origin, listener_already_active
):
    shell, ready = _spawn_shell(
        release=release,
        materialized=materialized,
        listener=listener,
        core_origin=core_origin,
        listener_already_active=listener_already_active,
    )
    children.append(shell)
    receive_shell_ready_frame(
        ready,
        expected_shell_origin=shell_origin,
        timeout_seconds=WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
    )
    return shell


class WebShellSession:
    """Context-managed custody of one started Core/Shell process pair."""

    __slots__ = (
        "_children",
        "_closed",
        "_control_listener",
        "_control_thread",
        "_core_listener",
        "_installation_id",
        "_lifecycle_lock",
        "_lock",
        "_materialized",
        "_native_handoff",
        "_native_storage_custody",
        "_runtime_lock",
        "_runtime_parent",
        "_restart_history",
        "_release",
        "_shell_listener",
        "_shell_origin",
        "_spec",
        "_supervisor_lifetime_id",
        "_shutdown_requested",
        "_storage_runtime_gate",
        "_update_shutdown",
    )

    def __init__(
        self,
        *,
        children: list[_Child],
        materialized: MaterializedWebShell,
        runtime_parent: Path,
        core_listener: socket.socket,
        shell_listener: socket.socket,
        runtime_lock: ExitStack,
        control_listener: RuntimeControlListener,
        shell_origin: str,
        spec: WebShellLaunchSpec,
        release: VerifiedWebShellRelease,
        installation_id: str,
        supervisor_lifetime_id: str,
        storage_runtime_gate: AbstractContextManager[object],
        native_storage_custody=None,
    ) -> None:
        self._children = children
        self._update_shutdown = None
        self._materialized = materialized
        self._runtime_parent = runtime_parent
        self._core_listener = core_listener
        self._shell_listener = shell_listener
        self._runtime_lock = runtime_lock
        self._control_listener = control_listener
        self._shell_origin = shell_origin
        self._spec = spec
        self._release = release
        self._installation_id = installation_id
        self._supervisor_lifetime_id = supervisor_lifetime_id
        self._storage_runtime_gate = storage_runtime_gate
        self._native_storage_custody = native_storage_custody
        self._native_handoff = prepare_update_handoff(
            directory=runtime_parent,
            application=spec.compatibility_record_path.parent.parent,
            runtime_gate=runtime_lock,
            storage_gate=native_storage_custody,
            listeners=(control_listener.socket, core_listener, shell_listener),
        )
        self._restart_history: deque[float] = deque()
        self._shutdown_requested = threading.Event()
        self._closed = False
        self._lifecycle_lock = threading.Lock()
        self._lock = threading.Lock()
        self._control_thread = threading.Thread(
            target=self._serve_control,
            name="web-shell-runtime-control",
            daemon=True,
        )
        try:
            self._control_thread.start()
        except BaseException:
            if self._native_handoff is not None:
                with suppress(OSError):
                    self._native_handoff.close()
            raise

    def __repr__(self) -> str:
        return "WebShellSession(processes=<private>, trusted_launch=<not retained>)"

    def __enter__(self) -> WebShellSession:
        return self

    def __exit__(self, *_args: object) -> None:
        self.stop()

    def wait(self) -> int:
        try:
            while not self._shutdown_requested.is_set():
                with self._lock:
                    if self._closed:
                        raise WebShellLaunchError("Web Shell session is already closed.")
                    children = list(self._children)
                    update = self._update_shutdown
                if update is not None:
                    result = update.result()
                    if self._native_handoff is not None:
                        with self._lifecycle_lock:
                            if self._native_handoff.perform(result) is True:
                                return 0
                    self._shutdown_requested.wait(WEB_SHELL_PROCESS_POLL_SECONDS)
                    continue
                for child in children:
                    status = child.process.poll()
                    if status is not None:
                        if child.role == "Core" and status == CORE_RECORD_PREPARATION_EXIT_CODE:
                            if self._finish_record_preparation(child):
                                break
                            return 0 if self._shutdown_requested.is_set() else 1
                        planned_rollover = child.role == "Core" and status in {
                            _CORE_RUNTIME_ROLLOVER_EXIT_CODE,
                            _CORE_OPERATOR_RESTART_EXIT_CODE,
                        }
                        if planned_rollover and status == _CORE_OPERATOR_RESTART_EXIT_CODE:
                            # The Core has already completed graceful settlement. The
                            # replacement path also settles the old Shell before spawn.
                            self._supervisor_lifetime_id = str(uuid4())
                        restarted = (
                            self._restart_children_until_ready(
                                exempt_first_attempt_from_budget=True,
                            )
                            if planned_rollover
                            else self._restart_children_until_ready()
                        )
                        if restarted or self._update_shutdown is not None:
                            break
                        return 0 if self._shutdown_requested.is_set() else 1
                else:
                    self._shutdown_requested.wait(WEB_SHELL_PROCESS_POLL_SECONDS)
                    continue
            return 0
        except KeyboardInterrupt:
            return 0

    def _finish_record_preparation(self, child) -> bool:
        """One native attempt; failures never enter the crash-restart loop."""
        with self._lifecycle_lock:
            try:
                with self._lock:
                    if self._closed or self._shutdown_requested.is_set():
                        return False
                    if self._update_shutdown is not None or child not in self._children:
                        return False
                    children = list(self._children)
                intent = receive_record_preparation(child)
                _shutdown_children(children)
                if any(item.process.poll() is None for item in children):
                    return False
                with self._lock:
                    self._children = []
                if self._shutdown_requested.is_set():
                    return False
                # Only this newly verified static proxy runs during maintenance.
                # The listener behind it accepts just the scoped monitor requests.
                proxy = _start_shell_proxy(
                    self._children,
                    release=self._release,
                    materialized=self._materialized,
                    listener=self._shell_listener,
                    shell_origin=self._shell_origin,
                    core_origin=f"http://127.0.0.1:{self._core_listener.getsockname()[1]}",
                    listener_already_active=True,
                )
                complete_record_preparation(
                    home=self._spec.app_home,
                    plugin_source_roots=self._spec.plugin_source_roots,
                    intent=intent,
                    storage_custody=self._native_storage_custody,
                    listener=self._core_listener,
                    shell_origin=self._shell_origin,
                    is_alive=lambda: (
                        not self._shutdown_requested.is_set() and proxy.process.poll() is None
                    ),
                )
                return self._restart_children_with_custody(consume_restart_budget=False)
            except Exception:
                return False

    def _restart_children_until_ready(
        self,
        *,
        exempt_first_attempt_from_budget: bool = False,
    ) -> bool:
        restart_budget_plan = (False,) if exempt_first_attempt_from_budget else ()
        restart_budget_plan += (True,) * WEB_SHELL_CHILD_RESTART_LIMIT
        for consume_budget in restart_budget_plan:
            if self._shutdown_requested.is_set():
                return False
            with self._lock:
                if self._closed:
                    return False
            try:
                restarted = self._restart_children(consume_restart_budget=consume_budget)
            except WebShellLaunchError:
                return False
            if restarted:
                return True
            if self._restart_limit_reached():
                return False
        return False

    def _restart_limit_reached(self) -> bool:
        now = time.monotonic()
        floor = now - WEB_SHELL_CHILD_RESTART_WINDOW_SECONDS
        while self._restart_history and self._restart_history[0] <= floor:
            self._restart_history.popleft()
        return len(self._restart_history) >= WEB_SHELL_CHILD_RESTART_LIMIT

    def _restart_children(self, *, consume_restart_budget: bool = True) -> bool:
        with self._lifecycle_lock:
            return self._restart_children_with_custody(
                consume_restart_budget=consume_restart_budget,
            )

    def _restart_children_with_custody(
        self,
        *,
        consume_restart_budget: bool,
    ) -> bool:
        def settle_or_preserve(children: list[_Child]) -> None:
            try:
                _shutdown_children(children)
            except Exception:
                with self._lock:
                    self._children = children
                raise WebShellLaunchError("Web Shell child cleanup is incomplete.") from None
            except BaseException:
                with self._lock:
                    self._children = children
                raise

        if self._update_shutdown is not None:
            return False
        if consume_restart_budget:
            if self._restart_limit_reached():
                return False
            self._restart_history.append(time.monotonic())
        with self._lock:
            if self._closed or self._shutdown_requested.is_set():
                return False
            old_children = self._children
            self._children = []
        settle_or_preserve(old_children)
        if self._shutdown_requested.is_set():
            return False

        new_children: list[_Child] = []
        try:
            core_port = self._core_listener.getsockname()[1]
            shell_port = self._shell_listener.getsockname()[1]
            core, core_ready_read = _spawn_core(
                spec=self._spec,
                listener=self._core_listener,
                shell_port=shell_port,
                installation_id=self._installation_id,
                supervisor_lifetime_id=self._supervisor_lifetime_id,
                issue_initial_pairing=False,
                listener_already_active=True,
            )
            new_children.append(core)
            if self._shutdown_requested.is_set():
                raise WebShellLaunchError("Web Shell restart was cancelled.")
            ready = receive_core_ready_v2_frame(
                core_ready_read,
                shell_origin=self._shell_origin,
                timeout_seconds=WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
            )
            if (
                ready.core_origin != f"http://127.0.0.1:{core_port}"
                or ready.initial_trusted_launch is not None
            ):
                raise WebShellLaunchError("restarted Core readiness is invalid.")
            if self._shutdown_requested.is_set():
                raise WebShellLaunchError("Web Shell restart was cancelled.")
            _start_shell_proxy(
                new_children,
                shell_origin=self._shell_origin,
                release=self._release,
                materialized=self._materialized,
                listener=self._shell_listener,
                core_origin=ready.core_origin,
                listener_already_active=True,
            )
            if self._shutdown_requested.is_set():
                raise WebShellLaunchError("Web Shell restart was cancelled.")
            _probe_shell(shell_port)
        except Exception:
            settle_or_preserve(new_children)
            return False
        except BaseException:
            with suppress(BaseException):
                settle_or_preserve(new_children)
            raise
        with self._lock:
            if self._closed or self._shutdown_requested.is_set():
                retain = False
            else:
                self._children = new_children
                retain = True
        if not retain:
            settle_or_preserve(new_children)
        return retain

    def stop(self) -> None:
        self._shutdown_requested.set()
        with self._lifecycle_lock:
            with self._lock:
                if self._closed:
                    return
                children = self._children
                materialized = self._materialized
                runtime_parent = self._runtime_parent
                core_listener = self._core_listener
                shell_listener = self._shell_listener
                runtime_lock = self._runtime_lock
                control_listener = self._control_listener
                control_thread = self._control_thread
            control_listener.close()
            control_thread.join(timeout=1.0)
            _shutdown_children(children)
            if any(child.process.poll() is None for child in children):
                raise WebShellLaunchError("Web Shell child settlement is incomplete.")
            # A failed or uncertain child cleanup retains the same handles,
            # home lock and selected-storage gate for an explicit retry.
            with self._lock:
                self._closed = True
                self._children = []
            try:
                core_listener.close()
                shell_listener.close()
            finally:
                runtime_lock.close()
                self._storage_runtime_gate.__exit__(None, None, None)
                with suppress(OSError):
                    materialized.close()
                if self._native_handoff is not None:
                    self._native_handoff.close()
                with suppress(OSError):
                    os.chmod(runtime_parent, 0o700)
                    os.rmdir(runtime_parent)

    def _serve_control(self) -> None:
        listener = self._control_listener.socket
        while not self._shutdown_requested.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with connection:
                connection.settimeout(2.0)
                try:
                    payload = receive_control_payload(connection)
                    if payload.get("schema") in {
                        WINDOWS_LISTENER_SCHEMA,
                        WINDOWS_RETIREMENT_SCHEMA,
                    }:
                        if self._update_shutdown is None:
                            raise WebShellControlError("Windows update custody is unavailable.")
                        with self._lifecycle_lock:
                            if (
                                self._closed
                                or self._update_shutdown is None
                                or type(self._native_handoff) is not WindowsUpdateHandoff
                            ):
                                raise WebShellControlError("Windows update custody is unavailable.")
                            if payload["schema"] == WINDOWS_RETIREMENT_SCHEMA:
                                self._native_handoff.retire(
                                    connection, payload, self._update_shutdown.result()
                                )
                            else:
                                response = self._native_handoff.exchange(
                                    connection, payload, self._update_shutdown.result()
                                )
                                send_control_payload(connection, response)
                    else:
                        request = decode_control_request(payload)
                        result = self._handle_control(request)
                        send_control_payload(connection, result.to_payload())
                except OSError, WebShellControlError, ApplicationCustodyError, DesktopServiceError:
                    continue

    def _handle_control(
        self, request: WebShellControlRequest | WebShellUpdateRequest
    ) -> WebShellControlResult | WebShellUpdateResult:
        if type(request) is WebShellUpdateRequest:
            try:
                return self._handle_update_control(request)
            except WebShellControlError:
                return WebShellUpdateResult.for_request(request, state="unavailable")
        reply = partial(
            WebShellControlResult,
            request_id=request.request_id,
            operation=request.operation,
            shell_origin=self._shell_origin,
        )
        if request.operation in {"open", "status", "shutdown"}:
            if request.operation == "shutdown":
                self._shutdown_requested.set()
            # Status proves supervisor ownership even while a replacement is pending.
            elif request.operation == "open":
                with self._lock:
                    if (
                        self._shutdown_requested.is_set()
                        or not self._children
                        or any(child.process.poll() is not None for child in self._children)
                    ):
                        return reply(state="error", error_code="core_unavailable")
            return reply(state="ok")
        core_operation = "pair" if request.operation == "pair" else "revoke_origin"
        try:
            core_result = self._exchange_core_control(
                WebShellCoreControlRequest(
                    request_id=request.request_id,
                    operation=core_operation,
                )
            )
        except WebShellControlError:
            return reply(state="error", error_code="core_unavailable")
        result = reply(
            state=core_result.state,
            trusted_launch=core_result.trusted_launch,
            pairing_launch_id=core_result.pairing_launch_id,
            expires_at=core_result.expires_at,
            revoked_binding_count=core_result.revoked_binding_count,
            error_code=core_result.error_code,
        )
        if request.operation == "origin_rebind" and result.state == "ok":
            try:
                installed_runtime = load_installed_runtime_metadata(self._spec.app_home)
                if (
                    installed_runtime is None
                    or installed_runtime.installation_id != self._installation_id
                    or installed_runtime.shell_origin != self._shell_origin
                ):
                    raise InstalledRuntimeMetadataError(
                        "installed runtime identity changed during origin rebind."
                    )
                if installed_runtime.initial_pairing_issued:
                    replace_installed_runtime_metadata(
                        self._spec.app_home,
                        expected=installed_runtime,
                        replacement=installed_runtime.require_initial_pairing(),
                    )
            except OSError, InstalledRuntimeMetadataError:
                return reply(state="error", error_code="recovery_marker_unavailable")
            self._shutdown_requested.set()
        return result

    def _handle_update_control(self, request):
        # The single native control listener must keep servicing desktop Open
        # and Shutdown while a plugin update is parked for an explicit decision.
        if not self._lifecycle_lock.acquire(blocking=False):
            return WebShellUpdateResult.for_request(request, state="unavailable")
        try:
            if self._closed or self._shutdown_requested.is_set():
                raise WebShellControlError("Runtime shutdown has already begun.")
            if self._update_shutdown is not None:
                return self._update_shutdown.result(request)
            if request.operation != "stop_update":
                return self._exchange_core_control(request)
            inspected = self._exchange_core_control(replace(request, operation="inspect_update"))
            if inspected.state != "ready":
                return WebShellUpdateResult.for_request(request, state="unavailable")
            with self._lock:
                update = PreparedUpdateShutdown(request, self._children)
                self._update_shutdown = update
            # Retain the exact child handles before sending. A missing reply
            # cannot restart this generation or become replacement readiness.
            try:
                result = self._exchange_core_control(request)
            except WebShellControlError:
                pass
            else:
                update.acknowledge(result)
                if result.state == "unavailable":
                    # Only a fresh exact ready result proves exit was not
                    # committed. An uncertain exchange keeps custody retained.
                    try:
                        fresh = self._exchange_core_control(
                            replace(request, operation="inspect_update")
                        )
                    except WebShellControlError:
                        pass
                    else:
                        if fresh.state == "ready":
                            self._update_shutdown = None
                            return result
            return update.result(request)
        finally:
            self._lifecycle_lock.release()

    def _exchange_core_control(
        self,
        request: WebShellCoreControlRequest | WebShellUpdateRequest,
    ) -> WebShellCoreControlResult | WebShellUpdateResult:
        with self._lock:
            core = next(
                (child for child in self._children if child.role == "Core"),
                None,
            )
            if core is None or core.control is None or core.process.poll() is not None:
                raise WebShellControlError("Core control is unavailable.")
            try:
                send_control_payload(core.control, request.to_payload())
                decoder = (
                    WebShellUpdateResult
                    if type(request) is WebShellUpdateRequest
                    else WebShellCoreControlResult
                )
                result = decoder.from_payload(receive_control_payload(core.control))
                if result.request_id != request.request_id or result.operation != request.operation:
                    raise WebShellControlError("Core control response is invalid.")
                if type(result) is WebShellUpdateResult:
                    result.require_response_to(request)
            except OSError, WebShellControlError:
                # An interrupted stream cannot be reused as the next reply.
                # No timeout or old acknowledgement establishes update readiness.
                lost_channel, core.control = core.control, None
                with suppress(OSError):
                    lost_channel.close()
                raise WebShellControlError("Core control is unavailable.") from None
        return result


def launch_web_shell(
    spec: WebShellLaunchSpec,
    *,
    trusted_launch_sink: Callable[[TrustedWebShellLaunch], None],
    setup_launch_sink: Callable[[str], None] | None = None,
    recovery_launch_sink: Callable[[str], None] | None = None,
    paired_origin_sink: Callable[[str], None] | None = None,
    before_origin_rebind: Callable[[InstalledRuntimeMetadata], None] | None = None,
    on_ready: Callable[[], None] | None = None,
) -> int:
    """Verify, start, disclose once, and supervise one exact Core/Shell pair."""

    session = start_web_shell(
        spec,
        trusted_launch_sink=trusted_launch_sink,
        setup_launch_sink=setup_launch_sink,
        recovery_launch_sink=recovery_launch_sink,
        paired_origin_sink=paired_origin_sink,
        before_origin_rebind=before_origin_rebind,
    )
    if session is None:
        return 0
    with session:
        if on_ready is not None:
            on_ready()
        return session.wait()


def start_web_shell(
    spec: WebShellLaunchSpec,
    *,
    trusted_launch_sink: Callable[[TrustedWebShellLaunch], None],
    setup_launch_sink: Callable[[str], None] | None = None,
    recovery_launch_sink: Callable[[str], None] | None = None,
    paired_origin_sink: Callable[[str], None] | None = None,
    before_origin_rebind: Callable[[InstalledRuntimeMetadata], None] | None = None,
    native_custody: NativeRuntimeCustody | None = None,
) -> WebShellSession | None:
    """Start one verified pair and return explicit, idempotent stop custody."""

    from branespace.app.services.governance.local_access.browser_bindings import (
        BrowserBindingOriginRebindError,
        revoke_browser_bindings_for_origin_rebind,
    )

    if type(spec) is not WebShellLaunchSpec or not callable(trusted_launch_sink):
        raise WebShellLaunchError("Web Shell launch configuration is invalid.")
    spec.require_valid()
    if sys.platform == "darwin":
        from branespace.app.runtime.custody.homebrew.checkpoint import require_no_handoff
        from branespace.app.runtime.desktop.selection import paths_for

        require_no_handoff(paths_for(spec.app_home))
    try:
        release = verify_web_shell_release(
            compatibility_record_path=spec.compatibility_record_path,
            expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
            compatibility_lock_path=spec.compatibility_lock_path,
            shell_archive_path=spec.shell_archive_path,
            core_wheel_path=spec.core_wheel_path,
            integration_contract_path=spec.integration_contract_path,
        )
    except WebShellReleaseError as exc:
        raise WebShellLaunchError("Web Shell release verification failed.") from exc

    from branespace.app.runtime.storage_setup.admission import is_storage_setup_launch

    setup_requested = is_storage_setup_launch(spec.app_home, explicit=spec.storage_setup)
    if setup_requested and (not callable(setup_launch_sink) or spec.rebind_origin):
        raise WebShellLaunchError("Web Shell storage setup launch configuration is invalid.")
    if native_custody is not None and (setup_requested or spec.rebind_origin):
        raise WebShellLaunchError("Native update cannot initialize storage or change its origin.")

    runtime_parent = create_runtime_parent()
    os.chmod(runtime_parent, 0o700)
    materialized: MaterializedWebShell | None = None
    runtime_lock: ExitStack | None = None
    core_listener = shell_listener = None
    control_listener: RuntimeControlListener | None = None
    children: list[_Child] = []
    supervisor_lifetime_id = str(uuid4())
    storage_runtime_gate = native_storage_custody = None
    try:
        if native_custody is not None:
            adopted = adopt_native_runtime(spec.app_home, native_custody)
            storage_runtime_gate, native_storage_custody = adopted.storage_gate, adopted.storage
            runtime_lock, control_listener = adopted.runtime_lock, adopted.control
            core_listener, shell_listener = adopted.core, adopted.shell
            installed_runtime = adopted.metadata
        else:
            if not setup_requested:
                storage_runtime_gate = personal_storage_runtime(spec.app_home)
                native_storage_custody = storage_runtime_gate.__enter__()
            runtime_lock = _acquire_installed_runtime_lock(spec.app_home)
            control_listener = bind_installed_runtime_control(spec.app_home)
            installed_runtime = load_installed_runtime_metadata(spec.app_home)
        retained = pending_record_preparation(spec.app_home)
        if retained is not None and (spec.rebind_origin or setup_requested):
            raise WebShellLaunchError("Recover the plugin update at the saved Shell origin first.")
        materialized = materialize_verified_web_shell(release, parent=runtime_parent)
        if spec.rebind_origin:
            if installed_runtime is None:
                raise WebShellLaunchError("installed Shell origin is unavailable for rebind.")
            if before_origin_rebind is not None:
                before_origin_rebind(installed_runtime)
            with select_core_storage(spec.app_home) as storage:
                if installed_runtime.initial_pairing_issued:
                    installed_runtime = replace_installed_runtime_metadata(
                        spec.app_home,
                        expected=installed_runtime,
                        replacement=installed_runtime.require_initial_pairing(),
                    )
                revoke_browser_bindings_for_origin_rebind(
                    installation_id=installed_runtime.installation_id,
                    storage_provider=storage.browser_binding_storage(),
                )
            shell_listener = _reserve_different_loopback_listener(installed_runtime.shell_port)
            rebound_runtime = installed_runtime.rebind_shell_port(shell_listener.getsockname()[1])
            installed_runtime = replace_installed_runtime_metadata(
                spec.app_home,
                expected=installed_runtime,
                replacement=rebound_runtime,
            )
        elif installed_runtime is None:
            shell_listener = _reserve_loopback_listener(reuse_address=True)
            shell_port = shell_listener.getsockname()[1]
            installed_runtime = persist_installed_runtime_metadata(
                spec.app_home,
                InstalledRuntimeMetadata.create(shell_port=shell_port),
            )
        elif shell_listener is None:
            # Closed browser connections may retain this stable port in TIME_WAIT.
            # Address reuse does not share a live listener or select another origin.
            try:
                shell_listener = _reserve_loopback_listener(
                    installed_runtime.shell_port, reuse_address=True
                )
            except OSError as exc:
                if exc.errno == errno.EADDRINUSE or (
                    os.name == "nt" and getattr(exc, "winerror", None) in {10013, 10048}
                ):
                    raise WebShellOriginInUseError(
                        "saved Web Shell origin port is unavailable."
                    ) from None
                raise
        if core_listener is None:
            core_listener = _reserve_loopback_listener()
        core_port = core_listener.getsockname()[1]
        shell_port = shell_listener.getsockname()[1]
        if shell_port != installed_runtime.shell_port:
            raise WebShellLaunchError("Shell listener differs from installed runtime metadata.")
        shell_origin = installed_runtime.shell_origin
        expected_core_origin = f"http://127.0.0.1:{core_port}"

        if setup_requested or retained is not None:
            shell = _start_shell_proxy(
                children,
                shell_origin=shell_origin,
                release=release,
                materialized=materialized,
                listener=shell_listener,
                core_origin=expected_core_origin,
                listener_already_active=native_custody is not None,
            )
            from branespace.app.runtime.storage_setup.native_control import (
                storage_setup_control,
            )

        if retained is not None:
            with storage_setup_control(
                control_listener, shell_origin, allow_open=True
            ) as cancelled:
                if setup_launch_sink is not None and recovery_launch_sink is None:
                    setup_launch_sink(shell_origin)
                try:
                    complete_record_preparation(
                        home=spec.app_home,
                        plugin_source_roots=spec.plugin_source_roots,
                        intent=retained.intent,
                        storage_custody=native_storage_custody,
                        listener=core_listener,
                        shell_origin=shell_origin,
                        retained=retained,
                        recovery_launch_sink=recovery_launch_sink,
                        is_alive=lambda: not cancelled.is_set() and shell.process.poll() is None,
                    )
                except RecordSchemaPreparationStopped:
                    if not cancelled.is_set():
                        raise
            if cancelled.is_set():
                return None
        if setup_requested:
            from branespace.app.server.application.storage_setup import run_storage_setup_server

            try:
                with storage_setup_control(control_listener, shell_origin) as cancelled:
                    continued = run_storage_setup_server(
                        home=spec.app_home,
                        listener=core_listener,
                        shell_origin=shell_origin,
                        launch_sink=setup_launch_sink,
                        is_alive=lambda: not cancelled.is_set() and shell.process.poll() is None,
                    )
            except RuntimeError:
                raise WebShellLaunchError("Web Shell storage setup failed.") from None
            if not continued or cancelled.is_set():
                return None
            storage_runtime_gate = personal_storage_runtime(spec.app_home)
            native_storage_custody = storage_runtime_gate.__enter__()

        core, core_ready_read = _spawn_core(
            spec=spec,
            listener=core_listener,
            shell_port=shell_port,
            installation_id=installed_runtime.installation_id,
            supervisor_lifetime_id=supervisor_lifetime_id,
            issue_initial_pairing=not installed_runtime.initial_pairing_issued,
            listener_already_active=setup_requested
            or retained is not None
            or native_custody is not None,
        )
        children.append(core)
        ready = receive_core_ready_v2_frame(
            core_ready_read,
            shell_origin=shell_origin,
            timeout_seconds=_INSTALLED_CORE_INITIAL_READY_TIMEOUT_SECONDS,
        )
        if ready.core_origin != expected_core_origin:
            raise WebShellLaunchError("Core ready origin differs from its reserved listener.")

        if not setup_requested and retained is None:
            _start_shell_proxy(
                children,
                shell_origin=shell_origin,
                release=release,
                materialized=materialized,
                listener=shell_listener,
                core_origin=ready.core_origin,
                listener_already_active=native_custody is not None,
            )
        _probe_shell(shell_port)
        initial_launch = ready.initial_trusted_launch
        if installed_runtime.initial_pairing_issued:
            if initial_launch is not None:
                raise WebShellLaunchError("unexpected initial trusted launch was issued.")
            if paired_origin_sink is not None and not setup_requested and retained is None:
                # Foreground Open navigates to the ready, stable origin. Setup
                # and recovery already own their browser handoffs.
                try:
                    paired_origin_sink(shell_origin)
                except Exception:
                    raise WebShellLaunchError("Web Shell browser open failed.") from None
        else:
            if initial_launch is None:
                raise WebShellLaunchError("initial trusted launch was not issued.")
            try:
                trusted_launch_sink(initial_launch)
            except Exception:
                raise WebShellLaunchError("trusted Web Shell launch disclosure failed.") from None
            installed_runtime = replace_installed_runtime_metadata(
                spec.app_home,
                expected=installed_runtime,
                replacement=installed_runtime.mark_initial_pairing_issued(),
            )
        session = WebShellSession(
            children=children,
            materialized=materialized,
            runtime_parent=runtime_parent,
            core_listener=core_listener,
            shell_listener=shell_listener,
            runtime_lock=runtime_lock,
            control_listener=control_listener,
            shell_origin=shell_origin,
            spec=spec,
            release=release,
            installation_id=installed_runtime.installation_id,
            supervisor_lifetime_id=supervisor_lifetime_id,
            storage_runtime_gate=storage_runtime_gate,
            native_storage_custody=native_storage_custody,
        )
        children = []
        materialized = core_listener = shell_listener = runtime_lock = None
        control_listener = storage_runtime_gate = None
        return session
    except (
        OSError,
        BrowserBindingOriginRebindError,
        CoreStorageUnavailable,
        InstalledRuntimeMetadataError,
        WebShellControlError,
        WebShellProtocolError,
        WebShellReleaseError,
    ) as exc:
        raise WebShellLaunchError("Web Shell launch failed before trusted disclosure.") from exc
    finally:
        # A listener error must not strand a live Core while another launch enters the home.
        try:
            with ExitStack() as listeners:
                for resource in (control_listener, shell_listener, core_listener):
                    if resource is not None:
                        listeners.callback(resource.close)
        finally:
            try:
                _shutdown_children(children)
            finally:
                # Failed startup has no session to retry settlement. After the
                # normal shutdown budget, retain custody until confirmed exit.
                for child in children:
                    if child.process.poll() is None:
                        child.process.wait()
                if runtime_lock is not None:
                    runtime_lock.close()
                if storage_runtime_gate is not None:
                    storage_runtime_gate.__exit__(None, None, None)
                if materialized is not None:
                    with suppress(OSError):
                        materialized.close()
                with suppress(OSError):
                    os.chmod(runtime_parent, 0o700)
                    os.rmdir(runtime_parent)


if __name__ == "__main__":
    if sys.argv[1:2] != ["--core-child"]:
        raise SystemExit(2)
    raise SystemExit(_core_child_main(sys.argv[2:]))
