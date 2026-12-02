"""Native-owner backup with settled shutdown of a registered personal service."""

import hashlib
import re
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from branespace.app.runtime.desktop import management
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    locked,
    read_json,
    registration_locked,
    write_bytes,
)
from branespace.app.runtime.desktop.runner import UPDATE_REVIEW_PENDING, read_state, record
from branespace.app.runtime.desktop.selection import load, paths_for
from branespace.app.runtime.storage.backup_archive import (
    CoreBackupManifest,
    inspect_retained_manifest,
    validate_archive_destination,
)
from branespace.app.runtime.storage.selection import selected_core_binding
from branespace.app.services.backups import personal
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.history import exclusive_history, read_history_binding
from branespace.bootstrap.storage.maintenance import CoreStorageMaintenance, capture_settled_binding
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .handoff import InstanceUpdateGroup
from .registration_update import require_no_registration_update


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
        selection = management.login_selection(paths)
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
            binding = selected_core_binding(home)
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
                if selected_core_binding(home) != binding:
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


def _update_backup_path(attempt, plan):
    return attempt / ("backup-" + plan.before.installation_id + ".json")


def _capture_directory(attempt, value):
    return attempt / ("backup-capture-" + value["capture_ids"][-1])


def stage_update_backups(attempt, plans, scopes):
    """Retain the required prior catalog before stopping or replacing an application.

    An incomplete capture cannot erase this requirement. The independent archive
    receipt is recorded only after native/database/file verification succeeds.
    Capture identities retain every destination; only the final identity can have
    the recorded manifest digest. Earlier identities remain unconfirmed evidence.
    """
    for plan, scope in zip(plans, scopes, strict=True):
        path = _update_backup_path(attempt, plan)
        if scope is not None and (
            scope.intent.before != plan.storage_before or scope.intent.after != plan.storage_after
        ):
            raise DesktopServiceError("storage_selection_changed")
        if scope is None and plan.storage_before != plan.storage_after:
            raise DesktopServiceError("storage_selection_changed")
        write_bytes(
            path,
            json_bytes(
                {
                    "schema": "branespace.update_backup.v2",
                    "registration": plan.evidence(),
                    "maintenance": None
                    if scope is None
                    else scope.intent.to_bytes().decode("ascii"),
                    "source_migration_digest": None
                    if scope is None
                    else scope.storage.applied_migration_digest,
                    "backup_required": scope is not None and scope.storage.database_backup_required,
                    "manifest_digest": None,
                    "capture_ids": [str(uuid4())]
                    if scope is not None and scope.storage.database_backup_required
                    else [],
                }
            ),
        )


def _update_backup_record(attempt, plan, *, expected):
    path = _update_backup_path(attempt, plan)
    value = read_json(path)
    keys = {
        "schema",
        "registration",
        "maintenance",
        "source_migration_digest",
        "backup_required",
        "manifest_digest",
        "capture_ids",
    }
    if (
        not isinstance(value, dict)
        or set(value) != keys
        or value["schema"] != "branespace.update_backup.v2"
        or value["registration"] != plan.evidence()
        or type(value["backup_required"]) is not bool
    ):
        raise DesktopServiceError("update_storage_recovery_required")
    if value["maintenance"] != (None if expected is None else expected.to_bytes().decode("ascii")):
        raise DesktopServiceError("storage_selection_changed")
    captures = value["capture_ids"]
    try:
        if (
            type(captures) is not list
            or any(type(item) is not str or str(UUID(item)) != item for item in captures)
            or len(set(captures)) != len(captures)
            or bool(captures) != value["backup_required"]
        ):
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise DesktopServiceError("update_storage_recovery_required") from None
    source, digest = value["source_migration_digest"], value["manifest_digest"]
    if digest is not None and (
        type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None
    ):
        raise DesktopServiceError("update_storage_recovery_required")
    if expected is None:
        valid = source is None and not value["backup_required"] and digest is None
    else:
        valid = (
            type(source) is str
            and re.fullmatch(r"[0-9a-f]{64}", source) is not None
            and value["backup_required"] == (source != expected.migration_digest)
        )
    if not valid or not value["backup_required"] and digest is not None:
        raise DesktopServiceError("update_storage_recovery_required")
    return value


def capture_update_backups(attempt, consumers, plans, scopes, storage):
    """Capture each required point once under the updater's already-held exclusion."""
    from .storage import capture_selected_core_update_backup

    for consumer, plan, scope in zip(consumers, plans, scopes, strict=True):
        expected = None if scope is None else scope.intent
        value = _update_backup_record(attempt, plan, expected=expected)
        if not value["backup_required"]:
            continue
        if value["manifest_digest"] is not None:
            raise DesktopServiceError("update_storage_recovery_required")
        home = plan.before.spec.app_home
        if (
            consumer.paths.home != home
            or scope.storage.applied_migration_digest != value["source_migration_digest"]
        ):
            raise DesktopServiceError("storage_selection_changed")
        path, destination = _update_backup_path(attempt, plan), _capture_directory(attempt, value)
        history = read_history_binding(home, plan.storage_before.identity)
        manifest = capture_selected_core_update_backup(
            home=home,
            custody=storage[home],
            expected=scope,
            directory=destination,
            admission_directory=None if history else consumer.paths.directory / "recovery",
        )
        if _update_backup_record(attempt, plan, expected=expected) != value:
            raise DesktopServiceError("storage_selection_changed")
        write_bytes(
            path,
            json_bytes({**value, "manifest_digest": manifest.receipt().manifest_digest}),
            replace=True,
        )


def inspect_update_backup(attempt, plan, *, scope=None, publication=None):
    """Read the bound capture journal without claiming that backup completed."""
    if publication is not None and type(publication) is not CoreStorageMaintenance:
        raise DesktopServiceError("storage_selection_changed")
    expected = publication if scope is None else scope.intent
    if publication is not None and publication != expected:
        raise DesktopServiceError("storage_selection_changed")
    value = _update_backup_record(attempt, plan, expected=expected)
    if (
        scope is not None
        and value["source_migration_digest"] != scope.storage.applied_migration_digest
    ):
        raise DesktopServiceError("update_storage_recovery_required")
    return value


def update_backup_arguments(attempt, plan, *, scope=None, publication=None):
    """Read the exact recorded backup; never infer code-only work from changed DDL."""
    value = inspect_update_backup(attempt, plan, scope=scope, publication=publication)
    source = value["source_migration_digest"]
    arguments = {} if source is None else {"source_migration_digest": source}
    if not value["backup_required"]:
        return arguments
    if value["manifest_digest"] is None:
        raise DesktopServiceError("update_storage_recovery_required")
    destination = _capture_directory(attempt, value)
    return {
        **arguments,
        "backup_directory": destination,
        "backup_manifest_digest": value["manifest_digest"],
    }


def recover_update_backups(attempt, consumers, plans, scopes, storage):
    """Explicit repair proves a capture or authorizes one separate recovery point.

    A lost acknowledgement requires retained provenance and fresh verification.
    Without completion proof, retain the earlier capture identity and every byte,
    and record a new destination before starting one capture under fresh custody.
    No partial path is reused, no unknown outcome is reclassified, and failure
    propagates without another attempt. This is never called by automatic restart.
    """
    from .storage import (
        inspect_selected_core_update_under_maintenance,
        verify_selected_core_update_backup,
    )

    for consumer, plan, scope in zip(consumers, plans, scopes, strict=True):
        home = plan.before.spec.app_home
        require_storage_maintenance(storage[home], home)
        if consumer.paths.home != home or capture_settled_binding(home) != plan.storage_before:
            raise DesktopServiceError("storage_selection_changed")
        if plan.storage_before != plan.storage_after:
            current = inspect_selected_core_update_under_maintenance(
                home, before=plan.storage_before, after=plan.storage_after, custody=storage[home]
            )
            current.storage.require_compatible_forward()
            if scope is not None and scope != current:
                raise DesktopServiceError("storage_selection_changed")
            scope = current
        value = inspect_update_backup(attempt, plan, scope=scope)
        if not value["backup_required"]:
            continue
        if value["manifest_digest"] is not None:
            verify_update_backups(attempt, (plan,), (scope,), storage)
            continue
        path, destination = _update_backup_path(attempt, plan), _capture_directory(attempt, value)
        try:
            destination.lstat()
        except FileNotFoundError:
            capture_update_backups(attempt, (consumer,), (plan,), (scope,), storage)
            continue
        binding = read_history_binding(home, plan.storage_before.identity)
        if binding is None:
            raise DesktopServiceError("update_storage_recovery_required")
        with exclusive_history(home, custody=storage[home], binding=binding) as anchor:
            manifest = inspect_retained_manifest(destination, anchor)
        if manifest is None:
            if inspect_update_backup(attempt, plan, scope=scope) != value:
                raise DesktopServiceError("storage_selection_changed")
            # All earlier entries remain unconfirmed. Their native exporters may
            # have produced files; neither their paths nor their receipts change.
            write_bytes(
                path,
                json_bytes({**value, "capture_ids": [*value["capture_ids"], str(uuid4())]}),
                replace=True,
            )
            capture_update_backups(attempt, (consumer,), (plan,), (scope,), storage)
            continue
        digest = manifest.receipt().manifest_digest
        manifest = verify_selected_core_update_backup(
            home,
            custody=storage[home],
            expected=scope.intent,
            directory=destination,
            manifest_digest=digest,
        )
        if manifest.fingerprint.migration_digest != value["source_migration_digest"]:
            raise DesktopServiceError("update_storage_recovery_required")
        if inspect_update_backup(attempt, plan, scope=scope) != value:
            raise DesktopServiceError("storage_selection_changed")
        write_bytes(path, json_bytes({**value, "manifest_digest": digest}), replace=True)


def verify_update_backups(attempt, plans, scopes, storage):
    """Recheck retained archives before an interrupted updater replaces files."""
    from .storage import verify_selected_core_update_backup

    for plan, scope in zip(plans, scopes, strict=True):
        options = update_backup_arguments(attempt, plan, scope=scope)
        if "backup_directory" not in options:
            continue
        home = plan.before.spec.app_home
        manifest = verify_selected_core_update_backup(
            home,
            custody=storage[home],
            expected=scope.intent,
            directory=options["backup_directory"],
            manifest_digest=options["backup_manifest_digest"],
        )
        if manifest.fingerprint.migration_digest != options["source_migration_digest"]:
            raise DesktopServiceError("update_storage_recovery_required")


@contextmanager
def backup_liveness(reply, *, interval=5.0):
    """Keep only the native backup wait alive; all storage work stays on its owner.

    This is a liveness signal, never a progress or completion receipt. A broken
    channel does not interrupt an uncertain database command or authorize retry.
    The final reply follows the joined writer, so framed responses cannot mix.
    """
    stopped, failed = threading.Event(), []

    def pulse():
        while not stopped.wait(interval):
            try:
                reply()
            except Exception as error:
                failed.append(error)
                return

    thread = threading.Thread(target=pulse, name="package-backup-liveness", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()  # reply's transport has its own bounded write deadline.
    if failed:
        raise DesktopServiceError("update_incomplete") from failed[0]
