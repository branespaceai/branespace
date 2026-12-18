"""One coherent, read-only intake for the onboarding status projection.

Only selected-store records leave this acquisition. Source discovery, inert
catalog projection and executable lookup run afterwards; runtime validation runs
before acquisition. No callback inherits this lease.
These records describe readiness; they grant no setup or execution authority.
"""

from dataclasses import dataclass

from branespace.app.services.extensions.management.lifecycle.queries import activation_error_detail
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetRecord,
)
from branespace.kernel.domain.extensions.plugin_settings import PluginSettingsSnapshot
from branespace.kernel.domain.extensions.plugins import PluginLifecycleRecord
from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetDefault,
    ModelEmbeddingTargetPresetRecord,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionDefaultRecord,
    ConnectionRecord,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.plugins import PluginActivationCurrentFacts
from branespace.kernel.ports.substrate.transactions import TransactionError, TransactionScopeError

from .provider_catalog import (
    LOCAL_MEMORY_PLUGIN_ID,
    onboarding_provider_policy,
    onboarding_providers,
)


@dataclass(frozen=True, slots=True)
class OnboardingObservation:
    activation_facts: tuple[PluginActivationCurrentFacts, ...]
    connections: tuple[ConnectionRecord, ...]
    connection_defaults: tuple[ConnectionDefaultRecord, ...]
    inference_default: AgentRunCompositionPresetDefault | None
    inference_record: AgentRunCompositionPresetRecord | None
    embedding_default: ModelEmbeddingTargetPresetDefault | None
    embedding_record: ModelEmbeddingTargetPresetRecord | None
    sequential_default: AgentRunCompositionPresetDefault | None
    memory_settings: PluginSettingsSnapshot | None
    lifecycle_records: tuple[PluginLifecycleRecord, ...]
    activation_error: str | None = None
    lifecycle_error: str | None = None
    memory_settings_error: bool = False
    provider_updates: dict | None = None


def acquire_onboarding_observation(provider: ConversationStorageProvider) -> OnboardingObservation:
    """Read only facts used by status, with no nested query-service acquisitions.

    In particular, listing a preset page is unnecessary when status consumes only
    its current default and the exact selected record. Native query counts remain
    explicit: this prototype composes existing repositories in one snapshot; it
    does not claim that the repository methods become one SQL statement.
    """
    with provider.session(readonly=True) as session, session.read_snapshot():
        activation_error = None
        lifecycle_error = None
        try:
            activation_facts = session.lifecycle.current_activation_facts()
            lifecycle_records = tuple(item.lifecycle for item in activation_facts)
        except ConversationStorageError, PluginConfigurationStorageError:
            activation_facts, lifecycle_records = (), ()
            lifecycle_error = activation_error = "plugin configuration storage unavailable"
        except (ValueError, KeyError, TypeError) as exc:
            # Preserve the existing configuration-error presentation: malformed
            # activation evidence is not an empty successful configuration.
            activation_facts = ()
            lifecycle_records = tuple(session.lifecycle.list_records())
            activation_error = activation_error_detail(exc)
        connections = session.connections.list_records()
        defaults = tuple(
            value
            for type_id in dict.fromkeys(item.connection_type_id for item in onboarding_providers())
            if (value := session.connections.get_global_default(type_id)) is not None
        )
        inference_default = session.presets.get_default()
        inference_record = (
            None if inference_default is None else session.presets.get(inference_default.preset_id)
        )
        embedding_default = session.embedding_presets.get_default()
        embedding_record = (
            None
            if embedding_default is None
            else session.embedding_presets.get(embedding_default.preset_id)
        )
        sequential_default = session.sequential_presets.get_default()
        memory_settings_error = False
        try:
            memory_settings = session.settings.get(plugin_id=LOCAL_MEMORY_PLUGIN_ID)
        except (
            ConversationStorageError,
            PluginConfigurationStorageError,
            TransactionError,
            ValueError,
        ):
            # The existing status only reads settings when this plugin is active.
            # Defer the presentation error until that same supplied-fact decision.
            memory_settings = None
            memory_settings_error = True
        observation = OnboardingObservation(
            tuple(activation_facts),
            tuple(connections),
            defaults,
            inference_default,
            inference_record,
            embedding_default,
            embedding_record,
            sequential_default,
            memory_settings,
            lifecycle_records,
            activation_error,
            lifecycle_error,
            memory_settings_error,
            onboarding_provider_policy().updates(session, lifecycle_records),
        )
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise TransactionScopeError("Onboarding facts cleanup is unconfirmed.")
    return observation
