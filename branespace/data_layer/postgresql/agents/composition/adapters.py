"""Import-time native participants for the selected PostgreSQL session."""

from branespace.data_layer.common.agent_custody.context_currentness.graph import ContextGraphAdapter
from branespace.data_layer.common.agent_custody.currentness.invocation_graph import (
    InvocationGraphAdapter,
)
from branespace.data_layer.common.agent_custody.terminal.command import TerminalCommandAdapter
from branespace.data_layer.common.agent_custody.terminal.model_settlement import (
    ModelSettlementAdapter,
)
from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
    PendingReviewAdapter,
)
from branespace.data_layer.common.agent_custody.turns.consent_reads import ConsentReadAdapter
from branespace.data_layer.common.agent_custody.turns.personal_reads import PersonalTurnReadAdapter
from branespace.data_layer.common.sequential import delegations as delegation_records
from branespace.data_layer.postgresql.agents.conversations.personal import (
    PostgreSQLPersonalTurnStore,
)
from branespace.data_layer.postgresql.agents.conversations.turns import (
    PostgreSQLAgentSessionTurnStore,
)
from branespace.data_layer.postgresql.agents.profiles.presets import (
    PostgreSQLAgentRunCompositionPresetStore,
)
from branespace.data_layer.postgresql.agents.profiles.sequential import (
    PostgreSQLSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.postgresql.extensions.preparation_changes import (
    PostgreSQLProfilePreparationSessionReader,
)
from branespace.data_layer.postgresql.extensions.runtime import PostgreSQLRuntimeStore
from branespace.data_layer.postgresql.governance.identity.local_identity import (
    PostgreSQLLocalIdentityStore,
)
from branespace.data_layer.postgresql.governance.identity.resource_ownership import (
    PostgreSQLResourceOwnershipStore,
)
from branespace.data_layer.postgresql.governance.permissions.scoped import (
    PostgreSQLScopedPermissionGrantStore,
)
from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryReader
from branespace.data_layer.postgresql.sequential.challenges import (
    PostgreSQLSequentialRunChallengeStore,
)
from branespace.data_layer.postgresql.sequential.delegations import (
    PostgreSQLSequentialRunDelegationStore,
)
from branespace.data_layer.postgresql.sequential.turn_binding import PostgreSQLFunctionToolTurnStore
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.data_layer.postgresql.tools.invocations import PostgreSQLToolInvocationStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

_INVOCATION_GRAPH = InvocationGraphAdapter(
    "postgresql",
    PostgreSQLFunctionToolTurnStore,
    PostgreSQLAgentSessionTurnStore,
    PostgreSQLLocalIdentityStore,
    PostgreSQLSequentialRunChallengeStore,
    PostgreSQLPersonalTurnStore,
    PostgreSQLHistoryReader,
    PostgreSQLResourceOwnershipStore,
)

_CONTEXT_GRAPH = ContextGraphAdapter(
    "postgresql",
    PostgreSQLPersonalTurnStore,
    PostgreSQLAgentSessionTurnStore,
    PostgreSQLLocalIdentityStore,
    PostgreSQLHistoryReader,
    PostgreSQLResourceOwnershipStore,
    PostgreSQLBraneStore,
    PostgreSQLEventStore,
    PostgreSQLFunctionToolTurnStore,
    relation_class=PostgreSQLRelationStore,
    profile_class=PostgreSQLSequentialAgentRunCompositionPresetStore,
    model_preset_class=PostgreSQLAgentRunCompositionPresetStore,
)

_PERSONAL_READS = PersonalTurnReadAdapter(
    "postgresql",
    PostgreSQLPersonalTurnStore,
    PostgreSQLAgentSessionTurnStore,
    PostgreSQLLocalIdentityStore,
    PostgreSQLResourceOwnershipStore,
    PostgreSQLHistoryReader,
)

_TERMINAL_COMMAND = TerminalCommandAdapter(
    PostgreSQLRuntimeStore,
    PostgreSQLEventStore,
    PostgreSQLSequentialRunDelegationStore,
    PostgreSQLUnitOfWork,
    native_helpers=(delegation_records,),
)

_MODEL_SETTLEMENT = ModelSettlementAdapter(
    "postgresql",
    PostgreSQLRuntimeStore,
    PostgreSQLEventStore,
    PostgreSQLRelationStore,
    PostgreSQLBraneStore,
    PostgreSQLUnitOfWork,
)


class _RelevanceSessionFacts:
    """Native relevance reads in the existing PostgreSQL session."""

    def relevance_query_message_facts(self, request):
        from branespace.data_layer.common.relevance.query.messages import (
            read_relevance_query_messages,
        )

        return read_relevance_query_messages(self, request, dialect="postgresql")

    def projection_planning_fixed_facts(self, request, *, scope=None):
        from branespace.data_layer.common.relevance.planning.owned import (
            acquire_owned_planning_fixed,
        )

        from .session import _PLANNING_READERS

        return acquire_owned_planning_fixed(
            self,
            request,
            dialect="postgresql",
            implementations=_PLANNING_READERS,
            scope=scope,
        )


def conversation_adapters(session_type):
    """Bind the two session-specific programs once, after its class definition."""
    return (
        ConsentReadAdapter(
            session_type,
            PostgreSQLUnitOfWork,
            _INVOCATION_GRAPH,
            _PERSONAL_READS,
            PostgreSQLBraneStore,
            PostgreSQLEventStore,
            PostgreSQLRelationStore,
        ),
        PendingReviewAdapter(
            "postgresql",
            session_type,
            PostgreSQLUnitOfWork,
            PostgreSQLRuntimeStore,
            PostgreSQLScopedPermissionGrantStore,
            PostgreSQLProfilePreparationSessionReader,
            PostgreSQLToolInvocationStore,
        ),
    )
