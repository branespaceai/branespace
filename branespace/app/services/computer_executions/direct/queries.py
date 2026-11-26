from __future__ import annotations

import re
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from uuid import RFC_4122, UUID

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourceCatalog,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    revalidate_computer_execution_operation_record,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionOperationInspection,
    revalidate_computer_execution_operation_inspection,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
    parse_computer_resource_inspection_record,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
)

__all__ = (
    "COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON",
    "ComputerExecutionQueryUnavailableError",
    "durable_quarantined_computer_resource_lock_ids",
    "get_quarantining_computer_execution_for_physical_resource",
    "inspect_computer_execution_operation",
    "list_mounted_computer_resources",
)

COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON = "computer execution query is unavailable."

_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)


class ComputerExecutionQueryUnavailableError(RuntimeError):
    """A fixed, non-echoing computer-execution query failure."""

    def __init__(self) -> None:
        super().__init__(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<ComputerExecutionQueryUnavailableError>"


def list_mounted_computer_resources(
    *,
    home: Path | None,
    catalog: MountedComputerResourceCatalog,
    storage_provider: ConversationStorageProvider,
) -> tuple[ComputerResourceInspectionRecord, ...]:
    """List only safe mounted descriptors with authoritative quarantine applied."""

    durable_quarantine_ids = durable_quarantined_computer_resource_lock_ids(
        home=home, storage_provider=storage_provider
    )
    try:
        records = catalog.inspection_records(
            durable_quarantined_physical_resource_lock_ids=durable_quarantine_ids,
        )
        return _safe_resource_inspection_snapshot(records)
    except Exception:
        raise ComputerExecutionQueryUnavailableError() from None


def durable_quarantined_computer_resource_lock_ids(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    storage_session=None,
) -> tuple[str, ...]:
    """Read canonical quarantine in the supplied storage snapshot."""
    try:
        with (
            (
                storage_provider.session(readonly=True)
                if storage_session is None
                else nullcontext(storage_session)
            ) as session,
            session.read_snapshot() if storage_session is None else nullcontext(),
        ):
            session.require_coherent_read()
            snapshot = _durable_quarantine_snapshot(
                session.computer_quarantine.list_quarantining_physical_resource_lock_ids()
            )
    except Exception:
        raise ComputerExecutionQueryUnavailableError() from None
    return snapshot


def inspect_computer_execution_operation(
    *,
    home: Path | None,
    operation_id: str,
    storage_provider: ConversationStorageProvider,
) -> ComputerExecutionOperationInspection | None:
    """Inspect one event-backed operation through a fresh database connection."""

    try:
        exact_operation_id = _canonical_uuid(operation_id)
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            store = session.computer_executions
            inspection = store.inspect_operation(exact_operation_id)
    except Exception:
        raise ComputerExecutionQueryUnavailableError() from None

    if inspection is None:
        return None
    try:
        return revalidate_computer_execution_operation_inspection(inspection)
    except Exception:
        raise ComputerExecutionQueryUnavailableError() from None


def get_quarantining_computer_execution_for_physical_resource(
    *,
    home: Path | None,
    physical_resource_lock_id: str,
    storage_provider: ConversationStorageProvider,
) -> ComputerExecutionOperationRecord | None:
    """Read the unresolved operation that conservatively quarantines one lock."""

    try:
        exact_lock_id = _sha256_digest(physical_resource_lock_id)
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            store = session.computer_executions
            operation = store.get_unresolved_operation_by_physical_resource_lock(exact_lock_id)
    except Exception:
        raise ComputerExecutionQueryUnavailableError() from None

    if operation is None:
        return None
    try:
        return revalidate_computer_execution_operation_record(operation)
    except Exception:
        raise ComputerExecutionQueryUnavailableError() from None


def _durable_quarantine_snapshot(value: object) -> tuple[str, ...]:
    if type(value) is not tuple:
        raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
    snapshot = value
    if any(
        type(lock_id) is not str or _SHA256_DIGEST_PATTERN.fullmatch(lock_id) is None
        for lock_id in snapshot
    ):
        raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
    if len(snapshot) != len(set(snapshot)):
        raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
    return snapshot


def _safe_resource_inspection_snapshot(
    value: object,
) -> tuple[ComputerResourceInspectionRecord, ...]:
    if type(value) is not tuple or len(value) > COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS:
        raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
    safe_records: list[ComputerResourceInspectionRecord] = []
    for record in value:
        if type(record) is not ComputerResourceInspectionRecord:
            raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
        snapshot = parse_computer_resource_inspection_record(record.payload)
        if snapshot != record:
            raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
        safe_records.append(snapshot)
    return tuple(safe_records)


def _sha256_digest(value: object) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
    return value


def _canonical_uuid(value: Any) -> str:
    if type(value) is not str:
        raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
    try:
        parsed = UUID(value)
    except AttributeError, ValueError:
        raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON) from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
    return value
