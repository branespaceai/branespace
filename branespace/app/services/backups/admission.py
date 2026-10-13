"""Storage admission for the bounded local-file snapshot v1 format.

The source caller holds personal maintenance custody. Archive callers inspect an
inert, hash-verified payload; neither path resolves credentials or loads a provider
named by archive contents. Native inspection subsequently proves the returned
revision against the captured database itself.
"""

import os
import stat
from pathlib import Path

from branespace.app.runtime.storage.selection import BUNDLED_SQLITE_PROVIDER, FULL_CORE_PROFILE
from branespace.app.services.backups.dtos import NodeSnapshotError
from branespace.bootstrap.storage.files import _read_bindings
from branespace.bootstrap.storage.maintenance import _read_intent
from branespace.data_layer.sqlite.database.snapshot_inspection import CORE_DATABASE_RELATIVE_PATH
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import CORE_STORAGE_CONTRACT


def snapshot_storage_revision(home: Path) -> CoreStorageRevision:
    """Read exact inert selection without creating or opening lock files for writing."""
    descriptor = None
    try:
        descriptor = os.open(
            home / "config", os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        status = os.fstat(descriptor)
        if stat.S_IMODE(status.st_mode) != 0o700 or status.st_uid != os.getuid():
            raise NodeSnapshotError("snapshot storage configuration is not private.")
        _, current = _read_bindings(descriptor)
        maintenance = _read_intent(descriptor)
        if current is None or (maintenance is not None and maintenance.after != current):
            raise NodeSnapshotError("snapshot requires a settled Core storage selection.")
        if (
            current.provider_id,
            current.profile,
            current.contract_id,
            current.destination,
            current.destination_digest,
        ) != (
            BUNDLED_SQLITE_PROVIDER,
            FULL_CORE_PROFILE,
            CORE_STORAGE_CONTRACT,
            CORE_DATABASE_RELATIVE_PATH,
            None,
        ):
            raise NodeSnapshotError(
                "local-file snapshot v1 supports only the bundled personal SQLite profile; "
                "it cannot capture or restore the selected Core storage."
            )
        return current.admitted_revision
    except (OSError, CoreStorageUnavailable) as exc:
        raise NodeSnapshotError(
            "snapshot Core storage selection is invalid or unavailable."
        ) from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
