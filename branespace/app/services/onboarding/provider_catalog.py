from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from branespace.app.runtime.computer.platforms import resolve_local_computer_platform

AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"
AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.agent_run"
SEQUENTIAL_AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
COMPACTION_STEWARD_PLUGIN_ID = "ai.branespace.core.context_assembly"
COMPACTION_PLUGIN_ID = "ai.branespace.context.compaction"
COMPACTION_PROVIDER_ID = "ai.branespace.context.compaction.default"
MEMORY_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
LOCAL_MEMORY_PLUGIN_ID = "ai.branespace.memory.local_vector"
LOCAL_MEMORY_RECALL_PROVIDER_ID = "ai.branespace.memory.local_vector.recall"
LOCAL_MEMORY_OBSERVE_PROVIDER_ID = "ai.branespace.memory.local_vector.observe"
DEFAULT_MEMORY_SCOPE_ID = "default"
COMPUTER_RESOURCES_STEWARD_PLUGIN_ID = "ai.branespace.core.computer_resources"
TOOLS_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
# Historical v4 lineage is macOS-specific; never derive it from the current host.
LOCAL_COMPUTER_PLUGIN_ID = "ai.branespace.provider.computer.local_macos"
LOCAL_COMPUTER_PROVIDER_ID = f"{LOCAL_COMPUTER_PLUGIN_ID}.current_user"
SPATIAL_SEMANTICS_STEWARD_PLUGIN_ID = "ai.branespace.core.spatial_semantics"
DOMAIN_RECORDS_STEWARD_PLUGIN_ID = "ai.branespace.core.domain_records"
RELEVANCE_STEWARD_PLUGIN_ID = "ai.branespace.core.relevance"
LOCAL_SCHEDULER_PLUGIN_ID = "ai.branespace.scheduler.local"
LOCAL_RELEVANCE_PLUGIN_ID = "ai.branespace.relevance.local_vector"
SOURCE_READINESS = "source"
RUNTIME_READINESS = "runtime"
ACTIVATION_READINESS = "activation"
OLLAMA_SUGGESTED_BASE_URL = "http://127.0.0.1:11434"


@dataclass(frozen=True, slots=True)
class OnboardingFoundationDefinition:
    plugin_id: str
    label: str
    readiness_requirement: Literal["source", "activation", "runtime"]


@dataclass(frozen=True, slots=True)
class OnboardingProviderDefinition:
    provider_key: str
    label: str
    kind: str
    support_state: str
    plugin_id: str
    model_provider_id: str | None
    embedding_provider_id: str | None
    connection_type_id: str
    required_secret_names: tuple[str, ...]
    suggested_model_ids: tuple[str, ...]
    suggested_embedding_model_ids: tuple[str, ...]
    suggested_base_url: str | None


ONBOARDING_COMMON_FOUNDATIONS = (
    OnboardingFoundationDefinition(
        plugin_id=COMPACTION_STEWARD_PLUGIN_ID,
        label="Core context compaction contract",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=COMPACTION_PLUGIN_ID,
        label="Context compaction",
        readiness_requirement=RUNTIME_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id="ai.branespace.core.conversations",
        label="Conversation message source",
        readiness_requirement=ACTIVATION_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id="ai.branespace.core.artifacts",
        label="Core artifact contracts",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id="ai.branespace.core.models",
        label="Core model contracts",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id="ai.branespace.core.agent_runtime",
        label="Core agent runtime contracts",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=MEMORY_STEWARD_PLUGIN_ID,
        label="Core Memory contracts",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=COMPUTER_RESOURCES_STEWARD_PLUGIN_ID,
        label="Core computer-resource contracts",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=TOOLS_STEWARD_PLUGIN_ID,
        label="Core image-generation and Web-search contracts",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=SPATIAL_SEMANTICS_STEWARD_PLUGIN_ID,
        label="Core spatial semantics contract",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=DOMAIN_RECORDS_STEWARD_PLUGIN_ID,
        label="Core domain-record contracts",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=RELEVANCE_STEWARD_PLUGIN_ID,
        label="Core relevance contracts",
        readiness_requirement=SOURCE_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=AGENT_PLUGIN_ID,
        label="Agentic engine",
        readiness_requirement=RUNTIME_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=LOCAL_MEMORY_PLUGIN_ID,
        label="Local Memory",
        readiness_requirement=RUNTIME_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=LOCAL_SCHEDULER_PLUGIN_ID,
        label="Local Scheduler",
        readiness_requirement=RUNTIME_READINESS,
    ),
    OnboardingFoundationDefinition(
        plugin_id=LOCAL_RELEVANCE_PLUGIN_ID,
        label="Local vector relevance",
        readiness_requirement=RUNTIME_READINESS,
    ),
)
ONBOARDING_ACTIVATION_ONLY_PLUGIN_IDS = frozenset(
    foundation.plugin_id
    for foundation in ONBOARDING_COMMON_FOUNDATIONS
    if foundation.readiness_requirement == ACTIVATION_READINESS
)
ONBOARDING_SOURCE_ONLY_PLUGIN_IDS = frozenset(
    foundation.plugin_id
    for foundation in ONBOARDING_COMMON_FOUNDATIONS
    if foundation.readiness_requirement == SOURCE_READINESS
)


def onboarding_foundations() -> tuple[OnboardingFoundationDefinition, ...]:
    computer = resolve_local_computer_platform()
    return (
        *ONBOARDING_COMMON_FOUNDATIONS[:-1],
        OnboardingFoundationDefinition(computer.plugin_id, computer.label, RUNTIME_READINESS),
        ONBOARDING_COMMON_FOUNDATIONS[-1],
    )


STARTER_ONBOARDING_PROVIDERS = (
    OnboardingProviderDefinition(
        provider_key="openai",
        label="OpenAI",
        kind="cloud",
        support_state="supported",
        plugin_id="ai.branespace.provider.openai",
        model_provider_id="ai.branespace.provider.openai.default",
        embedding_provider_id="ai.branespace.provider.openai.embedding",
        connection_type_id="ai.branespace.provider.openai.connection.account",
        required_secret_names=("api_key",),
        suggested_model_ids=("gpt-5.6", "gpt-5.5"),
        suggested_embedding_model_ids=(
            "text-embedding-3-small",
            "text-embedding-3-large",
        ),
        suggested_base_url=None,
    ),
    OnboardingProviderDefinition(
        provider_key="ollama",
        label="Ollama",
        kind="local",
        support_state="supported",
        plugin_id="ai.branespace.provider.ollama",
        model_provider_id="ai.branespace.provider.ollama.local",
        embedding_provider_id="ai.branespace.provider.ollama.embedding",
        connection_type_id="ai.branespace.provider.ollama.connection.runtime",
        required_secret_names=(),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url=OLLAMA_SUGGESTED_BASE_URL,
    ),
    OnboardingProviderDefinition(
        provider_key="vllm",
        label="vLLM",
        kind="local",
        support_state="supported",
        plugin_id="ai.branespace.provider.vllm",
        model_provider_id="ai.branespace.provider.vllm.local",
        embedding_provider_id="ai.branespace.provider.vllm.embedding",
        connection_type_id="ai.branespace.provider.vllm.connection.runtime",
        required_secret_names=(),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url="http://127.0.0.1:8000",
    ),
    OnboardingProviderDefinition(
        provider_key="anthropic",
        label="Anthropic",
        kind="cloud",
        support_state="supported",
        plugin_id="ai.branespace.provider.anthropic",
        model_provider_id="ai.branespace.provider.anthropic.default",
        embedding_provider_id=None,
        connection_type_id="ai.branespace.provider.anthropic.connection.account",
        required_secret_names=("api_key",),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url=None,
    ),
    OnboardingProviderDefinition(
        provider_key="google",
        label="Google Gemini",
        kind="cloud",
        support_state="supported",
        plugin_id="ai.branespace.provider.gemini",
        model_provider_id="ai.branespace.provider.gemini.default",
        embedding_provider_id="ai.branespace.provider.gemini.embedding",
        connection_type_id="ai.branespace.provider.gemini.connection.account",
        required_secret_names=("api_key",),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url=None,
    ),
    OnboardingProviderDefinition(
        provider_key="bedrock",
        label="AWS Bedrock",
        kind="cloud",
        support_state="supported",
        plugin_id="ai.branespace.provider.bedrock",
        model_provider_id="ai.branespace.provider.bedrock.default",
        embedding_provider_id=None,
        connection_type_id="ai.branespace.provider.bedrock.connection.account",
        required_secret_names=("api_key",),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url=None,
    ),
    OnboardingProviderDefinition(
        provider_key="azure",
        label="Azure OpenAI / Microsoft Foundry",
        kind="cloud",
        support_state="supported",
        plugin_id="ai.branespace.provider.azure",
        model_provider_id="ai.branespace.provider.azure.default",
        embedding_provider_id=None,
        connection_type_id="ai.branespace.provider.azure.connection.account",
        required_secret_names=("api_key",),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url=None,
    ),
    OnboardingProviderDefinition(
        provider_key="vertex",
        label="Google Cloud Vertex AI",
        kind="cloud",
        support_state="supported",
        plugin_id="ai.branespace.provider.vertex",
        model_provider_id="ai.branespace.provider.vertex.default",
        embedding_provider_id=None,
        connection_type_id="ai.branespace.provider.vertex.connection.account",
        required_secret_names=("service_account_json",),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url=None,
    ),
    OnboardingProviderDefinition(
        provider_key="cloudflare",
        label="Cloudflare Workers AI",
        kind="cloud",
        support_state="supported",
        plugin_id="ai.branespace.provider.cloudflare",
        model_provider_id="ai.branespace.provider.cloudflare.default",
        embedding_provider_id=None,
        connection_type_id="ai.branespace.provider.cloudflare.connection.account",
        required_secret_names=("api_key",),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url=None,
    ),
)


def _account_provider(
    key: str, label: str, *, embeddings: bool = False
) -> OnboardingProviderDefinition:
    plugin_id = f"ai.branespace.provider.{key}"
    return OnboardingProviderDefinition(
        provider_key=key,
        label=label,
        kind="cloud",
        support_state="supported",
        plugin_id=plugin_id,
        model_provider_id=f"{plugin_id}.default",
        embedding_provider_id=f"{plugin_id}.embedding" if embeddings else None,
        connection_type_id=f"{plugin_id}.connection.account",
        required_secret_names=("api_key",),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url=None,
    )


CATALOG_ONBOARDING_PROVIDERS = (
    _account_provider("deepseek", "DeepSeek"),
    _account_provider("groq", "Groq"),
    OnboardingProviderDefinition(
        provider_key="lmstudio",
        label="LM Studio",
        kind="local",
        support_state="supported",
        plugin_id="ai.branespace.provider.lmstudio",
        model_provider_id="ai.branespace.provider.lmstudio.local",
        embedding_provider_id="ai.branespace.provider.lmstudio.embedding",
        connection_type_id="ai.branespace.provider.lmstudio.connection.runtime",
        required_secret_names=(),
        suggested_model_ids=(),
        suggested_embedding_model_ids=(),
        suggested_base_url="http://127.0.0.1:1234",
    ),
    _account_provider("mistral", "Mistral AI", embeddings=True),
    _account_provider("openrouter", "OpenRouter"),
    _account_provider("xai", "xAI"),
)
ONBOARDING_PROVIDERS = STARTER_ONBOARDING_PROVIDERS + CATALOG_ONBOARDING_PROVIDERS


def onboarding_provider_definition(provider_key: str) -> OnboardingProviderDefinition:
    if type(provider_key) is not str or not provider_key or provider_key != provider_key.strip():
        raise ValueError("onboarding provider key must be non-empty and unpadded.")
    matches = tuple(
        provider for provider in ONBOARDING_PROVIDERS if provider.provider_key == provider_key
    )
    if len(matches) != 1:
        raise ValueError("onboarding provider key is not supported.")
    return matches[0]
