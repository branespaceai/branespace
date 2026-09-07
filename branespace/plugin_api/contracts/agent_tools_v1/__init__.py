"""Pure Agent-tool values and validation. Importing this leaf grants no authority."""

from branespace.kernel.domain.agent_tools.approvals import ToolDelegationAllowance
from branespace.kernel.domain.agent_tools.arguments import (
    AgentToolArgumentsSchema,
    normalize_agent_tool_arguments_schema,
)
from branespace.kernel.domain.agent_tools.definitions import (
    AgentToolDefinition,
    tool_definition_set_digest,
    validate_tool_definitions,
)
from branespace.kernel.domain.agent_tools.facets import (
    AgentToolRemoteClient,
    AgentToolRemoteEndpointProjection,
    AgentToolRemoteSource,
    validate_remote_client_declaration,
)
from branespace.kernel.domain.agent_tools.policy import (
    AgentToolContractPolicy,
    AgentToolProviderPolicy,
    combine_agent_tool_policy,
)
from branespace.kernel.domain.agent_tools.primitives import (
    ARGUMENTS_SCHEMA_ID,
    MAX_ARGUMENT_BYTES,
    MAX_CATALOG_TOOLS,
    MAX_RESULT_BYTES,
    MAX_SCHEMA_BYTES,
    MAX_SELECTED_TOOLS,
    AgentToolContractValidationError,
)
from branespace.kernel.domain.agent_tools.projections import (
    AgentToolRequestProjection,
    AgentToolResponseProjection,
)

__all__ = (
    "ARGUMENTS_SCHEMA_ID",
    "MAX_ARGUMENT_BYTES",
    "MAX_CATALOG_TOOLS",
    "MAX_RESULT_BYTES",
    "MAX_SCHEMA_BYTES",
    "MAX_SELECTED_TOOLS",
    "AgentToolArgumentsSchema",
    "AgentToolContractValidationError",
    "AgentToolContractPolicy",
    "AgentToolDefinition",
    "AgentToolProviderPolicy",
    "AgentToolRemoteEndpointProjection",
    "AgentToolRemoteClient",
    "AgentToolRemoteSource",
    "AgentToolRequestProjection",
    "AgentToolResponseProjection",
    "ToolDelegationAllowance",
    "combine_agent_tool_policy",
    "normalize_agent_tool_arguments_schema",
    "tool_definition_set_digest",
    "validate_tool_definitions",
    "validate_remote_client_declaration",
)
