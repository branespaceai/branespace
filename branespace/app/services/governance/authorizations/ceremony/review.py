"""Host-created first-phase review; pure proposals grant no consent or I/O."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from uuid import uuid4

from branespace.app.runtime.oauth.metadata_http import (
    PUBLIC_METADATA_POLICY_DIGEST,
    PUBLIC_METADATA_POLICY_ID,
    PUBLIC_TOKEN_POLICY_DIGEST,
)
from branespace.app.runtime.oauth.registration_terminal import (
    oauth_ceremony_display,
    oauth_discovery_display,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceInputs,
)
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_METADATA_DISCOVERY_APPROVAL_SCHEMA_ID,
    OAUTH_OPERATION_RECORD_SCHEMA_ID,
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
    oauth_metadata_candidate_uri,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    CEREMONY_APPROVAL_SCHEMA_ID,
    NETWORK_BINDING_SCHEMA_ID,
    REGISTRATION_SCOPE_POLICY,
    OAuthCeremonyApproval,
    ceremony_requested_scopes,
    network_binding,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_environment import (
    OAuthRefreshEnvironment,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.source_environment import (
    OAuthSourceEnvironment,
    refresh_activation_coordinates,
    refresh_source_coordinates,
    require_saved_parent_values,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.approvals import (
    ADAPTER_SELECTION_SCHEMA_ID,
    APPROVAL_FIELDS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.issuer_candidates import (
    OAuthIssuerSelectionProof,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    metadata_source_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.resource_bindings import (
    OAuthResourceEndpointBinding,
    OAuthResourceIndicator,
    oauth_registration_issuer_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    value_digest,
)

OPTIONS_SCHEMA_ID = "connection.authorization.oauth.metadata_adapter_options.v1"
RENDERING_SCHEMA_ID = "connection.authorization.oauth.metadata_discovery_terminal.v1"
OWNER_SCHEMA_ID = "connection.authorization.oauth.coordinator_owner.v1"
REQUEST_SCHEMA_ID = "connection.authorization.oauth.connect_request.v1"


class OAuthDiscoveryReviewUnavailable(ValueError):
    def __init__(self):
        super().__init__("oauth_discovery_review_unavailable")


def require_saved_ceremony_inputs(*, inputs, operation, approval, pending):
    """Reopen a consumed ceremony against canonical live parents, without recreating consent."""
    if type(approval) is not OAuthCeremonyApproval or approval.payload["state"] != "consumed":
        raise OAuthDiscoveryReviewUnavailable
    choice = approval.payload["parents"]["adapter_choice"]
    facets = tuple(
        f for f in inputs.adapter_options if f.descriptor.digest == choice["descriptor_digest"]
    )
    if len(facets) != 1:
        raise OAuthDiscoveryReviewUnavailable
    try:
        require_saved_parent_values(
            registration=inputs.registration,
            selection=inputs.selection,
            endpoint_projection=inputs.origin.oauth_endpoint_projection,
            metadata_adapter=facets[0].descriptor,
            adapter_activated_manifest_digest=facets[0].activated_manifest_digest,
            adapter_runtime_artifact_revision=facets[0].runtime_artifact_revision,
            connection_id=inputs.origin.connection_id,
            connection_revision=inputs.origin.connection_revision,
            connection_digest=inputs.origin.connection_digest,
            network_policy_digest=PUBLIC_METADATA_POLICY_DIGEST,
            token_policy_digest=PUBLIC_TOKEN_POLICY_DIGEST,
            bearer_response_guard_digest=BEARER_RESPONSE_GUARD_DIGEST,
            operation=operation,
            approval=approval,
            pending=pending,
        )
    except TypeError, ValueError, KeyError:
        raise OAuthDiscoveryReviewUnavailable from None


def prepare_refresh_environment(
    *,
    inputs,
    approval,
    activation_facts,
    runtime_cursor,
    runtime_history,
    publication_plugin_ids,
    refresh_provider,
    refresh_caller,
):
    """Detach exact expected values; each closed writer still proves currentness."""
    return OAuthRefreshEnvironment(
        **_source_environment_values(
            inputs=inputs,
            approval=approval,
            activation_facts=activation_facts,
            runtime_cursor=runtime_cursor,
            runtime_history=runtime_history,
            publication_plugin_ids=publication_plugin_ids,
        ),
        refresh_provider=refresh_provider,
        refresh_caller=refresh_caller,
    )


def prepare_source_environment(
    *,
    inputs,
    approval,
    activation_facts,
    runtime_cursor,
    runtime_history,
    publication_plugin_ids,
    caller_plugin_id,
):
    """Detach the source and caller expectations for the fixed direct command."""
    if type(caller_plugin_id) is not str or not caller_plugin_id:
        raise OAuthDiscoveryReviewUnavailable
    return OAuthSourceEnvironment(
        **_source_environment_values(
            inputs=inputs,
            approval=approval,
            activation_facts=activation_facts,
            runtime_cursor=runtime_cursor,
            runtime_history=runtime_history,
            publication_plugin_ids=publication_plugin_ids,
            caller_plugin_id=caller_plugin_id,
        )
    )


def _source_environment_values(
    *,
    inputs,
    approval,
    activation_facts,
    runtime_cursor,
    runtime_history,
    publication_plugin_ids,
    caller_plugin_id=None,
):
    from branespace.kernel.domain.tools.remote.sources import CustomRemoteSource

    if (
        type(inputs) is not OAuthDiscoverySourceInputs
        or type(approval) is not OAuthCeremonyApproval
    ):
        raise OAuthDiscoveryReviewUnavailable
    choice = approval.payload["parents"]["adapter_choice"]
    facets = tuple(
        f for f in inputs.adapter_options if f.descriptor.digest == choice["descriptor_digest"]
    )
    if len(facets) != 1:
        raise OAuthDiscoveryReviewUnavailable
    facet, origin = facets[0], inputs.origin
    source = origin.source if type(origin.source) is CustomRemoteSource else None
    owners = {origin.connection_owner_plugin_id, origin.profile.plugin_id, facet.plugin_id}
    if caller_plugin_id is not None:
        owners.add(caller_plugin_id)
    provenance = inputs.registration.payload["origin"]
    if provenance["origin_class"] == "plugin_declaration":
        owners.add(provenance["declaring_plugin_id"])
    if origin.consumer_class == "typed_capability":
        owners.update(
            (
                origin.consumer_binding["provider_plugin_id"],
                origin.consumer_binding["contract_steward_plugin_id"],
            )
        )
    return dict(
        registration=inputs.registration,
        selection=inputs.selection,
        endpoint_projection=origin.oauth_endpoint_projection,
        metadata_adapter=facet.descriptor,
        adapter_activated_manifest_digest=facet.activated_manifest_digest,
        adapter_runtime_artifact_revision=facet.runtime_artifact_revision,
        source_coordinates=refresh_source_coordinates(source),
        activation_coordinates=refresh_activation_coordinates(
            activation_facts, tuple(sorted(owners))
        ),
        publication_plugin_ids=publication_plugin_ids,
        runtime_cursor=runtime_cursor,
        runtime_history=runtime_history,
        network_policy_digest=PUBLIC_METADATA_POLICY_DIGEST,
        token_policy_digest=PUBLIC_TOKEN_POLICY_DIGEST,
        bearer_response_guard_digest=BEARER_RESPONSE_GUARD_DIGEST,
    )


@dataclass(frozen=True, slots=True, repr=False)
class OAuthDiscoveryOptions:
    inputs: OAuthDiscoverySourceInputs
    snapshot: object
    monotonic_end: float
    expected_authorization_revision: int
    next_lease_generation: int

    @classmethod
    def prepare(cls, inputs, current, *, replace_existing=False, presenter_session_id=None):
        if type(inputs) is not OAuthDiscoverySourceInputs:
            raise OAuthDiscoveryReviewUnavailable
        state = ExternalAuthorizationState() if current is None else current.lifecycle
        lease = ExternalAuthorizationLease() if current is None else current.lease
        if (
            type(replace_existing) is not bool
            or state.state
            not in (
                ("ready", "action_required", "disconnected", "revoked", "outcome_unknown")
                if replace_existing
                else ("absent",)
            )
            or (lease.operation_id is not None and not lease.unresolved)
            or (lease.unresolved and (not replace_existing or state.state != "outcome_unknown"))
        ):
            raise OAuthDiscoveryReviewUnavailable
        origin, r = inputs.origin, inputs.registration.payload
        monotonic_end = time.monotonic() + 120
        now = time.time_ns() // 1_000_000
        snapshot = bounded_value(
            {
                "schema_id": OPTIONS_SCHEMA_ID,
                "schema_version": 1,
                "snapshot_id": str(uuid4()),
                "authorization_id": str(uuid4()) if current is None else current.authorization_id,
                "connection_id": origin.connection_id,
                "connection_revision": origin.connection_revision,
                "connection_binding_digest": origin.connection_digest,
                "consumer_class": origin.consumer_class,
                "consumer_binding_digest": origin.consumer_digest,
                "registration_selection_digest": inputs.selection.digest,
                "registration_record_digest": inputs.registration.digest,
                "authorization_profile_id": r["authorization_profile_id"],
                "authorization_profile_digest": r["authorization_profile_digest"],
                "expected_authorization_revision": state.revision,
                "lease_generation": lease.generation + 1,
                "operation_kind": "reauthorize" if replace_existing else "authorize",
                "predecessor_state": state.state,
                "authorization_generation": 1
                + (0 if current is None else current.maximum_generation),
                "presenter_origin": "local.cli" if presenter_session_id is None else "local.http",
                "presenter_session_id": presenter_session_id,
                "issued_at_epoch_ms": now,
                "expires_at_epoch_ms": now + 120_000,
                "nonce": secrets.token_hex(32),
                "options": [
                    {
                        "descriptor_record": facet.descriptor.payload,
                        "descriptor_digest": facet.descriptor.digest,
                        "activated_manifest_digest": facet.activated_manifest_digest,
                        "runtime_artifact_revision": facet.runtime_artifact_revision,
                        "option_id": str(uuid4()),
                    }
                    for facet in inputs.adapter_options
                ],
            },
            maximum_bytes=65536,
        )
        if not snapshot["options"]:
            raise OAuthDiscoveryReviewUnavailable
        return cls(inputs, snapshot, monotonic_end, state.revision, lease.generation + 1)

    def require_live(self):
        if (
            time.monotonic() >= self.monotonic_end
            or not 0 < self.snapshot["expires_at_epoch_ms"] - time.time_ns() // 1_000_000 <= 120_000
        ):
            raise OAuthDiscoveryReviewUnavailable

    def choose(self, option_id):
        self.require_live()
        choices = tuple(
            o
            for o in self.snapshot["options"]
            if type(option_id) is str and o["option_id"] == option_id
        )
        if len(choices) != 1:
            raise OAuthDiscoveryReviewUnavailable
        return OAuthDiscoveryReview.prepare(self, choices[0])


@dataclass(frozen=True, slots=True, repr=False)
class OAuthDiscoveryReview:
    options: OAuthDiscoveryOptions
    operation: OAuthAuthorizationOperation
    approval: OAuthMetadataDiscoveryApproval
    rendering: object
    source_uris: object
    display: bytes

    @classmethod
    def prepare(cls, options, choice):
        options.require_live()
        if not any(choice is option for option in options.snapshot["options"]):
            raise OAuthDiscoveryReviewUnavailable
        inputs, snapshot = options.inputs, options.snapshot
        origin, r = inputs.origin, inputs.registration.payload
        indicator = OAuthResourceIndicator.from_registration(inputs.registration, inputs.selection)
        endpoint = origin.oauth_endpoint_projection
        binding = OAuthResourceEndpointBinding.from_parents(
            authorization_id=snapshot["authorization_id"],
            generation=snapshot["authorization_generation"],
            connection_binding_digest=origin.connection_digest,
            indicator=indicator,
            endpoint_projection=endpoint,
        )
        sources = bounded_value(
            {
                "protected_resource": oauth_metadata_candidate_uri(
                    r["protected_resource"], metadata_role="protected_resource"
                ),
                "authorization_server": oauth_metadata_candidate_uri(
                    r["issuer"], metadata_role="authorization_server"
                ),
            }
        )
        parents = {
            **{
                k: snapshot[k]
                for k in (
                    "connection_id",
                    "connection_revision",
                    "connection_binding_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "registration_selection_digest",
                    "registration_record_digest",
                )
            },
            "connection_type_id": r["connection_type_id"],
            "connection_type_declaration_digest": r["connection_type_declaration_digest"],
            "registration_selection_id": inputs.selection.payload["selection_id"],
            "registration_id": r["registration_id"],
            "registration_issuer_digest": oauth_registration_issuer_digest(r["issuer"]),
            "protected_resource_digest": indicator.payload["protected_resource_digest"],
            "resource_indicator_digest": indicator.digest,
            "resource_endpoint_binding_digest": binding.digest,
            **{
                role + "_candidate_digest": metadata_source_digest(role, uri)
                for role, uri in sources.items()
            },
            "discovery_rules_id": "connection.authorization.oauth.standard_discovery.v1",
            "network_policy_id": PUBLIC_METADATA_POLICY_ID,
            "network_policy_digest": PUBLIC_METADATA_POLICY_DIGEST,
            "maximum_reads": 6,
            "adapter_choice": choice,
            "adapter_selection_digest": value_digest(ADAPTER_SELECTION_SCHEMA_ID, choice),
        }
        operation_id = str(uuid4())
        request = {
            "schema_version": 1,
            "operation_id": operation_id,
            "authorization_id": snapshot["authorization_id"],
            "presenter_origin": snapshot["presenter_origin"],
            "options_snapshot_digest": value_digest(OPTIONS_SCHEMA_ID, snapshot),
            "parents": parents,
            "expected_authorization_revision": options.expected_authorization_revision,
            "lease_generation": options.next_lease_generation,
        }
        operation = OAuthAuthorizationOperation(
            {
                "schema_id": OAUTH_OPERATION_RECORD_SCHEMA_ID,
                "schema_version": 1,
                "operation_id": operation_id,
                "authorization_id": snapshot["authorization_id"],
                **{
                    k: parents[k]
                    for k in (
                        "connection_id",
                        "connection_binding_digest",
                        "authorization_profile_id",
                        "authorization_profile_digest",
                    )
                },
                "operation_kind": snapshot["operation_kind"],
                "predecessor_state": snapshot["predecessor_state"],
                "expected_connection_revision": origin.connection_revision,
                "expected_authorization_revision": options.expected_authorization_revision,
                "lease_generation": options.next_lease_generation,
                "owner_digest": value_digest(
                    OWNER_SCHEMA_ID,
                    {
                        "schema_version": 1,
                        "operation_id": operation_id,
                        "owner_id": str(uuid4()),
                        "nonce": secrets.token_hex(32),
                    },
                ),
                "request_commitment_digest": value_digest(REQUEST_SCHEMA_ID, request),
                "deadline_epoch_ms": snapshot["issued_at_epoch_ms"] + 600_000,
            }
        )
        review = {
            "schema_id": OAUTH_METADATA_DISCOVERY_APPROVAL_SCHEMA_ID,
            "schema_version": 1,
            "approval_id": str(uuid4()),
            "operation_id": operation_id,
            "authorization_id": snapshot["authorization_id"],
            "phase": "metadata_discovery",
            "state": "prepared",
            "revision": 1,
            "parents": parents,
            "presenter_origin": snapshot["presenter_origin"],
            "presenter_session_id": snapshot["presenter_session_id"],
            "presenter_proof_digest": None,
            "challenge_id": str(uuid4()),
            "options_snapshot_id": snapshot["snapshot_id"],
            "options_snapshot_digest": value_digest(OPTIONS_SCHEMA_ID, snapshot),
            "nonce": secrets.token_hex(32),
            "issued_at_epoch_ms": snapshot["issued_at_epoch_ms"],
            "deadline_epoch_ms": snapshot["expires_at_epoch_ms"],
        }
        rendering = bounded_value(
            {
                "schema_id": RENDERING_SCHEMA_ID,
                "schema_version": 1,
                "review": review,
                "connection_name": origin.source_metadata["public_name"],
                "registration_record": inputs.registration.payload,
                "resource_indicator": indicator.payload,
                "endpoint_projection": endpoint.payload,
                "resource_endpoint_binding": binding.payload,
                "metadata_urls": sources,
                "operation_kind": operation.payload["operation_kind"],
                "predecessor_state": operation.payload["predecessor_state"],
            },
            maximum_bytes=65536,
        )
        display = oauth_discovery_display(rendering=rendering)
        approval = OAuthMetadataDiscoveryApproval(
            review
            | {
                "trusted_rendering_digest": value_digest(
                    RENDERING_SCHEMA_ID, {"display_text": display.decode("ascii")}
                )
            }
        )
        return cls(options, operation, approval, rendering, sources, display)

    def require_records(self, operation, approval):
        self.options.require_live()
        if (
            operation != self.operation
            or type(approval) is not OAuthMetadataDiscoveryApproval
            or any(
                approval.payload[k] != self.approval.payload[k]
                for k in APPROVAL_FIELDS - {"state", "revision", "presenter_proof_digest"}
            )
            or (
                approval.payload["presenter_origin"] == "local.cli"
                and approval.payload["presenter_proof_digest"] is not None
            )
        ):
            raise OAuthDiscoveryReviewUnavailable
        if self.display != oauth_discovery_display(
            rendering=self.rendering
        ) or self.approval.payload["trusted_rendering_digest"] != value_digest(
            RENDERING_SCHEMA_ID, {"display_text": self.display.decode("ascii")}
        ):
            raise OAuthDiscoveryReviewUnavailable


CEREMONY_OPTIONS_SCHEMA_ID = "connection.authorization.oauth.ceremony_options.v1"
CEREMONY_RENDERING_SCHEMA_ID = "connection.authorization.oauth.ceremony_terminal.v1"


@dataclass(frozen=True, slots=True, repr=False)
class OAuthCeremonyReview:
    approval: OAuthCeremonyApproval
    display: bytes
    rendering: object
    monotonic_end: float

    @classmethod
    def prepare(
        cls,
        *,
        discovery,
        first_approval,
        proof,
        candidates,
        allow_refresh,
        monotonic_end,
        previous_scopes=(),
    ):
        if type(allow_refresh) is not bool or time.monotonic() >= monotonic_end:
            raise OAuthDiscoveryReviewUnavailable
        now = time.time_ns() // 1_000_000
        proof.require_admission_window(epoch_ms=now)
        inputs = discovery.options.inputs
        binding = network_binding(
            proof=proof,
            registration=inputs.registration,
            resource_source_digest=candidates.payload["protected_resource_metadata_record"][
                "source_document_digest"
            ],
            token_policy_digest=PUBLIC_TOKEN_POLICY_DIGEST,
        )
        parents = {
            **first_approval.payload["parents"],
            "discovery_approval_digest": first_approval.digest,
            "registration_record": inputs.registration.payload,
            "issuer_selection_record": proof.payload,
            "issuer_selection_digest": proof.digest,
            "network_binding": binding,
            "network_binding_digest": value_digest(NETWORK_BINDING_SCHEMA_ID, binding),
            "protected_resource_metadata_record": candidates.payload[
                "protected_resource_metadata_record"
            ],
            "previously_granted_scopes": sorted(previous_scopes),
            "scope_request_policy": REGISTRATION_SCOPE_POLICY,
            "requested_scopes": ceremony_requested_scopes(
                registration=inputs.registration,
                proof=proof,
                resource=candidates.payload["protected_resource_metadata_record"],
                allow_refresh=allow_refresh,
                previous_scopes=previous_scopes,
            ),
            "allow_refresh": allow_refresh,
            "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
        }
        options = bounded_value(
            {
                "schema_id": CEREMONY_OPTIONS_SCHEMA_ID,
                "schema_version": 1,
                "snapshot_id": str(uuid4()),
                "operation_id": first_approval.payload["operation_id"],
                "issuer_selection_digest": proof.digest,
                "network_binding_digest": parents["network_binding_digest"],
                "requested_scopes": parents["requested_scopes"],
                "allow_refresh": allow_refresh,
                "issued_at_epoch_ms": now,
                "expires_at_epoch_ms": proof.payload["expires_at_epoch_ms"],
                "nonce": secrets.token_hex(32),
            }
        )
        review = {
            "schema_id": CEREMONY_APPROVAL_SCHEMA_ID,
            "schema_version": 1,
            "approval_id": str(uuid4()),
            "operation_id": first_approval.payload["operation_id"],
            "authorization_id": first_approval.payload["authorization_id"],
            "phase": "browser_ceremony",
            "state": "prepared",
            "revision": 1,
            "parents": parents,
            "presenter_origin": first_approval.payload["presenter_origin"],
            "presenter_session_id": first_approval.payload["presenter_session_id"],
            "presenter_proof_digest": None,
            "challenge_id": str(uuid4()),
            "nonce": secrets.token_hex(32),
            "issued_at_epoch_ms": now,
            "deadline_epoch_ms": proof.payload["expires_at_epoch_ms"],
            "options_snapshot_id": options["snapshot_id"],
            "options_snapshot_digest": value_digest(CEREMONY_OPTIONS_SCHEMA_ID, options),
        }
        rendering = bounded_value(
            {
                "schema_id": CEREMONY_RENDERING_SCHEMA_ID,
                "schema_version": 1,
                "review": {k: v for k, v in review.items() if k != "parents"},
                "connection_id": parents["connection_id"],
                "connection_name": inputs.origin.source_metadata["public_name"],
                "registration_record": inputs.registration.payload,
                "network_binding": binding,
                "requested_scopes": parents["requested_scopes"],
                "allow_refresh": allow_refresh,
                "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
                "operation_kind": discovery.operation.payload["operation_kind"],
                "predecessor_state": discovery.operation.payload["predecessor_state"],
            },
            maximum_bytes=65536,
        )
        display = oauth_ceremony_display(rendering=rendering)
        approval = OAuthCeremonyApproval(
            review
            | {
                "trusted_rendering_digest": value_digest(
                    CEREMONY_RENDERING_SCHEMA_ID, {"display_text": display.decode("ascii")}
                ),
            }
        )
        return cls(approval, display, rendering, monotonic_end)

    def require_records(self, operation, approval):
        now = time.time_ns() // 1_000_000
        if (
            type(approval) is not OAuthCeremonyApproval
            or (approval.payload["state"] != "consumed" and time.monotonic() >= self.monotonic_end)
            or operation.payload["operation_id"] != self.approval.payload["operation_id"]
            or any(
                approval.payload[k] != self.approval.payload[k]
                for k in APPROVAL_FIELDS - {"state", "revision", "presenter_proof_digest"}
            )
            or (
                approval.payload["presenter_origin"] == "local.cli"
                and approval.payload["presenter_proof_digest"] is not None
            )
            or self.display != oauth_ceremony_display(rendering=self.rendering)
            or self.approval.payload["trusted_rendering_digest"]
            != value_digest(
                CEREMONY_RENDERING_SCHEMA_ID, {"display_text": self.display.decode("ascii")}
            )
            or approval.payload["parents"]["network_binding"]["token_policy_digest"]
            != PUBLIC_TOKEN_POLICY_DIGEST
        ):
            raise OAuthDiscoveryReviewUnavailable
        if approval.payload["state"] != "consumed":
            OAuthIssuerSelectionProof(
                approval.payload["parents"]["issuer_selection_record"]
            ).require_admission_window(epoch_ms=now)
