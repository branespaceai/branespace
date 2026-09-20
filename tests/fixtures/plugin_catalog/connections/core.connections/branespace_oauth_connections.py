"""Fixed first-party OAuth effects; every actual effect is supplied by the host."""

from urllib.parse import urlencode

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_BROWSER_LAUNCH,
    OAUTH_CLIENT_SETUP,
    OAUTH_CODE_EXCHANGE,
    OAUTH_METADATA_READ,
    OAUTH_STEWARD_PLUGIN_ID,
    OAUTH_TOKEN_REFRESH,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthBrowserLaunchRequest,
    OAuthBrowserLaunchResponse,
    OAuthClientSetupRequest,
    OAuthClientSetupResponse,
    OAuthCodeExchangeRequest,
    OAuthCodeExchangeResponse,
    OAuthMetadataReadRequest,
    OAuthMetadataReadResponse,
    OAuthPublicMetadataDocument,
    OAuthPublicMetadataRequest,
    OAuthPublicMetadataResult,
    OAuthTokenRefreshRequest,
    OAuthTokenRefreshResponse,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    OAuthClientSetupContext,
    OAuthClientSetupHttpResponse,
    OAuthEffectContext,
    OAuthMetadataHttpResponse,
    OAuthPrivateBrowserParameters,
    OAuthPrivateBrowserResult,
    OAuthPrivateMetadataResult,
    OAuthPrivateTokenParameters,
    OAuthPrivateTokenResult,
    OAuthTokenHttpResponse,
    encode_client_registration,
    encode_token_form,
    parse_client_setup_result,
    parse_token_response,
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
        discovery = response.discovery
        status, body = response.consume_for(sent)
        document = (
            OAuthPublicMetadataDocument.from_bytes(
                body, metadata_role=role, source_uri=source_uri, discovery=discovery
            )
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


def launch_browser(request, context: OAuthEffectContext):
    material = result = None
    try:
        sent = OAuthBrowserLaunchRequest(getattr(request, "payload", request))
        context.require_browser_operation(sent)
        material = context.browser_parameters
        if type(material) is not OAuthPrivateBrowserParameters:
            raise OAuthMetadataUnavailable
        parameters = dict(material.consume_for(sent))
        endpoint = parameters.pop("authorization_endpoint")
        url = endpoint + "?" + urlencode(sorted(parameters.items()))
        context.transport.launch_authorization_url(
            request_commitment_digest=sent.digest, authorization_url=url
        )
        parameters = url = None
        context.require_browser_operation(sent)
        result = OAuthPrivateBrowserResult(sent)
        commitment = context.result_sink.submit_browser(result)
        return OAuthBrowserLaunchResponse(
            {
                "schema_version": 1,
                "operation_id": sent.payload["operation_id"],
                "outcome": "succeeded",
                "private_result_commitment_digest": commitment,
                "private_payload_serialized": False,
            }
        ).payload
    except Exception:
        raise OAuthMetadataUnavailable from None
    finally:
        parameters = url = None
        if type(material) is OAuthPrivateBrowserParameters:
            material.close()
        if type(result) is OAuthPrivateBrowserResult:
            result.close()


def exchange_code(request, context: OAuthEffectContext):
    return _exchange_token(request, context, OAuthCodeExchangeRequest, OAuthCodeExchangeResponse)


def refresh_token(request, context: OAuthEffectContext):
    return _exchange_token(request, context, OAuthTokenRefreshRequest, OAuthTokenRefreshResponse)


def _exchange_token(request, context, request_type, response_type):
    material = response = result = parameters = body = authorization = None
    try:
        sent = request_type(getattr(request, "payload", request))
        context.require_token_operation(sent)
        material = context.token_parameters
        if type(material) is not OAuthPrivateTokenParameters:
            raise OAuthMetadataUnavailable
        parameters = material.consume_for(sent)
        body, authorization = encode_token_form(parameters)
        response = context.transport.exchange_token(
            request_commitment_digest=sent.digest,
            body=body,
            authorization=authorization,
        )
        body = authorization = None
        if type(response) is not OAuthTokenHttpResponse:
            raise OAuthMetadataUnavailable
        status, received = response.consume_for(sent)
        observation = parse_token_response(
            status=status,
            body=received,
            requested_scopes=parameters["scope"].split() if parameters["scope"] else (),
        )
        received = None
        context.require_token_operation(sent)
        result = OAuthPrivateTokenResult(sent, observation=observation)
        observation = None
        commitment = context.result_sink.submit_token(result)
        return response_type(
            {
                "schema_version": 1,
                "operation_id": sent.payload["operation_id"],
                "outcome": "succeeded",
                "private_result_commitment_digest": commitment,
                "private_payload_serialized": False,
            }
        ).payload
    except Exception:
        raise OAuthMetadataUnavailable from None
    finally:
        parameters = body = authorization = received = observation = None
        for capsule, kind in (
            (material, OAuthPrivateTokenParameters),
            (response, OAuthTokenHttpResponse),
            (result, OAuthPrivateTokenResult),
        ):
            if type(capsule) is kind:
                capsule.close()


def setup_client(request, context: OAuthClientSetupContext):
    response = None
    try:
        sent = OAuthClientSetupRequest(getattr(request, "payload", request))
        context.require_operation(sent)
        parameters = context.parameters
        body = (
            encode_client_registration(
                parameters["callback_uri"],
                parameters["metadata"]["scopes"],
                parameters["metadata"].get("supports_refresh", True),
            )
            if parameters["role"] == "registration"
            else None
        )
        response = context.exchange(sent, body)
        if type(response) is not OAuthClientSetupHttpResponse:
            raise OAuthMetadataUnavailable
        discovery = response.discovery
        status, received = response.consume_for(sent)
        result = parse_client_setup_result(
            **parameters, status=status, body=received, discovery=discovery
        )
        received = None
        commitment = context.accept(sent, result)
        return OAuthClientSetupResponse(
            {
                "schema_version": 1,
                "operation_id": sent.payload["operation_id"],
                "outcome": "succeeded",
                "private_result_commitment_digest": commitment,
                "private_payload_serialized": False,
            }
        ).payload
    except Exception:
        raise OAuthMetadataUnavailable from None
    finally:
        if response is not None:
            response.close()


def register(context):
    context.declare_connection_authorization_profile(profile=STANDARD_OAUTH_AUTHORIZATION_PROFILE)
    for package, handler in (
        (OAUTH_METADATA_READ, read_metadata),
        (OAUTH_BROWSER_LAUNCH, launch_browser),
        (OAUTH_CODE_EXCHANGE, exchange_code),
        (OAUTH_TOKEN_REFRESH, refresh_token),
        (OAUTH_CLIENT_SETUP, setup_client),
    ):
        context.provide_capability(
            provider_id=package.provider_id,
            capability_name=package.capability_name,
            risk_class=package.risk_class,
            handler=handler,
        )
        context.declare_provider_contract(
            provider_id=package.provider_id,
            steward_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            contract_id=package.contract_id,
            contract_digest=package.contract_digest,
        )
