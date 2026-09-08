"""Host-created first-phase review; pure proposals grant no consent or I/O."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from uuid import uuid4

from branespace.app.runtime.oauth_metadata_http import (
    PUBLIC_METADATA_POLICY_DIGEST,
    PUBLIC_METADATA_POLICY_ID,
)
from branespace.app.runtime.oauth_registration_terminal import oauth_discovery_display
from branespace.app.services.authorizations.discovery_sources import OAuthDiscoverySourceInputs
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_METADATA_DISCOVERY_APPROVAL_SCHEMA_ID,
    OAUTH_OPERATION_RECORD_SCHEMA_ID,
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
    oauth_metadata_candidate_uri,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._approvals import (
    ADAPTER_SELECTION_SCHEMA_ID,
    APPROVAL_FIELDS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._metadata_effects import (
    metadata_source_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._resource_bindings import (
    OAuthEndpointProjection,
    OAuthResourceEndpointBinding,
    OAuthResourceIndicator,
    oauth_registration_issuer_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import (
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


@dataclass(frozen=True, slots=True, repr=False)
class OAuthDiscoveryOptions:
    inputs: OAuthDiscoverySourceInputs
    snapshot: object
    monotonic_end: float
    expected_authorization_revision: int
    next_lease_generation: int

    @classmethod
    def prepare(cls, inputs, current):
        if type(inputs) is not OAuthDiscoverySourceInputs:
            raise OAuthDiscoveryReviewUnavailable
        state = ExternalAuthorizationState() if current is None else current.lifecycle
        lease = ExternalAuthorizationLease() if current is None else current.lease
        if state.state != "absent" or lease.operation_id is not None or lease.unresolved:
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
                "remote_source_binding_digest": origin.source.binding.digest,
                "registration_selection_digest": inputs.selection.digest,
                "registration_record_digest": inputs.registration.digest,
                "authorization_profile_id": r["authorization_profile_id"],
                "authorization_profile_digest": r["authorization_profile_digest"],
                "expected_authorization_revision": state.revision,
                "lease_generation": lease.generation + 1,
                "presenter_origin": "local.cli",
                "presenter_session_id": None,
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
        endpoint = OAuthEndpointProjection.from_remote_projection(origin.endpoint_projection)
        binding = OAuthResourceEndpointBinding.from_parents(
            authorization_id=snapshot["authorization_id"],
            generation=1,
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
            "maximum_reads": 2,
            "adapter_choice": choice,
            "adapter_selection_digest": value_digest(ADAPTER_SELECTION_SCHEMA_ID, choice),
        }
        operation_id = str(uuid4())
        request = {
            "schema_version": 1,
            "operation_id": operation_id,
            "authorization_id": snapshot["authorization_id"],
            "presenter_origin": "local.cli",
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
                "operation_kind": "authorize",
                "predecessor_state": "absent",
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
            "presenter_origin": "local.cli",
            "presenter_session_id": None,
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
                "connection_name": origin.source.content.payload["public_name"],
                "registration_record": inputs.registration.payload,
                "resource_indicator": indicator.payload,
                "endpoint_projection": endpoint.payload,
                "resource_endpoint_binding": binding.payload,
                "metadata_urls": sources,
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
            or approval.payload["presenter_proof_digest"] is not None
        ):
            raise OAuthDiscoveryReviewUnavailable
        if self.display != oauth_discovery_display(
            rendering=self.rendering
        ) or self.approval.payload["trusted_rendering_digest"] != value_digest(
            RENDERING_SCHEMA_ID, {"display_text": self.display.decode("ascii")}
        ):
            raise OAuthDiscoveryReviewUnavailable
