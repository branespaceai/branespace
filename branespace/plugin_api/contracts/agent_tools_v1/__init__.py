"""Pure Agent-tool values and validation. Importing this leaf grants no authority."""

from branespace.kernel.domain.tools.agent.authority.approvals import ToolDelegationAllowance
from branespace.kernel.domain.tools.agent.declarations.arguments import (
    AgentToolArgumentsSchema,
    normalize_agent_tool_arguments_schema,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import (
    AgentToolDefinition,
    tool_definition_set_digest,
    validate_tool_definitions,
)
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolRemoteClient,
    AgentToolRemoteEndpointProjection,
    AgentToolRemoteSource,
    validate_remote_client_declaration,
)
from branespace.kernel.domain.tools.agent.declarations.policy import (
    AgentToolContractPolicy,
    AgentToolProviderPolicy,
    combine_agent_tool_policy,
)
from branespace.kernel.domain.tools.agent.declarations.projections import (
    AgentToolRequestProjection,
    AgentToolResponseProjection,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    ARGUMENTS_SCHEMA_ID,
    MAX_ARGUMENT_BYTES,
    MAX_CATALOG_TOOLS,
    MAX_RESULT_BYTES,
    MAX_SCHEMA_BYTES,
    MAX_SELECTED_TOOLS,
    AgentToolContractValidationError,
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
