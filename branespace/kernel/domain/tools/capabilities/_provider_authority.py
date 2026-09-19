from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NoReturn

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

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

PROVIDER_CLASSES = frozenset(
    (
        PROVIDER_CLASS_DETERMINISTIC_TEST,
        PROVIDER_CLASS_CLOUD_API,
        PROVIDER_CLASS_COMPOSITE_MODEL,
        PROVIDER_CLASS_LOCAL_RUNTIME,
        PROVIDER_CLASS_USER_OWNED_REMOTE_RUNTIME,
    )
)
DATA_EGRESS_CLASSES = frozenset(
    (
        DATA_EGRESS_CLASS_NONE,
        DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
        DATA_EGRESS_CLASS_DELEGATED,
        DATA_EGRESS_CLASS_LOCAL_PROCESS,
        DATA_EGRESS_CLASS_LOCAL_NETWORK,
        DATA_EGRESS_CLASS_USER_OWNED_REMOTE,
    )
)

_SCOPE_FIELDS = frozenset(("schema_version", "provider", "model", "data_egress", "connection"))
_PROVIDER_FIELDS = frozenset(("provider_id", "provider_plugin_id", "provider_class"))
_MODEL_FIELDS = frozenset(("model_id",))
_DATA_EGRESS_FIELDS = frozenset(("class",))
_CONNECTION_FIELDS = frozenset(("connection_type_id",))


def validate_provider_model_authority_payload(
    payload: Any,
    *,
    label: str,
    error_type: type[ValueError],
) -> Mapping[str, Any]:
    scope = _json_object(payload, label, error_type)
    _exact_fields(scope, _SCOPE_FIELDS, label, error_type)
    if type(scope["schema_version"]) is not int or scope["schema_version"] != 1:
        _raise(error_type, f"{label} schema version is unsupported.")

    provider = _json_object(scope["provider"], f"{label} provider", error_type)
    _exact_fields(provider, _PROVIDER_FIELDS, f"{label} provider", error_type)
    _unpadded(provider["provider_id"], f"{label} provider_id", error_type)
    _unpadded(provider["provider_plugin_id"], f"{label} provider_plugin_id", error_type)
    provider_class = _unpadded(
        provider["provider_class"],
        f"{label} provider_class",
        error_type,
    )
    if provider_class not in PROVIDER_CLASSES:
        _raise(error_type, f"{label} provider class is unsupported.")

    model = _json_object(scope["model"], f"{label} model", error_type)
    _exact_fields(model, _MODEL_FIELDS, f"{label} model", error_type)
    _unpadded(model["model_id"], f"{label} model_id", error_type)

    data_egress = _json_object(
        scope["data_egress"],
        f"{label} data egress",
        error_type,
    )
    _exact_fields(data_egress, _DATA_EGRESS_FIELDS, f"{label} data egress", error_type)
    data_egress_class = _unpadded(
        data_egress["class"],
        f"{label} data egress class",
        error_type,
    )
    if data_egress_class not in DATA_EGRESS_CLASSES:
        _raise(error_type, f"{label} data egress class is unsupported.")
    if (
        provider_class == PROVIDER_CLASS_CLOUD_API
        and data_egress_class != DATA_EGRESS_CLASS_EXTERNAL_PROVIDER
    ):
        _raise(error_type, f"{label} cloud providers require external-provider egress.")
    if (
        provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        and data_egress_class != DATA_EGRESS_CLASS_DELEGATED
    ):
        _raise(error_type, f"{label} composite providers require delegated egress.")
    if (
        data_egress_class == DATA_EGRESS_CLASS_DELEGATED
        and provider_class != PROVIDER_CLASS_COMPOSITE_MODEL
    ):
        _raise(error_type, f"{label} delegated egress requires a composite provider.")

    connection = _json_object(scope["connection"], f"{label} connection", error_type)
    _exact_fields(connection, _CONNECTION_FIELDS, f"{label} connection", error_type)
    connection_type_id = connection["connection_type_id"]
    if connection_type_id is not None:
        _unpadded(connection_type_id, f"{label} connection type", error_type)
    return freeze_json_like(scope)


def _json_object(
    value: Any,
    label: str,
    error_type: type[ValueError],
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        _raise(error_type, f"{label} must be an object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError:
        _raise(error_type, f"{label} must be JSON-compatible.")
    if not isinstance(compatible, dict):
        _raise(error_type, f"{label} must be an object.")
    return compatible


def _exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    label: str,
    error_type: type[ValueError],
) -> None:
    if frozenset(value) != expected:
        _raise(error_type, f"{label} fields are invalid.")


def _unpadded(
    value: Any,
    label: str,
    error_type: type[ValueError],
) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        _raise(error_type, f"{label} must be non-empty unpadded text.")
    return value


def _raise(error_type: type[ValueError], message: str) -> NoReturn:
    raise error_type(message)


__all__ = ()
