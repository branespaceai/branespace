"""Fixed first-party OAuth effects; every actual effect is supplied by the host."""

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_METADATA_READ,
    OAUTH_STEWARD_PLUGIN_ID,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthMetadataReadRequest,
    OAuthMetadataReadResponse,
    OAuthPublicMetadataDocument,
    OAuthPublicMetadataRequest,
    OAuthPublicMetadataResult,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    OAuthEffectContext,
    OAuthMetadataHttpResponse,
    OAuthPrivateMetadataResult,
)


class OAuthMetadataUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_metadata_unavailable")


def read_metadata(request, context: OAuthEffectContext):
    """No selected URL or headers, discovery loop, adapter, browser, or credential access."""
    response = result = None
    try:
        sent = OAuthMetadataReadRequest(getattr(request, "payload", request))
        context.require_metadata_operation(sent)
        role, source_uri = context.metadata_role, context.metadata_source_uri
        response = context.transport.read_public_metadata(request_commitment_digest=sent.digest)
        if type(response) is not OAuthMetadataHttpResponse:
            raise OAuthMetadataUnavailable
        status, body = response.consume_for(sent)
        document = (
            OAuthPublicMetadataDocument.from_bytes(body, metadata_role=role, source_uri=source_uri)
            if status == 200
            else None
        )
        body = None
        context.require_metadata_operation(sent)
        result = OAuthPrivateMetadataResult(sent, document=document)
        commitment = context.result_sink.submit_metadata(result)
        return OAuthMetadataReadResponse(
            {
                "schema_version": 1,
                "operation_id": sent.payload["operation_id"],
                "outcome": "succeeded",
                "private_result_commitment_digest": commitment,
                "private_payload_serialized": False,
            }
        ).payload
    except Exception:
        # Only the host's independent dispatch/custody evidence classifies failure.
        raise OAuthMetadataUnavailable from None
    finally:
        if type(response) is OAuthMetadataHttpResponse:
            response.close()
        if type(result) is OAuthPrivateMetadataResult:
            result.close()


def normalize_public_metadata(request: OAuthPublicMetadataRequest) -> OAuthPublicMetadataResult:
    """The standard no-quirks callable; activation or availability selects nothing."""
    if type(request) is not OAuthPublicMetadataRequest:
        raise OAuthMetadataUnavailable
    return OAuthPublicMetadataResult(
        dict(request.payload, schema_id=OAuthPublicMetadataResult.SCHEMA_ID)
    )


def register(context):
    context.declare_connection_authorization_profile(profile=STANDARD_OAUTH_AUTHORIZATION_PROFILE)
    package = OAUTH_METADATA_READ
    context.provide_capability(
        provider_id=package.provider_id,
        capability_name=package.capability_name,
        risk_class=package.risk_class,
        handler=read_metadata,
    )
    context.declare_provider_contract(
        provider_id=package.provider_id,
        steward_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
        contract_id=package.contract_id,
        contract_digest=package.contract_digest,
    )
