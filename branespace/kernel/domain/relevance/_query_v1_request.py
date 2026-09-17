from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    to_json_compatible,
)

from ._query_v1_authority import (
    RelevanceQueryAuthorityScope,
    RelevanceQueryOperationSeal,
    _validate_caller,
    _validate_connection,
    _validate_destination,
    _validate_settings,
    _validate_source_runtime,
)
from ._query_v1_primitives import (
    _AUTHORITY_QUERY_FIELDS,
    _FOCUS_FIELDS,
    _HOST_VECTOR_FIELDS,
    _QUERY_ITEM_FIELDS,
    _QUERY_SPACE_FIELDS,
    _RANKING_FIELDS,
    _REQUEST_BODY_FIELDS,
    _REQUEST_FIELDS,
    _ROUTE_FIELDS,
    _TARGET_CLASS_FIELDS,
    MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER,
    MAX_RELEVANCE_QUERY_REQUEST_BYTES,
    MAX_RELEVANCE_QUERY_RESULTS,
    MAX_RELEVANCE_QUERY_TARGET_CLASSES,
    MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
    MAX_RELEVANCE_QUERY_TEXT_ITEMS,
    MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES,
    MAX_RELEVANCE_QUERY_VECTOR_DIMENSIONS,
    RELEVANCE_QUERY_AUTHORITY_KINDS,
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_REQUEST_DIGEST_PROTOCOL,
    RELEVANCE_QUERY_REQUEST_MODES,
    RELEVANCE_QUERY_REQUEST_SCHEMA_ID,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RELEVANCE_QUERY_ROUTE_DIGEST_PROTOCOL,
    RELEVANCE_QUERY_ROUTE_KINDS,
    RELEVANCE_QUERY_SCHEMA_VERSION,
    RelevanceQueryContractValidationError,
    _authority_id,
    _bounded_sequence,
    _bounded_text,
    _brane_id,
    _canonical_byte_limit,
    _digest,
    _enum,
    _exact_fields,
    _identifier,
    _json_object,
    _nonnegative_bounded_integer,
    _plugin_version,
    _positive_bounded_integer,
    _schema,
    _uuid,
    _validate_vector_data,
)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceQueryRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_relevance_query_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> RelevanceQueryRequest:
        return cls(payload)

    @property
    def operation_id(self) -> str:
        return self.payload["operation_id"]

    @property
    def request_mode(self) -> str:
        return self.payload["query"]["mode"]

    @property
    def operation_seal(self) -> RelevanceQueryOperationSeal:
        return RelevanceQueryOperationSeal.from_payload(self.payload["operation_seal"])

    @property
    def target_classes(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["target_classes"])

    @property
    def authority_scope(self) -> RelevanceQueryAuthorityScope:
        return RelevanceQueryAuthorityScope.from_payload(self.payload["authority_scope"])


def relevance_query_route_digest(route: Any) -> str:
    """Return the route digest after validating every route field except the digest itself."""
    value = _json_object(route, "relevance query route")
    expected_fields = _ROUTE_FIELDS - {"route_digest"}
    _exact_fields(value, expected_fields, "relevance query route")
    _validate_route_fields(value, require_route_digest=False)
    envelope = {
        "digest_protocol": RELEVANCE_QUERY_ROUTE_DIGEST_PROTOCOL,
        "route": value,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def relevance_query_request_digest(request_body: Any) -> str:
    """Digest one complete logical request body, excluding only its operation seal."""

    value = _json_object(request_body, "relevance query request body")
    _exact_fields(value, _REQUEST_BODY_FIELDS, "relevance query request body")
    _validate_relevance_query_request_body(value)
    envelope = {
        "digest_protocol": RELEVANCE_QUERY_REQUEST_DIGEST_PROTOCOL,
        "request": value,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def validate_relevance_query_request_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "relevance query request")
    _exact_fields(value, _REQUEST_FIELDS, "relevance query request")
    request_body = {key: nested for key, nested in value.items() if key != "operation_seal"}
    expected_request_digest = relevance_query_request_digest(request_body)
    _schema(value, schema_id=RELEVANCE_QUERY_REQUEST_SCHEMA_ID, field_name="request")
    operation_seal = RelevanceQueryOperationSeal.from_payload(value["operation_seal"])
    caller = value["caller"]
    route = value["route"]
    deadline = value["deadline_unix_ms"]
    _validate_operation_seal_matches_request(
        operation_seal.payload,
        operation_id=value["operation_id"],
        caller_plugin_id=caller["plugin_id"],
        deadline_unix_ms=deadline,
        request_digest=expected_request_digest,
        route=route,
    )
    _canonical_byte_limit(value, maximum=MAX_RELEVANCE_QUERY_REQUEST_BYTES, field_name="request")
    return freeze_json_like(value)


def _validate_relevance_query_request_body(value: Mapping[str, Any]) -> None:
    _schema(value, schema_id=RELEVANCE_QUERY_REQUEST_SCHEMA_ID, field_name="request")
    _uuid("operation_id", value["operation_id"])
    caller = _validate_caller(value["caller"])
    authority_scope = RelevanceQueryAuthorityScope.from_payload(value["authority_scope"])
    _validate_focus(value["focus"])
    query = _validate_query(value["query"])
    target_classes = _validate_target_classes(value["target_classes"])
    if not 1 <= len(target_classes) <= MAX_RELEVANCE_QUERY_TARGET_CLASSES:
        raise RelevanceQueryContractValidationError(
            "relevance query target_classes cardinality is outside the closed bound."
        )
    _positive_bounded_integer(
        "max_results", value["max_results"], maximum=MAX_RELEVANCE_QUERY_RESULTS
    )
    route = _validate_route(value["route"])
    if route["authority_scope_digest"] != authority_scope.digest:
        raise RelevanceQueryContractValidationError(
            "relevance query authority scope digest does not match the sealed route."
        )
    if query["mode"] != route["query_mode"]:
        raise RelevanceQueryContractValidationError(
            "relevance query representation mode does not match the sealed route."
        )
    if (
        query["mode"] == "host_vector"
        and query["vector_space_digest"] != route["query_space"]["vector_space_digest"]
    ):
        raise RelevanceQueryContractValidationError(
            "host vector input space does not match the sealed route."
        )
    if any(item["source_plugin_id"] != route["source_plugin_id"] for item in target_classes):
        raise RelevanceQueryContractValidationError(
            "relevance query target_classes must belong to the sealed route source plugin."
        )
    _validate_authority_scope_matches_request(
        authority_scope.payload,
        caller=caller,
        query=query,
        route=route,
    )
    _positive_bounded_integer(
        "deadline_unix_ms",
        value["deadline_unix_ms"],
        maximum=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER,
    )
    _canonical_byte_limit(
        value,
        maximum=MAX_RELEVANCE_QUERY_REQUEST_BYTES,
        field_name="request body",
    )


def validate_relevance_query_request_for_grant(
    request: RelevanceQueryRequest,
    grant: ScopedPermissionGrant,
) -> None:
    """Match the exact scoped-grant tuple; active status remains store policy."""

    if type(request) is not RelevanceQueryRequest:
        raise RelevanceQueryContractValidationError("request must be a RelevanceQueryRequest.")
    if type(grant) is not ScopedPermissionGrant:
        raise RelevanceQueryContractValidationError("grant must be a ScopedPermissionGrant.")
    route = request.payload["route"]
    expected = (
        request.payload["caller"]["plugin_id"],
        RELEVANCE_QUERY_CAPABILITY_NAME,
        RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
        route["authority_scope_schema_id"],
        route["authority_scope_digest"],
    )
    actual = (
        grant.caller_plugin_id,
        grant.capability_name,
        grant.risk_class,
        grant.authority_scope_schema_id,
        grant.authority_scope_digest,
    )
    if actual != expected:
        raise RelevanceQueryContractValidationError(
            "scoped permission grant does not authorize this relevance query request."
        )


def _validate_focus(value: Any) -> Mapping[str, Any]:
    focus = _json_object(value, "relevance query focus")
    _exact_fields(focus, _FOCUS_FIELDS, "relevance query focus")
    _authority_id("focus.authority_id", focus["authority_id"])
    for field_name in ("conversation_brane_id", "conversation_version_brane_id"):
        _brane_id(f"focus.{field_name}", focus[field_name])
    _nonnegative_bounded_integer(
        "focus.completed_content_revision",
        focus["completed_content_revision"],
    )
    _digest("focus.completed_content_digest", focus["completed_content_digest"])
    return focus


def _validate_query(value: Any) -> Mapping[str, Any]:
    query = _json_object(value, "relevance query representation")
    mode = _enum("query.mode", query.get("mode"), RELEVANCE_QUERY_REQUEST_MODES)
    if query.get("modality") != "text":
        raise RelevanceQueryContractValidationError(
            "relevance.query.v1 supports only the text modality."
        )
    if mode == "authority_query":
        if query.get("material_class") == "conversation.message_references":
            _exact_fields(
                query,
                frozenset({"mode", "modality", "material_class", "snapshot"}),
                "paged conversation query",
            )
            snapshot = _json_object(query["snapshot"], "query.snapshot")
            _exact_fields(
                snapshot, frozenset({"message_count", "feedback_revision"}), "query.snapshot"
            )
            _positive_bounded_integer(
                "query.snapshot.message_count",
                snapshot["message_count"],
                maximum=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER,
            )
            _nonnegative_bounded_integer(
                "query.snapshot.feedback_revision", snapshot["feedback_revision"]
            )
            return query
        _exact_fields(query, _AUTHORITY_QUERY_FIELDS, "authority query representation")
        _identifier("query.material_class", query["material_class"])
        items = _bounded_sequence(
            query["items"],
            "authority query items",
            maximum=MAX_RELEVANCE_QUERY_TEXT_ITEMS,
        )
        if not items:
            raise RelevanceQueryContractValidationError(
                "authority query representation requires at least one item."
            )
        aggregate_bytes = 0
        identities: set[str] = set()
        for item_value in items:
            item = _json_object(item_value, "authority query item")
            _exact_fields(item, _QUERY_ITEM_FIELDS, "authority query item")
            _brane_id("content_brane_id", item["content_brane_id"])
            _brane_id("content_version_brane_id", item["content_version_brane_id"])
            if item["content_version_brane_id"] in identities:
                raise RelevanceQueryContractValidationError(
                    "authority query items contain duplicate content versions."
                )
            identities.add(item["content_version_brane_id"])
            text = _bounded_text(
                "authority query item text",
                item["text"],
                maximum_characters=MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
            )
            aggregate_bytes += len(text.encode("utf-8"))
            if aggregate_bytes > MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES:
                raise RelevanceQueryContractValidationError(
                    "authority query material exceeds the aggregate UTF-8 byte limit."
                )
    else:
        _exact_fields(query, _HOST_VECTOR_FIELDS, "host vector representation")
        _digest("query.vector_space_digest", query["vector_space_digest"])
        dimensions = _positive_bounded_integer(
            "query.dimensions",
            query["dimensions"],
            maximum=MAX_RELEVANCE_QUERY_VECTOR_DIMENSIONS,
        )
        if query["encoding"] != "base64-f32le":
            raise RelevanceQueryContractValidationError("host vector encoding is unsupported.")
        _validate_vector_data(query["data"], dimensions=dimensions)
    return query


def _validate_target_classes(value: Any) -> tuple[Mapping[str, Any], ...]:
    items = _bounded_sequence(
        value,
        "relevance query target_classes",
        maximum=MAX_RELEVANCE_QUERY_TARGET_CLASSES,
    )
    normalized: list[Mapping[str, Any]] = []
    identities: set[tuple[str, str, str, str, str]] = set()
    for item_value in items:
        item = _json_object(item_value, "relevance query target class")
        _exact_fields(item, _TARGET_CLASS_FIELDS, "relevance query target class")
        for field_name in (
            "source_plugin_id",
            "brane_type_id",
            "version_brane_type_id",
            "facet_id",
        ):
            _identifier(f"target_class.{field_name}", item[field_name])
        _digest("target_class.facet_declaration_digest", item["facet_declaration_digest"])
        identity = (
            item["source_plugin_id"],
            item["brane_type_id"],
            item["version_brane_type_id"],
            item["facet_id"],
            item["facet_declaration_digest"],
        )
        if identity in identities:
            raise RelevanceQueryContractValidationError(
                "relevance query target_classes contain duplicates."
            )
        identities.add(identity)
        normalized.append(item)
    return tuple(normalized)


def _validate_route(value: Any) -> Mapping[str, Any]:
    route = _json_object(value, "relevance query route")
    _exact_fields(route, _ROUTE_FIELDS, "relevance query route")
    _validate_route_fields(route, require_route_digest=True)
    expected = relevance_query_route_digest(
        {key: nested for key, nested in route.items() if key != "route_digest"}
    )
    if route["route_digest"] != expected:
        raise RelevanceQueryContractValidationError(
            "relevance query route_digest does not match the exact route."
        )
    return route


def _validate_route_fields(value: Mapping[str, Any], *, require_route_digest: bool) -> None:
    _enum("route.route_kind", value["route_kind"], RELEVANCE_QUERY_ROUTE_KINDS)
    _enum("route.query_mode", value["query_mode"], RELEVANCE_QUERY_REQUEST_MODES)
    for field_name in (
        "source_plugin_id",
        "authority_mode_id",
        "provider_id",
        "provider_plugin_id",
        "provider_class",
        "corpus_id",
    ):
        _identifier(f"route.{field_name}", value[field_name])
    _enum(
        "route.authority_kind",
        value["authority_kind"],
        RELEVANCE_QUERY_AUTHORITY_KINDS,
    )
    for field_name in ("source_plugin_version", "provider_plugin_version"):
        _plugin_version(f"route.{field_name}", value[field_name])
    for field_name in (
        "source_manifest_digest",
        "authority_binding_digest",
        "provider_manifest_digest",
        "provider_runtime_artifact_digest",
        "contract_digest",
        "privacy_scope_digest",
        "tenant_scope_digest",
        "authority_scope_digest",
    ):
        _digest(f"route.{field_name}", value[field_name])
    if value["authority_scope_schema_id"] != RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID:
        raise RelevanceQueryContractValidationError(
            "relevance query route authority_scope_schema_id is unsupported."
        )
    _authority_id("route.authority_id", value["authority_id"])
    _nonnegative_bounded_integer("route.corpus_revision", value["corpus_revision"])
    source_runtime = _validate_source_runtime(value["source_runtime"])
    if value["authority_id"] != f"{value['source_plugin_id']}/{value['authority_mode_id']}":
        raise RelevanceQueryContractValidationError(
            "relevance query route authority id does not match its source plugin and mode."
        )
    settings = _validate_settings(value["settings"])
    _validate_connection(value["connection"])
    destination = _validate_destination(value["destination"])
    if destination["destination_id"] != value["provider_id"]:
        raise RelevanceQueryContractValidationError(
            "relevance query destination does not match the sealed provider."
        )
    query_space = _validate_query_space(value["query_space"])
    _validate_ranking(value["ranking"])
    if value["query_mode"] == "host_vector":
        if query_space["kind"] != "vector_space":
            raise RelevanceQueryContractValidationError(
                "host_vector relevance routes require an exact vector input space."
            )
    elif query_space["kind"] != "provider_private":
        raise RelevanceQueryContractValidationError(
            "authority_query relevance routes require a provider-private query space."
        )
    authority_kind = value["authority_kind"]
    route_kind = value["route_kind"]
    if route_kind == "host_local_projection" and value["provider_class"] != "local_runtime":
        raise RelevanceQueryContractValidationError(
            "host-local relevance routes require a local_runtime provider."
        )
    if authority_kind == "core_local":
        if route_kind != "host_local_projection":
            raise RelevanceQueryContractValidationError(
                "core-local relevance routes require host-local placement."
            )
        if destination["egress_class"] != "local_process":
            raise RelevanceQueryContractValidationError(
                "core-local relevance routes require local_process egress."
            )
        if value["connection"]["kind"] != "none":
            raise RelevanceQueryContractValidationError(
                "core-local relevance routes cannot carry a connection binding."
            )
        if settings["kind"] not in {"none", "revision"}:
            raise RelevanceQueryContractValidationError(
                "core-local relevance routes require absent or exact-revision settings."
            )
    elif authority_kind == "plugin_local_provider":
        if value["provider_class"] != "local_runtime":
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance routes require a local_runtime provider."
            )
        if destination["egress_class"] != "local_process":
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance routes require local_process egress."
            )
        if value["connection"]["kind"] != "none":
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance routes cannot carry a connection binding."
            )
        if settings["kind"] not in {"default_without_record", "revision"}:
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance routes require default-without-record or "
                "exact-revision settings."
            )
        if route_kind == "authority_local_provider" and (
            value["provider_plugin_id"] != value["source_plugin_id"]
            or value["provider_plugin_version"] != value["source_plugin_version"]
            or value["provider_manifest_digest"] != value["source_manifest_digest"]
        ):
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance routes require a same-release provider."
            )
        if source_runtime["kind"] != "artifact":
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance routes require a source runtime artifact."
            )
    else:
        if route_kind != "authority_local_provider":
            raise RelevanceQueryContractValidationError(
                "external relevance routes require authority-local placement."
            )
        if destination["egress_class"] == "local_process":
            raise RelevanceQueryContractValidationError(
                "external relevance routes cannot claim local_process egress."
            )
        if settings["kind"] != "revision":
            raise RelevanceQueryContractValidationError(
                "external relevance routes require a settings revision."
            )
        if value["connection"]["kind"] != "bound":
            raise RelevanceQueryContractValidationError(
                "external relevance routes require a connection binding."
            )
        if source_runtime["kind"] != "artifact":
            raise RelevanceQueryContractValidationError(
                "external relevance routes require a source runtime artifact."
            )
        if (
            value["provider_plugin_id"] != value["source_plugin_id"]
            or value["provider_plugin_version"] != value["source_plugin_version"]
            or value["provider_manifest_digest"] != value["source_manifest_digest"]
        ):
            raise RelevanceQueryContractValidationError(
                "external relevance routes require a same-release provider."
            )
    if value["contract_id"] != RELEVANCE_QUERY_CONTRACT_ID:
        raise RelevanceQueryContractValidationError(
            "relevance query route contract_id is unsupported."
        )
    if value["contract_digest"] != RELEVANCE_QUERY_CONTRACT_DIGEST:
        raise RelevanceQueryContractValidationError(
            "relevance query route contract_digest is unsupported."
        )
    if require_route_digest:
        _digest("route.route_digest", value["route_digest"])


def _validate_query_space(value: Any) -> Mapping[str, Any]:
    query_space = _json_object(value, "relevance query route query space")
    kind = query_space.get("kind")
    if type(kind) is not str or kind not in _QUERY_SPACE_FIELDS:
        raise RelevanceQueryContractValidationError(
            "relevance query route query space kind is unsupported."
        )
    _exact_fields(
        query_space,
        _QUERY_SPACE_FIELDS[kind],
        "relevance query route query space",
    )
    if kind == "vector_space":
        _digest("query_space.vector_space_digest", query_space["vector_space_digest"])
    return query_space


def _validate_ranking(value: Any) -> Mapping[str, Any]:
    ranking = _json_object(value, "relevance query route ranking")
    _exact_fields(ranking, _RANKING_FIELDS, "relevance query route ranking")
    for field_name in ("algorithm_id", "ranking_space_id"):
        _identifier(f"ranking.{field_name}", ranking[field_name])
    for field_name in (
        "algorithm_digest",
        "ranking_space_digest",
        "rerank_rule_digest",
    ):
        _digest(f"ranking.{field_name}", ranking[field_name])
    _nonnegative_bounded_integer("ranking.index_generation", ranking["index_generation"])
    return ranking


def _validate_authority_scope_matches_request(
    scope: Mapping[str, Any],
    *,
    caller: Mapping[str, Any],
    query: Mapping[str, Any],
    route: Mapping[str, Any],
) -> None:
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
    expected = {
        "schema_version": RELEVANCE_QUERY_SCHEMA_VERSION,
        "caller": to_json_compatible(caller),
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
            "runtime": to_json_compatible(route["source_runtime"]),
        },
        "settings": to_json_compatible(route["settings"]),
        "connection": to_json_compatible(route["connection"]),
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
        "destination": to_json_compatible(route["destination"]),
    }
    if to_json_compatible(scope) != expected:
        raise RelevanceQueryContractValidationError(
            "relevance query authority scope does not match the caller, query, and sealed route."
        )


def _validate_operation_seal_matches_request(
    seal: Mapping[str, Any],
    *,
    operation_id: str,
    caller_plugin_id: str,
    deadline_unix_ms: int,
    request_digest: str,
    route: Mapping[str, Any],
) -> None:
    if seal["request_digest"] != request_digest:
        raise RelevanceQueryContractValidationError(
            "relevance query operation seal request digest does not match the request."
        )
    expected = {
        "schema_version": RELEVANCE_QUERY_SCHEMA_VERSION,
        "operation_nonce": seal["operation_nonce"],
        "operation_id": operation_id,
        "caller_plugin_id": caller_plugin_id,
        "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
        "risk_class": RELEVANCE_QUERY_REQUIRED_RISK_CLASS.value,
        "deadline_unix_ms": deadline_unix_ms,
        "request_digest": request_digest,
        "authority_scope_schema_id": route["authority_scope_schema_id"],
        "authority_scope_digest": route["authority_scope_digest"],
        "route_digest": route["route_digest"],
    }
    if to_json_compatible(seal) != expected:
        raise RelevanceQueryContractValidationError(
            "relevance query operation seal does not match the request."
        )
