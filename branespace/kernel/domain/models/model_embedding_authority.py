from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    MODEL_INFER_DATA_EGRESS_CLASSES,
    MODEL_INFER_PROVIDER_CLASSES,
    PROVIDER_CLASS_CLOUD_API,
    PROVIDER_CLASS_COMPOSITE_MODEL,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID = "model.embed.authority_scope.v1"
MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_VERSION = 1

_SCOPE_FIELDS = frozenset(
    ("schema_version", "provider", "model", "vector_space", "data_egress", "connection")
)
_PROVIDER_FIELDS = frozenset(("provider_id", "provider_plugin_id", "provider_class"))
_MODEL_FIELDS = frozenset(("model_id",))
_VECTOR_SPACE_FIELDS = frozenset(("schema_id", "digest"))
_DATA_EGRESS_FIELDS = frozenset(("class",))
_CONNECTION_FIELDS = frozenset(("connection_type_id",))
_LOWER_HEX = frozenset("0123456789abcdef")


class ModelEmbeddingAuthorityValidationError(ValueError):
    """Raised when model embedding authority scope data is invalid."""


@dataclass(frozen=True, repr=False)
class ModelEmbeddingAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_model_embedding_authority_scope(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> ModelEmbeddingAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        provider_id: str,
        provider_plugin_id: str,
        provider_class: str,
        model_id: str,
        vector_space_digest: str,
        data_egress_class: str,
        connection_type_id: str | None,
    ) -> ModelEmbeddingAuthorityScope:
        return cls(
            {
                "schema_version": MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_VERSION,
                "provider": {
                    "provider_id": provider_id,
                    "provider_plugin_id": provider_plugin_id,
                    "provider_class": provider_class,
                },
                "model": {"model_id": model_id},
                "vector_space": {
                    "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                    "digest": vector_space_digest,
                },
                "data_egress": {"class": data_egress_class},
                "connection": {"connection_type_id": connection_type_id},
            }
        )

    @property
    def schema_id(self) -> str:
        return MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return model_embedding_authority_scope_digest(self)


def validate_model_embedding_authority_scope(payload: Any) -> Mapping[str, Any]:
    scope = _json_object(payload, "model embedding authority scope")
    _require_exact_fields(scope, _SCOPE_FIELDS, "model embedding authority scope")
    _require_schema_version(scope["schema_version"])

    provider_class = _validate_provider(scope["provider"])
    _validate_model(scope["model"])
    _validate_vector_space(scope["vector_space"])
    data_egress_class = _validate_data_egress(scope["data_egress"])
    _validate_provider_data_egress(provider_class, data_egress_class)
    _validate_connection(scope["connection"])
    return freeze_json_like(scope)


def model_embedding_authority_scope_digest(scope: ModelEmbeddingAuthorityScope) -> str:
    if not isinstance(scope, ModelEmbeddingAuthorityScope):
        raise ModelEmbeddingAuthorityValidationError(
            "scope must be a ModelEmbeddingAuthorityScope."
        )
    return scoped_authority_scope_digest(scope.payload)


def _validate_provider(value: Any) -> str:
    provider = _json_object(value, "model embedding authority provider")
    _require_exact_fields(provider, _PROVIDER_FIELDS, "model embedding authority provider")
    _require_unpadded_string(provider["provider_id"], "provider_id")
    _require_unpadded_string(provider["provider_plugin_id"], "provider_plugin_id")
    provider_class = _require_unpadded_string(provider["provider_class"], "provider_class")
    if provider_class not in MODEL_INFER_PROVIDER_CLASSES:
        raise ModelEmbeddingAuthorityValidationError("provider_class is unsupported.")
    return provider_class


def _validate_model(value: Any) -> None:
    model = _json_object(value, "model embedding authority model")
    _require_exact_fields(model, _MODEL_FIELDS, "model embedding authority model")
    _require_unpadded_string(model["model_id"], "model_id")


def _validate_vector_space(value: Any) -> None:
    vector_space = _json_object(value, "model embedding authority vector space")
    _require_exact_fields(
        vector_space,
        _VECTOR_SPACE_FIELDS,
        "model embedding authority vector space",
    )
    if vector_space["schema_id"] != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
        raise ModelEmbeddingAuthorityValidationError("vector-space schema is unsupported.")
    _require_sha256_digest(vector_space["digest"], "vector-space digest")


def _validate_data_egress(value: Any) -> str:
    data_egress = _json_object(value, "model embedding authority data egress")
    _require_exact_fields(
        data_egress,
        _DATA_EGRESS_FIELDS,
        "model embedding authority data egress",
    )
    data_egress_class = _require_unpadded_string(
        data_egress["class"],
        "data egress class",
    )
    if data_egress_class not in MODEL_INFER_DATA_EGRESS_CLASSES:
        raise ModelEmbeddingAuthorityValidationError("data egress class is unsupported.")
    return data_egress_class


def _validate_provider_data_egress(provider_class: str, data_egress_class: str) -> None:
    if (
        provider_class == PROVIDER_CLASS_CLOUD_API
        and data_egress_class != DATA_EGRESS_CLASS_EXTERNAL_PROVIDER
    ):
        raise ModelEmbeddingAuthorityValidationError(
            "cloud_api provider scopes require external_provider data egress."
        )
    if (
        provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        and data_egress_class != DATA_EGRESS_CLASS_DELEGATED
    ):
        raise ModelEmbeddingAuthorityValidationError(
            "composite_model provider scopes require delegated data egress."
        )
    if (
        data_egress_class == DATA_EGRESS_CLASS_DELEGATED
        and provider_class != PROVIDER_CLASS_COMPOSITE_MODEL
    ):
        raise ModelEmbeddingAuthorityValidationError(
            "delegated data egress requires a composite_model provider."
        )


def _validate_connection(value: Any) -> None:
    connection = _json_object(value, "model embedding authority connection")
    _require_exact_fields(
        connection,
        _CONNECTION_FIELDS,
        "model embedding authority connection",
    )
    if connection["connection_type_id"] is not None:
        _require_unpadded_string(connection["connection_type_id"], "connection_type_id")


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ModelEmbeddingAuthorityValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ModelEmbeddingAuthorityValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise ModelEmbeddingAuthorityValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise ModelEmbeddingAuthorityValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any) -> None:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value != MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_VERSION
    ):
        raise ModelEmbeddingAuthorityValidationError("schema_version is unsupported.")


def _require_unpadded_string(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ModelEmbeddingAuthorityValidationError(f"{field_name} must be a string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ModelEmbeddingAuthorityValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    if not value or value != value.strip():
        raise ModelEmbeddingAuthorityValidationError(f"{field_name} must not be empty or padded.")
    return value


def _require_sha256_digest(value: Any, field_name: str) -> None:
    value = _require_unpadded_string(value, field_name)
    if (
        len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in _LOWER_HEX for character in value[7:])
    ):
        raise ModelEmbeddingAuthorityValidationError(f"{field_name} is invalid.")
