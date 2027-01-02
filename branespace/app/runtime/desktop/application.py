"""Interactive native application composition; the login runner stays quiet."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.custody.registration_update import (
    registration_update_pending,
    require_no_registration_update,
)
from branespace.app.runtime.custody.registrations import SharedPackageRegistration
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellControlRequest,
    WebShellControlUnavailableError,
    installed_runtime_control_path,
    request_installed_runtime_control,
)
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
from branespace.app.runtime.web_shell.supervisor import wait_for_web_shell_runtime_exit
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

from . import inputs, management, runner
from .catalog import catalog_roots
from .files import DesktopServiceError, json_bytes, locked, registration_locked, write_bytes
from .selection import DesktopSelection, ServicePaths, load, runtime_path, select, update_only

APP_SCHEMA = "branespace.desktop_app.v1"
RELEASE_FILES = {
    "compatibility_record_path": "shell-compatibility.json",
    "compatibility_lock_path": "compatibility-lock.json",
    "shell_archive_path": "shell.tar.gz",
    "core_wheel_path": "core.whl",
    "integration_contract_path": "integration-contract.md",
}


def app_spec(resources: Path, home: Path) -> WebShellLaunchSpec:
    """Read inert bundle coordinates. This is not download authentication."""
    inputs.directory(resources)
    value = inputs.read_json(resources / "desktop.json")
    if (
        set(value) != {"schema", "compatibility_sha256"}
        or value["schema"] != APP_SCHEMA
        or type(value["compatibility_sha256"]) is not str
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", value["compatibility_sha256"])
    ):
        raise DesktopServiceError("invalid_app_bundle")
    # A copied virtualenv would retain an external base Python. Both the actual
    # interpreter and prefix must belong to this app's portable runtime.
    runtime = resources / "runtime"
    executable = runtime / ("python.exe" if sys.platform == "win32" else "bin/python3.14")
    if (
        runtime_path(sys.executable) != executable
        or runtime_path(sys.base_prefix).resolve() != runtime.resolve()
        or runtime_path(sys.prefix).resolve() != runtime.resolve()
    ):
        raise DesktopServiceError("app_runtime_unavailable")
    try:
        installed_runtime_control_path(home)
    except WebShellControlError as error:
        raise DesktopServiceError("instance_path_too_long") from error
    return WebShellLaunchSpec(
        **{field: resources / "release" / name for field, name in RELEASE_FILES.items()},
        expected_compatibility_record_sha256=value["compatibility_sha256"],
        app_home=home,
        plugin_source_roots=catalog_roots(resources),
    )


def require_same_selection(paths: ServicePaths, spec: WebShellLaunchSpec) -> bool:
    """Validate the saved selection and report whether it has a login registration."""
    try:
        selected = load(paths)
    except FileNotFoundError:
        return False
    selected.require_runtime()
    if selected.spec != spec:
        raise DesktopServiceError("registration_changed")
    return not update_only(paths, selected)


def _windows_setup_problem(spec: WebShellLaunchSpec) -> str:
    """Preview only the packaged host requirements. Launch still verifies the full release."""
    from branespace.app.runtime.web_shell import installed_core, runtime_support

    try:
        captured = installed_core.capture_release_file(
            spec.compatibility_record_path, role="Web Shell compatibility record"
        )
        if captured.sha256 != spec.expected_compatibility_record_sha256:
            return "setup_release"
        record = installed_core.strict_canonical_object(
            captured.contents, label="Web Shell compatibility"
        )
        if record.get("schema_id") != "branespace.web_shell_compatibility.v2":
            return ""  # Older records have no support profile.
        envelope = installed_core.mapping(record.get("envelope"), label="runtime envelope")
        profile = runtime_support.validate_profile(envelope.get("support_profile"))
    except installed_core.WebShellReleaseError, runtime_support.SupportProfileError:
        return "setup_release"
    try:
        runtime_support.require_supported_host(profile, runtime_support.current_host())
    except runtime_support.SupportProfileError:
        return "setup_host"
    return ""


def observation(paths: ServicePaths, spec: WebShellLaunchSpec) -> dict[str, object]:
    """Status never initializes storage or opens the selected database."""
    from branespace.app.runtime.custody.homebrew.checkpoint import handoff_pending

    if handoff_pending(paths):
        return {
            "state": "needs_attention",
            "reason": "homebrew_repair_required",
            "start_at_login": False,
            "background_registered": False,
        }
    if registration_update_pending(paths):
        result = management.status(paths)
        return {
            **{key: result[key] for key in ("state", "reason", "start_at_login")},
            "background_registered": not update_only(paths, load(paths)),
        }
    if runner.read_state(paths)["reason"] == runner.REBIND_INCOMPLETE:
        _, selected = _require_origin_rebind_state(paths, spec)
        login = selected is not None and not update_only(paths, selected)
        return {
            "state": "needs_attention",
            "reason": runner.REBIND_INCOMPLETE,
            "start_at_login": login and management.manager(paths).enabled(),
            "background_registered": login,
        }
    try:
        registered = require_same_selection(paths, spec)
    except DesktopServiceError as error:
        if str(error) != "registration_changed":
            raise
        old, replacement = _update_selection(paths, spec)
        login = not update_only(paths, old)
        return {
            "state": "app_update_required",
            "reason": "",
            "start_at_login": login,
            "background_registered": login,
            "expected_update": _update_digest(old, replacement),
        }
    if registered:
        result = management.status(paths)
        if (
            result["state"] not in {"running", "starting"}
            and result["reason"] != "package_registration_retiring"
            and (foreground := _foreground(paths)[0])
        ):
            # Explicit storage review may have continued into a foreground Core
            # while the registered login job is stopped. Opening must attach to
            # it; only the operator's Resume action hands it back to the login service.
            result = {**result, "state": foreground, "reason": ""}
        elif result["reason"] == runner.UPDATE_REVIEW_PENDING:
            result = {**result, "state": "update_review_required"}
        return {
            **{key: result[key] for key in ("state", "reason", "start_at_login")},
            "background_registered": True,
        }
    if runner.read_state(paths)["reason"] == runner.UPDATE_REVIEW_PENDING:
        return {
            "state": "needs_attention",
            "reason": "storage_review_required",
            "start_at_login": False,
            "background_registered": False,
        }
    state, _ = _foreground(paths)
    config = paths.home / "config"
    metadata = (
        load_installed_runtime_metadata(paths.home)
        if config.exists() or config.is_symlink()
        else None
    )
    if state is None and metadata is not None and metadata.initial_pairing_issued:
        if runner.read_state(paths)["reason"] == runner.ORIGIN_IN_USE:
            return {
                "state": "needs_attention",
                "reason": runner.ORIGIN_IN_USE,
                "start_at_login": False,
                "background_registered": False,
            }
        state = "prepared"
    elif state is None:
        state = "setup_required"
    reason = (
        _windows_setup_problem(spec)
        if state == "setup_required" and sys.platform == "win32"
        else ""
    )
    return {
        "state": "needs_attention" if reason else state,
        "reason": reason,
        "start_at_login": False,
        "background_registered": False,
    }


def _foreground(paths: ServicePaths) -> tuple[str | None, str | None]:
    try:
        result = request_installed_runtime_control(
            paths.home, WebShellControlRequest.create("open")
        )
    except WebShellControlUnavailableError:
        return None, None
    if result.state == "ok":
        return "foreground", result.shell_origin
    if result.error_code == "core_unavailable":
        return "starting", None
    return None, None


def running_origin(paths: ServicePaths) -> str | None:
    return management._origin(paths)


def open_running(
    paths: ServicePaths, spec: WebShellLaunchSpec, *, open_url: Callable[[str], None]
) -> bool:
    require_no_registration_update(paths)
    if runner.read_state(paths)["reason"] == runner.REBIND_INCOMPLETE:
        raise DesktopServiceError(runner.REBIND_INCOMPLETE)
    registered = require_same_selection(paths, spec)
    if not registered and runner.read_state(paths)["reason"] == runner.UPDATE_REVIEW_PENDING:
        raise DesktopServiceError("storage_review_required")
    state, origin = _foreground(paths)
    if state == "starting":
        raise DesktopServiceError("service_busy")
    if origin is not None and registered:
        load(paths).verify_release()
    if origin is None and registered:
        origin = management.start(paths)["origin"]
    if origin is None:
        return False
    from branespace.app.services.extensions.management.lifecycle.preparation_claim import (
        native_preparation_launch,
    )

    preparation = native_preparation_launch(paths.home, shell_origin=origin)
    if not registered and preparation is None:
        management.remember(paths, spec, attached_origin=origin)
    open_url(preparation or origin)
    return True


def storage_review_spec(paths: ServicePaths, spec: WebShellLaunchSpec) -> WebShellLaunchSpec:
    """Explicit native entry into ADR-175's existing temporary setup authority.

    Verify the selected app before stopping anything. Opening the review neither
    migrates storage nor replaces a registration; its browser operation owns the
    exact database decision and exclusive maintenance custody.
    """
    require_no_registration_update(paths)
    if runner.read_state(paths)["reason"] == runner.REBIND_INCOMPLETE:
        raise DesktopServiceError(runner.REBIND_INCOMPLETE)
    if spec.app_home != paths.home or spec.storage_setup or spec.rebind_origin:
        raise DesktopServiceError("installation_changed")
    registered = require_same_selection(paths, spec)
    verify_web_shell_release(
        **{key: getattr(spec, key) for key in RELEASE_FILES},
        expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
    )
    if registered:
        management.stop(paths)
    stop_foreground(paths)
    return replace(spec, storage_setup=True)


def _require_origin_rebind_state(
    paths: ServicePaths,
    spec: WebShellLaunchSpec,
    *,
    expected_installation_id: str | None = None,
    installed_runtime: object | None = None,
) -> tuple[str, DesktopSelection | None]:
    from branespace.app.runtime.custody.homebrew.checkpoint import handoff_pending
    from branespace.app.runtime.web_shell.processes import pending_record_preparation

    if handoff_pending(paths):
        raise DesktopServiceError("homebrew_repair_required")
    require_no_registration_update(paths)
    state = runner.read_state(paths)
    if state["reason"] == runner.UPDATE_REVIEW_PENDING:
        raise DesktopServiceError("storage_review_required")
    if state["reason"] == runner.REGISTRATION_RETIRING:
        raise DesktopServiceError("package_registration_retiring")
    retry = state["reason"] == runner.REBIND_INCOMPLETE
    if state["state"] != "needs_attention" or not (
        retry or state["reason"] == runner.ORIGIN_IN_USE
    ):
        raise DesktopServiceError("origin_rebind_not_required")
    try:
        selected = load(paths)
    except FileNotFoundError:
        if retry:
            raise DesktopServiceError("registration_changed") from None
        selected = None
    if selected is not None:
        if selected.interpreter != runtime_path(sys.executable):
            raise DesktopServiceError("interpreter_changed")
        if selected.spec != spec:
            raise DesktopServiceError("registration_changed")
        management.require_participant(paths, selected)
        shared = SharedPackageRegistration.for_selection(paths, selected)
        if shared is not None:
            shared.require_active()
    config = paths.home / "config"
    metadata = (
        (
            load_installed_runtime_metadata(paths.home)
            if installed_runtime is None
            else installed_runtime
        )
        if (installed_runtime is not None or config.exists() or config.is_symlink())
        else None
    )
    if metadata is None or not (metadata.initial_pairing_issued or retry):
        raise DesktopServiceError("interactive_setup_required")
    if selected is not None and metadata.installation_id != selected.installation_id:
        raise DesktopServiceError("installation_changed")
    if (
        expected_installation_id is not None
        and metadata.installation_id != expected_installation_id
    ):
        raise DesktopServiceError("installation_changed")
    if management._runner_active(paths):
        raise DesktopServiceError("service_busy")
    if pending_record_preparation(paths.home) is not None:
        raise DesktopServiceError("plugin_preparation_failed")
    return metadata.installation_id, selected


def origin_rebind_spec(
    paths: ServicePaths, spec: WebShellLaunchSpec, *, confirmed: bool = False
) -> tuple[WebShellLaunchSpec, Callable[[object], None]]:
    """Explicit confirmed recovery for an occupied/unavailable saved Shell origin.

    Refuses healthy, active, retiring or pending homes without stopping anything.
    """
    if type(confirmed) is not bool or not confirmed:
        raise DesktopServiceError("origin_rebind_confirmation_required")
    if spec.app_home != paths.home or spec.storage_setup or spec.rebind_origin:
        raise DesktopServiceError("installation_changed")
    with locked(paths.directory / "operator.lock"):
        installation_id, selected = _require_origin_rebind_state(paths, spec)
        if running_origin(paths) is not None:
            raise DesktopServiceError("foreground_runtime_active")
    verify_web_shell_release(
        **{key: getattr(spec, key) for key in RELEASE_FILES},
        expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
    )

    def before_mutation(installed_runtime: object) -> None:
        with locked(paths.directory / "operator.lock"):
            _, current = _require_origin_rebind_state(
                paths,
                spec,
                expected_installation_id=installation_id,
                installed_runtime=installed_runtime,
            )
            # Preserve a retry for an exact desktop selection through interrupted
            # revocation or initial pairing. A quiet login must never perform it.
            if current != selected:
                raise DesktopServiceError("registration_changed")
            if selected is not None:
                runner.record(
                    paths, "needs_attention", attempts=[], reason=runner.REBIND_INCOMPLETE
                )

    return replace(spec, rebind_origin=True), before_mutation


def record_origin_in_use(paths: ServicePaths) -> None:
    config = paths.home / "config"
    metadata = (
        load_installed_runtime_metadata(paths.home)
        if config.exists() or config.is_symlink()
        else None
    )
    if metadata is None or not metadata.initial_pairing_issued:
        return
    paths.prepare(login=False)
    with locked(paths.directory / "operator.lock"):
        if runner.read_state(paths)["reason"] not in {
            runner.UPDATE_REVIEW_PENDING,
            runner.REGISTRATION_RETIRING,
        }:
            runner.record(paths, "needs_attention", attempts=[], reason=runner.ORIGIN_IN_USE)


def disable_background(paths: ServicePaths, spec: WebShellLaunchSpec) -> None:
    """Settle the selected login job and retain its ordinary update participation."""
    try:
        load(paths)
    except FileNotFoundError:
        return
    with registration_locked(paths.directory.parent), locked(paths.directory / "operator.lock"):
        require_no_registration_update(paths)
        if runner.read_state(paths)["reason"] == runner.REBIND_INCOMPLETE:
            _, selected = _require_origin_rebind_state(paths, spec)
            assert selected is not None
            login = not update_only(paths, selected)
        else:
            login = require_same_selection(paths, spec)
            selected = load(paths)
        if not login:
            try:
                management.require_no_login_definition(paths, selected)
            except DesktopServiceError as error:
                if str(error) != "registration_changed":
                    raise
                # Resume an interrupted Disable only for the exact saved login job.
                management.manager(paths).require_definition(selected)
            else:
                return
        management._stop(paths)
        stop_foreground(paths)
        if runner.read_state(paths)["reason"] == runner.REGISTRATION_RETIRING:
            # Finish a removal that the prior release already started.
            management._remove_registration(paths)
        else:
            management.disable_login(paths, selected)


def resume_background(paths: ServicePaths, spec: WebShellLaunchSpec) -> dict[str, object]:
    """Explicitly return a reviewed instance to its unchanged login registration."""
    if runner.read_state(paths)["reason"] == runner.REBIND_INCOMPLETE:
        raise DesktopServiceError(runner.REBIND_INCOMPLETE)
    if not require_same_selection(paths, spec):
        raise DesktopServiceError("service_registration_required")
    with locked(paths.directory / "operator.lock"):
        require_no_registration_update(paths)
        if not require_same_selection(paths, spec):
            raise DesktopServiceError("service_registration_required")
        select(spec)  # Exact installed release/home, before stopping the foreground.
        # Failed or unsettled maintenance cannot finish; release the readiness
        # owner before stopping the foreground and handing off to the service.
        with select_core_storage(paths.home):
            pass
        stop_foreground(paths)
        if runner.read_state(paths)["reason"] == runner.UPDATE_REVIEW_PENDING:
            runner.record(paths, "stopped", attempts=[])
        return management._start(paths, management.manager(paths))


def _update_selection(
    paths: ServicePaths, spec: WebShellLaunchSpec
) -> tuple[DesktopSelection, DesktopSelection]:
    old = load(paths)
    old.require_runtime()
    # This bounded handoff changes only the release envelope at the same paths.
    # Moved apps, catalogs, homes and interpreters need a different explicit flow.
    if (
        spec == old.spec
        or replace(
            old.spec,
            expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
        )
        != spec
    ):
        raise DesktopServiceError("registration_changed")
    management.require_participant(paths, old)
    if update_only(paths, old) and SharedPackageRegistration.for_selection(paths, old) is not None:
        # A shared native update owns the protected receipt and its private
        # registration transition. Manually exchanged files confer neither.
        raise DesktopServiceError("package_owner_repair_required")
    return old, replace(old, spec=spec)


def _update_digest(old: DesktopSelection, replacement: DesktopSelection) -> str:
    return hashlib.sha256(
        json_bytes({"old": old.payload(), "replacement": replacement.payload()})
    ).hexdigest()


def app_update_review_spec(
    paths: ServicePaths, spec: WebShellLaunchSpec, *, expected_update: str | None
) -> WebShellLaunchSpec:
    """Explicitly re-register a replaced app, then enter existing storage review."""
    if type(expected_update) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected_update):
        raise DesktopServiceError("update_selection_changed")
    with registration_locked(paths.directory.parent), locked(paths.directory / "operator.lock"):
        require_no_registration_update(paths)
        old, replacement = _update_selection(paths, spec)
        if _update_digest(old, replacement) != expected_update:
            raise DesktopServiceError("update_selection_changed")
        replacement.verify_release()
        if not update_only(paths, old):
            management._stop(paths)
        stop_foreground(paths)
        # Settlement may take time: do not publish against changed installation
        # identity, source files, or an out-of-band registration replacement.
        if load(paths) != old:
            raise DesktopServiceError("update_selection_changed")
        replacement.verify_release()
        # Persist the stop latch first. Interrupted publication leaves either
        # old or new selection held, never a new selection eligible for login.
        runner.record(paths, "needs_attention", attempts=[], reason=runner.UPDATE_REVIEW_PENDING)
        write_bytes(paths.selection, json_bytes(replacement.payload()), replace=True)
    return replace(spec, storage_setup=True)


def has_active_browser_binding(paths: ServicePaths, spec: WebShellLaunchSpec) -> bool:
    """Read-only check whether the selected workspace has a committed browser binding."""
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    require_no_registration_update(paths)
    if spec.app_home != paths.home:
        raise DesktopServiceError("installation_changed")
    config = paths.home / "config"
    if not config.exists() and not config.is_symlink():
        return False
    metadata = load_installed_runtime_metadata(paths.home)
    if metadata is None or not metadata.initial_pairing_issued:
        return False
    try:
        with select_core_storage(paths.home) as storage:
            bindings = storage.browser_binding_storage().list_for_installation(
                metadata.installation_id
            )
    except CoreStorageUnavailable:
        return False
    return any(
        binding.installation_id == metadata.installation_id
        and binding.shell_origin == metadata.shell_origin
        and binding.lifecycle_state == "active"
        for binding in bindings
    )


def enable_background(paths: ServicePaths, spec: WebShellLaunchSpec) -> dict[str, object]:
    """An explicit native Finish action settles first launch, then registers it.

    An issued URL is insufficient: require a committed active browser binding
    before invalidating the initial launch's ephemeral pairing authority.
    """
    require_no_registration_update(paths)
    if runner.read_state(paths)["reason"] == runner.REBIND_INCOMPLETE:
        raise DesktopServiceError(runner.REBIND_INCOMPLETE)
    if require_same_selection(paths, spec):
        if runner.read_state(paths)["reason"] == runner.REGISTRATION_RETIRING:
            raise DesktopServiceError("package_registration_retiring")
        shared = SharedPackageRegistration.for_selection(paths, load(paths))
        if shared is not None and shared.phase() in {None, "preparing", "interrupted"}:
            select(spec)
            stop_foreground(paths)
            return management.install(paths, spec)
        return management.start(paths)
    selected = select(spec)  # Exact release and prepared identity before any stop.
    metadata = load_installed_runtime_metadata(paths.home)
    assert metadata is not None
    with select_core_storage(paths.home) as storage:
        bindings = storage.browser_binding_storage().list_for_installation(selected.installation_id)
    if not any(
        binding.installation_id == selected.installation_id
        and binding.shell_origin == metadata.shell_origin
        and binding.lifecycle_state == "active"
        for binding in bindings
    ):
        raise DesktopServiceError("browser_pairing_required")
    stop_foreground(paths)
    # A competing operator must not turn this Finish into a different install.
    selected.require_home()
    return management.install(paths, spec)


def stop_foreground(paths: ServicePaths) -> None:
    try:
        result = request_installed_runtime_control(
            paths.home, WebShellControlRequest.create("shutdown")
        )
    except WebShellControlUnavailableError:
        # An absent endpoint is not settlement: retain the runtime-lock check.
        # Setup accepts shutdown before it can report normal Core readiness.
        wait_for_web_shell_runtime_exit(paths.home)
        return
    if result.state != "ok":
        raise DesktopServiceError("service_stop_unverified")
    wait_for_web_shell_runtime_exit(paths.home)


def launch_application_update(resources: Path, *, expected_proposal: str | None) -> dict:
    """Hand an exact reviewed offer to the native installation owner, without a home."""
    if sys.platform == "win32":
        from .windows import launch_application_update as windows_update

        return windows_update(resources, expected_proposal=expected_proposal)
    result = {"state": "update_launch", "status": "failed"}
    if sys.platform != "linux" or os.getuid() == 0:
        return result
    from branespace.app.runtime.inspection.application_updates import select_update

    try:
        if resources != Path("/opt/branespace") or not os.environ.get("DISPLAY"):
            raise DesktopServiceError("invalid_app_bundle")
        executable = resources / "bin/branespace"
        terminal, broker = Path("/usr/bin/xterm"), Path("/usr/bin/pkexec")
        for path in (executable, terminal, broker):
            inputs.directory(path.parent)
            info = path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != 0
                or info.st_mode & 0o022
                or not info.st_mode & 0o111
                or any(parent.lstat().st_uid != 0 for parent in path.parents)
            ):
                raise DesktopServiceError("invalid_app_bundle")
        observation = select_update(resources, expected_proposal=expected_proposal)
        if observation.get("status") != "selected":
            return result
        owner = observation["distribution"]["installation_owner"]
        if observation["distribution"]["platform"] != "linux" or owner not in {"apt", "dnf"}:
            return result
        candidate = observation["candidate"]
        # /proc's start tick identifies this desktop lifetime even if its PID is reused.
        proc = Path("/proc/self/stat").read_text()
        birth = proc[proc.rindex(")") + 2 :].split()[19]
        if not birth.isascii() or not birth.isdecimal():
            return result
        arguments = [
            str(terminal),
            "-hold",
            "-T",
            "Branespace Update",
            "-e",
            str(broker),
            str(executable),
            "--branespace-reviewed-update",
            owner,
            candidate["package_version"],
            candidate["delivery"]["sha256"].removeprefix("sha256:"),
            candidate["compatibility_sha256"].removeprefix("sha256:"),
            observation["configuration_sha256"].removeprefix("sha256:"),
            str(os.getpid()),
            birth,
            "v1",
        ]
        # No app lease or credential reaches the terminal. The privileged program
        # reconstructs its own closed manager environment after OS authorization.
        import pwd

        environment = {
            key: os.environ[key]
            for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
            if key in os.environ
        }
        environment.update(
            HOME=pwd.getpwuid(os.getuid()).pw_dir, PATH="/usr/bin:/bin", LANG="C.UTF-8"
        )
        process = subprocess.Popen(
            arguments,
            cwd="/",
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
        # The updater may wait for this desktop to exit. Reap an earlier exit without blocking it.
        threading.Thread(target=process.wait, daemon=True).start()
        return {"state": "update_launch", "status": "launched"}
    except AttributeError, DesktopServiceError, OSError, ValueError, KeyError, TypeError:
        return result
