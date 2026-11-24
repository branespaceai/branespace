"""Service-owned registration facts without retaining executable handlers.

These values support admission; they do not grant permission or establish node
readiness. The service must revalidate the publication inside each new-work
transaction and separately check the current principal, node and model authority.
"""

from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.agents.runs.core.bindings import (
    AgentRunBindingError,
    prepare_agent_run_surface_binding,
)
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ManagedRuntimeContractsUnavailable(RuntimeError):
    """The selected registered contracts cannot admit new managed work."""


@dataclass(frozen=True, slots=True)
class RegisteredManagedContracts:
    facts: AgentRunBindingFacts
    publication: RuntimePublicationMetadata = field(repr=False, compare=False)
    contextual: AgentRunBindingFacts | None = None


def load_managed_runtime_contracts(
    *,
    home: Path,
    storage_provider: PluginRuntimeStorageProvider,
    plugin_source_roots: Iterable[Path],
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    expected_history: CoreHistoryAdmission | None = None,
) -> RegisteredManagedContracts:
    if storage_provider is None:
        raise ManagedRuntimeContractsUnavailable("Registered runtime publication is unavailable.")
    runtime = load_plugin_runtime_providers(
        home=home,
        storage_provider=storage_provider,
        plugin_source_roots=tuple(plugin_source_roots),
        expected_history=expected_history,
    )
    publication = runtime._publication_metadata
    if (
        type(publication) is not RuntimePublicationMetadata
        or publication.home != resolve_home(home)
        or publication.storage_provider is not storage_provider
    ):
        raise ManagedRuntimeContractsUnavailable("Registered runtime publication is unavailable.")
    try:
        # This derives contracts only. The durable managed owner replaces this
        # provisional initiator with verified principal/node attribution.
        prepared = prepare_agent_run_surface_binding(
            runtime_snapshot=runtime,
            command_origin="local.cli",
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
        )
    except AgentRunBindingError:
        raise ManagedRuntimeContractsUnavailable(
            "Registered runtime contracts are unavailable."
        ) from None
    contextual = None
    # A text-only provider does not acquire a contextual contract.
    with suppress(AgentRunBindingError):
        contextual = prepare_agent_run_surface_binding(
            runtime_snapshot=runtime,
            command_origin="local.cli",
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            execution_profile=AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
        ).facts
    return RegisteredManagedContracts(prepared.facts, publication, contextual)


def require_managed_runtime_contracts_current(
    session: ConversationStorageSession,
    scope: TransactionScope,
    contracts: RegisteredManagedContracts,
    *,
    contextual: bool = False,
) -> AgentRunBindingFacts:
    if (
        type(contracts) is not RegisteredManagedContracts
        or type(contracts.facts) is not AgentRunBindingFacts
        or type(contracts.publication) is not RuntimePublicationMetadata
    ):
        raise ManagedRuntimeContractsUnavailable("Registered runtime contracts are unavailable.")
    session.require_participants(scope)
    try:
        session.preparation_changes.require_runtime_current(
            contracts.publication.cursor, scope=scope
        )
    except ProfilePreparationChangesUnavailable:
        raise ManagedRuntimeContractsUnavailable(
            "Registered runtime publication changed."
        ) from None
    facts = contracts.contextual if contextual else contracts.facts
    if type(facts) is not AgentRunBindingFacts:
        raise ManagedRuntimeContractsUnavailable("Registered contextual contracts are unavailable.")
    return facts
