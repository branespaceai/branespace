"""Quiet login entry: no browser launch, setup, implicit pairing or effect replay."""

from __future__ import annotations

import math
import os
import signal
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from branespace.app.runtime.web_shell.supervisor import WebShellOriginInUseError, start_web_shell

from .files import DesktopServiceError, json_bytes, locked, read_json, write_bytes
from .selection import ServicePaths, load, update_only

START_LIMIT = 3
START_WINDOW_SECONDS = 60
ORIGIN_IN_USE = "shell_origin_in_use"
REBIND_INCOMPLETE = "origin_rebind_incomplete"
UPDATE_REVIEW_PENDING = "update_review_pending"
REGISTRATION_RETIRING = "registration_retiring"
STATES = frozenset({"starting", "running", "stopped", "needs_attention"})
REASONS = frozenset(
    {
        "",
        "recovery_limit",
        "startup_failed",
        ORIGIN_IN_USE,
        REBIND_INCOMPLETE,
        "runtime_recovery_failed",
        "interrupted_start",
        "plugin_preparation_failed",
        "backup_failed",
        "backup_restart_required",
        UPDATE_REVIEW_PENDING,
        REGISTRATION_RETIRING,
    }
)


def read_state(paths: ServicePaths) -> dict[str, object]:
    try:
        value = read_json(paths.state)
    except FileNotFoundError:
        return {"state": "stopped", "reason": "", "attempts": [], "updated_at": 0.0}
    if (
        set(value) != {"state", "reason", "attempts", "updated_at"}
        or type(value["state"]) is not str
        or type(value["reason"]) is not str
        or value["state"] not in STATES
        or value["reason"] not in REASONS
        or type(value["attempts"]) is not list
        or len(value["attempts"]) > START_LIMIT
    ):
        raise DesktopServiceError("invalid_service_file")
    for number in [value["updated_at"], *value["attempts"]]:
        if type(number) not in {float, int} or not math.isfinite(number) or number < 0:
            raise DesktopServiceError("invalid_service_file")
    return value


def record(paths: ServicePaths, state: str, *, attempts: list[float], reason: str = "") -> None:
    if state not in STATES or reason not in REASONS:
        raise DesktopServiceError("invalid_service_file")
    write_bytes(
        paths.state,
        json_bytes(
            {
                "state": state,
                "reason": reason,
                "attempts": attempts,
                "updated_at": time.time(),
            }
        ),
        replace=True,
    )


def _deny_launch(_launch: object) -> None:
    raise DesktopServiceError("interactive_setup_required")


@contextmanager
def _service_environment(paths: ServicePaths) -> Iterator[None]:
    """Restore bounded user-session environment stripped by native update handoff."""
    updates: dict[str, str] = {}
    if paths.platform in {"darwin", "linux"}:
        if not os.environ.get("HOME"):
            updates["HOME"] = str(paths.user_home)
        if not os.environ.get("PATH"):
            updates["PATH"] = (
                "/usr/local/bin:/usr/bin:/bin"
                if paths.platform == "linux"
                else "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
            )
    if paths.platform == "linux" and (
        not os.environ.get("XDG_RUNTIME_DIR") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    ):
        from .systemd import linux_session_bus_environment

        for name, value in linux_session_bus_environment().items():
            if not os.environ.get(name):
                updates[name] = value
    previous = {name: os.environ.get(name) for name in updates}
    os.environ.update(updates)
    try:
        yield
    finally:
        for name, old in previous.items():
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old


def _terminate(_signal: int, _frame: object) -> None:
    # Also unwinds startup's own cleanup if the OS stops the job before it is
    # ready. The supervisor remains the sole child-settlement owner.
    raise KeyboardInterrupt


def run(paths: ServicePaths) -> int:
    """Known failures exit cleanly so OS recovery cannot reset the child retry budget."""
    from branespace.app.runtime.custody.registration_update import registration_update_pending

    previous = signal.signal(signal.SIGTERM, _terminate)
    try:
        if paths.platform == "win32" and registration_update_pending(paths):
            from branespace.app.runtime.custody.native_resume import resume_windows_service

            return resume_windows_service(paths)
        with locked(paths.directory / "runner.lock"):
            if registration_update_pending(paths):
                return 0
            return _run_owned(paths)
    except Exception, KeyboardInterrupt:
        # No exception text or launch material reaches service-manager diagnostics.
        return 0
    finally:
        signal.signal(signal.SIGTERM, previous)


def _run_owned(
    paths: ServicePaths, *, native_custody=None, expected_selection=None, on_running=None
) -> int:
    attempts: list[float] = []
    try:
        selection = load(paths)
        if update_only(paths, selection):
            # A remembered workspace never authorizes an OS login launch.
            return 0
        if expected_selection is not None and selection != expected_selection:
            raise DesktopServiceError("registration_changed")
        state = read_state(paths)
        if state["state"] == "needs_attention":
            # A new login is not an operator retry of an exhausted supervisor
            # or failed startup. Only explicit start/open clears this latch.
            return 0
        selection.require_runtime()
        if paths.platform in {"linux", "win32"}:
            from branespace.app.runtime.custody.registrations import SharedPackageRegistration

            shared = SharedPackageRegistration.for_selection(paths, selection)
            if shared is not None:
                shared.require_active()
        if paths.platform == "linux":
            from .systemd import SystemdUserService

            SystemdUserService(paths).require_login_profile()
        floor = time.time() - START_WINDOW_SECONDS
        attempts = [stamp for stamp in state["attempts"] if stamp > floor]
        if len(attempts) >= START_LIMIT:
            record(paths, "needs_attention", attempts=attempts, reason="recovery_limit")
            return 0
        attempts.append(time.time())
        record(paths, "starting", attempts=attempts)
        # start_web_shell verifies the exact selected release again. The marker
        # check above prohibits initial pairing and pre-Core setup on login.
        options = {} if native_custody is None else {"native_custody": native_custody}
        with _service_environment(paths):
            session = start_web_shell(selection.spec, trusted_launch_sink=_deny_launch, **options)
            if session is None:
                raise DesktopServiceError("interactive_setup_required")
            with session:
                record(paths, "running", attempts=attempts)
                if on_running is not None:
                    on_running()
                try:
                    result = session.wait()
                except KeyboardInterrupt:
                    result = 0
        # Count unexpected process loss, not a completed stop or logout. Clear
        # the outer attempt budget only after the session has settled children;
        # failed startup/cleanup and exhausted child recovery retain their latch.
        record(
            paths,
            "stopped" if result == 0 else "needs_attention",
            attempts=[] if result == 0 else attempts,
            reason="" if result == 0 else "runtime_recovery_failed",
        )
    except KeyboardInterrupt:
        with suppress(Exception):
            record(paths, "stopped", attempts=attempts)
    except WebShellOriginInUseError:
        with suppress(Exception):
            record(paths, "needs_attention", attempts=attempts, reason=ORIGIN_IN_USE)
    except Exception:
        with suppress(Exception):
            record(paths, "needs_attention", attempts=attempts, reason="startup_failed")
    return 0
