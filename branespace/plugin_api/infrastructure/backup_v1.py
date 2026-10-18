"""Personal selected-database capture under independent native-owner custody.

This contract grants neither maintenance ownership nor restoration. The host must
hold stopped-runtime maintenance and the separate history anchor through enrollment,
capture, object/configuration verification and durable manifest publication.
Native connections, snapshots, utility arguments and credentials stay in the adapter.
"""

from contextlib import AbstractContextManager
from pathlib import Path
from typing import Protocol

from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment, CoreHistoryAdmission
from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup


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
