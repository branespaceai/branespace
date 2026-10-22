"""Native operator lifecycle for one personal desktop login service."""

from __future__ import annotations

import time
from contextlib import nullcontext

from branespace.app.runtime.custody.registration_update import (
    registration_update_pending,
    require_no_registration_update,
)
from branespace.app.runtime.custody.registrations import SharedPackageRegistration
from branespace.app.runtime.web_shell.control import (
    WebShellControlRequest,
    WebShellControlUnavailableError,
    request_installed_runtime_control,
)
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

from .files import DesktopServiceError, is_locked, locked, registration_locked, remove_file
from .launchd import LaunchAgent
from .runner import REGISTRATION_RETIRING, UPDATE_REVIEW_PENDING, read_state, record
from .selection import ServicePaths, load, save, select
from .systemd import SystemdUserService
from .windows import WindowsUserTask


def manager(paths: ServicePaths) -> LaunchAgent | SystemdUserService | WindowsUserTask:
    if paths.platform == "win32":
        return WindowsUserTask(paths)
    return SystemdUserService(paths) if paths.platform == "linux" else LaunchAgent(paths)


def _origin(paths: ServicePaths) -> str | None:
    try:
        result = request_installed_runtime_control(
            paths.home, WebShellControlRequest.create("status")
        )
    except WebShellControlUnavailableError:
        return None
    if result.state != "ok":
        return None
    return result.shell_origin


def _runner_active(paths: ServicePaths) -> bool:
    return is_locked(paths.directory / "runner.lock")


def install(paths: ServicePaths, spec: WebShellLaunchSpec) -> dict[str, object]:
    selection = select(spec)
    if spec.app_home != paths.home:
        raise DesktopServiceError("installation_changed")
    paths.prepare()
    with registration_locked(paths.directory.parent), locked(paths.directory / "operator.lock"):
        require_no_registration_update(paths)
        retired_selection = read_state(paths)["reason"] == REGISTRATION_RETIRING
        if retired_selection:
            try:
                load(paths)
            except FileNotFoundError:
                pass
            else:
                raise DesktopServiceError("package_registration_retiring")
        if _origin(paths) and not _runner_active(paths):
            raise DesktopServiceError("foreground_runtime_active")
        shared = SharedPackageRegistration.for_selection(paths, selection)
        if shared is not None:
            shared.prepare()
        if retired_selection:
            # Selection removal commits retirement. A leftover status file is
            # cleanup only; this new explicit install has acquired custody and
            # prepared its exact shared record before clearing that stale latch.
            record(paths, "stopped", attempts=[])
        save(paths, selection)
        agent = manager(paths)
        agent.publish(selection)
        if shared is not None:
            shared.activate()
        return _start(paths, agent)


def start(paths: ServicePaths) -> dict[str, object]:
    with locked(paths.directory / "operator.lock"):
        return _start(paths, manager(paths))


def _start(
    paths: ServicePaths, agent: LaunchAgent | SystemdUserService | WindowsUserTask
) -> dict[str, object]:
    require_no_registration_update(paths)
    selection = load(paths)
    selection.verify_release()
    if read_state(paths)["reason"] == REGISTRATION_RETIRING:
        raise DesktopServiceError("package_registration_retiring")
    agent.require_definition(selection)
    shared = SharedPackageRegistration.for_selection(paths, selection)
    if shared is not None:
        shared.require_active()
    if read_state(paths)["reason"] == UPDATE_REVIEW_PENDING:
        raise DesktopServiceError("update_review_required")
    active = _runner_active(paths)
    origin = _origin(paths)
    if origin and not active:
        raise DesktopServiceError("foreground_runtime_active")
    if not active:
        record(paths, "stopped", attempts=[])
        agent.start()
    _wait_ready(paths)
    result = status(paths)
    if result["state"] != "running" or not result["origin"]:
        raise DesktopServiceError("service_start_unverified")
    return result


def _wait_ready(paths: ServicePaths, *, timeout: float = 65) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        origin = _origin(paths)
        if origin and _runner_active(paths):
            return origin
        state = read_state(paths)
        if state["state"] == "needs_attention":
            raise DesktopServiceError("service_needs_attention")
        time.sleep(0.2)
    raise DesktopServiceError("service_start_unverified")


def status(paths: ServicePaths) -> dict[str, object]:
    selection = load(paths)
    agent = manager(paths)
    selection.require_home()
    shared = SharedPackageRegistration.for_selection(paths, selection)
    if shared is not None:
        phase = shared.phase()
        retiring = phase == "retiring" or read_state(paths)["reason"] == REGISTRATION_RETIRING
        if phase != "active" or retiring:
            return {
                "state": "needs_attention" if retiring else "prepared",
                "registered": True,
                "start_at_login": False,
                "origin": None,
                "reason": "package_registration_retiring"
                if retiring
                else "package_registration_incomplete",
            }
    agent.require_definition(selection)
    registered = agent.registered()
    active = _runner_active(paths)
    origin = _origin(paths) if active else None
    observation = read_state(paths)
    state = "running" if origin else "starting" if active else "stopped"
    if not active and observation["state"] == "needs_attention":
        state = "needs_attention"
    reason = observation["reason"] if state == "needs_attention" else ""
    if not active and observation["state"] in {"starting", "running"}:
        state, reason = "needs_attention", "interrupted_start"
    if registration_update_pending(paths):
        state, reason, origin = "needs_attention", "update_incomplete", None
    return {
        "state": state,
        "registered": registered,
        "start_at_login": agent.enabled(),
        "origin": origin,
        "reason": reason,
    }


def stop(paths: ServicePaths) -> None:
    with locked(paths.directory / "operator.lock"):
        _stop(paths)


def _stop(paths: ServicePaths) -> None:
    selection = load(paths)
    agent = manager(paths)
    try:
        agent.require_definition(selection)
    except FileNotFoundError:
        if not isinstance(agent, SystemdUserService):
            raise
        agent.require_stopped_without_file()
    else:
        agent.stop()
    deadline = time.monotonic() + 240
    while _runner_active(paths):
        if time.monotonic() >= deadline:
            raise DesktopServiceError("service_stop_unverified")
        time.sleep(0.1)


def remove(paths: ServicePaths) -> None:
    with registration_locked(paths.directory.parent), locked(paths.directory / "operator.lock"):
        require_no_registration_update(paths)
        _stop(paths)
        _remove_registration(paths)


def _remove_registration(paths: ServicePaths, *, retirement_prefix=None) -> None:
    # Caller holds registration and operator custody and has confirmed shutdown.
    require_no_registration_update(paths)
    selected = load(paths)
    shared = (
        SharedPackageRegistration.for_selection(paths, selected)
        if retirement_prefix is None
        else SharedPackageRegistration.for_selection(
            paths, selected, retirement_prefix=retirement_prefix
        )
    )
    if retirement_prefix is not None and shared is None:
        raise DesktopServiceError("invalid_application_retirement")
    with shared.retirement_custody() if shared is not None else nullcontext():
        if shared is not None:
            # Preserve removal intent before the first shared mutation. An exact
            # Windows reservation stays held through task and record removal.
            record(paths, "needs_attention", attempts=[], reason=REGISTRATION_RETIRING)
            shared.retire()
        manager(paths).remove()
        if shared is not None:
            shared.remove_retired()
        # Keep lock identities. No Core home, installed artifact or binding is removed.
        for path in (paths.selection, paths.state):
            remove_file(path)
