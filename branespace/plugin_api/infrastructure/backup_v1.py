"""Personal selected-database backup and recovery under native-owner custody.

These contracts grant no maintenance or restoration authority by themselves. The host must
hold stopped-runtime maintenance and the separate history anchor through enrollment,
capture, object/configuration verification and durable manifest publication.
Native connections, snapshots, utility arguments and credentials stay in the adapter.
"""

from contextlib import AbstractContextManager
from pathlib import Path
from typing import Protocol

from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreRestoreRetention,
    CoreStorageFingerprint,
    CoreStorageRecovery,
    CoreStorageRevision,
)
from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup, CoreStorageRestoreLease


class PersonalCoreStorageBackup(Protocol):
    def enroll_anchor(self, enrollment: CoreAnchorEnrollment) -> CoreHistoryAdmission:
        """Publish/read back the exact host-staged initial anchor; never choose one."""
        ...

    def capture(
        self,
        *,
        expected_history: CoreHistoryAdmission,
        native_tool_directory: Path | None,
        archive_path: Path,
        boundary: tuple[str, str, int] | None = None,
    ) -> AbstractContextManager[CapturedCoreBackup]:
        """Hold native exclusion until the host finishes all backup domains.

        A yielded capture is database evidence, not a complete recoverable backup.
        Unsupported schemas/tools, a managed namespace or mismatched exact history
        fail closed. Capture may leave an incomplete output after failure; it cannot
        be adopted as a completed archive or retried at that path implicitly.
        """
        ...


class PersonalCoreStorageRestoration(Protocol):
    """Native replacement under separate stopped-owner and closed-anchor custody.

    The host fixes the exact intent, preserves the current tail and authorizes
    replacement separately from backup. No managed namespace is created. Personal
    transitions use zero for the shared transition's managed-generation field.
    Native connections, utilities and schema validation remain in the adapter.
    """

    def recovery_plan(
        self, *, source_revision: CoreStorageRevision, fingerprint: CoreStorageFingerprint
    ) -> CoreStorageRecovery | None:
        """Declare the exact supported route; None means the unchanged revision.

        This grants no replacement authority. The host must still verify immutable
        archive/configuration bytes and bind the returned provenance in its intent.
        Unsupported earlier schemas fail before replacement.
        """
        ...

    def verify_backup(
        self,
        *,
        native_tool_directory: Path | None,
        archive_path: Path,
        archive_digest: str,
        fingerprint: CoreStorageFingerprint,
        tool_version: str,
        recovery: CoreStorageRecovery | None = None,
    ) -> CoreStorageFingerprint:
        """Validate the native artifact without replacing or adopting a database."""
        ...

    def prepare_recovery(
        self,
        *,
        native_tool_directory: Path | None,
        archive_path: Path,
        archive_digest: str,
        fingerprint: CoreStorageFingerprint,
        tool_version: str,
        recovery: CoreStorageRecovery,
        prepared_archive_path: Path,
    ) -> CoreStorageRecovery:
        """Prepare a separate native archive, never replace the selected database.

        The exact declared plan must be returned with verified prepared facts.
        The host retains exclusive maintenance; existing/partial output cannot be
        adopted or retried implicitly. Original archive bytes remain unchanged.
        This is called only for a plan explicitly requiring schema preparation.
        """
        ...

    def verify_recovery_preparation(
        self,
        *,
        native_tool_directory: Path | None,
        archive_path: Path,
        fingerprint: CoreStorageFingerprint,
        recovery: CoreStorageRecovery,
    ) -> CoreStorageFingerprint:
        """Read back the exact prepared archive under its fixed source/target plan."""
        ...

    def current_history(
        self, *, transition: CoreHistoryTransition | None = None
    ) -> CoreHistoryAdmission:
        """Observe a candidate for comparison with an independently fixed intent."""
        ...

    def restoration(
        self, *, expected_fingerprint: CoreStorageFingerprint, transition: CoreHistoryTransition
    ) -> AbstractContextManager[CoreStorageRestoreLease]:
        """Hold native exclusion through replacement and canonical publication."""
        ...

    def verify_publication(
        self, admission: CoreHistoryAdmission, retention: CoreRestoreRetention
    ) -> None:
        """Read back canonical history and exclusions before host admission opens."""
        ...
