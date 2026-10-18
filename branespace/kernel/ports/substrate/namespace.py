"""Managed namespace fencing; independent of identity and database engines."""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreRestoreRetention,
    CoreStorageFingerprint,
    CoreStorageRevision,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import TransactionScope

type NamespacePhase = Literal["ready", "draining", "migrating", "recovery"]


class NamespaceAdmissionError(RuntimeError):
    """The exact namespace cannot currently authorize ordinary work."""


@dataclass(frozen=True, slots=True)
class NamespaceStamp:
    store_id: str
    history_id: str
    generation: int

    def __post_init__(self) -> None:
        for value in (self.store_id, self.history_id):
            if type(value) is not str or str(UUID(value)) != value:
                raise ValueError("Namespace identities must be canonical UUIDs.")
        if type(self.generation) is not int or self.generation < 0:
            raise ValueError("Namespace generation must be a nonnegative integer.")


class ManagedRuntimeHandle(Protocol):
    """A bounded permit must surround the entire transaction/disclosure.

    Admission is neither authentication nor resource authority. Those checks
    still run inside the admitted transaction before materializing a response.
    Call validate_transaction after the serialized writer gate: a permit issued
    before waiting for that gate is not proof that its namespace remains ready.
    This first managed profile does not authorize disclosure from old snapshots.
    Never retain a permit around network calls or external execution.
    """

    @property
    def stamp(self) -> NamespaceStamp: ...

    def admission(self, session: ConversationStorageSession) -> AbstractContextManager[None]: ...

    def validate_transaction(
        self, session: ConversationStorageSession, scope: TransactionScope
    ) -> None:
        """Recheck after the actual writer gate, before membership/resource checks."""
        ...

    def close(self) -> None:
        """Release retained ownership; permitted after admission has been withdrawn."""
        ...


class ManagedNamespace(Protocol):
    """Privileged lifecycle for a captured managed destination and history.

    Initial provisioning, runtime service custody and independent operator permits
    remain distinct. Every implementation supplies the native exclusion and current
    history/generation proof required by its handles. Restore has separate custody.
    """

    def provision(self) -> NamespaceStamp: ...

    def provision_runtime_access(self) -> None: ...

    def start_service(self) -> ManagedRuntimeHandle: ...

    def operator_admission(self) -> ManagedRuntimeHandle: ...

    def drain(self) -> NamespaceStamp: ...

    def resume_after_drain(self) -> NamespaceStamp: ...

    def inspect(self) -> tuple[NamespaceStamp, NamespacePhase]: ...


class ManagedStorageMaintenance(Protocol):
    """Privileged persistence for one captured managed provider revision.

    The host owns independent operator admission, intent publication and external
    history exclusion. The adapter owns native revision proof, migration resources
    and the transaction/DDL barrier. No connection or migration session escapes.
    Merely constructing this port neither reads credentials nor opens storage.
    """

    def require_recorded_revision(self) -> None:
        """Prove the captured admission without requiring the target schema to be applied."""
        ...

    def migration_digest(self) -> str:
        """Identify the adapter's current checksummed forward migration resources."""
        ...

    def maintain(
        self, before: CoreStorageRevision, migration_digest: str, *, repair: bool = False
    ) -> int:
        """Advance from the exact predecessor to this port's captured revision.

        Enter only an explicitly drained namespace, or its exact pending recovery,
        under native exclusion intersecting every ordinary transaction. Retain that
        exclusion through migrations, admission receipt and runtime grants. Failure
        keeps recovery closed; never retry an uncertain mutation automatically.
        """
        ...


@dataclass(frozen=True, slots=True)
class CapturedCoreBackup:
    """Facts from one coherent native capture; the adapter retains its exclusion."""

    fingerprint: CoreStorageFingerprint
    archive_digest: str
    tool_version: str
    retention: CoreRestoreRetention
    object_roster: tuple[tuple[str, str], ...]


class PreparedStorageReplacement(Protocol):
    def replace(self) -> CoreStorageFingerprint:
        """Dispatch at most once, after the host durably enters its exact intent.

        An uncertain outcome never authorizes retry. The prepared archive remains
        immutable and native exclusion stays owned until its context exits.
        """
        ...


class CoreStorageRestoreLease(Protocol):
    """Native exclusion within independent, closed host restoration custody."""

    def prepare_replacement(
        self,
        *,
        native_tool_directory: Path | None,
        archive_path: Path,
        archive_digest: str,
        fingerprint: CoreStorageFingerprint,
        tool_version: str,
    ) -> AbstractContextManager[PreparedStorageReplacement]:
        """Authenticate and retain exact inputs without dispatching replacement."""
        ...

    def confirm_replacement(self, fingerprint: CoreStorageFingerprint) -> None:
        """Read back the exact candidate; this cannot dispatch a replacement."""
        ...

    def publish_history(
        self, transition: CoreHistoryTransition, retention: CoreRestoreRetention
    ) -> CoreHistoryAdmission:
        """Atomically commit history and permanent-deletion exclusions; remain closed."""
        ...


class ManagedStorageRestoration(Protocol):
    """Adapter-owned same-deployment capture and restoration for a fixed selection.

    Construction performs no I/O. The host separately owns independent operator
    admission, exclusive external anchor custody, the exact intent, review and
    object publication. These ports grant none of that authority. Native handles,
    snapshots, transactions, executable names and command arguments stay private.
    """

    def inspect(self) -> tuple[NamespaceStamp, NamespacePhase]: ...

    def enroll_anchor(
        self, enrollment: CoreAnchorEnrollment, *, departed: NamespaceStamp
    ) -> CoreHistoryAdmission: ...

    def capture(
        self,
        *,
        expected_history: CoreHistoryAdmission,
        departed: NamespaceStamp,
        native_tool_directory: Path | None,
        archive_path: Path,
        boundary: tuple[str, str, int] | None = None,
    ) -> AbstractContextManager[CapturedCoreBackup]:
        """Retain native exclusion through coherent export and host intent closure."""
        ...

    def current_history(self) -> CoreHistoryAdmission:
        """Observe candidate history for host comparison with its fixed restore intent."""
        ...

    def restoration(
        self,
        *,
        expected_history: CoreHistoryAdmission,
        departed: NamespaceStamp,
        recovery: bool = False,
    ) -> AbstractContextManager[CoreStorageRestoreLease]: ...

    def verify_publication(
        self, admission: CoreHistoryAdmission, retention: CoreRestoreRetention
    ) -> None: ...

    def finish_restoration(
        self, transition: CoreHistoryTransition, admission: CoreHistoryAdmission
    ) -> NamespaceStamp:
        """Reopen only after the host publishes objects and matching external admission."""
        ...
