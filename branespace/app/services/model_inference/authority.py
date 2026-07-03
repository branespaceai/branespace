from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.plugin_runtime import ModelInferenceProviderAuthorityDescriptor
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.permissions.scoped_store import (
    ScopedPermissionGrantReadError,
    read_scoped_permission_grants,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceRequest,
)
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.scoped_permissions import ScopedPermissionGrantStatus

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
    request: ModelInferenceRequest,
    authority: ModelInferenceProviderAuthorityDescriptor | None,
) -> ModelInferenceAuthorityDecision:
    if authority is None:
        return ModelInferenceAuthorityDecision(
            allowed=True,
            reason="provider has no scoped model authority declaration.",
        )

    model_id = selected_model_id(request.payload)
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
        records = read_scoped_permission_grants(
            database_path(app_home),
            caller_plugin_id=caller_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
            status=ScopedPermissionGrantStatus.ACTIVE,
        )
    except ScopedPermissionGrantReadError:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
            scope=scope,
        )

    if any(record.risk_class is risk_class for record in records):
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


def selected_model_id(payload: Mapping[str, Any]) -> str | None:
    model = payload.get("model", {})
    if not isinstance(model, Mapping):
        return None
    model_id = model.get("requested_model_id")
    if not isinstance(model_id, str):
        return None
    if not model_id or model_id != model_id.strip():
        return None
    return model_id
