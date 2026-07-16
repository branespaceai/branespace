from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

SIGNED_64_MIN = -(2**63)
SIGNED_64_MAX = 2**63 - 1

CANONICAL_JSON_PROTOCOL = "branespace.canonical_json.v1"
SEMANTIC_PROFILE_DIGEST_PROTOCOL = "branespace.capability_semantic_profile_digest.v1"
CONTRACT_SCHEMA_DIGEST_PROTOCOL = "branespace.capability_contract_schema_digest.v1"
CAPABILITY_CONTRACT_DIGEST_PROTOCOL = "branespace.capability_contract_digest.v1"

MATERIALIZE_REQUEST_DOMAIN = "branespace.memory.materialize.request.v1"
MATERIALIZE_PROPOSAL_DOMAIN = "branespace.memory.materialize.proposal.v1"
MATERIALIZE_BINDING_DOMAIN = "branespace.memory.materialize.binding.v1"
MATERIALIZE_DIRECT_AUTHORITY_DOMAIN = "branespace.memory.materialize.direct_authority.v1"
PROJECT_PAYLOAD_DOMAIN = "branespace.memory.project.payload.v1"
PROJECT_DELIVERY_KEY_DOMAIN = "branespace.memory.project.delivery_key.v1"

MEMORY_DIGEST_DOMAINS = (
    MATERIALIZE_REQUEST_DOMAIN,
    MATERIALIZE_PROPOSAL_DOMAIN,
    MATERIALIZE_BINDING_DOMAIN,
    MATERIALIZE_DIRECT_AUTHORITY_DOMAIN,
    PROJECT_PAYLOAD_DOMAIN,
    PROJECT_DELIVERY_KEY_DOMAIN,
)

MATERIALIZE_CONTRACT_DIGEST = (
    "sha256:30057f53ae2fc7c75e4676f57b2f066324dc78bedc07066ca62317292bad8a5d"
)
PROJECT_CONTRACT_DIGEST = "sha256:9ff56e599a681065f09d48269e7637a314024f6bbc262e7465e0ccefc2b2d51a"

CANONICAL_DOMAIN_VALUE = {"schema_version": 1, "text": "café\n", "z": -2}
CANONICAL_DOMAIN_VALUE_HEX = (
    "7b22736368656d615f76657273696f6e223a312c2274657874223a22636166c3"
    "a95c7530303061222c227a223a2d327d"
)
CANONICAL_DOMAIN_DIGESTS = {
    MATERIALIZE_REQUEST_DOMAIN: (
        "sha256:faf0787a1656afeeeeeac44b00b1ed5c01dcdff9ff25324df93bf20da1c8cdee"
    ),
    MATERIALIZE_PROPOSAL_DOMAIN: (
        "sha256:c46dc5bcc6078c28539eaeef36cac3af0b48ac81f0ce262ba104ee9941c04347"
    ),
    MATERIALIZE_BINDING_DOMAIN: (
        "sha256:f3953965c9671b251d58058866a3a0a32e7702c2a5e7a14308face44e23b5b15"
    ),
    MATERIALIZE_DIRECT_AUTHORITY_DOMAIN: (
        "sha256:cbb990444aebcfa5953fb519c7acdc0ac97824ab8056515411303821e9a3046d"
    ),
    PROJECT_PAYLOAD_DOMAIN: (
        "sha256:c7e3b7871bf0bac2556d4cc4bdedfa4417d9f383e352c78a9bb0efa4cde6fb75"
    ),
    PROJECT_DELIVERY_KEY_DOMAIN: (
        "sha256:d777db810fd315a1196781e122ea9ddba025d7b77cfada6f11012419e2362ef4"
    ),
}

EXPECTED_CONTENT_OBJECT_ID = "c63c3c426fec9a1ec6b75ff8a17d36667b6e773db9c9f4628dee81bee0ff2227"
EXPECTED_REQUEST_DIGEST = "sha256:2ec265285157c78c957a53c72b3029ed0f051a987bef197051f6b7d845dee6f1"
EXPECTED_PROPOSAL_DIGEST = "sha256:71778922bad8802a5fb4d974c713932307d693115e50bf16dffc4fec5e00d209"
EXPECTED_PROJECT_AUTHORITY_SCOPE_DIGEST = (
    "sha256:bf42b3517c55c2b44647f026c4d769139f82eb90afd6efe146cd0ee3677bcc14"
)
EXPECTED_DIRECT_AUTHORITY_SCOPE_DIGEST = (
    "sha256:a76bf613f8a36854b3b1610d9b9d0092132cf9a9691cdba9ce15231a37249ffd"
)
EXPECTED_BINDING_DIGEST = "sha256:25851a2c75e80ae2479acb02a4d78f861527ccb2d85593fd7210dfcc07927212"
EXPECTED_PAYLOAD_DIGEST = "sha256:c00f5bf3cbb0c88e15403ebedf218768917fd561be8a3c4595740d216744f1fa"
EXPECTED_DELIVERY_KEY = "sha256:76b4606591c6f0dba5e168fd0ec91a378a915d873600adb41e9949d8d3718981"

EXPECTED_REVERSED_SOURCE_REQUEST_DIGEST = (
    "sha256:3cb3a24e02d86b5dd01cdcc50877903a7bea2c13b80f1977ef20327ed6ce5b8e"
)
EXPECTED_REVERSED_SOURCE_PROPOSAL_DIGEST = (
    "sha256:a0d828fe654f3c2b51ba6e9c9a3ccbe0d6f1b327755f69398bab733f5c866431"
)
EXPECTED_CHANGED_PAYLOAD_DIGEST = (
    "sha256:8236ebb43dd52e6bbe4b89af45df92fdc5c51f52205fe79eb3b6ecb2cfa192ab"
)

EXPECTED_NO_DOMAIN_DIGEST = (
    "sha256:391358c93ad65840e434f458357975e1383315e0696b1fa5a00a302bf3dfc97d"
)
EXPECTED_NO_NUL_REQUEST_DIGEST = (
    "sha256:24cfcc9b4ca2969fce66c2a7cf40ed759c1b8f2aa0c70c42604e03f970119dee"
)
EXPECTED_ORDINARY_JSON_REQUEST_DIGEST = (
    "sha256:a1e0ccb3bd907328270321650b8994d131a0335cf5b3c9bf3abc1e8fcad7ead7"
)


class IndependentCanonicalJsonError(ValueError):
    """Raised when a vector value is outside branespace.canonical_json.v1."""


@dataclass(frozen=True)
class MemoryContractPositiveVector:
    content_object: dict[str, Any]
    propose_request: dict[str, Any]
    proposal: dict[str, Any]
    project_authority_scope: dict[str, Any]
    direct_authority_scope: dict[str, Any]
    binding: dict[str, Any]
    projection_body: dict[str, Any]
    delivery_key_record: dict[str, Any]
    continue_evidence: dict[str, Any]


def canonical_json_bytes(value: Any) -> bytes:
    return _canonical_json_text(value, active_container_ids=set()).encode("utf-8")


def normalize_capability_contract_schema(value: Any) -> Any:
    """Independently apply ADR-117's only semantic schema normalization."""

    if type(value) is dict:
        normalized = {
            key: normalize_capability_contract_schema(nested) for key, nested in value.items()
        }
        for field_name in ("required", "enum"):
            field_value = normalized.get(field_name)
            if type(field_value) is list:
                if not all(type(item) is str for item in field_value):
                    raise IndependentCanonicalJsonError(
                        f"schema {field_name} values must be exact strings"
                    )
                normalized[field_name] = sorted(field_value)
        return normalized
    if type(value) is list:
        return [normalize_capability_contract_schema(item) for item in value]
    return value


def capability_semantic_profile_digest_envelope(
    *,
    steward_plugin_id: str,
    package: dict[str, Any],
) -> dict[str, Any]:
    profile = package["semantic_profile"]
    return {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": SEMANTIC_PROFILE_DIGEST_PROTOCOL,
        "steward_plugin_id": steward_plugin_id,
        "capability_name": package["capability_name"],
        "profile_id": profile["profile_id"],
        "media_type": profile["media_type"],
        "document": profile["document"],
    }


def capability_contract_schema_digest_envelope(
    *,
    steward_plugin_id: str,
    package: dict[str, Any],
    schema_role: str,
) -> dict[str, Any]:
    if schema_role not in {"request", "response"}:
        raise IndependentCanonicalJsonError("schema role is not request or response")
    schema = package[f"{schema_role}_schema"]
    return {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": CONTRACT_SCHEMA_DIGEST_PROTOCOL,
        "steward_plugin_id": steward_plugin_id,
        "capability_name": package["capability_name"],
        "schema_role": schema_role,
        "schema_id": schema["schema_id"],
        "schema_language": schema["schema_language"],
        "schema": normalize_capability_contract_schema(schema["schema"]),
    }


def capability_contract_package_digest_envelope(
    *,
    steward_plugin_id: str,
    package: dict[str, Any],
) -> dict[str, Any]:
    profile = package["semantic_profile"]
    request_schema = package["request_schema"]
    response_schema = package["response_schema"]
    component_digests = capability_contract_component_digests(
        steward_plugin_id=steward_plugin_id,
        package=package,
    )
    return {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": CAPABILITY_CONTRACT_DIGEST_PROTOCOL,
        "steward_plugin_id": steward_plugin_id,
        "contract_id": package["contract_id"],
        "capability_name": package["capability_name"],
        "semantic_profile": {
            "profile_id": profile["profile_id"],
            "media_type": profile["media_type"],
            "semantic_profile_digest": component_digests["semantic_profile"],
        },
        "request_schema": {
            "schema_id": request_schema["schema_id"],
            "schema_language": request_schema["schema_language"],
            "schema_digest": component_digests["request_schema"],
        },
        "response_schema": {
            "schema_id": response_schema["schema_id"],
            "schema_language": response_schema["schema_language"],
            "schema_digest": component_digests["response_schema"],
        },
    }


def capability_contract_component_digests(
    *,
    steward_plugin_id: str,
    package: dict[str, Any],
) -> dict[str, str]:
    return {
        "semantic_profile": _adr117_envelope_digest(
            capability_semantic_profile_digest_envelope(
                steward_plugin_id=steward_plugin_id,
                package=package,
            )
        ),
        "request_schema": _adr117_envelope_digest(
            capability_contract_schema_digest_envelope(
                steward_plugin_id=steward_plugin_id,
                package=package,
                schema_role="request",
            )
        ),
        "response_schema": _adr117_envelope_digest(
            capability_contract_schema_digest_envelope(
                steward_plugin_id=steward_plugin_id,
                package=package,
                schema_role="response",
            )
        ),
    }


def capability_contract_digests(
    *,
    steward_plugin_id: str,
    package: dict[str, Any],
) -> dict[str, str]:
    component_digests = capability_contract_component_digests(
        steward_plugin_id=steward_plugin_id,
        package=package,
    )
    return component_digests | {
        "package": _adr117_envelope_digest(
            capability_contract_package_digest_envelope(
                steward_plugin_id=steward_plugin_id,
                package=package,
            )
        )
    }


def memory_domain_digest(domain: str, value: Any) -> str:
    if type(domain) is not str or domain not in MEMORY_DIGEST_DOMAINS:
        raise IndependentCanonicalJsonError("memory digest domain is not admitted")
    payload = domain.encode("utf-8") + b"\x00" + canonical_json_bytes(value)
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def scoped_authority_scope_digest(value: Any) -> str:
    """Independently reproduce the existing generic scoped-grant digest."""

    canonical_json_bytes(value)
    payload = json.dumps(
        value,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def content_object_id(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _adr117_envelope_digest(envelope: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def decode_unique_json(raw: str) -> Any:
    def reject_constant(_value: str) -> None:
        raise IndependentCanonicalJsonError("JSON constants are not canonical values")

    def parse_integer(value: str) -> int:
        parsed = int(value)
        if not SIGNED_64_MIN <= parsed <= SIGNED_64_MAX:
            raise IndependentCanonicalJsonError("integer is outside signed 64-bit range")
        return parsed

    def reject_float(_value: str) -> None:
        raise IndependentCanonicalJsonError("floating values are not canonical values")

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, nested in pairs:
            if key in value:
                raise IndependentCanonicalJsonError("duplicate object member")
            value[key] = nested
        return value

    try:
        value = json.loads(
            raw,
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
            parse_float=reject_float,
            parse_int=parse_integer,
        )
    except IndependentCanonicalJsonError:
        raise
    except (RecursionError, TypeError, ValueError) as exc:
        raise IndependentCanonicalJsonError("raw JSON is invalid") from exc
    canonical_json_bytes(value)
    return value


def build_positive_vector() -> MemoryContractPositiveVector:
    operation_id = "123e4567-e89b-42d3-a456-426614174000"
    scope = {
        "target_type": "brane",
        "target_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    }
    sources = [
        {
            "target_type": "event",
            "target_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        },
        {"target_type": "object", "target_id": "c" * 64},
    ]
    content = {
        "schema_id": "memory.item.content.v1",
        "text": "Remember café.\n",
        "utf8_bytes": 16,
        "media_type": "text/plain;charset=utf-8",
    }
    propose_request = {
        "schema_version": 1,
        "phase": "propose",
        "operation_id": operation_id,
        "content": content,
        "scope": scope,
        "sources": sources,
        "canonical_evidence": [],
    }
    proposal = _proposal_for_sources(content=content, scope=scope, sources=sources)

    semantic_provider = {
        "provider_id": "default.memory.semantic",
        "provider_plugin_id": "ai.branespace.memory.default",
        "capability_name": "memory.materialize",
        "activated_manifest_digest": "sha256:" + "1" * 64,
        "runtime_artifact_revision": "sha256:" + "2" * 64,
        "contract": {
            "contract_steward_plugin_id": "ai.branespace.core.memory",
            "contract_id": "memory.materialize.v1",
            "contract_digest": MATERIALIZE_CONTRACT_DIGEST,
        },
    }
    project_provider = {
        "provider_id": "sqlite.memory.projection",
        "provider_plugin_id": "ai.branespace.memory.projection.sqlite",
        "capability_name": "memory.project",
        "activated_manifest_digest": "sha256:" + "3" * 64,
        "runtime_artifact_revision": "sha256:" + "4" * 64,
        "contract": {
            "contract_steward_plugin_id": "ai.branespace.core.memory",
            "contract_id": "memory.project.v1",
            "contract_digest": PROJECT_CONTRACT_DIGEST,
        },
    }
    project_authority_scope = {
        "schema_version": 1,
        "provider_id": project_provider["provider_id"],
        "provider_plugin_id": project_provider["provider_plugin_id"],
        "contract_steward_plugin_id": project_provider["contract"]["contract_steward_plugin_id"],
        "contract_id": project_provider["contract"]["contract_id"],
        "contract_digest": project_provider["contract"]["contract_digest"],
        "store_id": "memory.local",
        "generation_id": "generation.one",
        "scope": scope,
    }
    direct_authority_scope = {
        "schema_version": 1,
        "command": "kernel.memory_items.materialize",
        "origin": "local.cli",
        "initiator_kind": "local_operator",
        "initiator_id": "local.node.operator",
        "operation_id": operation_id,
        "semantic_provider_id": semantic_provider["provider_id"],
        "semantic_provider_plugin_id": semantic_provider["provider_plugin_id"],
        "scope": scope,
        "request_digest": EXPECTED_REQUEST_DIGEST,
        "project_authority_scope_digest": EXPECTED_PROJECT_AUTHORITY_SCOPE_DIGEST,
        "persistence_observation": {
            "capture_intent": "explicit",
            "persistence_mode": "persistent_local",
            "decision": "allow",
        },
    }
    binding = {
        "schema_id": "memory.materialization.binding.v1",
        "operation_id": operation_id,
        "command": "kernel.memory_items.materialize",
        "origin": "local.cli",
        "initiator_kind": "local_operator",
        "initiator_id": "local.node.operator",
        "scope": scope,
        "semantic_provider": semantic_provider,
        "project_provider": project_provider,
        "store_id": "memory.local",
        "generation_id": "generation.one",
        "direct_authority_scope": direct_authority_scope,
        "direct_authority_scope_digest": EXPECTED_DIRECT_AUTHORITY_SCOPE_DIGEST,
        "project_authority_scope": project_authority_scope,
        "project_authority_scope_digest": EXPECTED_PROJECT_AUTHORITY_SCOPE_DIGEST,
    }
    continue_evidence = {
        "item_id": "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
        "item_created_event_id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        "content_object_id": EXPECTED_CONTENT_OBJECT_ID,
        "materialization_event_id": "ffffffff-ffff-4fff-8fff-ffffffffffff",
        "content_relation_id": "11111111-1111-4111-8111-111111111111",
        "scope_relation_id": "22222222-2222-4222-8222-222222222222",
        "source_relation_ids": [
            "33333333-3333-4333-8333-333333333333",
            "44444444-4444-4444-8444-444444444444",
        ],
        "request_digest": EXPECTED_REQUEST_DIGEST,
        "proposal_digest": EXPECTED_PROPOSAL_DIGEST,
        "binding_digest": EXPECTED_BINDING_DIGEST,
    }
    projection_body = {
        "schema_id": "memory.item.projection.v1",
        "item_id": continue_evidence["item_id"],
        "content_object_id": EXPECTED_CONTENT_OBJECT_ID,
        "materialization_event_id": continue_evidence["materialization_event_id"],
        "content": content,
        "scope": scope,
        "sources": sources,
    }
    delivery_key_record = {
        "operation_id": operation_id,
        "item_id": continue_evidence["item_id"],
        "content_object_id": EXPECTED_CONTENT_OBJECT_ID,
        "materialization_event_id": continue_evidence["materialization_event_id"],
        "semantic_provider": semantic_provider,
        "project_provider": project_provider,
        "store_id": "memory.local",
        "generation_id": "generation.one",
    }
    return MemoryContractPositiveVector(
        content_object=content,
        propose_request=propose_request,
        proposal=proposal,
        project_authority_scope=project_authority_scope,
        direct_authority_scope=direct_authority_scope,
        binding=binding,
        projection_body=projection_body,
        delivery_key_record=delivery_key_record,
        continue_evidence=continue_evidence,
    )


def proposal_with_reversed_sources(vector: MemoryContractPositiveVector) -> dict[str, Any]:
    sources = list(reversed(vector.propose_request["sources"]))
    return _proposal_for_sources(
        content=vector.content_object,
        scope=vector.propose_request["scope"],
        sources=sources,
    )


def _proposal_for_sources(
    *,
    content: dict[str, Any],
    scope: dict[str, Any],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "content_object_intent": {
            "local_ref": "content",
            "role": "memory.literal_content",
            "content": content,
        },
        "item_brane_intent": {
            "local_ref": "item",
            "brane_type": "core.memory.item",
        },
        "content_relation_intent": {
            "local_ref": "item_content",
            "relation_type": "core.memory.item.has_content_object",
            "item_ref": "item",
            "content_ref": "content",
        },
        "scope_relation_intent": {
            "local_ref": "item_scope",
            "relation_type": "core.memory.item.in_scope",
            "item_ref": "item",
            "scope": scope,
        },
        "source_relation_intents": [
            {
                "local_ref": f"item_source.{index}",
                "relation_type": "core.memory.item.has_source",
                "item_ref": "item",
                "source": source,
            }
            for index, source in enumerate(sources)
        ],
    }


def _canonical_json_text(value: Any, *, active_container_ids: set[int]) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if type(value) is int:
        if not SIGNED_64_MIN <= value <= SIGNED_64_MAX:
            raise IndependentCanonicalJsonError("integer is outside signed 64-bit range")
        return str(value)
    if type(value) is str:
        return _canonical_json_string(value)
    if type(value) not in {dict, list}:
        raise IndependentCanonicalJsonError("value is not an exact canonical JSON type")

    identity = id(value)
    if identity in active_container_ids:
        raise IndependentCanonicalJsonError("canonical JSON value contains a cycle")
    active_container_ids.add(identity)
    try:
        if type(value) is list:
            return (
                "["
                + ",".join(
                    _canonical_json_text(item, active_container_ids=active_container_ids)
                    for item in value
                )
                + "]"
            )

        keys = tuple(value)
        if not all(type(key) is str for key in keys):
            raise IndependentCanonicalJsonError("object keys must be exact strings")
        for key in keys:
            _require_unicode_scalars(key)
        return (
            "{"
            + ",".join(
                _canonical_json_string(key)
                + ":"
                + _canonical_json_text(value[key], active_container_ids=active_container_ids)
                for key in sorted(keys)
            )
            + "}"
        )
    finally:
        active_container_ids.remove(identity)


def _canonical_json_string(value: str) -> str:
    _require_unicode_scalars(value)
    output = ['"']
    for character in value:
        code_point = ord(character)
        if character == '"':
            output.append('\\"')
        elif character == "\\":
            output.append("\\\\")
        elif code_point <= 0x1F:
            output.append(f"\\u00{code_point:02x}")
        else:
            output.append(character)
    output.append('"')
    return "".join(output)


def _require_unicode_scalars(value: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise IndependentCanonicalJsonError("string contains a lone surrogate")
