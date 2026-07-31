from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID = "model.infer.authority_scope.v1"
MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_VERSION = 1

PROVIDER_CLASS_DETERMINISTIC_TEST = "deterministic_test"
PROVIDER_CLASS_CLOUD_API = "cloud_api"
PROVIDER_CLASS_COMPOSITE_MODEL = "composite_model"
PROVIDER_CLASS_LOCAL_RUNTIME = "local_runtime"
PROVIDER_CLASS_USER_OWNED_REMOTE_RUNTIME = "user_owned_remote_runtime"

DATA_EGRESS_CLASS_NONE = "none"
DATA_EGRESS_CLASS_EXTERNAL_PROVIDER = "external_provider"
DATA_EGRESS_CLASS_DELEGATED = "delegated"
DATA_EGRESS_CLASS_LOCAL_PROCESS = "local_process"
DATA_EGRESS_CLASS_LOCAL_NETWORK = "local_network"
DATA_EGRESS_CLASS_USER_OWNED_REMOTE = "user_owned_remote"

_SCOPE_FIELDS = frozenset(("schema_version", "provider", "model", "data_egress", "connection"))
_PROVIDER_FIELDS = frozenset(("provider_id", "provider_plugin_id", "provider_class"))
_MODEL_FIELDS = frozenset(("model_id",))
_DATA_EGRESS_FIELDS = frozenset(("class",))
_CONNECTION_FIELDS = frozenset(("connection_type_id",))

_PROVIDER_CLASSES = frozenset(
    (
        PROVIDER_CLASS_DETERMINISTIC_TEST,
        PROVIDER_CLASS_CLOUD_API,
        PROVIDER_CLASS_COMPOSITE_MODEL,
        PROVIDER_CLASS_LOCAL_RUNTIME,
        PROVIDER_CLASS_USER_OWNED_REMOTE_RUNTIME,
    )
)
_DATA_EGRESS_CLASSES = frozenset(
    (
        DATA_EGRESS_CLASS_NONE,
        DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
        DATA_EGRESS_CLASS_DELEGATED,
        DATA_EGRESS_CLASS_LOCAL_PROCESS,
        DATA_EGRESS_CLASS_LOCAL_NETWORK,
        DATA_EGRESS_CLASS_USER_OWNED_REMOTE,
    )
)
MODEL_INFER_PROVIDER_CLASSES = _PROVIDER_CLASSES
MODEL_INFER_DATA_EGRESS_CLASSES = _DATA_EGRESS_CLASSES


class ModelInferenceAuthorityValidationError(ValueError):
    """Raised when model inference authority scope data is invalid."""


@dataclass(frozen=True)
class ModelInferenceAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_model_inference_authority_scope(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> ModelInferenceAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        provider_id: str,
        provider_plugin_id: str,
        provider_class: str,
        model_id: str,
        data_egress_class: str,
        connection_type_id: str | None,
    ) -> ModelInferenceAuthorityScope:
        return cls(
            {
                "schema_version": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_VERSION,
                "provider": {
                    "provider_id": provider_id,
                    "provider_plugin_id": provider_plugin_id,
                    "provider_class": provider_class,
                },
                "model": {"model_id": model_id},
                "data_egress": {"class": data_egress_class},
                "connection": {"connection_type_id": connection_type_id},
            }
        )

    @property
    def schema_id(self) -> str:
        return MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return model_inference_authority_scope_digest(self)


def validate_model_inference_authority_scope(payload: Any) -> Mapping[str, Any]:
    scope_payload = _json_object(payload, "authority scope")
    _require_exact_fields(scope_payload, _SCOPE_FIELDS, "authority scope")
    _require_schema_version(scope_payload)

    provider_class = _validate_provider(scope_payload["provider"])
    _validate_model(scope_payload["model"])
    data_egress_class = _validate_data_egress(scope_payload["data_egress"])
    _validate_provider_data_egress(provider_class, data_egress_class)
    _validate_connection(scope_payload["connection"])

    return freeze_json_like(scope_payload)


def validate_model_infer_authority_scope(payload: Any) -> Mapping[str, Any]:
    return validate_model_inference_authority_scope(payload)


def model_inference_authority_scope_digest(scope: ModelInferenceAuthorityScope) -> str:
    if not isinstance(scope, ModelInferenceAuthorityScope):
        raise ModelInferenceAuthorityValidationError(
            "scope must be a ModelInferenceAuthorityScope."
        )
    return scoped_authority_scope_digest(scope.payload)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ModelInferenceAuthorityValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible_value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ModelInferenceAuthorityValidationError(
            f"{field_name} must be JSON-compatible.",
        ) from exc
    if not isinstance(compatible_value, dict):
        raise ModelInferenceAuthorityValidationError(f"{field_name} must be a JSON object.")
    return compatible_value


def _require_exact_fields(
    value: Mapping[str, Any],
    expected_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected_fields:
        raise ModelInferenceAuthorityValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(payload: Mapping[str, Any]) -> None:
    schema_version = payload["schema_version"]
    if (
        not isinstance(schema_version, int)
        or isinstance(schema_version, bool)
        or schema_version != MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_VERSION
    ):
        raise ModelInferenceAuthorityValidationError("schema_version is unsupported.")


def _validate_provider(value: Any) -> str:
    provider = _json_object(value, "authority scope provider")
    _require_exact_fields(provider, _PROVIDER_FIELDS, "authority scope provider")
    _require_non_empty_unpadded_string(provider["provider_id"], "provider provider_id")
    _require_non_empty_unpadded_string(
        provider["provider_plugin_id"],
        "provider provider_plugin_id",
    )
    provider_class = _require_non_empty_unpadded_string(
        provider["provider_class"],
        "provider provider_class",
    )
    if provider_class not in _PROVIDER_CLASSES:
        raise ModelInferenceAuthorityValidationError("provider_class is unsupported.")
    return provider_class


def _validate_model(value: Any) -> None:
    model = _json_object(value, "authority scope model")
    _require_exact_fields(model, _MODEL_FIELDS, "authority scope model")
    _require_non_empty_unpadded_string(model["model_id"], "model model_id")


def _validate_data_egress(value: Any) -> str:
    data_egress = _json_object(value, "authority scope data_egress")
    _require_exact_fields(data_egress, _DATA_EGRESS_FIELDS, "authority scope data_egress")
    data_egress_class = _require_non_empty_unpadded_string(
        data_egress["class"],
        "data_egress class",
    )
    if data_egress_class not in _DATA_EGRESS_CLASSES:
        raise ModelInferenceAuthorityValidationError("data_egress class is unsupported.")
    return data_egress_class


def _validate_provider_data_egress(provider_class: str, data_egress_class: str) -> None:
    if (
        provider_class == PROVIDER_CLASS_CLOUD_API
        and data_egress_class != DATA_EGRESS_CLASS_EXTERNAL_PROVIDER
    ):
        raise ModelInferenceAuthorityValidationError(
            "cloud_api provider authority scopes require external_provider data egress."
        )
    if (
        provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        and data_egress_class != DATA_EGRESS_CLASS_DELEGATED
    ):
        raise ModelInferenceAuthorityValidationError(
            "composite_model provider authority scopes require delegated data egress."
        )
    if (
        data_egress_class == DATA_EGRESS_CLASS_DELEGATED
        and provider_class != PROVIDER_CLASS_COMPOSITE_MODEL
    ):
        raise ModelInferenceAuthorityValidationError(
            "delegated data egress requires a composite_model provider."
        )


def _validate_connection(value: Any) -> None:
    connection = _json_object(value, "authority scope connection")
    _require_exact_fields(connection, _CONNECTION_FIELDS, "authority scope connection")
    connection_type_id = connection["connection_type_id"]
    if connection_type_id is not None:
        _require_non_empty_unpadded_string(
            connection_type_id,
            "connection connection_type_id",
        )


def _require_non_empty_unpadded_string(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ModelInferenceAuthorityValidationError(f"{field_name} must be a string.")
    if not value or value != value.strip():
        raise ModelInferenceAuthorityValidationError(
            f"{field_name} must not be empty or padded.",
        )
    return value
