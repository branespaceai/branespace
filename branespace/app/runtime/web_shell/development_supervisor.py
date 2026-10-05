"""Retain one development Core listener across proven lifecycle rollovers."""

from __future__ import annotations

import errno
import signal
import socket
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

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
)
from branespace.app.runtime.web_shell.protocol import (
    WebShellProtocolError,
    receive_core_ready_v2_frame,
)
from branespace.app.runtime.web_shell.supervisor import (
    WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
    _acquire_installed_runtime_lock,
    _reserve_loopback_listener,
    _shutdown_children,
    _spawn_core,
)
from branespace.app.server.application.shell_launch import shell_origin_from_launch_url


@dataclass(frozen=True, slots=True)
class DevelopmentCoreLaunchSpec:
    app_home: Path
    plugin_source_roots: tuple[Path, ...]


class _ReadinessCancelled(Exception):
    """The launch owner stopped a pending readiness wait."""


def run_development_server(
    *,
    app_home: Path,
    host: str,
    port: int,
    plugin_source_roots: tuple[Path, ...],
    shell_launch_url: str,
) -> int:
    """Supervise Core only; the explicitly selected Vite process stays external.

    A planned child exit permits exactly one replacement attempt. Unexpected
    exit or failed replacement stops this launch without replay or rollback.
    """

    if host != "127.0.0.1":
        raise WebShellLaunchError("development Shell supervision requires 127.0.0.1.")
    shell_origin = shell_origin_from_launch_url(shell_launch_url)
    spec = DevelopmentCoreLaunchSpec(
        app_home=app_home.resolve(),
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
            raise _ReadinessCancelled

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
        first_generation = True
        while not stop.is_set():
            child, ready_descriptor = _spawn_core(
                spec=spec,
                listener=listener,
                shell_port=binding.shell_port,
                installation_id=binding.installation_id,
                supervisor_lifetime_id=lifetime_id,
                issue_initial_pairing=first_generation,
                listener_already_active=not first_generation,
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
            # Cleanup must complete before another authoritative Core starts.
            _shutdown_children(children)
            children.clear()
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
    except _ReadinessCancelled:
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
            _close_quietly(runtime_lock)
            for number, handler in prior_handlers.items():
                signal.signal(number, handler)
