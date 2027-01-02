from __future__ import annotations

import argparse
import asyncio
import errno
import os
import socket
import stat
import threading
from contextlib import suppress
from pathlib import Path
from uuid import RFC_4122, UUID

from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellCoreControlResult,
    WebShellUpdateRequest,
    WebShellUpdateResult,
    decode_control_request,
    receive_control_payload,
    send_control_payload,
)
from branespace.app.runtime.web_shell.protocol import (
    CORE_RECORD_PREPARATION_EXIT_CODE,
    TrustedWebShellLaunch,
    WebShellCoreReadyV2,
    send_core_ready_v2_frame,
    send_record_preparation,
    start_parent_death_watcher,
)
from branespace.app.server.application.web_shell_core_child import (
    SupervisedRuntimeRolloverLatch,
    WebShellCoreChildError,
)
from branespace.app.server.application.web_shell_core_child import (
    serve_web_shell_core_child as _serve_core_child,
)
from branespace.bootstrap.storage.runtime import personal_storage_runtime

from .processes import (
    CORE_UPDATE_STOP_EXIT_CODE,
    _adopt_windows_child_pipes,
    _close_quietly,
)

# Private child/supervisor protocol value. Only a supervised Core child that
# armed its runtime-rollover latch may return this exit status.
_CORE_RUNTIME_ROLLOVER_EXIT_CODE = 75
_CORE_OPERATOR_RESTART_EXIT_CODE = 76


def _core_child_main(argv: list[str] | None = None) -> int:
    args = _parse_core_child_args(argv)
    with personal_storage_runtime(args.home):
        return _run_admitted_core_child(args)


def _run_admitted_core_child(args: argparse.Namespace) -> int:
    from branespace.app.server.application.main import create_server_app

    listener = _adopt_bound_loopback_listener(
        args.listen_fd,
        allow_accepting=args.listener_already_active,
    )
    control = _adopt_core_control_socket(args.control_fd)
    preparation_channel = (
        None
        if args.record_preparation_fd is None
        else _adopt_core_control_socket(args.record_preparation_fd)
    )
    shell_origin = f"http://127.0.0.1:{args.shell_port}"
    core_origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
    request_drain_signal = asyncio.Event()
    runtime_rollover_latch = SupervisedRuntimeRolloverLatch()
    parent_lost = threading.Event()
    ready_fd = args.ready_fd
    control_thread: threading.Thread | None = None
    try:
        from branespace.app.server.features.extensions.plugin_management.preparation import (
            WebRecordPreparation,
        )

        _require_supervision_pipe(args.ready_fd, label="Core ready")
        _require_supervision_pipe(args.parent_death_fd, label="Core parent-death")
        start_parent_death_watcher(
            args.parent_death_fd,
            request_shutdown=parent_lost.set,
            thread_name="web-shell-core-parent-death",
        )
        # The supervisor may have exited before the child finished importing.
        if parent_lost.is_set():
            return 1
        app = create_server_app(
            app_home=args.home,
            core_port=listener.getsockname()[1],
            plugin_source_roots=tuple(args.plugin_source_root),
            local_shell_authority_handoff_shell_url=f"{shell_origin}/",
            installed_runtime_installation_id=args.installation_id,
            supervisor_lifetime_id=args.supervisor_lifetime_id,
            issue_initial_trusted_shell_launch=args.issue_initial_pairing,
            request_drain_signal=request_drain_signal,
            request_runtime_rollover=runtime_rollover_latch.request,
            request_runtime_restart=runtime_rollover_latch.request_operator_restart,
            record_preparation=(
                None
                if preparation_channel is None
                else WebRecordPreparation(
                    stage=runtime_rollover_latch.stage_record_preparation,
                    request=runtime_rollover_latch.request_record_preparation,
                )
            ),
            reconcile_standard_agentic_foundation_on_start=args.development_foundation,
        )
        # A failed launch can lose its supervisor while composing the app.
        # Do not start workers or accept control requests for an abandoned launch.
        if parent_lost.is_set():
            app.state.http_update_admission.close()
            asyncio.run(app.state.services.lifespan_startup_service.stop())
            return 1
        launch_url = getattr(app.state, "shell_authority_handoff_launch_url", None)
        if args.issue_initial_pairing:
            if type(launch_url) is not str:
                raise WebShellCoreChildError("trusted Web Shell launch is unavailable.")
            delattr(app.state, "shell_authority_handoff_launch_url")
            initial_launch = TrustedWebShellLaunch(launch_url)
        else:
            if launch_url is not None:
                raise WebShellCoreChildError("unexpected trusted Web Shell launch was issued.")
            initial_launch = None
        app.state.update_preparation.bind_native_stop_requester(
            runtime_rollover_latch.request_update_stop
        )
        control_thread = _start_core_control_server(control, app=app)

        def publish_ready() -> None:
            nonlocal ready_fd
            # The sender closes the pipe even on failure. Its number can be
            # reused by another owner while the server drains.
            descriptor, ready_fd = ready_fd, None
            send_core_ready_v2_frame(
                descriptor,
                WebShellCoreReadyV2(
                    core_origin=core_origin,
                    initial_trusted_launch=initial_launch,
                ),
            )

        runtime_rollover_completed = _serve_core_child(
            app=app,
            listener=listener,
            request_drain_signal=request_drain_signal,
            publish_ready=publish_ready,
            runtime_rollover_requested=lambda: runtime_rollover_latch.armed,
            parent_shutdown_requested=parent_lost.is_set,
            begin_request_drain=app.state.begin_request_drain,
        )
        if not runtime_rollover_completed:
            return 0
        if runtime_rollover_latch.record_preparation is not None:
            if preparation_channel is None:
                raise WebShellCoreChildError("Native record preparation is unavailable.")
            send_record_preparation(preparation_channel, runtime_rollover_latch.record_preparation)
            return CORE_RECORD_PREPARATION_EXIT_CODE
        if runtime_rollover_latch.update_stop:
            return CORE_UPDATE_STOP_EXIT_CODE
        return (
            _CORE_OPERATOR_RESTART_EXIT_CODE
            if runtime_rollover_latch.operator_restart
            else _CORE_RUNTIME_ROLLOVER_EXIT_CODE
        )
    finally:
        listener.close()
        control.close()
        if preparation_channel is not None:
            preparation_channel.close()
        if control_thread is not None:
            control_thread.join(timeout=1.0)
        if ready_fd is not None:
            _close_quietly(ready_fd)


def _start_core_control_server(channel: socket.socket, *, app: object) -> threading.Thread:
    def serve() -> None:
        while True:
            try:
                request = decode_control_request(receive_control_payload(channel), core=True)
            except OSError, WebShellControlError:
                return
            try:
                if type(request) is WebShellUpdateRequest:
                    result = app.state.update_preparation.request_native_update(request)
                elif request.operation == "pair":
                    issuer = app.state.trusted_shell_launch_issuer
                    issued = issuer.issue_launch()
                    result = WebShellCoreControlResult(
                        request_id=request.request_id,
                        operation=request.operation,
                        state="ok",
                        trusted_launch=TrustedWebShellLaunch(issued.url),
                        pairing_launch_id=issued.launch_id,
                        expires_at=issued.expires_at,
                    )
                else:
                    coordinator = app.state.browser_binding_coordinator
                    count = coordinator.revoke_all_active(reason_code="origin_rebound")
                    result = WebShellCoreControlResult(
                        request_id=request.request_id,
                        operation=request.operation,
                        state="ok",
                        revoked_binding_count=count,
                    )
            except Exception:
                if type(request) is WebShellUpdateRequest:
                    result = WebShellUpdateResult.for_request(request, state="unavailable")
                else:
                    result = WebShellCoreControlResult(
                        request_id=request.request_id,
                        operation=request.operation,
                        state="error",
                        error_code="operation_unavailable",
                    )
            try:
                send_control_payload(channel, result.to_payload())
            except OSError, WebShellControlError:
                return

    thread = threading.Thread(
        target=serve,
        name="web-shell-core-control",
        daemon=True,
    )
    thread.start()
    return thread


def _adopt_core_control_socket(descriptor: int) -> socket.socket:
    if type(descriptor) is not int or descriptor < 3:
        raise WebShellCoreChildError("Core control descriptor is invalid.")
    channel: socket.socket | None = None
    try:
        if os.name != "nt" and not stat.S_ISSOCK(os.fstat(descriptor).st_mode):
            raise WebShellCoreChildError("Core control descriptor is not a socket.")
        channel = socket.socket(fileno=descriptor)
        if os.name == "nt":
            local, peer = channel.getsockname(), channel.getpeername()
            valid = (
                channel.family == socket.AF_INET
                and local[0] == peer[0] == "127.0.0.1"
                and 0 < local[1] <= 65535
                and 0 < peer[1] <= 65535
                and local != peer
                and not _listener_is_accepting(channel)
            )
        else:
            valid = channel.family == socket.AF_UNIX
        if not valid or channel.type & 0xF != socket.SOCK_STREAM:
            raise WebShellCoreChildError("Core control descriptor is invalid.")
        channel.set_inheritable(False)
        return channel
    except WebShellCoreChildError:
        if channel is not None:
            channel.close()
        raise
    except OSError as exc:
        if channel is not None:
            channel.close()
        raise WebShellCoreChildError("Core control descriptor is unavailable.") from exc


def _adopt_bound_loopback_listener(
    descriptor: int,
    *,
    allow_accepting: bool = False,
) -> socket.socket:
    if type(descriptor) is not int or descriptor < 3:
        raise WebShellCoreChildError("Core listener descriptor is invalid.")
    if type(allow_accepting) is not bool:
        raise WebShellCoreChildError("Core listener activation policy is invalid.")
    listener: socket.socket | None = None
    try:
        listener = socket.socket(fileno=descriptor)
        family = listener.family
        kind = listener.type & 0xF
        address = listener.getsockname()
        accepting = _listener_is_accepting(listener)
    except OSError as exc:
        if listener is not None:
            listener.close()
        else:
            # A failed socket constructor has not taken ownership of the raw
            # inherited handle. socket.close also handles Windows SOCKETs.
            with suppress(OSError):
                socket.close(descriptor)
        raise WebShellCoreChildError("Core listener descriptor is unavailable.") from exc
    assert listener is not None
    if (
        family != socket.AF_INET
        or kind != socket.SOCK_STREAM
        or type(address) is not tuple
        or len(address) < 2
        or address[0] != "127.0.0.1"
        or type(address[1]) is not int
        or not 1 <= address[1] <= 65535
        or accepting != allow_accepting
    ):
        listener.close()
        raise WebShellCoreChildError(
            "Core listener descriptor is not an exact bound loopback socket."
        )
    listener.set_inheritable(False)
    return listener


def _listener_is_accepting(listener: socket.socket) -> bool:
    try:
        return listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) != 0
    except OSError as exc:
        if exc.errno not in {errno.EINVAL, errno.ENOPROTOOPT}:
            raise
    previous_timeout = listener.gettimeout()
    try:
        listener.setblocking(False)
        try:
            accepted, _ = listener.accept()
        except BlockingIOError:
            return True
        except OSError as exc:
            if exc.errno in {errno.EINVAL, errno.ENOTCONN, errno.EOPNOTSUPP}:
                return False
            raise
        else:
            accepted.close()
            return True
    finally:
        listener.settimeout(previous_timeout)


def _require_supervision_pipe(descriptor: int, *, label: str) -> None:
    if type(descriptor) is not int or descriptor < 3:
        raise WebShellCoreChildError(f"{label} descriptor is invalid.")
    try:
        status = os.fstat(descriptor)
        os.set_inheritable(descriptor, False)
    except OSError as exc:
        raise WebShellCoreChildError(f"{label} descriptor is unavailable.") from exc
    if not stat.S_ISFIFO(status.st_mode):
        raise WebShellCoreChildError(f"{label} descriptor is not a supervision pipe.")


def _parse_core_child_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--plugin-source-root", type=Path, action="append", default=[])
    parser.add_argument("--listen-fd", type=int, required=True)
    parser.add_argument("--ready-fd", type=int, required=True)
    parser.add_argument("--parent-death-fd", type=int, required=True)
    parser.add_argument("--shell-port", type=int, required=True)
    parser.add_argument("--installation-id", required=True)
    parser.add_argument("--supervisor-lifetime-id", required=True)
    parser.add_argument("--control-fd", type=int, required=True)
    parser.add_argument("--record-preparation-fd", type=int)
    parser.add_argument("--issue-initial-pairing", action="store_true")
    parser.add_argument("--listener-already-active", action="store_true")
    parser.add_argument("--development-foundation", action="store_true")
    args = parser.parse_args(argv)
    if (
        not args.home.is_absolute()
        or not 1 <= args.shell_port <= 65535
        or not _is_canonical_uuid4(args.installation_id)
        or not _is_canonical_uuid4(args.supervisor_lifetime_id)
    ):
        raise WebShellCoreChildError("Core launch arguments are invalid.")
    if any(not root.is_absolute() for root in args.plugin_source_root):
        raise WebShellCoreChildError("Core plugin-source roots are invalid.")
    descriptors = (
        args.listen_fd,
        args.ready_fd,
        args.parent_death_fd,
        args.control_fd,
    )
    if args.record_preparation_fd is not None:
        if os.name != "posix":
            raise WebShellCoreChildError("Native record preparation is unavailable.")
        descriptors += (args.record_preparation_fd,)
    if os.name == "nt":
        try:
            _adopt_windows_child_pipes(args, sockets=(args.listen_fd, args.control_fd))
        except (OSError, RuntimeError) as exc:
            raise WebShellCoreChildError("Core inherited handles are invalid.") from exc
        return args
    if len(set(descriptors)) != len(descriptors):
        raise WebShellCoreChildError("Core inherited descriptor roles overlap.")
    try:
        identities = {(status.st_dev, status.st_ino) for status in map(os.fstat, descriptors)}
    except OSError as exc:
        raise WebShellCoreChildError("Core inherited descriptor role is unavailable.") from exc
    if len(identities) != len(descriptors):
        raise WebShellCoreChildError("Core inherited descriptor roles alias.")
    return args


def _is_canonical_uuid4(value: object) -> bool:
    if type(value) is not str or len(value) != 36:
        return False
    try:
        parsed = UUID(value)
    except AttributeError, ValueError:
        return False
    return str(parsed) == value and parsed.variant == RFC_4122 and parsed.version == 4
