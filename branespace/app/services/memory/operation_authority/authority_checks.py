from __future__ import annotations

from enum import StrEnum as _StrEnum
from pathlib import Path as _Path

from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDocumentEmbeddingDependency as _MemoryDocumentEmbeddingDependency,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryQueryEmbeddingDependency as _MemoryQueryEmbeddingDependency,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryRetentionInferenceDependency as _MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
    _resolve_memory_recall_execution_profile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant as _PreparedMemoryObserveParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan as _PreparedMemoryObservePlan,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryRecallParticipant as _PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryRecallPlan as _PreparedMemoryRecallPlan,
)
from branespace.data_layer.sqlite.database.manager import database_path as _database_path
from branespace.data_layer.sqlite.permissions.scoped_store import (
    read_scoped_permission_grant_snapshot as _read_scoped_permission_grant_snapshot,
)
from branespace.kernel.domain.governance.permissions import RiskClass as _RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant as _ScopedPermissionGrant,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord as _ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus as _ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope as _MemoryObserveAuthorityScope,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveBinding as _MemoryObserveBinding,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryRecallAuthorityScope as _MemoryRecallAuthorityScope,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryRecallBinding as _MemoryRecallBinding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME as _MEMORY_OBSERVE_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME as _MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME as _MODEL_EMBED_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_REQUIRED_RISK_CLASS as _MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope as _ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME as _MODEL_INFER_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope as _ModelInferenceAuthorityScope,
)

_MEMORY_OPERATION_AUTHORITY_UNAVAILABLE_REASON = "Memory operation authority unavailable."


class _MemoryOperationAuthorityUnavailable(RuntimeError):
    """Fixed private denial for an absent or non-exact Memory authority grant."""


class _MemoryOperationAuthorityInspectionState(_StrEnum):
    """Closed private result for one exact Memory-authority snapshot read."""

    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


def _memory_plan_grant_expectations(plan):
    """Derive immutable-plan expectations once, before snapshot publication."""
    if type(plan) not in (_PreparedMemoryRecallPlan, _PreparedMemoryObservePlan):
        raise ValueError
    plan.__post_init__()
    expectations = []
    for participant in plan.participants:
        participant.__post_init__()
        dependency = participant.selection.dependency
        if type(plan) is _PreparedMemoryRecallPlan:
            _resolve_memory_recall_execution_profile(participant=participant)
            expectations.append(_memory_recall_grant_expectation(participant))
            embedding = dependency.query_embedding
        else:
            profile = _resolve_memory_observe_execution_profile(participant=participant)
            if not profile.persistence_admitted:
                continue
            expectations.append(_memory_observe_grant_expectation(participant))
            if dependency.retention_inference is not None:
                expectations.append(
                    _retention_inference_grant_expectation(dependency.retention_inference)
                )
            embedding = dependency.document_embedding
        if embedding is not None:
            expectations.append(_embedding_grant_expectation(embedding))
    return tuple(expectations)


def _inspect_memory_plan_snapshot_authority(*, app_home, snapshot, plan):
    """Read current grants using this exact published plan's captured scopes."""
    from .prepared_pair_snapshot import _PreparedMemoryPlanSnapshot

    try:
        if snapshot is None:
            if type(plan) is _PreparedMemoryRecallPlan:
                return _inspect_memory_recall_plan_authority(app_home=app_home, plan=plan)
            if type(plan) is _PreparedMemoryObservePlan:
                return _inspect_memory_observe_plan_authority(app_home=app_home, plan=plan)
            raise ValueError
        if type(snapshot) is not _PreparedMemoryPlanSnapshot or snapshot.plan_token is not plan:
            raise ValueError
        return _inspect_exact_memory_plan_authority(
            app_home=app_home, expectations=snapshot._expectations()
        )
    except Exception:
        return _MemoryOperationAuthorityInspectionState.UNAVAILABLE


def _inspect_memory_observe_plan_authority(
    *,
    app_home: _Path,
    plan: _PreparedMemoryObservePlan,
) -> _MemoryOperationAuthorityInspectionState:
    """Inspect every semantic Observe and child-model grant in one snapshot."""

    try:
        if type(plan) is not _PreparedMemoryObservePlan:
            raise ValueError
        plan.__post_init__()
        expectations: list[tuple[_ScopedPermissionGrant, object]] = []
        for participant in plan.participants:
            _PreparedMemoryObserveParticipant.__post_init__(participant)
            profile = _resolve_memory_observe_execution_profile(participant=participant)
            if not profile.persistence_admitted:
                continue
            expectations.append(_memory_observe_grant_expectation(participant))
            dependency = participant.selection.dependency
            retention = dependency.retention_inference
            if retention is not None:
                expectations.append(_retention_inference_grant_expectation(retention))
            embedding = dependency.document_embedding
            if embedding is not None:
                expectations.append(_embedding_grant_expectation(embedding))
        return _inspect_exact_memory_plan_authority(
            app_home=app_home,
            expectations=tuple(expectations),
        )
    except Exception:
        return _MemoryOperationAuthorityInspectionState.UNAVAILABLE


def _inspect_memory_recall_plan_authority(
    *,
    app_home: _Path,
    plan: _PreparedMemoryRecallPlan,
) -> _MemoryOperationAuthorityInspectionState:
    """Inspect every Recall and child-model grant in one snapshot."""

    try:
        if type(plan) is not _PreparedMemoryRecallPlan:
            raise ValueError
        plan.__post_init__()
        expectations: list[tuple[_ScopedPermissionGrant, object]] = []
        for participant in plan.participants:
            _PreparedMemoryRecallParticipant.__post_init__(participant)
            _resolve_memory_recall_execution_profile(participant=participant)
            expectations.append(_memory_recall_grant_expectation(participant))
            embedding = participant.selection.dependency.query_embedding
            if embedding is not None:
                expectations.append(_embedding_grant_expectation(embedding))
        return _inspect_exact_memory_plan_authority(
            app_home=app_home,
            expectations=tuple(expectations),
        )
    except Exception:
        return _MemoryOperationAuthorityInspectionState.UNAVAILABLE


def _require_current_memory_observe_authority(
    *,
    app_home: _Path,
    participant: _PreparedMemoryObserveParticipant,
) -> None:
    """Require one current, exact, active HIGH observe grant."""

    try:
        state = _inspect_current_memory_observe_authority(
            app_home=app_home,
            participant=participant,
        )
        if state is not _MemoryOperationAuthorityInspectionState.READY:
            raise ValueError
    except Exception:
        raise _memory_authority_unavailable() from None


def _inspect_current_memory_observe_authority(
    *,
    app_home: _Path,
    participant: _PreparedMemoryObserveParticipant,
) -> _MemoryOperationAuthorityInspectionState:
    """Inspect one exact observe grant without collapsing denial into read failure."""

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
        return _inspect_exact_memory_authority(
            app_home=app_home,
            expected=expected,
            scope=scope.payload,
        )
    except Exception:
        return _MemoryOperationAuthorityInspectionState.UNAVAILABLE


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
        if state is not _MemoryOperationAuthorityInspectionState.READY:
            raise ValueError
    except Exception:
        raise _memory_authority_unavailable() from None


def _inspect_current_memory_recall_authority(
    *,
    app_home: _Path,
    participant: _PreparedMemoryRecallParticipant,
) -> _MemoryOperationAuthorityInspectionState:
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
        return _inspect_exact_memory_authority(
            app_home=app_home,
            expected=expected,
            scope=scope.payload,
        )
    except Exception:
        return _MemoryOperationAuthorityInspectionState.UNAVAILABLE


def _memory_observe_grant_expectation(
    participant: _PreparedMemoryObserveParticipant,
) -> tuple[_ScopedPermissionGrant, object]:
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
    return (
        _ScopedPermissionGrant(
            caller_plugin_id=binding.caller_plugin_id,
            capability_name=_MEMORY_OBSERVE_CAPABILITY_NAME,
            risk_class=_RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        ),
        scope.payload,
    )


def _memory_recall_grant_expectation(
    participant: _PreparedMemoryRecallParticipant,
) -> tuple[_ScopedPermissionGrant, object]:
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
    return (
        _ScopedPermissionGrant(
            caller_plugin_id=binding.caller_plugin_id,
            capability_name=_MEMORY_RECALL_CAPABILITY_NAME,
            risk_class=_RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        ),
        scope.payload,
    )


def _retention_inference_grant_expectation(
    dependency: _MemoryRetentionInferenceDependency,
) -> tuple[_ScopedPermissionGrant, object]:
    if (
        type(dependency) is not _MemoryRetentionInferenceDependency
        or type(dependency.authority_scope) is not _ModelInferenceAuthorityScope
    ):
        raise ValueError
    scope = dependency.authority_scope
    return (
        _ScopedPermissionGrant(
            caller_plugin_id=dependency.caller_activation.plugin_id,
            capability_name=_MODEL_INFER_CAPABILITY_NAME,
            risk_class=_RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        ),
        scope.payload,
    )


def _embedding_grant_expectation(
    dependency: _MemoryQueryEmbeddingDependency | _MemoryDocumentEmbeddingDependency,
) -> tuple[_ScopedPermissionGrant, object]:
    if type(dependency) not in (
        _MemoryQueryEmbeddingDependency,
        _MemoryDocumentEmbeddingDependency,
    ):
        raise ValueError
    scope = dependency.authority_scope
    if type(scope) is not _ModelEmbeddingAuthorityScope:
        raise ValueError
    return (
        _ScopedPermissionGrant(
            caller_plugin_id=dependency.binding.caller_plugin_id,
            capability_name=_MODEL_EMBED_CAPABILITY_NAME,
            risk_class=_MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        ),
        scope.payload,
    )


def _inspect_exact_memory_plan_authority(
    *,
    app_home: _Path,
    expectations: tuple[tuple[_ScopedPermissionGrant, object], ...],
) -> _MemoryOperationAuthorityInspectionState:
    if type(expectations) is not tuple:
        raise ValueError
    if not expectations:
        return _MemoryOperationAuthorityInspectionState.READY
    grants = tuple(expectation[0] for expectation in expectations)
    if any(type(grant) is not _ScopedPermissionGrant for grant in grants):
        raise ValueError
    records = _read_scoped_permission_grant_snapshot(
        _database_path(app_home),
        grants=grants,
    )
    if type(records) is not tuple or len(records) != len(expectations):
        raise ValueError

    denied = False
    for record, (expected, scope) in zip(records, expectations, strict=True):
        if record is None:
            denied = True
            continue
        if (
            type(record) is not _ScopedPermissionGrantRecord
            or record.caller_plugin_id != expected.caller_plugin_id
            or record.capability_name != expected.capability_name
            or record.risk_class is not expected.risk_class
            or record.authority_scope_schema_id != expected.authority_scope_schema_id
            or record.authority_scope_digest != expected.authority_scope_digest
            or record.authority_scope != scope
        ):
            return _MemoryOperationAuthorityInspectionState.UNAVAILABLE
        if record.status is _ScopedPermissionGrantStatus.REVOKED:
            denied = True
        elif record.status is not _ScopedPermissionGrantStatus.ACTIVE:
            return _MemoryOperationAuthorityInspectionState.UNAVAILABLE
    return (
        _MemoryOperationAuthorityInspectionState.DENIED
        if denied
        else _MemoryOperationAuthorityInspectionState.READY
    )


def _inspect_exact_memory_authority(
    *,
    app_home: _Path,
    expected: _ScopedPermissionGrant,
    scope: object,
) -> _MemoryOperationAuthorityInspectionState:
    records = _read_scoped_permission_grant_snapshot(
        _database_path(app_home),
        grants=(expected,),
    )
    if type(records) is not tuple or len(records) != 1:
        raise ValueError
    record = records[0]
    if record is None:
        return _MemoryOperationAuthorityInspectionState.DENIED
    if (
        type(record) is not _ScopedPermissionGrantRecord
        or record.caller_plugin_id != expected.caller_plugin_id
        or record.capability_name != expected.capability_name
        or record.risk_class is not _RiskClass.HIGH
        or record.authority_scope_schema_id != expected.authority_scope_schema_id
        or record.authority_scope_digest != expected.authority_scope_digest
        or record.authority_scope != scope
    ):
        raise ValueError
    if record.status is _ScopedPermissionGrantStatus.ACTIVE:
        return _MemoryOperationAuthorityInspectionState.READY
    if record.status is _ScopedPermissionGrantStatus.REVOKED:
        return _MemoryOperationAuthorityInspectionState.DENIED
    raise ValueError


def _memory_authority_unavailable() -> _MemoryOperationAuthorityUnavailable:
    return _MemoryOperationAuthorityUnavailable(_MEMORY_OPERATION_AUTHORITY_UNAVAILABLE_REASON)


__all__: tuple[str, ...] = ()
