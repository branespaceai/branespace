"""Generation consent and credential-use commitments over existing operation journals."""

from .._authorization.credentials import BINDING_SCHEMA_ID, POINTER_SCHEMA_ID
from .._protocol.selections import consumer_binding_digest
from .._protocol.values import bounded_value, value_digest

RECIPIENT_SCHEMA_ID = "connection.authorization.oauth.recipient_acceptance.v1"
USE_FENCE_SCHEMA_ID = "connection.authorization.oauth.credential_use_fence.v1"
RELEASE_SCHEMA_ID = "connection.authorization.oauth.access_token_release.operation_seal.v1"
RECIPIENT_REJECTION_SCHEMA_ID = "connection.authorization.oauth.recipient_rejection.v1"


def recipient_acceptance(*, binding, approval, selection):
    """A projection of the published generation's consumed disclosure, never new consent."""
    if (
        binding["ceremony_approval_digest"] != approval.digest
        or approval.payload["state"] != "consumed"
    ):
        raise ValueError("oauth_resource_use_invalid")
    parents = approval.payload["parents"]
    if selection.digest != parents["registration_selection_digest"]:
        raise ValueError("oauth_resource_use_invalid")
    return bounded_value(
        {
            "schema_id": RECIPIENT_SCHEMA_ID,
            "schema_version": 1,
            "authorization_id": binding["authorization_id"],
            "revision": binding["generation"],
            "authorization_binding_digest": value_digest(BINDING_SCHEMA_ID, binding),
            "ceremony_approval_digest": approval.digest,
            "source_binding_digest": consumer_binding_digest(selection.payload),
            "resource_endpoint_binding_digest": parents["resource_endpoint_binding_digest"],
            "bearer_response_guard_digest": parents["bearer_response_guard_digest"],
            "trusted_rendering_digest": approval.payload["trusted_rendering_digest"],
        },
        maximum_bytes=8192,
    )


def resource_use_fences(*, binding, pointer, mutation_revision, operation, kind):
    """Commit a reservation before dispatch; its acknowledged marker activates this fence."""
    key = {
        "catalog": "credential_fences",
        "tool": "oauth_fences",
        "capability": "oauth_fences",
    }.get(kind)
    if (
        key is None
        or key in operation
        or type(mutation_revision) is not int
        or not 1 <= mutation_revision < 2**63
        or pointer["binding_digest"] != value_digest(BINDING_SCHEMA_ID, binding)
        or (pointer["authorization_id"], pointer["generation"])
        != (binding["authorization_id"], binding["generation"])
    ):
        raise ValueError("oauth_resource_use_invalid")
    preimage = {
        "operation_kind": kind,
        "operation": operation,
        "authorization_binding_digest": pointer["binding_digest"],
        "credential_pointer_digest": value_digest(POINTER_SCHEMA_ID, pointer),
        "credential_mutation_fence_revision": mutation_revision,
    }
    fence = value_digest(USE_FENCE_SCHEMA_ID, preimage)
    return bounded_value(
        {
            "credential_revision": pointer["bundle_revision"],
            "credential_use_fence_digest": fence,
            "access_token_release_seal_digest": value_digest(
                RELEASE_SCHEMA_ID,
                {
                    "credential_use_fence_digest": fence,
                    "credential_pointer_digest": preimage["credential_pointer_digest"],
                },
            ),
        },
        maximum_bytes=8192,
    )


def resource_commitments(*, binding, approval, selection):
    recipient = recipient_acceptance(binding=binding, approval=approval, selection=selection)
    parents = approval.payload["parents"]
    return bounded_value(
        {
            "connection_binding_digest": parents["connection_binding_digest"],
            "client_registration_selection_digest": selection.digest,
            "authorization_binding_digest": recipient["authorization_binding_digest"],
            "protected_resource_digest": parents["protected_resource_digest"],
            "oauth_resource_indicator_digest": parents["resource_indicator_digest"],
            "resource_endpoint_binding_digest": parents["resource_endpoint_binding_digest"],
            "bearer_response_guard_digest": recipient["bearer_response_guard_digest"],
            "recipient_confidentiality_acceptance_digest": value_digest(
                RECIPIENT_SCHEMA_ID, recipient
            ),
        },
        maximum_bytes=8192,
    )


def recipient_rejection_receipt(operation):
    """Known host response rejection, with no claim about the dispatched tool's outcome."""
    approval = operation.reservation.approval.payload
    if approval["authentication_class"] != "oauth_bearer" or operation.dispatch is None:
        raise ValueError("oauth_recipient_rejection_invalid")
    receipt = bounded_value(
        {
            "schema_id": RECIPIENT_REJECTION_SCHEMA_ID,
            "schema_version": 1,
            "invocation_id": operation.reservation.payload["invocation_id"],
            "authorization_binding_digest": approval["authorization_binding_digest"],
            "recipient_confidentiality_acceptance_digest": approval[
                "recipient_confidentiality_acceptance_digest"
            ],
            "dispatch_fence_digest": operation.dispatch["dispatch_fence_digest"],
            "diagnostic_code": "credential_reflection_blocked",
        },
        maximum_bytes=4096,
    )
    return bounded_value(
        {
            "schema_version": 1,
            "invocation_id": receipt["invocation_id"],
            "authorization_binding_digest": receipt["authorization_binding_digest"],
            "receipt_record": receipt,
            "receipt_digest": value_digest(RECIPIENT_REJECTION_SCHEMA_ID, receipt),
        },
        maximum_bytes=8192,
    )
