"""Independent canonical encoding and digest vectors for contract conformance."""

from __future__ import annotations

import hashlib
from typing import Any


def _independent_digest_vector(
    *,
    steward_plugin_id: str,
    package: dict[str, Any],
) -> dict[str, str]:
    capability_name = package["capability_name"]
    profile = package["semantic_profile"]
    request_schema = package["request_schema"]
    response_schema = package["response_schema"]
    semantic_digest = _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_semantic_profile_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "profile_id": profile["profile_id"],
            "media_type": profile["media_type"],
            "document": profile["document"],
        }
    )
    request_digest = _independent_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=capability_name,
        schema_role="request",
        schema=request_schema,
    )
    response_digest = _independent_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=capability_name,
        schema_role="response",
        schema=response_schema,
    )
    package_digest = _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_contract_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "contract_id": package["contract_id"],
            "capability_name": capability_name,
            "semantic_profile": {
                "profile_id": profile["profile_id"],
                "media_type": profile["media_type"],
                "semantic_profile_digest": semantic_digest,
            },
            "request_schema": {
                "schema_id": request_schema["schema_id"],
                "schema_language": request_schema["schema_language"],
                "schema_digest": request_digest,
            },
            "response_schema": {
                "schema_id": response_schema["schema_id"],
                "schema_language": response_schema["schema_language"],
                "schema_digest": response_digest,
            },
        }
    )
    return {
        "semantic_profile": semantic_digest,
        "request_schema": request_digest,
        "response_schema": response_digest,
        "package": package_digest,
    }


def _independent_schema_digest(
    *,
    steward_plugin_id: str,
    capability_name: str,
    schema_role: str,
    schema: dict[str, Any],
) -> str:
    return _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_contract_schema_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "schema_role": schema_role,
            "schema_id": schema["schema_id"],
            "schema_language": schema["schema_language"],
            "schema": _independent_normalize_schema(schema["schema"]),
        }
    )


def _independent_normalize_schema(value: Any, *, parent_key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {
            key: _independent_normalize_schema(nested, parent_key=key)
            for key, nested in value.items()
        }
    if isinstance(value, list):
        normalized = [_independent_normalize_schema(nested, parent_key=None) for nested in value]
        return sorted(normalized) if parent_key in {"required", "enum"} else normalized
    return value


def _independent_digest(value: Any) -> str:
    canonical = _independent_canonical_text(value).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _independent_canonical_text(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if type(value) is int:
        return str(value)
    if isinstance(value, str):
        escaped: list[str] = ['"']
        for character in value:
            code_point = ord(character)
            if character == '"':
                escaped.append('\\"')
            elif character == "\\":
                escaped.append("\\\\")
            elif code_point <= 0x1F:
                escaped.append(f"\\u00{code_point:02x}")
            else:
                escaped.append(character)
        escaped.append('"')
        return "".join(escaped)
    if isinstance(value, list):
        return "[" + ",".join(_independent_canonical_text(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(
                _independent_canonical_text(key) + ":" + _independent_canonical_text(value[key])
                for key in sorted(value)
            )
            + "}"
        )
    raise TypeError(f"unsupported independent canonical value: {type(value).__name__}")
