"""Native-owner capture of the selected personal store and its matching files."""

import os
from pathlib import Path

from branespace.app.runtime.storage.backup_archive import (
    CoreBackupManifest,
    create_archive_directory,
    prepare_backup_manifest,
    publish_manifest,
    read_retained_manifest,
)
from branespace.app.runtime.storage.backup_configuration import (
    capture_configuration,
    current_configuration,
    verify_configuration,
)
from branespace.app.runtime.storage.selection import _selected_provider
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.history import (
    exclusive_history,
    read_history_binding,
    stage_history_anchor,
)
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_maintenance,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def create_personal_backup(
    *,
    home: Path,
    directory: Path,
    admission_directory: Path | None = None,
    native_tool_directory: Path | None = None,
    vault: BootCredentialResolver | None = None,
) -> CoreBackupManifest:
    """Capture a stopped personal instance; neither stop processes nor restore data."""
    home = resolve_home(home)
    with personal_storage_maintenance(home) as custody:
        return create_personal_backup_under_maintenance(
            home=home,
            custody=custody,
            directory=directory,
            admission_directory=admission_directory,
            native_tool_directory=native_tool_directory,
            vault=vault,
        )


def create_personal_backup_under_maintenance(
    *,
    home: Path,
    custody: StorageMaintenanceCustody,
    directory: Path,
    admission_directory: Path | None = None,
    native_tool_directory: Path | None = None,
    vault: BootCredentialResolver | None = None,
) -> CoreBackupManifest:
    """The update/native owner keeps its existing exclusion through durable publication.

    A completed capture is not evidence that an adapter's replacement route has
    been exercised. Schema-changing updates must separately require that route.
    """
    require_storage_maintenance(custody, home)
    selected = capture_settled_binding(home)
    provider = _selected_provider(selected, home, fresh=True)
    services = provider.compose(home, selected, vault)
    backup = services.backup
    if backup is None:
        raise CoreStorageUnavailable("Selected storage does not yet support personal backup.")
    return _create_selected_backup_under_maintenance(
        home=home,
        custody=custody,
        selected=selected,
        backup=backup,
        directory=directory,
        admission_directory=admission_directory,
        native_tool_directory=native_tool_directory,
    )


def _create_selected_backup_under_maintenance(
    *, home, custody, selected, backup, directory, admission_directory, native_tool_directory
):
    """Compose a checked adapter capture with private files/configuration and anchor.

    Ordinary capture uses the selected artifact. An exact update may instead use
    the candidate's declared prior-schema capture port; callers verify that route.
    """
    require_storage_maintenance(custody, home)
    if os.name not in {"posix", "nt"}:
        raise CoreStorageUnavailable("Personal backup archive custody is unsupported on this host.")
    # Constructing a selected factory validates its non-secret boot coordinates.
    # No directory walk copies arbitrary configuration, secrets or trust records.
    current_configuration(home, selected)
    binding = read_history_binding(home, selected.identity)
    if binding is None:
        if admission_directory is None:
            raise CoreStorageUnavailable("First backup requires independent recovery custody.")
        binding = stage_history_anchor(
            home, custody=custody, identity=selected.identity, directory=admission_directory
        )
    elif (
        admission_directory is not None and str(admission_directory) != binding.descriptor.directory
    ):
        raise CoreStorageUnavailable("Backup must retain the enrolled recovery directory.")
    with exclusive_history(home, custody=custody, binding=binding) as anchor:
        state = anchor.inspect()
        if state.phase == "enrolling":
            admission = backup.enroll_anchor(binding.descriptor.enrollment)
            binding = anchor.publish_admission(admission)
        elif state.phase != "ready" or state.admission != binding.admission:
            raise CoreStorageUnavailable("An unresolved restoration must be settled first.")
        manifest, _ = capture_personal_archive(
            home=home,
            custody=custody,
            selected=selected,
            backup=backup,
            binding=binding,
            directory=directory,
            native_tool_directory=native_tool_directory,
        )
        anchor.retain_backup(manifest.receipt())
        if read_retained_manifest(directory, anchor) != manifest:
            raise CoreStorageUnavailable("Backup publication was not confirmed.")
        return manifest


def capture_personal_archive(
    *, home, custody, selected, backup, binding, directory, native_tool_directory, boundary=None
):
    """Capture under already-held host/anchor custody; caller retains the final receipt."""
    require_storage_maintenance(custody, home)
    initial_configuration = current_configuration(home, selected)
    create_archive_directory(directory, home, Path(binding.descriptor.directory))
    with backup.capture(
        expected_history=binding.admission,
        native_tool_directory=native_tool_directory,
        archive_path=directory / "core.dump",
        boundary=boundary,
    ) as captured:
        configuration = capture_configuration(home, directory, selected)
        manifest, retention = prepare_backup_manifest(
            home=home,
            revision=selected.admitted_revision,
            history=binding.admission,
            captured=captured,
            directory=directory,
            configuration=configuration,
            boundary=boundary,
        )
        if (
            verify_configuration(directory, configuration, selected.admitted_revision)
            != initial_configuration
            or current_configuration(home, selected) != initial_configuration
        ):
            raise CoreStorageUnavailable("Boot configuration changed during backup.")
        require_storage_maintenance(custody, home)
        # Publication is a candidate until adapter exit confirms native custody.
        publish_manifest(directory, manifest)
    require_storage_maintenance(custody, home)
    return manifest, retention
