"""Shared exact grant derivation for Profile review and routing dispatch."""

from types import SimpleNamespace

from branespace.app.services.agents.tools.authority.grants import read_current_grant_set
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


def routing_grant_states(store, requests):
    requests = tuple(requests)
    result = read_current_grant_set(store, tuple(request.grant for _, request, _, _ in requests))
    return checked_routing_grant_states(requests, result)


def checked_routing_grant_states(requests, result):
    for (_, request, _, _), (record, _) in zip(requests, result, strict=True):
        if record is not None and record.authority_scope != request.authority_scope:
            raise RoutingProfileUnavailable("routing_permission_evidence_unavailable")
    return result


def require_routing_profile_authority(store, *, record, binding):
    requests = routing_profile_grant_requests(record=record, binding=binding)
    states = routing_grant_states(store, requests)
    require_active_routing_grants(states)
    return requests


def require_active_routing_grants(states):
    if any(item is None or item.status.value != "active" for item, _ in states):
        raise RoutingProfileUnavailable("routing_permission_required")


def compaction_record(record, binding):
    """Translate the exact routing selection for the shared context owner."""
    classifier, document = binding.classifier, record.document
    if classifier is None:
        return None
    return SimpleNamespace(
        preset_id=record.profile_id,
        revision=record.revision,
        document=SimpleNamespace(
            agent_provider_plugin_id=binding.plugin_id,
            compaction_provider_id=document.compaction_provider_id,
            compaction_provider_plugin_id=document.compaction_provider_plugin_id,
            model_provider_id=classifier.provider_id,
            model_provider_plugin_id=classifier.provider_plugin_id,
            model_id=classifier.model_id,
            context_strategy=document.context_strategy,
            recent_context_tokens=document.recent_context_tokens,
            context_source_policy="canonical_messages.v1",
        ),
    )


def compaction_grants(record, runtime, session):
    from branespace.app.services.models.context.provider import read_compaction_selection

    selected = read_compaction_selection(session=session, runtime=runtime, record=record)
    return compaction_grants_for_selection(record, selected)


def compaction_grants_for_selection(record, selected):
    """Pure exact selectors for an already acquired compaction settings snapshot."""
    document = record.document
    rights = [
        (
            "context_compaction",
            document.agent_provider_plugin_id,
            "context.compact",
            selected.authority,
            selected.authority.provider_id,
            "none",
        )
    ]
    if getattr(document, "context_strategy", "compact") == "compact":
        rights.append(
            (
                "compaction_summary",
                document.compaction_provider_plugin_id,
                "model.infer",
                selected.summary_authority,
                document.model_provider_id + ":" + document.model_id,
                selected.summary_authority.payload["data_egress"]["class"],
            )
        )
    return tuple(
        (
            kind,
            ScopedPermissionGrantRequest(
                ScopedPermissionGrant(
                    caller,
                    capability,
                    RiskClass.HIGH,
                    scope.schema_id,
                    scope.digest,
                ),
                scope.payload,
            ),
            destination,
            egress,
        )
        for kind, caller, capability, scope, destination, egress in rights
    ), selected.configuration_revision


def canonical_grants(requests):
    """Retain disclosure rows but commit each identical exact grant once."""
    unique = {}
    for _, request, _, _ in requests:
        before = unique.setdefault(request.grant, request)
        if before != request:
            raise RoutingProfileConflict("routing_review_grant_collision")
    return tuple(unique.values())
