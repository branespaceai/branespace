"""Exact canonical model authority reads on the retained selected Core store."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.governance.permissions.storage import (
    permission_read_session,
    runtime_authority_snapshot,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantReadError,
    ScopedPermissionGrantReadError,
)

SCOPED_MODEL_AUTHORITY_REQUIRED_REASON = "scoped model authority grant required"
MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON = "model authority scope unavailable"
SELECTED_MODEL_ID_REQUIRED_REASON = "selected model id is required"


@dataclass(frozen=True)
class ModelInferenceAuthorityDecision:
    allowed: bool
    reason: str
    scope: ModelInferenceAuthorityScope | None = None


def decide_model_inference_authority(
    *,
    app_home: Path,
    caller_plugin_id: str,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
    selected_risk_class: str,
    request_payload: Any,
    authority: ModelInferenceProviderAuthorityDescriptor | None,
    storage_provider: PluginRuntimeStorageProvider,
    runtime_loading_result: PluginRuntimeLoadingResult,
) -> ModelInferenceAuthorityDecision:
    if authority is None:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
        )

    model_id = selected_model_id(request_payload)
    if model_id is None:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=SELECTED_MODEL_ID_REQUIRED_REASON,
        )

    try:
        scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=selected_provider_id,
            provider_plugin_id=selected_provider_plugin_id,
            provider_class=authority.provider_class,
            model_id=model_id,
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        )
        risk_class = RiskClass(selected_risk_class)
    except ModelInferenceAuthorityValidationError, ValueError:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
        )

    try:
        if storage_provider is None or not isinstance(
            runtime_loading_result, PluginRuntimeLoadingResult
        ):
            raise ScopedPermissionGrantReadError(MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON)
        with permission_read_session(
            app_home, storage_provider, runtime_loading_result=runtime_loading_result
        ) as session:
            record, _ = session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
            )
            if record is not None and record.authority_scope != scope.payload:
                raise ScopedPermissionGrantReadError(MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON)
    except PermissionGrantReadError, ScopedPermissionGrantReadError:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
            scope=scope,
        )

    if record is not None and record.status is ScopedPermissionGrantStatus.ACTIVE:
        return ModelInferenceAuthorityDecision(
            allowed=True,
            reason="scoped model authority grant matched.",
            scope=scope,
        )

    return ModelInferenceAuthorityDecision(
        allowed=False,
        reason=SCOPED_MODEL_AUTHORITY_REQUIRED_REASON,
        scope=scope,
    )


def read_exact_model_inference_grant(
    *,
    app_home: Path,
    expected: ScopedPermissionGrant,
    storage_provider: PluginRuntimeStorageProvider,
    runtime_loading_result: PluginRuntimeLoadingResult,
    storage_session=None, transaction_scope=None,
):
    """Read the exact canonical grant in the supplied runtime's coherent history."""
    if not isinstance(runtime_loading_result, PluginRuntimeLoadingResult):
        raise ScopedPermissionGrantReadError(MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON)
    with runtime_authority_snapshot(
        home=app_home,
        storage_provider=storage_provider,
        runtime_loading_result=runtime_loading_result,
        storage_session=storage_session, transaction_scope=transaction_scope,
    ) as session:
        record, _revision = session.scoped_permissions.get_current_with_event_revision(
            caller_plugin_id=expected.caller_plugin_id,
            capability_name=expected.capability_name,
            risk_class=expected.risk_class,
            authority_scope_schema_id=expected.authority_scope_schema_id,
            authority_scope_digest=expected.authority_scope_digest,
        )
    return (record,)
