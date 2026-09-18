from __future__ import annotations

import base64
import hashlib
import json
import struct
import uuid
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.plugin_api.contracts.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_REQUEST_SCHEMA_ID,
    RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
    RelevanceQueryAuthorityScope,
    relevance_query_request_digest,
    relevance_query_route_digest,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

_PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"
_MANIFEST_PATH = _PLUGIN_ROOT / "core.relevance" / "plugin.json"
_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=20_000,
    max_depth=16,
    max_string_utf8_bytes=5_000_000,
    max_array_items=5_000,
    max_integer_bits=64,
)

_EXPECTED_DIGESTS = {
    "semantic": "sha256:b72c109ecde0447ab3bcf73404e629a3b8d2f7aa9015abc15d2a4217e89f5226",
    "request": "sha256:8b914718c4faf08c2a103168b70ac071339e0320671409c0ecfc45e8abcff137",
    "response": "sha256:024807202336b6ae11b074d4cc468a175f72223d867c3259a2e230de45c89de2",
    "package": "sha256:8eb345326571fa669fed6f2c7fc12a6bae2bb333453e53a21daed10397ebf078",
}

_EXACT_FACADE_EXPORTS = (
    "RelevanceQuerySourceReader",
    "MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER",
    "MAX_RELEVANCE_QUERY_LINEAGE_ITEMS",
    "MAX_RELEVANCE_QUERY_REQUEST_BYTES",
    "MAX_RELEVANCE_QUERY_RESPONSE_BYTES",
    "MAX_RELEVANCE_QUERY_RESULTS",
    "MAX_RELEVANCE_QUERY_SCORE_CHARACTERS",
    "MAX_RELEVANCE_QUERY_TARGET_CLASSES",
    "MAX_RELEVANCE_QUERY_TEXT_CHARACTERS",
    "MAX_RELEVANCE_QUERY_TEXT_ITEMS",
    "MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES",
    "MAX_RELEVANCE_QUERY_VECTOR_DATA_CHARACTERS",
    "MAX_RELEVANCE_QUERY_VECTOR_DIMENSIONS",
    "RELEVANCE_QUERY_CAPABILITY_NAME",
    "RELEVANCE_FEDERATION_PROJECTION_SCHEMA_ID",
    "RELEVANCE_QUERY_AUTHORITY_KINDS",
    "RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID",
    "RELEVANCE_QUERY_CONTRACT_DIGEST",
    "RELEVANCE_QUERY_CONTRACT_ID",
    "RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID",
    "RELEVANCE_QUERY_COVERAGE_STATES",
    "RELEVANCE_QUERY_DISCLOSURE_CLASSES",
    "RELEVANCE_QUERY_EGRESS_CLASSES",
    "RELEVANCE_QUERY_FRESHNESS_STATES",
    "RELEVANCE_QUERY_PROVIDER_STATES",
    "RELEVANCE_QUERY_REQUEST_DIGEST_PROTOCOL",
    "RELEVANCE_QUERY_REQUEST_MODES",
    "RELEVANCE_QUERY_REQUEST_SCHEMA_ID",
    "RELEVANCE_QUERY_REQUIRED_RISK_CLASS",
    "RELEVANCE_QUERY_RESPONSE_SCHEMA_ID",
    "RELEVANCE_QUERY_ROUTE_DIGEST_PROTOCOL",
    "RELEVANCE_QUERY_ROUTE_KINDS",
    "RELEVANCE_QUERY_SCHEMA_VERSION",
    "RelevanceQueryAuthorityScope",
    "RelevanceQueryContractValidationError",
    "RelevanceQueryOperationSeal",
    "RelevanceQueryRequest",
    "RelevanceQueryResponse",
    "relevance_query_authority_scope_digest",
    "relevance_query_request_digest",
    "relevance_query_route_digest",
    "validate_relevance_query_authority_scope_payload",
    "validate_relevance_query_operation_seal_payload",
    "validate_relevance_query_request_payload",
    "validate_relevance_query_response_for_request",
    "validate_relevance_query_response_payload",
)


def _id(value: int) -> str:
    return str(uuid.UUID(f"00000000-0000-4000-8000-{value:012x}"))


def _sha(character: str) -> str:
    return "sha256:" + (character * 64)


def _authority(plugin_id: str, mode_id: str) -> str:
    return f"{plugin_id}/{mode_id}"


def _authority_scope(
    route: dict[str, object],
    query: dict[str, object],
    caller: dict[str, object] | None = None,
) -> dict[str, object]:
    if query["mode"] == "host_vector":
        disclosure = {
            "class": "query_vector",
            "vector_space_digest": query["vector_space_digest"],
        }
    else:
        disclosure = {
            "class": "query_content",
            "modality": query["modality"],
            "material_class": query["material_class"],
        }
    value: dict[str, object] = {
        "schema_version": 1,
        "caller": caller
        or {
            "plugin_id": "ai.branespace.shell.spatial",
            "purpose_id": "spatial.conversation.relevance.v1",
        },
        "authority": {
            "kind": route["authority_kind"],
            "mode_id": route["authority_mode_id"],
            "authority_id": route["authority_id"],
            "binding_digest": route["authority_binding_digest"],
        },
        "source": {
            "plugin_id": route["source_plugin_id"],
            "plugin_version": route["source_plugin_version"],
            "manifest_digest": route["source_manifest_digest"],
            "runtime": dict(route["source_runtime"]),  # type: ignore[arg-type]
        },
        "settings": dict(route["settings"]),  # type: ignore[arg-type]
        "connection": dict(route["connection"]),  # type: ignore[arg-type]
        "provider": {
            "provider_id": route["provider_id"],
            "plugin_id": route["provider_plugin_id"],
            "provider_class": route["provider_class"],
            "plugin_version": route["provider_plugin_version"],
            "manifest_digest": route["provider_manifest_digest"],
            "runtime_artifact_digest": route["provider_runtime_artifact_digest"],
        },
        "contract": {
            "contract_id": route["contract_id"],
            "contract_digest": route["contract_digest"],
        },
        "corpus_id": route["corpus_id"],
        "privacy_scope_digest": route["privacy_scope_digest"],
        "tenant_scope_digest": route["tenant_scope_digest"],
        "route_kind": route["route_kind"],
        "query_mode": route["query_mode"],
        "disclosure": disclosure,
        "destination": dict(route["destination"]),  # type: ignore[arg-type]
    }
    return value


def _bind_request_authority(request: dict[str, object]) -> None:
    route = request["route"]
    existing_seal = request.get("operation_seal")
    operation_nonce = (
        existing_seal["operation_nonce"]  # type: ignore[index]
        if isinstance(existing_seal, dict)
        else _id(900)
    )
    route.pop("route_digest", None)  # type: ignore[union-attr]
    scope = _authority_scope(  # type: ignore[arg-type]
        route,
        request["query"],
        request["caller"],
    )
    request["authority_scope"] = scope
    route["authority_scope_digest"] = RelevanceQueryAuthorityScope.from_payload(  # type: ignore[index]
        scope
    ).digest
    route["route_digest"] = relevance_query_route_digest(route)  # type: ignore[index]
    request_body = {key: nested for key, nested in request.items() if key != "operation_seal"}
    request["operation_seal"] = {
        "schema_version": 1,
        "operation_nonce": operation_nonce,
        "operation_id": request["operation_id"],
        "caller_plugin_id": request["caller"]["plugin_id"],  # type: ignore[index]
        "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
        "risk_class": RiskClass.HIGH.value,
        "deadline_unix_ms": request["deadline_unix_ms"],
        "request_digest": relevance_query_request_digest(request_body),
        "authority_scope_schema_id": RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": route["authority_scope_digest"],  # type: ignore[index]
        "route_digest": route["route_digest"],  # type: ignore[index]
    }


def _route() -> dict[str, object]:
    value: dict[str, object] = {
        "route_kind": "authority_local_provider",
        "source_plugin_id": "ai.branespace.crm.simple",
        "source_plugin_version": "1.2.3",
        "source_manifest_digest": _sha("a"),
        "source_runtime": {"kind": "artifact", "artifact_digest": _sha("8")},
        "authority_kind": "external_provider",
        "authority_mode_id": "supabase",
        "authority_id": _authority("ai.branespace.crm.simple", "supabase"),
        "authority_binding_digest": _sha("b"),
        "settings": {"kind": "revision", "revision": "settings-revision-7"},
        "connection": {"kind": "bound", "binding_digest": _sha("c")},
        "query_mode": "authority_query",
        "query_space": {"kind": "provider_private"},
        "provider_id": "ai.branespace.crm.simple.relevance",
        "provider_plugin_id": "ai.branespace.crm.simple",
        "provider_class": "local_runtime",
        "provider_plugin_version": "1.2.3",
        "provider_manifest_digest": _sha("a"),
        "provider_runtime_artifact_digest": _sha("d"),
        "contract_id": RELEVANCE_QUERY_CONTRACT_ID,
        "contract_digest": RELEVANCE_QUERY_CONTRACT_DIGEST,
        "privacy_scope_digest": _sha("e"),
        "tenant_scope_digest": _sha("f"),
        "authority_scope_schema_id": RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
        "corpus_id": "crm.simple.records.v1",
        "corpus_revision": 9,
        "destination": {
            "destination_id": "ai.branespace.crm.simple.relevance",
            "egress_class": "user_owned_remote",
        },
        "ranking": {
            "algorithm_id": "crm.relevance.pgvector.v1",
            "algorithm_digest": _sha("5"),
            "index_generation": 3,
            "ranking_space_id": "crm.relevance.cosine.v1",
            "ranking_space_digest": _sha("6"),
            "rerank_rule_digest": _sha("7"),
        },
    }
    query = {
        "mode": "authority_query",
        "modality": "text",
        "material_class": "conversation.completed_content",
    }
    scope = RelevanceQueryAuthorityScope.from_payload(_authority_scope(value, query))
    value["authority_scope_digest"] = scope.digest
    value["route_digest"] = relevance_query_route_digest(value)
    return value


def _target_class() -> dict[str, object]:
    value: dict[str, object] = {
        "source_plugin_id": "ai.branespace.crm.simple",
        "brane_type_id": "crm.record",
        "version_brane_type_id": "crm.record.version",
        "facet_id": "crm.record.semantic_text.v1",
        "facet_declaration_digest": _sha("2"),
    }
    return value


def _authority_query_request(*, max_results: int = 4) -> dict[str, object]:
    query: dict[str, object] = {
        "mode": "authority_query",
        "modality": "text",
        "material_class": "conversation.completed_content",
        "items": [
            {
                "content_brane_id": _id(6),
                "content_version_brane_id": _id(7),
                "text": "Acme renewal risk",
            }
        ],
    }
    route = _route()
    operation_id = _id(2)
    deadline_unix_ms = 1_788_489_600_000
    value: dict[str, object] = {
        "schema_id": RELEVANCE_QUERY_REQUEST_SCHEMA_ID,
        "schema_version": 1,
        "operation_id": operation_id,
        "operation_seal": {
            "schema_version": 1,
            "operation_nonce": _id(900),
            "operation_id": operation_id,
            "caller_plugin_id": "ai.branespace.shell.spatial",
            "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
            "risk_class": RiskClass.HIGH.value,
            "deadline_unix_ms": deadline_unix_ms,
            "request_digest": _sha("0"),
            "authority_scope_schema_id": RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            "authority_scope_digest": route["authority_scope_digest"],
            "route_digest": route["route_digest"],
        },
        "caller": {
            "plugin_id": "ai.branespace.shell.spatial",
            "purpose_id": "spatial.conversation.relevance.v1",
        },
        "authority_scope": _authority_scope(route, query),
        "focus": {
            "authority_id": _authority("ai.branespace.core.conversations", "local"),
            "conversation_brane_id": _id(4),
            "conversation_version_brane_id": _id(5),
            "completed_content_revision": 12,
            "completed_content_digest": _sha("3"),
        },
        "query": query,
        "target_classes": [_target_class()],
        "max_results": max_results,
        "route": route,
        "deadline_unix_ms": deadline_unix_ms,
    }
    request_body = {key: nested for key, nested in value.items() if key != "operation_seal"}
    value["operation_seal"]["request_digest"] = relevance_query_request_digest(  # type: ignore[index]
        request_body
    )
    return value


def _host_vector_request() -> dict[str, object]:
    value = _authority_query_request()
    value["query"] = {
        "mode": "host_vector",
        "modality": "text",
        "vector_space_digest": _sha("4"),
        "dimensions": 3,
        "encoding": "base64-f32le",
        "data": base64.b64encode(struct.pack("<3f", 0.25, -0.5, 1.0)).decode("ascii"),
    }
    route = value["route"]
    route["query_mode"] = "host_vector"  # type: ignore[index]
    route["query_space"] = {  # type: ignore[index]
        "kind": "vector_space",
        "vector_space_digest": _sha("4"),
    }
    _bind_request_authority(value)
    return value


def _host_local_vector_request(*, explicit_settings: bool = False) -> dict[str, object]:
    value = _host_vector_request()
    route = value["route"]
    route.update(  # type: ignore[union-attr]
        {
            "route_kind": "host_local_projection",
            "authority_kind": "core_local",
            "authority_mode_id": "core_local",
            "authority_id": _authority("ai.branespace.crm.simple", "core_local"),
            "source_runtime": {"kind": "none"},
            "settings": (
                {"kind": "revision", "revision": "settings-revision-core-local-3"}
                if explicit_settings
                else {"kind": "none"}
            ),
            "connection": {"kind": "none"},
            "destination": {
                "destination_id": "ai.branespace.crm.simple.relevance",
                "egress_class": "local_process",
            },
        }
    )
    _bind_request_authority(value)
    return value


def _host_local_authority_query_request() -> dict[str, object]:
    value = _authority_query_request()
    route = value["route"]
    route.update(  # type: ignore[union-attr]
        {
            "route_kind": "host_local_projection",
            "authority_kind": "core_local",
            "authority_mode_id": "core_local",
            "authority_id": _authority("ai.branespace.crm.simple", "core_local"),
            "source_runtime": {"kind": "none"},
            "settings": {"kind": "none"},
            "connection": {"kind": "none"},
            "destination": {
                "destination_id": "ai.branespace.crm.simple.relevance",
                "egress_class": "local_process",
            },
        }
    )
    _bind_request_authority(value)
    return value


def _plugin_local_request(
    *,
    route_kind: str,
    settings: dict[str, object] | None = None,
) -> dict[str, object]:
    value = (
        _host_vector_request()
        if route_kind == "host_local_projection"
        else _authority_query_request()
    )
    route = value["route"]
    route.update(  # type: ignore[union-attr]
        {
            "route_kind": route_kind,
            "authority_kind": "plugin_local_provider",
            "authority_mode_id": "plugin_local",
            "authority_id": _authority("ai.branespace.crm.simple", "plugin_local"),
            "settings": settings or {"kind": "default_without_record"},
            "connection": {"kind": "none"},
            "destination": {
                "destination_id": "ai.branespace.crm.simple.relevance",
                "egress_class": "local_process",
            },
        }
    )
    _bind_request_authority(value)
    return value


def _brane_ref(*, stable: int, version: int) -> dict[str, object]:
    return {
        "authority_id": _authority("ai.branespace.crm.simple", "supabase"),
        "brane_type_id": "crm.record",
        "brane_id": _id(stable),
        "version_brane_type_id": "crm.record.version",
        "version_brane_id": _id(version),
    }


def _provider_trace() -> dict[str, object]:
    route = _route()
    return {
        "authority_id": route["authority_id"],
        "provider_id": route["provider_id"],
        "provider_plugin_id": route["provider_plugin_id"],
        "provider_class": route["provider_class"],
        "provider_runtime_artifact_digest": route["provider_runtime_artifact_digest"],
        "contract_id": route["contract_id"],
        "contract_digest": route["contract_digest"],
        "algorithm_id": "crm.relevance.pgvector.v1",
        "algorithm_digest": _sha("5"),
        "corpus_id": route["corpus_id"],
        "index_generation": 3,
        "ranking_space_id": "crm.relevance.cosine.v1",
        "ranking_space_digest": _sha("6"),
        "rerank_rule_digest": _sha("7"),
    }


def _claim(*, rank: int = 1, stable: int = 8, version: int = 9) -> dict[str, object]:
    trace = _provider_trace()
    target = _brane_ref(stable=stable, version=version)
    return {
        "rank": rank,
        "target": target,
        "facet": {
            "source_plugin_id": "ai.branespace.crm.simple",
            "facet_id": "crm.record.semantic_text.v1",
            "facet_declaration_digest": _sha("2"),
        },
        "presentable_parent": _brane_ref(stable=10, version=11),
        "source_lineage": [
            {
                "relation_type_id": "crm.record.derived_from",
                "source": _brane_ref(stable=10, version=11),
            }
        ],
        "evidence": {
            "evidence_type_id": "crm.relevance.pgvector.evidence.v1",
            "evidence_digest": _sha("8"),
        },
        "basis": {
            "provider_id": trace["provider_id"],
            "algorithm_digest": trace["algorithm_digest"],
            "corpus_id": trace["corpus_id"],
            "index_generation": trace["index_generation"],
            "ranking_space_digest": trace["ranking_space_digest"],
            "corpus_revision": 9,
            "indexed_through_revision": 9,
            "coverage": "complete",
            "freshness": "current",
        },
        "score": {
            "value": "0.875",
            "ranking_space_id": trace["ranking_space_id"],
            "ranking_space_digest": trace["ranking_space_digest"],
            "score_semantics_id": "crm.relevance.cosine.score.v1",
            "score_semantics_digest": _sha("9"),
        },
    }


def _response(*, claims: list[dict[str, object]] | None = None) -> dict[str, object]:
    route = _route()
    return {
        "schema_id": RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
        "schema_version": 1,
        "operation_id": _id(2),
        "route_digest": route["route_digest"],
        "state": "ready",
        "coverage": "complete",
        "freshness": "current",
        "corpus_revision": 9,
        "indexed_through_revision": 9,
        "provider_trace": _provider_trace(),
        "claims": [_claim()] if claims is None else claims,
    }


def _normalize_schema(value: Any, parent_key: str | None = None) -> Any:
    if type(value) is dict:
        return {key: _normalize_schema(item, key) for key, item in value.items()}
    if type(value) is list:
        items = [_normalize_schema(item) for item in value]
        return sorted(items) if parent_key in {"required", "enum"} else items
    return value


def _quote_canonical_string(value: str) -> str:
    output = ['"']
    for character in value:
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise ValueError("canonical JSON cannot contain a lone surrogate")
        if character == '"':
            output.append('\\"')
        elif character == "\\":
            output.append("\\\\")
        elif code_point <= 0x1F:
            output.append(f"\\u00{code_point:02x}")
        else:
            output.append(character)
    return "".join(output) + '"'


def _canonical_text(value: Any) -> str:
    if value is None:
        return "null"
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is int:
        return str(value)
    if type(value) is str:
        return _quote_canonical_string(value)
    if type(value) is list:
        return "[" + ",".join(_canonical_text(item) for item in value) + "]"
    if type(value) is dict:
        return (
            "{"
            + ",".join(
                _quote_canonical_string(key) + ":" + _canonical_text(value[key])
                for key in sorted(value)
            )
            + "}"
        )
    raise TypeError(f"unsupported canonical value: {type(value).__name__}")


def _independent_digest(value: dict[str, Any]) -> str:
    encoded = _canonical_text(value).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _independent_contract_digests() -> dict[str, str]:
    manifest = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
    contract = manifest["capabilities"]["contracts"][0]
    steward = manifest["id"]
    capability = contract["capability_name"]
    semantic = contract["semantic_profile"]
    request = contract["request_schema"]
    response = contract["response_schema"]
    semantic_digest = _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_semantic_profile_digest.v1",
            "steward_plugin_id": steward,
            "capability_name": capability,
            "profile_id": semantic["profile_id"],
            "media_type": semantic["media_type"],
            "document": semantic["document"],
        }
    )

    def schema_digest(schema: dict[str, Any], role: str) -> str:
        return _independent_digest(
            {
                "canonical_json_protocol": "branespace.canonical_json.v1",
                "digest_protocol": "branespace.capability_contract_schema_digest.v1",
                "steward_plugin_id": steward,
                "capability_name": capability,
                "schema_role": role,
                "schema_id": schema["schema_id"],
                "schema_language": schema["schema_language"],
                "schema": _normalize_schema(schema["schema"]),
            }
        )

    request_digest = schema_digest(request, "request")
    response_digest = schema_digest(response, "response")
    package_digest = _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_contract_digest.v1",
            "steward_plugin_id": steward,
            "contract_id": contract["contract_id"],
            "capability_name": capability,
            "semantic_profile": {
                "profile_id": semantic["profile_id"],
                "media_type": semantic["media_type"],
                "semantic_profile_digest": semantic_digest,
            },
            "request_schema": {
                "schema_id": request["schema_id"],
                "schema_language": request["schema_language"],
                "schema_digest": request_digest,
            },
            "response_schema": {
                "schema_id": response["schema_id"],
                "schema_language": response["schema_language"],
                "schema_digest": response_digest,
            },
        }
    )
    return {
        "semantic": semantic_digest,
        "request": request_digest,
        "response": response_digest,
        "package": package_digest,
    }
