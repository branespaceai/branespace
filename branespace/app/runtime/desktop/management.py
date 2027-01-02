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

from .files import (
    DesktopServiceError,
    is_locked,
    locked,
    registration_locked,
    remove_file,
    write_bytes,
)
from .launchd import LaunchAgent
from .runner import (
    ORIGIN_IN_USE,
    REBIND_INCOMPLETE,
    REGISTRATION_RETIRING,
    UPDATE_REVIEW_PENDING,
    read_state,
    record,
)
from .selection import (
    DesktopSelection,
    ServicePaths,
    load,
    require_no_login_definition,
    save,
    select,
    update_only,
    workspace_definition,
)
from .systemd import SystemdUserService
from .windows import WindowsUserTask


def manager(paths: ServicePaths) -> LaunchAgent | SystemdUserService | WindowsUserTask:
    if paths.platform == "win32":
        return WindowsUserTask(paths)
    return SystemdUserService(paths) if paths.platform == "linux" else LaunchAgent(paths)


def require_participant(
    paths: ServicePaths,
    selected: DesktopSelection,
    *,
    retiring: bool = False,
    settle: bool = False,
) -> None:
    """The package owns a workspace registration; an OS login job is optional."""
    if update_only(paths, selected):
        require_no_login_definition(paths, selected)
    elif settle:
        manager(paths).settle_retirement(selected)
    elif retiring:
        manager(paths).require_retirement_ready(selected)
    else:
        manager(paths).require_definition(selected)


def login_selection(paths: ServicePaths) -> DesktopSelection | None:
    """Preserve the ordinary foreground behavior of non-update operations."""
    selected = load(paths)
    if not update_only(paths, selected):
        return selected
    require_no_login_definition(paths, selected)
    if read_state(paths)["reason"] == UPDATE_REVIEW_PENDING:
        raise DesktopServiceError("update_review_required")
    return None


def remember(
    paths: ServicePaths,
    spec: WebShellLaunchSpec,
    *,
    attached_origin: str | None = None,
    reviewed: bool = False,
) -> None:
    """Enroll only the exact, already opened Personal desktop workspace."""
    from branespace.app.runtime.storage.selection import FULL_CORE_PROFILE, _binding_descriptor
    from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
    from branespace.bootstrap.storage.maintenance import capture_settled_binding

    if spec.app_home != paths.home:
        raise DesktopServiceError("installation_changed")
    # A setup or recovery page can be cancelled before Core is ready. This
    # operation only runs after the entry point has observed a ready session.
    binding = capture_settled_binding(paths.home, wait=True)
    if binding.profile != FULL_CORE_PROFILE:
        return
    selected = select(spec)
    if attached_origin is not None:
        metadata = load_installed_runtime_metadata(paths.home)
        if metadata is None or metadata.shell_origin != attached_origin:
            raise DesktopServiceError("installation_changed")
        # A previous release can still own the origin after files were replaced.
        if (
            _binding_descriptor(binding, paths.home, fresh=True).artifact_digest
            != binding.artifact_digest
        ):
            raise DesktopServiceError("storage_review_required")
    paths.prepare(login=False)
    with registration_locked(paths.directory.parent), locked(paths.directory / "operator.lock"):
        require_no_registration_update(paths)
        reason = read_state(paths)["reason"]
        try:
            current = load(paths)
        except FileNotFoundError:
            current = None
        remembered = update_only(paths, selected)
        if current is not None:
            if current != selected:
                raise DesktopServiceError("registration_changed")
            if reason == REGISTRATION_RETIRING:
                raise DesktopServiceError("package_registration_retiring")
            if reason in {ORIGIN_IN_USE, REBIND_INCOMPLETE}:
                record(paths, "stopped", attempts=[])
            if not remembered:
                return
        require_no_login_definition(paths, selected)
        shared = SharedPackageRegistration.for_selection(paths, selected)
        if reason == UPDATE_REVIEW_PENDING:
            if not reviewed or current is None:
                raise DesktopServiceError("update_review_required")
            if shared is not None:
                raise DesktopServiceError("package_owner_repair_required")
            # Only a successful explicit native review may release this local
            # re-registration latch. Package transaction holds were checked above.
            if (
                _binding_descriptor(binding, paths.home, fresh=True).artifact_digest
                != binding.artifact_digest
            ):
                raise DesktopServiceError("storage_review_required")
            record(paths, "stopped", attempts=[])
        if current is not None and (shared is None or shared.phase() == "active"):
            return
        if shared is not None:
            shared.prepare()
        if reason in {REGISTRATION_RETIRING, ORIGIN_IN_USE, REBIND_INCOMPLETE}:
            # Private selection removal committed the prior retirement. Any
            # remaining shared retirement would have refused preparation above.
            record(paths, "stopped", attempts=[])
        write_bytes(paths.update_only, workspace_definition(paths, selected))
        save(paths, selected)
        if shared is not None:
            shared.activate()


def disable_login(paths: ServicePaths, selected: DesktopSelection) -> None:
    """Under both registration locks, remove the exact stopped login definition."""
    shared = SharedPackageRegistration.for_selection(paths, selected)
    if shared is not None:
        shared.require_active()
    agent = manager(paths)
    agent.require_definition(selected)
    write_bytes(paths.update_only, workspace_definition(paths, selected))
    agent.remove()
    require_no_login_definition(paths, selected)


def _origin(paths: ServicePaths, *, ready: bool = False) -> str | None:
    try:
        result = request_installed_runtime_control(
            paths.home, WebShellControlRequest.create("open" if ready else "status")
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
        if update_only(paths, selection):
            remove_file(paths.update_only)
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
    if update_only(paths, selection):
        raise DesktopServiceError("service_registration_required")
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


def _wait_ready(paths: ServicePaths, *, timeout: float = 95) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        origin = _origin(paths, ready=True)
        if origin and _runner_active(paths):
            return origin
        state = read_state(paths)
        if state["state"] == "needs_attention":
            if state["reason"] in {ORIGIN_IN_USE, REBIND_INCOMPLETE}:
                raise DesktopServiceError(state["reason"])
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
    if update_only(paths, selection):
        require_no_login_definition(paths, selection)
        pending = registration_update_pending(paths)
        return {
            "state": "needs_attention" if pending else "prepared",
            "registered": False,
            "start_at_login": False,
            "origin": None,
            "reason": "update_incomplete" if pending else "",
        }
    if isinstance(agent, WindowsUserTask):
        registered, start_at_login = agent.inspect_registration(selection)
    else:
        agent.require_definition(selection)
        registered = agent.registered()
        start_at_login = agent.enabled()
    active = _runner_active(paths)
    origin = _origin(paths, ready=True) if active else None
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
        "start_at_login": start_at_login,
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
        selected = load(paths)
        if update_only(paths, selected):
            require_participant(paths, selected)
            if _runner_active(paths) or _origin(paths) is not None:
                raise DesktopServiceError("foreground_runtime_active")
        else:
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
        if update_only(paths, selected):
            require_no_login_definition(paths, selected)
        else:
            manager(paths).remove()
        if shared is not None:
            shared.remove_retired()
        # Keep lock identities. No Core home, installed artifact or binding is removed.
        for path in (paths.selection, paths.update_only, paths.state):
            remove_file(path)
