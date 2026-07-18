from __future__ import annotations

from enum import StrEnum as _StrEnum
from pathlib import Path as _Path

from branespace.app.services.memory_operations.plans import (
    PreparedMemoryObserveParticipant as _PreparedMemoryObserveParticipant,
)
from branespace.app.services.memory_operations.plans import (
    PreparedMemoryRecallParticipant as _PreparedMemoryRecallParticipant,
)
from branespace.data_layer.sqlite.database.manager import database_path as _database_path
from branespace.data_layer.sqlite.permissions.scoped_store import (
    read_scoped_permission_grant_snapshot as _read_scoped_permission_grant_snapshot,
)
from branespace.kernel.domain.memory_operation_authority import (
    MemoryObserveAuthorityScope as _MemoryObserveAuthorityScope,
)
from branespace.kernel.domain.memory_operation_authority import (
    MemoryObserveBinding as _MemoryObserveBinding,
)
from branespace.kernel.domain.memory_operation_authority import (
    MemoryRecallAuthorityScope as _MemoryRecallAuthorityScope,
)
from branespace.kernel.domain.memory_operation_authority import (
    MemoryRecallBinding as _MemoryRecallBinding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME as _MEMORY_OBSERVE_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME as _MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.permissions import RiskClass as _RiskClass
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionGrant as _ScopedPermissionGrant,
)
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionGrantRecord as _ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionGrantStatus as _ScopedPermissionGrantStatus,
)

_MEMORY_OPERATION_AUTHORITY_UNAVAILABLE_REASON = "Memory operation authority unavailable."


class _MemoryOperationAuthorityUnavailable(RuntimeError):
    """Fixed private denial for an absent or non-exact Memory authority grant."""


class _MemoryRecallAuthorityInspectionState(_StrEnum):
    """Closed private result for one exact recall-authority snapshot read."""

    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


def _require_current_memory_observe_authority(
    *,
    app_home: _Path,
    participant: _PreparedMemoryObserveParticipant,
) -> None:
    """Require one current, exact, active HIGH observe grant."""

    try:
        if type(participant) is not _PreparedMemoryObserveParticipant:
            raise ValueError
        binding = participant.binding
        scope = participant.authority_scope
        if (
            type(binding) is not _MemoryObserveBinding
            or type(scope) is not _MemoryObserveAuthorityScope
            or binding.capability_name != _MEMORY_OBSERVE_CAPABILITY_NAME
            or participant.provider.risk_class is not _RiskClass.HIGH
            or scope != _MemoryObserveAuthorityScope.from_binding(binding)
        ):
            raise ValueError
        expected = _ScopedPermissionGrant(
            caller_plugin_id=binding.caller_plugin_id,
            capability_name=_MEMORY_OBSERVE_CAPABILITY_NAME,
            risk_class=_RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
        _require_exact_memory_authority(
            app_home=app_home,
            expected=expected,
            scope=scope.payload,
        )
    except Exception:
        raise _memory_authority_unavailable() from None


def _require_current_memory_recall_authority(
    *,
    app_home: _Path,
    participant: _PreparedMemoryRecallParticipant,
) -> None:
    """Require one current, exact, active HIGH recall grant."""

    try:
        state = _inspect_current_memory_recall_authority(
            app_home=app_home,
            participant=participant,
        )
        if state is not _MemoryRecallAuthorityInspectionState.READY:
            raise ValueError
    except Exception:
        raise _memory_authority_unavailable() from None


def _inspect_current_memory_recall_authority(
    *,
    app_home: _Path,
    participant: _PreparedMemoryRecallParticipant,
) -> _MemoryRecallAuthorityInspectionState:
    """Inspect one exact recall grant without collapsing denial into read failure."""

    try:
        if type(participant) is not _PreparedMemoryRecallParticipant:
            raise ValueError
        binding = participant.binding
        scope = participant.authority_scope
        if (
            type(binding) is not _MemoryRecallBinding
            or type(scope) is not _MemoryRecallAuthorityScope
            or binding.capability_name != _MEMORY_RECALL_CAPABILITY_NAME
            or participant.provider.risk_class is not _RiskClass.HIGH
            or scope != _MemoryRecallAuthorityScope.from_binding(binding)
        ):
            raise ValueError
        expected = _ScopedPermissionGrant(
            caller_plugin_id=binding.caller_plugin_id,
            capability_name=_MEMORY_RECALL_CAPABILITY_NAME,
            risk_class=_RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
        records = _read_scoped_permission_grant_snapshot(
            _database_path(app_home),
            grants=(expected,),
        )
        if type(records) is not tuple or len(records) != 1:
            raise ValueError
        record = records[0]
        if record is None:
            return _MemoryRecallAuthorityInspectionState.DENIED
        if (
            type(record) is not _ScopedPermissionGrantRecord
            or record.caller_plugin_id != expected.caller_plugin_id
            or record.capability_name != expected.capability_name
            or record.risk_class is not _RiskClass.HIGH
            or record.authority_scope_schema_id != expected.authority_scope_schema_id
            or record.authority_scope_digest != expected.authority_scope_digest
            or record.authority_scope != scope.payload
        ):
            raise ValueError
        if record.status is _ScopedPermissionGrantStatus.ACTIVE:
            return _MemoryRecallAuthorityInspectionState.READY
        if record.status is _ScopedPermissionGrantStatus.REVOKED:
            return _MemoryRecallAuthorityInspectionState.DENIED
        raise ValueError
    except Exception:
        return _MemoryRecallAuthorityInspectionState.UNAVAILABLE


def _require_exact_memory_authority(
    *,
    app_home: _Path,
    expected: _ScopedPermissionGrant,
    scope: object,
) -> None:
    records = _read_scoped_permission_grant_snapshot(
        _database_path(app_home),
        grants=(expected,),
    )
    if type(records) is not tuple or len(records) != 1:
        raise ValueError
    record = records[0]
    if (
        type(record) is not _ScopedPermissionGrantRecord
        or record.caller_plugin_id != expected.caller_plugin_id
        or record.capability_name != expected.capability_name
        or record.risk_class is not _RiskClass.HIGH
        or record.authority_scope_schema_id != expected.authority_scope_schema_id
        or record.authority_scope_digest != expected.authority_scope_digest
        or record.authority_scope != scope
        or record.status is not _ScopedPermissionGrantStatus.ACTIVE
    ):
        raise ValueError


def _memory_authority_unavailable() -> _MemoryOperationAuthorityUnavailable:
    return _MemoryOperationAuthorityUnavailable(_MEMORY_OPERATION_AUTHORITY_UNAVAILABLE_REASON)


__all__: tuple[str, ...] = ()
