"""Shared exact grant derivation for Profile review and routing dispatch."""

from dataclasses import asdict

from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.routing.disclosure import (
    ROUTING_DISCLOSURE_CALLER,
    RoutingProfileDisclosureScope,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantRequest

from .errors import RoutingProfileConflict, RoutingProfileUnavailable


def require_binding_matches_record(record, binding):
    doc = record.document
    if record.status.value != "active" or (
        doc.router_provider_id,
        doc.router_plugin_id,
        doc.router_manifest_digest,
        doc.router_runtime_artifact_revision,
        doc.router_settings_revision,
    ) != (
        binding.provider_id,
        binding.plugin_id,
        binding.manifest_digest,
        binding.runtime_artifact_revision,
        binding.settings_revision,
    ):
        raise RoutingProfileConflict("routing_profile_router_changed")


def routing_profile_grant_requests(*, record, binding):
    require_binding_matches_record(record, binding)
    classifier = binding.classifier
    child_scope = None if classifier is None else classifier.authority_scope
    scope = RoutingProfileDisclosureScope.from_profile(record, classifier_scope=child_scope)
    requests = [
        (
            "routing_disclosure",
            ScopedPermissionGrantRequest(
                ScopedPermissionGrant(
                    ROUTING_DISCLOSURE_CALLER,
                    "profile.route",
                    RiskClass.HIGH,
                    scope.schema_id,
                    scope.digest,
                ),
                scope.payload,
            ),
            binding.provider_id,
            "local_process",
        )
    ]
    if child_scope is not None:
        requests.append(
            (
                "classifier_model",
                ScopedPermissionGrantRequest(
                    ScopedPermissionGrant(
                        binding.plugin_id,
                        "model.infer",
                        RiskClass.HIGH,
                        child_scope.schema_id,
                        child_scope.digest,
                    ),
                    child_scope.payload,
                ),
                classifier.provider_id + ":" + classifier.model_id,
                child_scope.payload["data_egress"]["class"],
            )
        )
    return tuple(requests)


def routing_grant_states(connection, requests):
    store = SQLiteScopedPermissionGrantStore(connection)
    result = []
    for _, request, _, _ in requests:
        record, revision = store.get_current_with_event_revision(**asdict(request.grant))
        if record is not None and record.authority_scope != request.authority_scope:
            raise RoutingProfileUnavailable("routing_permission_evidence_unavailable")
        result.append((record, revision))
    return tuple(result)


def require_routing_profile_authority(connection, *, record, binding):
    requests = routing_profile_grant_requests(record=record, binding=binding)
    states = routing_grant_states(connection, requests)
    if any(item is None or item.status.value != "active" for item, _ in states):
        raise RoutingProfileUnavailable("routing_permission_required")
    return requests
