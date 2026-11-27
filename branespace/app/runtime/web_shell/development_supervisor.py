"""Retain one development Core listener across proven lifecycle rollovers."""

from __future__ import annotations

import errno
import signal
import socket
import sys
import threading
import webbrowser
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from branespace.app.runtime.storage_setup.admission import is_storage_setup_launch
from branespace.app.runtime.web_shell.core_child import (
    _CORE_OPERATOR_RESTART_EXIT_CODE,
    _CORE_RUNTIME_ROLLOVER_EXIT_CODE,
)
from branespace.app.runtime.web_shell.development_binding import prepare_development_shell_binding
from branespace.app.runtime.web_shell.processes import (
    WEB_SHELL_PROCESS_POLL_SECONDS,
    WebShellLaunchError,
    _Child,
    _close_quietly,
    complete_record_preparation,
    pending_record_preparation,
)
from branespace.app.runtime.web_shell.protocol import (
    CORE_RECORD_PREPARATION_EXIT_CODE,
    WebShellProtocolError,
    receive_core_ready_v2_frame,
    receive_record_preparation,
)
from branespace.app.runtime.web_shell.supervisor import (
    WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
    _acquire_installed_runtime_lock,
    _reserve_loopback_listener,
    _shutdown_children,
    _spawn_core,
)
from branespace.app.server.application.shell_launch import shell_origin_from_launch_url
from branespace.app.server.application.storage_setup import run_storage_setup_server
from branespace.bootstrap.home.paths import ensure_home, resolve_home
from branespace.bootstrap.storage.runtime import personal_storage_runtime
from branespace.kernel.domain.domain_records.storage import RecordSchemaPreparationStopped


@dataclass(frozen=True, slots=True)
class DevelopmentCoreLaunchSpec:
    app_home: Path
    plugin_source_roots: tuple[Path, ...]


class _LaunchCancelled(Exception):
    """The launch owner stopped readiness or a parked preparation monitor."""


def _open_update_recovery(url):
    try:
        opened = webbrowser.open(url, new=2, autoraise=True)
    except OSError, webbrowser.Error:
        opened = False
    if not opened:
        print(
            "The update is waiting for review. Reopen the original Shell tab, "
            "or restart this development Core with a browser available.",
            file=sys.stderr,
        )


def run_development_server(
    *,
    app_home: Path,
    host: str,
    port: int,
    plugin_source_roots: tuple[Path, ...],
    shell_launch_url: str,
    storage_setup: bool = False,
) -> int:
    if host != "127.0.0.1":
        raise WebShellLaunchError("development Shell supervision requires 127.0.0.1.")
    setup = is_storage_setup_launch(app_home, explicit=storage_setup)
    if setup:
        ensure_home(app_home)
    with ExitStack() as runtime_stack:
        storage_custody = None
        if not setup:
            storage_custody = runtime_stack.enter_context(personal_storage_runtime(app_home))
        return _run_development_server(
            app_home=app_home,
            host=host,
            port=port,
            plugin_source_roots=plugin_source_roots,
            shell_launch_url=shell_launch_url,
            storage_setup=setup,
            runtime_stack=runtime_stack,
            storage_custody=storage_custody,
        )


def _run_development_server(
    *,
    app_home: Path,
    host: str,
    port: int,
    plugin_source_roots: tuple[Path, ...],
    shell_launch_url: str,
    storage_setup: bool,
    runtime_stack: ExitStack,
    storage_custody,
) -> int:
    """Supervise Core only; the explicitly selected Vite process stays external.

    A planned child exit permits exactly one replacement attempt. Unexpected
    exit or failed replacement stops this launch without replay or rollback.
    """

    shell_origin = shell_origin_from_launch_url(shell_launch_url)
    spec = DevelopmentCoreLaunchSpec(
        app_home=resolve_home(app_home),
        plugin_source_roots=tuple(root.resolve() for root in plugin_source_roots),
    )
    runtime_lock = _acquire_installed_runtime_lock(spec.app_home)
    listener: socket.socket | None = None
    children: list[_Child] = []
    stop = threading.Event()
    prior_handlers: dict[int, object] = {}
    waiting_for_ready = False

    def request_stop(_signal: int, _frame: FrameType | None) -> None:
        stop.set()
        if waiting_for_ready:
            raise _LaunchCancelled

    try:
        binding = prepare_development_shell_binding(app_home=spec.app_home, shell_url=shell_origin)
        try:
            # Reclaim closed connections in TIME_WAIT after a full development
            # launch stops. This does not enable SO_REUSEPORT or share a live listener.
            listener = _reserve_loopback_listener(port, reuse_address=True)
        except OSError as error:
            detail = (
                "development Core address is already in use; launch stopped."
                if error.errno == errno.EADDRINUSE
                else "development Core listener could not be reserved; launch stopped."
            )
            raise WebShellLaunchError(detail) from None
        lifetime_id = str(uuid4())
        for number in (signal.SIGINT, signal.SIGTERM):
            prior_handlers[number] = signal.signal(number, request_stop)
        retained = pending_record_preparation(spec.app_home)
        if retained is not None and storage_setup:
            raise WebShellLaunchError("Recover the plugin update at the saved Shell origin first.")
        if storage_setup:
            try:
                continued = run_storage_setup_server(
                    home=spec.app_home,
                    listener=listener,
                    shell_origin=shell_origin,
                    launch_sink=lambda url: print(
                        f"Trusted storage setup launch URL: {url}", flush=True
                    ),
                    is_alive=lambda: not stop.is_set(),
                )
            except RuntimeError:
                raise WebShellLaunchError("Storage setup launch could not continue.") from None
            if not continued or stop.is_set():
                return 0
            storage_custody = runtime_stack.enter_context(personal_storage_runtime(app_home))

        def prepare(intent, *, retained=None):
            try:
                return complete_record_preparation(
                    home=spec.app_home,
                    plugin_source_roots=spec.plugin_source_roots,
                    intent=intent,
                    storage_custody=storage_custody,
                    listener=listener,
                    shell_origin=shell_origin,
                    is_alive=lambda: not stop.is_set(),
                    retained=retained,
                    recovery_launch_sink=_open_update_recovery if retained is not None else None,
                )
            except Exception as error:
                if isinstance(error, RecordSchemaPreparationStopped) and stop.is_set():
                    raise _LaunchCancelled from None
                print("Native record preparation needs attention; launch stopped.", file=sys.stderr)
                return None

        if retained is not None and prepare(retained.intent, retained=retained) is None:
            return 1
        first_generation = True
        while not stop.is_set():
            child, ready_descriptor = _spawn_core(
                spec=spec,
                listener=listener,
                shell_port=binding.shell_port,
                installation_id=binding.installation_id,
                supervisor_lifetime_id=lifetime_id,
                issue_initial_pairing=first_generation,
                listener_already_active=storage_setup
                or retained is not None
                or not first_generation,
                development_mode=True,
            )
            children.append(child)
            if stop.is_set():
                _close_quietly(ready_descriptor)
                return 0
            try:
                waiting_for_ready = True
                ready = receive_core_ready_v2_frame(
                    ready_descriptor,
                    shell_origin=shell_origin,
                    timeout_seconds=WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
                )
            finally:
                waiting_for_ready = False
            if ready.core_origin != f"http://127.0.0.1:{listener.getsockname()[1]}":
                raise WebShellLaunchError("development Core readiness origin is invalid.")
            if first_generation:
                if ready.initial_trusted_launch is None:
                    raise WebShellLaunchError("development trusted launch was not issued.")
                launch = urlsplit(ready.initial_trusted_launch.url)
                selected = urlsplit(shell_launch_url)
                launch_url = urlunsplit(
                    (launch.scheme, launch.netloc, selected.path, selected.query, launch.fragment)
                )
                print(f"Trusted Web Shell launch URL: {launch_url}", flush=True)
                if storage_setup:
                    # Setup has stopped. This independently issued normal launch
                    # belongs to the native supervisor, never to setup authority.
                    try:
                        opened = webbrowser.open(launch_url, new=2, autoraise=True)
                    except OSError, webbrowser.Error:
                        opened = False
                    if not opened:
                        print(
                            "The browser could not be opened. Use the trusted Web Shell "
                            "launch URL above to continue.",
                            file=sys.stderr,
                        )
                del launch, selected, launch_url
            elif ready.initial_trusted_launch is not None:
                raise WebShellLaunchError("replacement Core issued an unexpected trusted launch.")
            del ready
            first_generation = False
            while not stop.is_set() and child.process.poll() is None:
                stop.wait(WEB_SHELL_PROCESS_POLL_SECONDS)
            if stop.is_set():
                return 0
            status = child.process.poll()
            intent = None
            if status == CORE_RECORD_PREPARATION_EXIT_CODE:
                try:
                    intent = receive_record_preparation(child)
                except Exception:
                    print(
                        "Native record preparation needs attention; launch stopped.",
                        file=sys.stderr,
                    )
                    return 1
            # Cleanup must complete before another authoritative Core starts.
            _shutdown_children(children)
            children.clear()
            if stop.is_set():
                return 0
            if intent is not None:
                outcome = prepare(intent)
                if outcome is None:
                    return 1
                if stop.is_set():
                    return 0
                print(f"Plugin preparation {outcome}; the Web Shell will reconnect.", flush=True)
                continue
            if status not in {_CORE_RUNTIME_ROLLOVER_EXIT_CODE, _CORE_OPERATOR_RESTART_EXIT_CODE}:
                print(
                    "Branespace Core stopped unexpectedly; development launch stopped.",
                    file=sys.stderr,
                )
                return 1
            if status == _CORE_OPERATOR_RESTART_EXIT_CODE:
                lifetime_id = str(uuid4())
            print("Restarting Branespace; the Web Shell will reconnect.", flush=True)
        return 0
    except _LaunchCancelled:
        return 0
    except OSError, WebShellProtocolError:
        raise WebShellLaunchError(
            "development Core could not become ready; launch stopped."
        ) from None
    finally:
        try:
            _shutdown_children(children)
        finally:
            if listener is not None:
                listener.close()
            runtime_lock.close()
            for number, handler in prior_handlers.items():
                signal.signal(number, handler)
