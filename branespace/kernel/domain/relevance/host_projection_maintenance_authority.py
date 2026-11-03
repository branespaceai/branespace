"""Closed authority scope for host-local relevance projection maintenance."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.extensions.plugins import validate_version
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_DOCUMENT_PURPOSE
from branespace.kernel.domain.relevance._host_projection_common import (
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID,
    _authority,
    _digest,
    _identifier,
    _text,
)
from branespace.kernel.domain.relevance._host_projection_facets import (
    RelevanceHostProjectionFacetSet,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID = "ai.branespace.core.relevance"
RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME = "relevance.projection.host_local.maintain"
RELEVANCE_HOST_PROJECTION_MAINTENANCE_PURPOSE_ID = "relevance.projection.host_local.maintenance.v1"
RELEVANCE_HOST_PROJECTION_MAINTENANCE_REQUIRED_RISK_CLASS = RiskClass.HIGH


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionMaintenanceAuthorityScope:
    """Content-free exact authority for one reusable maintenance route."""

    operation_route_digest: str
    source_authority_id: str
    source_corpus_id: str
    authority_binding_digest: str
    privacy_scope_digest: str
    tenant_scope_digest: str
    source_plugin_id: str
    source_plugin_version: str
    source_manifest_digest: str
    source_runtime_artifact_revision: str | None
    facet_set: RelevanceHostProjectionFacetSet
    provider_id: str
    provider_plugin_id: str
    provider_plugin_version: str
    provider_manifest_digest: str
    provider_runtime_artifact_revision: str
    provider_runtime_artifact_digest: str
    route_destination_id: str
    route_data_egress_class: str
    embedding_target_digest: str
    embedding_binding_digest: str
    embedding_provider_id: str
    embedding_provider_plugin_id: str
    embedding_model_id: str
    embedding_vector_space_digest: str
    embedding_provider_artifact_digest: str
    embedding_data_egress_class: str
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)
    _digest: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        for field_name in (
            "operation_route_digest",
            "authority_binding_digest",
            "privacy_scope_digest",
            "tenant_scope_digest",
            "source_manifest_digest",
            "provider_manifest_digest",
            "provider_runtime_artifact_revision",
            "provider_runtime_artifact_digest",
            "embedding_target_digest",
            "embedding_binding_digest",
            "embedding_vector_space_digest",
            "embedding_provider_artifact_digest",
        ):
            _digest(field_name, getattr(self, field_name))
        if self.source_runtime_artifact_revision is not None:
            _digest(
                "source_runtime_artifact_revision",
                self.source_runtime_artifact_revision,
            )
        _authority("source_authority_id", self.source_authority_id)
        _text("source_corpus_id", self.source_corpus_id, maximum=255)
        for field_name in (
            "source_plugin_id",
            "provider_id",
            "provider_plugin_id",
            "route_destination_id",
            "route_data_egress_class",
            "embedding_provider_id",
            "embedding_provider_plugin_id",
            "embedding_data_egress_class",
        ):
            _identifier(field_name, getattr(self, field_name))
        for field_name in ("source_plugin_version", "provider_plugin_version"):
            try:
                exact = validate_version(getattr(self, field_name))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{field_name} is invalid") from exc
            object.__setattr__(self, field_name, exact)
        _text("embedding_model_id", self.embedding_model_id, maximum=255)
        if (
            type(self.facet_set) is not RelevanceHostProjectionFacetSet
            or self.facet_set.source_plugin_id != self.source_plugin_id
        ):
            raise ValueError("maintenance authority facet set is invalid")

        payload = freeze_json_like(
            {
                "schema_id": (RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID),
                "schema_version": 1,
                "caller": {
                    "plugin_id": (RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID),
                    "purpose_id": RELEVANCE_HOST_PROJECTION_MAINTENANCE_PURPOSE_ID,
                },
                "source": {
                    "authority_id": self.source_authority_id,
                    "corpus_id": self.source_corpus_id,
                    "authority_binding_digest": self.authority_binding_digest,
                    "plugin_id": self.source_plugin_id,
                    "plugin_version": self.source_plugin_version,
                    "manifest_digest": self.source_manifest_digest,
                    "runtime_artifact_revision": (self.source_runtime_artifact_revision),
                    "facet_set": self.facet_set.payload,
                },
                "privacy_scope_digest": self.privacy_scope_digest,
                "tenant_scope_digest": self.tenant_scope_digest,
                "route": {
                    "kind": "host_local_projection",
                    "operation_route_digest": self.operation_route_digest,
                    "destination_id": self.route_destination_id,
                    "egress_class": self.route_data_egress_class,
                },
                "provider": {
                    "provider_id": self.provider_id,
                    "plugin_id": self.provider_plugin_id,
                    "plugin_version": self.provider_plugin_version,
                    "manifest_digest": self.provider_manifest_digest,
                    "runtime_artifact_revision": (self.provider_runtime_artifact_revision),
                    "runtime_artifact_digest": (self.provider_runtime_artifact_digest),
                },
                "embedding": {
                    "target_digest": self.embedding_target_digest,
                    "binding_digest": self.embedding_binding_digest,
                    "purpose": MODEL_EMBED_DOCUMENT_PURPOSE,
                    "recipient": {
                        "provider_id": self.embedding_provider_id,
                        "provider_plugin_id": self.embedding_provider_plugin_id,
                    },
                    "model_id": self.embedding_model_id,
                    "vector_space_digest": self.embedding_vector_space_digest,
                    "provider_artifact_digest": (self.embedding_provider_artifact_digest),
                    "egress_class": self.embedding_data_egress_class,
                },
            }
        )
        object.__setattr__(self, "_payload", payload)
        object.__setattr__(self, "_digest", scoped_authority_scope_digest(payload))

    @property
    def schema_id(self) -> str:
        return RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return self._digest

    @property
    def grant(self) -> ScopedPermissionGrant:
        return relevance_host_projection_maintenance_grant(
            authority_scope_digest=self.digest,
        )

    @classmethod
    def from_payload(
        cls,
        value: Any,
    ) -> RelevanceHostProjectionMaintenanceAuthorityScope:
        """Reconstitute and revalidate one persisted content-free exact scope."""

        payload = _exact_mapping(
            value,
            fields={
                "schema_id",
                "schema_version",
                "caller",
                "source",
                "privacy_scope_digest",
                "tenant_scope_digest",
                "route",
                "provider",
                "embedding",
            },
            field_name="maintenance authority scope",
        )
        if (
            payload["schema_id"] != RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID
            or payload["schema_version"] != 1
        ):
            raise ValueError("maintenance authority scope schema is invalid")
        caller = _exact_mapping(
            payload["caller"],
            fields={"plugin_id", "purpose_id"},
            field_name="maintenance authority caller",
        )
        source = _exact_mapping(
            payload["source"],
            fields={
                "authority_id",
                "corpus_id",
                "authority_binding_digest",
                "plugin_id",
                "plugin_version",
                "manifest_digest",
                "runtime_artifact_revision",
                "facet_set",
            },
            field_name="maintenance authority source",
        )
        route = _exact_mapping(
            payload["route"],
            fields={"kind", "operation_route_digest", "destination_id", "egress_class"},
            field_name="maintenance authority route",
        )
        provider = _exact_mapping(
            payload["provider"],
            fields={
                "provider_id",
                "plugin_id",
                "plugin_version",
                "manifest_digest",
                "runtime_artifact_revision",
                "runtime_artifact_digest",
            },
            field_name="maintenance authority provider",
        )
        embedding = _exact_mapping(
            payload["embedding"],
            fields={
                "target_digest",
                "binding_digest",
                "purpose",
                "recipient",
                "model_id",
                "vector_space_digest",
                "provider_artifact_digest",
                "egress_class",
            },
            field_name="maintenance authority embedding",
        )
        recipient = _exact_mapping(
            embedding["recipient"],
            fields={"provider_id", "provider_plugin_id"},
            field_name="maintenance authority embedding recipient",
        )
        if (
            caller
            != {
                "plugin_id": RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID,
                "purpose_id": RELEVANCE_HOST_PROJECTION_MAINTENANCE_PURPOSE_ID,
            }
            or route["kind"] != "host_local_projection"
            or embedding["purpose"] != MODEL_EMBED_DOCUMENT_PURPOSE
        ):
            raise ValueError("maintenance authority scope identity is invalid")
        return cls(
            operation_route_digest=route["operation_route_digest"],
            source_authority_id=source["authority_id"],
            source_corpus_id=source["corpus_id"],
            authority_binding_digest=source["authority_binding_digest"],
            privacy_scope_digest=payload["privacy_scope_digest"],
            tenant_scope_digest=payload["tenant_scope_digest"],
            source_plugin_id=source["plugin_id"],
            source_plugin_version=source["plugin_version"],
            source_manifest_digest=source["manifest_digest"],
            source_runtime_artifact_revision=source["runtime_artifact_revision"],
            facet_set=RelevanceHostProjectionFacetSet.from_payload(source["facet_set"]),
            provider_id=provider["provider_id"],
            provider_plugin_id=provider["plugin_id"],
            provider_plugin_version=provider["plugin_version"],
            provider_manifest_digest=provider["manifest_digest"],
            provider_runtime_artifact_revision=provider["runtime_artifact_revision"],
            provider_runtime_artifact_digest=provider["runtime_artifact_digest"],
            route_destination_id=route["destination_id"],
            route_data_egress_class=route["egress_class"],
            embedding_target_digest=embedding["target_digest"],
            embedding_binding_digest=embedding["binding_digest"],
            embedding_provider_id=recipient["provider_id"],
            embedding_provider_plugin_id=recipient["provider_plugin_id"],
            embedding_model_id=embedding["model_id"],
            embedding_vector_space_digest=embedding["vector_space_digest"],
            embedding_provider_artifact_digest=embedding["provider_artifact_digest"],
            embedding_data_egress_class=embedding["egress_class"],
        )


def _exact_mapping(
    value: Any,
    *,
    fields: set[str],
    field_name: str,
) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError(f"{field_name} is invalid")
    return dict(value)


def require_projection_maintenance_grant(record, authority_scope):
    """Apply the same exact scope rule to application and fixed-writer facts."""
    if type(authority_scope) is not RelevanceHostProjectionMaintenanceAuthorityScope:
        raise ValueError("Projection maintenance authority is unavailable.")
    expected = authority_scope.grant
    if (type(record) is not ScopedPermissionGrantRecord
            or record.status is not ScopedPermissionGrantStatus.ACTIVE
            or record.to_grant() != expected
            or record.authority_scope != authority_scope.payload
            or record.authority_scope_digest != authority_scope.digest):
        raise ValueError("Projection maintenance permission is inconsistent.")
    return expected


def relevance_host_projection_maintenance_grant(
    *,
    authority_scope_digest: str,
) -> ScopedPermissionGrant:
    """Construct the one exact grant coordinate without reconstructing a route."""

    return ScopedPermissionGrant(
        caller_plugin_id=RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID,
        capability_name=RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
        risk_class=RELEVANCE_HOST_PROJECTION_MAINTENANCE_REQUIRED_RISK_CLASS,
        authority_scope_schema_id=(RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID),
        authority_scope_digest=authority_scope_digest,
    )


__all__ = (
    "RELEVANCE_HOST_PROJECTION_MAINTENANCE_CALLER_PLUGIN_ID",
    "RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME",
    "RELEVANCE_HOST_PROJECTION_MAINTENANCE_PURPOSE_ID",
    "RELEVANCE_HOST_PROJECTION_MAINTENANCE_REQUIRED_RISK_CLASS",
    "RelevanceHostProjectionMaintenanceAuthorityScope",
    "relevance_host_projection_maintenance_grant",
    "require_projection_maintenance_grant",
)
