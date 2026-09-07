"""Inert connection-owner facets. No gateway dependency, settings access, or I/O."""

from branespace.plugin_api.contracts.agent_tools_v1 import AgentToolRemoteSource
from branespace.plugin_api.contracts.mcp_catalog_read_v1 import (
    MCP_CATALOG_READ_CONTRACT_DIGEST,
    MCP_CATALOG_READ_CONTRACT_ID,
)
from branespace.plugin_api.contracts.mcp_tool_invoke_v1 import (
    MCP_TOOL_INVOKE_CONTRACT_DIGEST,
    MCP_TOOL_INVOKE_CONTRACT_ID,
)

PLUGIN_ID = "ai.branespace.integration.mcp"


def register(context):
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
