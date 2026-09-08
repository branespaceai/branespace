"""Inert connection-owner facets. No gateway dependency, settings access, or I/O."""

from branespace.plugin_api.contracts.agent_tools_v1 import AgentToolRemoteSource
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_PUBLIC_METADATA_ADAPTER_SCHEMA_ID,
    OAUTH_PUBLIC_METADATA_MEMBRANE_ID,
    OAUTH_PUBLIC_METADATA_MEMBRANE_REVISION,
    OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA_DIGEST,
    OAUTH_PUBLIC_METADATA_RESULT_SCHEMA_DIGEST,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthPublicMetadataAdapter,
    OAuthPublicMetadataRequest,
    OAuthPublicMetadataResult,
    oauth_metadata_runtime_contribution_digest,
)
from branespace.plugin_api.contracts.mcp_catalog_read_v1 import (
    MCP_CATALOG_READ_CONTRACT_DIGEST,
    MCP_CATALOG_READ_CONTRACT_ID,
)
from branespace.plugin_api.contracts.mcp_tool_invoke_v1 import (
    MCP_TOOL_INVOKE_CONTRACT_DIGEST,
    MCP_TOOL_INVOKE_CONTRACT_ID,
)

PLUGIN_ID = "ai.branespace.integration.mcp"


def oauth_metadata_adapter():
    fields = {
        "adapter_id": PLUGIN_ID + ".oauth.public_metadata",
        "adapter_plugin_id": PLUGIN_ID,
        "connection_type_owner_plugin_id": PLUGIN_ID,
        "connection_type_id": PLUGIN_ID + ".oauth",
        "connection_type_declaration_digest": "sha256:cdb8e236a1e3c0d6f78bd1077beabddcd835d50a1c5e9b67033391ac5bdea3ac",
        "authorization_profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
        "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        "membrane_id": OAUTH_PUBLIC_METADATA_MEMBRANE_ID,
        "membrane_revision": OAUTH_PUBLIC_METADATA_MEMBRANE_REVISION,
        "request_schema_digest": OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA_DIGEST,
        "result_schema_digest": OAUTH_PUBLIC_METADATA_RESULT_SCHEMA_DIGEST,
        "runtime_contribution_id": PLUGIN_ID + ".oauth.public_metadata.runtime",
    }
    return OAuthPublicMetadataAdapter(
        {
            "schema_id": OAUTH_PUBLIC_METADATA_ADAPTER_SCHEMA_ID,
            "schema_version": 1,
            **fields,
            "runtime_contribution_digest": oauth_metadata_runtime_contribution_digest(fields),
        }
    )


def normalize_oauth_public_metadata(request):
    """Standard no-quirks projection: one public request, with no host context or I/O."""
    if type(request) is not OAuthPublicMetadataRequest:
        raise ValueError("mcp_oauth_metadata_request_invalid")
    return OAuthPublicMetadataResult(
        dict(request.payload, schema_id=OAuthPublicMetadataResult.SCHEMA_ID)
    )


def register(context):
    context.declare_oauth_public_metadata_adapter(
        descriptor=oauth_metadata_adapter(), normalizer=normalize_oauth_public_metadata
    )
    for suffix, name, authentication, declaration_digest in (
        (
            "public",
            "MCP without authentication",
            "none",
            "sha256:8cb867fc033ab3871ffc0a524357155e99f4cf586a96713b75b9bceafd446ed9",
        ),
        (
            "static_bearer",
            "MCP with a Bearer token",
            "static_bearer",
            "sha256:704983a49d477b319338307ddf40c3a33e931beba14aeb33a4fbf83e984c1ff9",
        ),
    ):
        context.declare_agent_tool_remote_source(
            facet=AgentToolRemoteSource(
                {
                    "schema_id": "agent.tool.remote_source.v1",
                    "schema_version": 1,
                    "source_id": PLUGIN_ID + ".source." + suffix,
                    "public_name": name,
                    "connection_type_id": PLUGIN_ID + "." + suffix,
                    "connection_type_declaration_digest": declaration_digest,
                    "endpoint_setting_field": "endpoint",
                    "transport_class": "streamable_http",
                    "authentication_class": authentication,
                    "catalog_contract_id": MCP_CATALOG_READ_CONTRACT_ID,
                    "catalog_contract_digest": MCP_CATALOG_READ_CONTRACT_DIGEST,
                    "invoke_contract_id": MCP_TOOL_INVOKE_CONTRACT_ID,
                    "invoke_contract_digest": MCP_TOOL_INVOKE_CONTRACT_DIGEST,
                    "authorization_profile_id": None,
                    "authorization_profile_digest": None,
                    "registration_requirement_class": None,
                    "client_registration_declaration_id": None,
                    "client_registration_declaration_digest": None,
                }
            )
        )
