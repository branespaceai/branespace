from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

from ._query_v1_primitives import (
    _AUTHORITY_SCOPE_AUTHORITY_FIELDS,
    _AUTHORITY_SCOPE_CONTRACT_FIELDS,
    _AUTHORITY_SCOPE_FIELDS,
    _AUTHORITY_SCOPE_PROVIDER_FIELDS,
    _AUTHORITY_SCOPE_SOURCE_FIELDS,
    _CALLER_FIELDS,
    _CONNECTION_FIELDS,
    _DESTINATION_FIELDS,
    _DISCLOSURE_FIELDS,
    _OPERATION_SEAL_FIELDS,
    _SETTINGS_FIELDS,
    _SOURCE_RUNTIME_FIELDS,
    MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER,
    RELEVANCE_QUERY_AUTHORITY_KINDS,
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_EGRESS_CLASSES,
    RELEVANCE_QUERY_REQUEST_MODES,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RELEVANCE_QUERY_ROUTE_KINDS,
    RELEVANCE_QUERY_SCHEMA_VERSION,
    RelevanceQueryContractValidationError,
    _authority_id,
    _bounded_unpadded_string,
    _digest,
    _enum,
    _exact_fields,
    _identifier,
    _json_object,
    _plugin_version,
    _positive_bounded_integer,
    _uuid,
)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceQueryAuthorityScope:
    """Exact content-free grant scope for one relevance-provider invocation."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_relevance_query_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> RelevanceQueryAuthorityScope:
        return cls(payload)

    @property
    def schema_id(self) -> str:
        return RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return relevance_query_authority_scope_digest(self)

    @property
    def disclosure_class(self) -> str:
        return self.payload["disclosure"]["class"]


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceQueryOperationSeal:
    """Exact one-operation binding; nonce consumption remains host policy."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_relevance_query_operation_seal_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> RelevanceQueryOperationSeal:
        return cls(payload)

    @property
    def operation_nonce(self) -> str:
        return self.payload["operation_nonce"]


def validate_relevance_query_authority_scope_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "relevance query authority scope")
    _exact_fields(value, _AUTHORITY_SCOPE_FIELDS, "relevance query authority scope")
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != RELEVANCE_QUERY_SCHEMA_VERSION
    ):
        raise RelevanceQueryContractValidationError(
            "relevance query authority scope schema version is unsupported."
        )

    _validate_caller(value["caller"])

    authority = _json_object(value["authority"], "relevance query scope authority")
    _exact_fields(
        authority,
        _AUTHORITY_SCOPE_AUTHORITY_FIELDS,
        "relevance query scope authority",
    )
    _enum("authority.kind", authority["kind"], RELEVANCE_QUERY_AUTHORITY_KINDS)
    _identifier("authority.mode_id", authority["mode_id"])
    _authority_id("authority.authority_id", authority["authority_id"])
    _digest("authority.binding_digest", authority["binding_digest"])

    source = _json_object(value["source"], "relevance query scope source")
    _exact_fields(source, _AUTHORITY_SCOPE_SOURCE_FIELDS, "relevance query scope source")
    _identifier("source.plugin_id", source["plugin_id"])
    _plugin_version("source.plugin_version", source["plugin_version"])
    _digest("source.manifest_digest", source["manifest_digest"])
    _validate_source_runtime(source["runtime"])
    if authority["authority_id"] != f"{source['plugin_id']}/{authority['mode_id']}":
        raise RelevanceQueryContractValidationError(
            "relevance query authority id does not match its source plugin and mode."
        )

    settings = _validate_settings(value["settings"])
    connection = _validate_connection(value["connection"])

    provider = _json_object(value["provider"], "relevance query scope provider")
    _exact_fields(
        provider,
        _AUTHORITY_SCOPE_PROVIDER_FIELDS,
        "relevance query scope provider",
    )
    for field_name in ("provider_id", "plugin_id", "provider_class"):
        _identifier(f"provider.{field_name}", provider[field_name])
    _plugin_version("provider.plugin_version", provider["plugin_version"])
    for field_name in ("manifest_digest", "runtime_artifact_digest"):
        _digest(f"provider.{field_name}", provider[field_name])

    contract = _json_object(value["contract"], "relevance query scope contract")
    _exact_fields(
        contract,
        _AUTHORITY_SCOPE_CONTRACT_FIELDS,
        "relevance query scope contract",
    )
    if contract["contract_id"] != RELEVANCE_QUERY_CONTRACT_ID:
        raise RelevanceQueryContractValidationError(
            "relevance query authority scope contract_id is unsupported."
        )
    if contract["contract_digest"] != RELEVANCE_QUERY_CONTRACT_DIGEST:
        raise RelevanceQueryContractValidationError(
            "relevance query authority scope contract_digest is unsupported."
        )

    _identifier("authority_scope.corpus_id", value["corpus_id"])
    _digest("authority_scope.privacy_scope_digest", value["privacy_scope_digest"])
    _digest("authority_scope.tenant_scope_digest", value["tenant_scope_digest"])
    route_kind = _enum(
        "authority_scope.route_kind",
        value["route_kind"],
        RELEVANCE_QUERY_ROUTE_KINDS,
    )
    query_mode = _enum(
        "authority_scope.query_mode",
        value["query_mode"],
        RELEVANCE_QUERY_REQUEST_MODES,
    )
    disclosure = _validate_disclosure(value["disclosure"])
    if query_mode == "host_vector" and disclosure["class"] != "query_vector":
        raise RelevanceQueryContractValidationError(
            "host_vector authority scopes require query_vector disclosure."
        )
    if query_mode == "authority_query" and disclosure["class"] != "query_content":
        raise RelevanceQueryContractValidationError(
            "authority_query authority scopes require query_content disclosure."
        )
    destination = _validate_destination(value["destination"])
    if destination["destination_id"] != provider["provider_id"]:
        raise RelevanceQueryContractValidationError(
            "relevance query authority-scope destination does not match its provider."
        )
    authority_kind = authority["kind"]
    if route_kind == "host_local_projection" and provider["provider_class"] != "local_runtime":
        raise RelevanceQueryContractValidationError(
            "host-local relevance authority scopes require a local_runtime provider."
        )
    if authority_kind == "core_local":
        if route_kind != "host_local_projection":
            raise RelevanceQueryContractValidationError(
                "core-local relevance authority scopes require host-local placement."
            )
        if connection["kind"] != "none":
            raise RelevanceQueryContractValidationError(
                "core-local relevance authority scopes cannot carry a connection binding."
            )
        if destination["egress_class"] != "local_process":
            raise RelevanceQueryContractValidationError(
                "core-local relevance authority scopes require local_process egress."
            )
        if settings["kind"] not in {"none", "revision"}:
            raise RelevanceQueryContractValidationError(
                "core-local relevance authority scopes require absent or exact-revision settings."
            )
    elif authority_kind == "plugin_local_provider":
        if provider["provider_class"] != "local_runtime":
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance authority scopes require a local_runtime provider."
            )
        if connection["kind"] != "none":
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance authority scopes cannot carry a connection binding."
            )
        if destination["egress_class"] != "local_process":
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance authority scopes require local_process egress."
            )
        if settings["kind"] not in {"default_without_record", "revision"}:
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance authority scopes require default-without-record or "
                "exact-revision settings."
            )
        if route_kind == "authority_local_provider" and (
            provider["plugin_id"] != source["plugin_id"]
            or provider["plugin_version"] != source["plugin_version"]
            or provider["manifest_digest"] != source["manifest_digest"]
        ):
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance authority scopes require a same-release provider."
            )
        if source["runtime"]["kind"] != "artifact":
            raise RelevanceQueryContractValidationError(
                "plugin-local relevance authority scopes require a source runtime artifact."
            )
    else:
        if route_kind != "authority_local_provider":
            raise RelevanceQueryContractValidationError(
                "external relevance authority scopes require authority-local placement."
            )
        if destination["egress_class"] == "local_process":
            raise RelevanceQueryContractValidationError(
                "external relevance authority scopes cannot claim local_process egress."
            )
        if settings["kind"] != "revision":
            raise RelevanceQueryContractValidationError(
                "external relevance authority scopes require a settings revision."
            )
        if connection["kind"] != "bound":
            raise RelevanceQueryContractValidationError(
                "external relevance authority scopes require a connection binding."
            )
        if source["runtime"]["kind"] != "artifact":
            raise RelevanceQueryContractValidationError(
                "external relevance authority scopes require a source runtime artifact."
            )
        if (
            provider["plugin_id"] != source["plugin_id"]
            or provider["plugin_version"] != source["plugin_version"]
            or provider["manifest_digest"] != source["manifest_digest"]
        ):
            raise RelevanceQueryContractValidationError(
                "external relevance authority scopes require a same-release provider."
            )
    return freeze_json_like(value)


def relevance_query_authority_scope_digest(scope: RelevanceQueryAuthorityScope) -> str:
    if type(scope) is not RelevanceQueryAuthorityScope:
        raise RelevanceQueryContractValidationError("scope must be a RelevanceQueryAuthorityScope.")
    return scoped_authority_scope_digest(scope.payload)


def validate_relevance_query_operation_seal_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "relevance query operation seal")
    _exact_fields(value, _OPERATION_SEAL_FIELDS, "relevance query operation seal")
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != RELEVANCE_QUERY_SCHEMA_VERSION
    ):
        raise RelevanceQueryContractValidationError(
            "relevance query operation seal schema version is unsupported."
        )
    operation_nonce = _uuid("operation_seal.operation_nonce", value["operation_nonce"])
    operation_id = _uuid("operation_seal.operation_id", value["operation_id"])
    if operation_nonce == operation_id:
        raise RelevanceQueryContractValidationError(
            "relevance query operation nonce must be distinct from operation_id."
        )
    _identifier("operation_seal.caller_plugin_id", value["caller_plugin_id"])
    if value["capability_name"] != RELEVANCE_QUERY_CAPABILITY_NAME:
        raise RelevanceQueryContractValidationError(
            "relevance query operation seal capability_name is unsupported."
        )
    if value["risk_class"] != RELEVANCE_QUERY_REQUIRED_RISK_CLASS.value:
        raise RelevanceQueryContractValidationError(
            "relevance query operation seal risk_class is unsupported."
        )
    _positive_bounded_integer(
        "operation_seal.deadline_unix_ms",
        value["deadline_unix_ms"],
        maximum=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER,
    )
    _digest("operation_seal.request_digest", value["request_digest"])
    if value["authority_scope_schema_id"] != RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID:
        raise RelevanceQueryContractValidationError(
            "relevance query operation seal authority_scope_schema_id is unsupported."
        )
    _digest("operation_seal.authority_scope_digest", value["authority_scope_digest"])
    _digest("operation_seal.route_digest", value["route_digest"])
    return freeze_json_like(value)


def _validate_caller(value: Any) -> Mapping[str, Any]:
    caller = _json_object(value, "relevance query caller")
    _exact_fields(caller, _CALLER_FIELDS, "relevance query caller")
    _identifier("caller.plugin_id", caller["plugin_id"])
    _identifier("caller.purpose_id", caller["purpose_id"])
    return caller


def _validate_source_runtime(value: Any) -> Mapping[str, Any]:
    source_runtime = _json_object(value, "relevance query route source runtime")
    kind = source_runtime.get("kind")
    if type(kind) is not str or kind not in _SOURCE_RUNTIME_FIELDS:
        raise RelevanceQueryContractValidationError(
            "relevance query route source runtime kind is unsupported."
        )
    _exact_fields(
        source_runtime,
        _SOURCE_RUNTIME_FIELDS[kind],
        "relevance query route source runtime",
    )
    if kind == "artifact":
        _digest("source_runtime.artifact_digest", source_runtime["artifact_digest"])
    return source_runtime


def _validate_settings(value: Any) -> Mapping[str, Any]:
    settings = _json_object(value, "relevance query route settings")
    kind = settings.get("kind")
    if type(kind) is not str or kind not in _SETTINGS_FIELDS:
        raise RelevanceQueryContractValidationError(
            "relevance query route settings kind is unsupported."
        )
    _exact_fields(settings, _SETTINGS_FIELDS[kind], "relevance query route settings")
    if kind == "revision":
        _bounded_unpadded_string(
            "settings.revision",
            settings["revision"],
            maximum=255,
        )
    return settings


def _validate_connection(value: Any) -> Mapping[str, Any]:
    connection = _json_object(value, "relevance query route connection")
    kind = connection.get("kind")
    if type(kind) is not str or kind not in _CONNECTION_FIELDS:
        raise RelevanceQueryContractValidationError(
            "relevance query route connection kind is unsupported."
        )
    _exact_fields(connection, _CONNECTION_FIELDS[kind], "relevance query route connection")
    if kind == "bound":
        _digest("connection.binding_digest", connection["binding_digest"])
    return connection


def _validate_disclosure(value: Any) -> Mapping[str, Any]:
    disclosure = _json_object(value, "relevance query authority disclosure")
    disclosure_class = disclosure.get("class")
    if type(disclosure_class) is not str or disclosure_class not in _DISCLOSURE_FIELDS:
        raise RelevanceQueryContractValidationError(
            "relevance query authority disclosure class is unsupported."
        )
    _exact_fields(
        disclosure,
        _DISCLOSURE_FIELDS[disclosure_class],
        "relevance query authority disclosure",
    )
    if disclosure_class == "query_vector":
        _digest("disclosure.vector_space_digest", disclosure["vector_space_digest"])
    else:
        if disclosure["modality"] != "text":
            raise RelevanceQueryContractValidationError(
                "relevance query authority disclosure modality is unsupported."
            )
        _identifier("disclosure.material_class", disclosure["material_class"])
    return disclosure


def _validate_destination(value: Any) -> Mapping[str, Any]:
    destination = _json_object(value, "relevance query authority destination")
    _exact_fields(destination, _DESTINATION_FIELDS, "relevance query authority destination")
    _identifier("destination.destination_id", destination["destination_id"])
    _enum(
        "destination.egress_class",
        destination["egress_class"],
        RELEVANCE_QUERY_EGRESS_CLASSES,
    )
    return destination
