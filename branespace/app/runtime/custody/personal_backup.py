"""Native-owner backup with settled shutdown of a registered personal service."""

import hashlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

from branespace.app.runtime.desktop import management
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    locked,
    registration_locked,
)
from branespace.app.runtime.desktop.runner import UPDATE_REVIEW_PENDING, read_state, record
from branespace.app.runtime.desktop.selection import load, paths_for
from branespace.app.runtime.storage.backup_archive import (
    CoreBackupManifest,
    validate_archive_destination,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.backups import personal
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.history import read_history_binding
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .registration_update import require_no_registration_update
from .updates import InstanceUpdateGroup


@dataclass(frozen=True)
class PersonalBackupOutcome:
    manifest: CoreBackupManifest
    service_state: Literal["unregistered", "stopped", "running", "needs_attention"]


class BackupPostponed(CoreStorageUnavailable):
    """No backup started because the registered instance could not settle idle."""


def create_backup(
    *,
    home: Path,
    directory: Path,
    admission_directory=None,
    native_tool_directory=None,
    expected_spec=None,
) -> PersonalBackupOutcome:
    """Capture once; restart only a previously running, unchanged registration."""
    home = resolve_home(home)
    arguments = {
        "home": home,
        "directory": directory,
        "admission_directory": admission_directory,
        "native_tool_directory": native_tool_directory,
    }
    try:
        paths = paths_for(home)
        require_no_registration_update(paths)
        selection = load(paths)
    except FileNotFoundError:
        selection = None
    except DesktopServiceError as error:
        if str(error) != "desktop_user_required":
            raise
        selection = None
    if expected_spec is not None and (selection is None or selection.spec != expected_spec):
        raise DesktopServiceError("registration_changed")
    if selection is None:
        return PersonalBackupOutcome(personal.create_personal_backup(**arguments), "unregistered")
    with registration_locked(paths.directory.parent), locked(paths.directory / "operator.lock"):
        require_no_registration_update(paths)
        if load(paths) != selection:
            raise DesktopServiceError("registration_changed")
        if read_state(paths)["reason"] == UPDATE_REVIEW_PENDING:
            raise DesktopServiceError("update_review_required")
        selection.verify_release()
        manager = management.manager(paths)
        manager.require_definition(selection)
        with personal_storage_runtime(home, require_existing=True):
            binding = select_core_storage(home).binding
            history = read_history_binding(home, binding.identity)
            if admission_directory is None and history is None:
                arguments["admission_directory"] = paths.directory / "recovery"
            anchor = (
                Path(history.descriptor.directory) if history else arguments["admission_directory"]
            )
            if (
                admission_directory is not None
                and history is not None
                and admission_directory != anchor
            ):
                raise CoreStorageUnavailable("Backup must retain the enrolled recovery directory.")
        validate_archive_destination(directory, home, anchor)
        running = management._runner_active(paths)
        origin = management._origin(paths)
        if running and origin is None:
            raise BackupPostponed("The installed service is not ready for backup.")
        if not running and origin is not None:
            raise DesktopServiceError("foreground_runtime_active")
        if running:
            _prepare_running(home, selection, binding, directory)
        try:
            if running:
                # No package bytes are replaced: ordinary graceful stop releases
                # the old supervisor, unlike the package-replacement handoff.
                management._stop(paths)
            with (
                locked(paths.directory / "runner.lock"),
                personal_storage_maintenance(home, require_existing=True) as custody,
            ):
                if load(paths) != selection:
                    raise DesktopServiceError("registration_changed")
                if select_core_storage(home).binding != binding:
                    raise CoreStorageUnavailable("The selected database changed before backup.")
                manifest = personal.create_personal_backup_under_maintenance(
                    **arguments, custody=custody
                )
        except BaseException:
            # Enrollment or publication may have started. Keep the failure
            # inspectable, with no retry or claim that a partial archive is valid.
            _needs_attention(paths, "backup_failed")
            raise
        if running:
            try:
                if load(paths) != selection:
                    raise DesktopServiceError("registration_changed")
                management._start(paths, manager)
            except Exception, KeyboardInterrupt:
                _needs_attention(paths, "backup_restart_required")
                # Capture is confirmed even when restart is not. Returning its
                # receipt prevents a caller mistaking this for a failed backup.
                return PersonalBackupOutcome(manifest, "needs_attention")
        return PersonalBackupOutcome(manifest, "running" if running else "stopped")


def _needs_attention(paths, reason):
    state = read_state(paths)
    record(paths, "needs_attention", attempts=state["attempts"], reason=reason)


def _prepare_running(home, selection, binding, directory):
    digest = hashlib.sha256(
        json_bytes(
            {
                "purpose": "personal_backup",
                "registration": selection.payload(),
                "storage": asdict(binding),
                "destination": str(directory),
            }
        )
    ).hexdigest()
    group = InstanceUpdateGroup((home,), update_id=str(uuid4()), selection_digest=digest)
    if group.prepare() != "ready":
        raise BackupPostponed("Active or unavailable work postpones backup.")
    if group.inspect() != "ready":
        group.cancel()
        raise BackupPostponed("The service could not confirm idle preparation.")
