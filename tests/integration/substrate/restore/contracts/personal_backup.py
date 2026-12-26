"""Personal native backup receipt and custody proofs."""

import hashlib
from unittest.mock import patch

from branespace.app.runtime.storage.backup_archive import read_retained_manifest
from branespace.app.runtime.storage.backup_configuration import verify_configuration
from branespace.app.services.backups import personal
from branespace.bootstrap.storage.history import exclusive_history, read_history_binding
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionError


def require_backup_receipt(case, manifest):
    binding = read_history_binding(case.home, case.selected.binding.identity)
    with (
        personal_storage_maintenance(case.home) as custody,
        exclusive_history(case.home, custody=custody, binding=binding) as anchor,
    ):
        case.assertEqual(read_retained_manifest(case.directory, anchor), manifest)
    configuration = verify_configuration(case.directory, manifest.configuration, manifest.revision)
    case.assertEqual(configuration.destination, case.target.to_bytes())
    case.assertEqual(configuration.binding, case.selected.binding)
    with (case.directory / "core.dump").open("rb") as stream:
        case.assertEqual(hashlib.file_digest(stream, "sha256").hexdigest(), manifest.archive_digest)


def require_failed_export(case, archive):
    with (
        patch.object(
            archive,
            "export_core",
            side_effect=CoreStorageUnavailable("Synthetic export failure."),
        ),
        case.assertRaises(CoreStorageUnavailable),
    ):
        case.create()
    case.assertFalse((case.directory / "manifest.json").exists())


def require_writer_loss(case, adapter, rollback):
    observed = []
    require_open = adapter._PersonalCaptureLease._require_open
    capture_configuration = personal.capture_configuration

    def inspect(lease):
        observed[:] = [lease]
        return require_open(lease)

    def lose_writer(*args, **kwargs):
        result = capture_configuration(*args, **kwargs)
        rollback(observed[0]._transactions._connection)
        return result

    with (
        patch.object(adapter._PersonalCaptureLease, "_require_open", inspect),
        patch.object(personal, "capture_configuration", side_effect=lose_writer),
        case.assertRaises((CoreStorageUnavailable, TransactionError)),
    ):
        case.create()
    binding = read_history_binding(case.home, case.selected.binding.identity)
    with (
        personal_storage_maintenance(case.home) as custody,
        exclusive_history(case.home, custody=custody, binding=binding) as anchor,
        case.assertRaises(CoreStorageUnavailable),
    ):
        read_retained_manifest(case.directory, anchor)
