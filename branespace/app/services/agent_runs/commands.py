from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.model_inference import (
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    ScopedPermissionGrantReadError,
    read_scoped_permission_grant_snapshot,
)
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    AGENT_RUN_PLUGIN_INITIATOR_KIND,
    AgentRunContractValidationError,
    AgentRunInitiator,
    AgentRunProviderResult,
    AgentRunRequest,
    AgentRunResponse,
    AgentRunTerminalWriteStage,
    agent_run_failure_closure_payload_for_initiator,
    agent_run_failure_terminal_shapes,
    agent_run_failure_terminal_stage_allows_degraded_retry,
    agent_run_model_inference_intent_payload_for_initiator,
    build_agent_run_bound_model_inference_request,
    classify_agent_run_handler_outcome,
    classify_agent_run_success_terminal_write_failure,
    select_agent_run_failure_reason,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
    capability_invocation_trace_payload_with_agent_run_initiator,
)
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDecision,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    agent_run_memory_aware_failure_closure_payload,
    select_agent_run_memory_aware_failure_reason,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.ports.secrets import SecretVault
from branespace.kernel.ports.transactions import (
    RollbackVerifyingTransactionManager,
    TransactionOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)
from branespace.kernel.services.agent_runs import (
    BOUND_MODEL_PROVENANCE_INVALID_REASON,
    AgentRunFactValidationResult,
    AgentRunLifecycleIdentity,
    AgentRunRelationTargetAlreadyUsed,
    AgentRunTerminalEligibility,
    CapturedAgentRunChildFacts,
    agent_run_initialized_prefix_matches,
    agent_run_model_relation_participants_from_captured,
    agent_run_terminal_readback_matches,
    canonical_captured_child_facts_match,
    captured_child_facts_contradict_durable,
    classify_agent_run_terminal_eligibility,
    require_agent_run_relation_targets_unused,
    validate_agent_run_facts,
    validate_agent_run_running_prefix,
)
from branespace.kernel.services.agent_runs.facts import (
    MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicy
from branespace.kernel.services.runtime.service import RuntimeService

from .bindings import (
    AgentRunBindingError,
    AgentRunHandlerMissingError,
    PreparedAgentRunBinding,
    prepare_agent_run_binding,
    prepare_agent_run_surface_binding,
    revalidate_prepared_agent_run_binding,
)
from .context import (
    AgentRunBoundModelAttemptResult,
    AgentRunOperationBindingContext,
    AgentRunProviderInvocationContext,
    BoundModelAttemptController,
)
from .dtos import AgentRunInvocationResult
from .lifecycle import (
    AgentRunLifecycle,
    initialize_agent_run_lifecycle,
    transition_agent_run_lifecycle_in_current_transaction,
)
from .model_child import execute_strict_model_child, incomplete_attempt

AGENT_RUN_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=AGENT_RUN_INVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)
AGENT_RUN_DIRECT_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=AGENT_RUN_INVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)

COMMAND_DENIED_REASON = "agent run command denied."
PAYLOAD_INVALID_REASON = "agent run request payload is invalid."
HOME_UNAVAILABLE_REASON = "agent run home is unavailable."
NOT_ROUTED_REASON = "agent run binding is unavailable."
HANDLER_MISSING_REASON = "agent run handler is unavailable."
ADMISSION_DENIED_REASON = "exact agent run authority is required."
INITIALIZATION_UNAVAILABLE_REASON = "agent run lifecycle initialization failed."
LIFECYCLE_INVALID_REASON = "agent_lifecycle_invalid"
OUTCOME_UNKNOWN_REASON = "agent run durable outcome is unknown."
TERMINALIZATION_UNAVAILABLE_REASON = "agent run terminalization is unavailable."


@dataclass(frozen=True, slots=True)
class AgentRunTerminalWriteResult:
    state: str
    reason: str
    trace_event: Event | None = None


@dataclass(frozen=True, slots=True)
class _AgentRunAdmissionPreview:
    app_home: Path
    decision: CommandDecision
    request: AgentRunRequest = field(repr=False)
    requested_agent_provider_id: str
    requested_model_provider_id: str
    selected_agent_provider_id: str
    selected_model_id: str


@dataclass(frozen=True, slots=True)
class _PreparedAgentRunInvocation:
    app_home: Path
    decision: CommandDecision
    request: AgentRunRequest = field(repr=False)
    binding: PreparedAgentRunBinding = field(repr=False)
    source_roots: tuple[Path, ...]
    vault: SecretVault | None = field(repr=False, compare=False)
    runtime_loading_result: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    requested_agent_provider_id: str
    requested_model_provider_id: str
    selected_model_id: str


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunTerminalizationProfile:
    """Retain one exact model-only or Memory-aware terminalization identity."""

    model_only_prepared: PreparedAgentRunBinding | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    memory_aware_initiator: AgentRunInitiator | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    memory_aware_binding: AgentRunMemoryAwareBinding | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    memory_aware_authority_scope: AgentRunMemoryAwareAuthorityScope | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        model_only = isinstance(self.model_only_prepared, PreparedAgentRunBinding)
        memory_aware = (
            type(self.memory_aware_initiator) is AgentRunInitiator
            and type(self.memory_aware_binding) is AgentRunMemoryAwareBinding
            and type(self.memory_aware_authority_scope) is AgentRunMemoryAwareAuthorityScope
        )
        if model_only is memory_aware:
            raise TypeError("exactly one agent terminalization profile is required.")
        if model_only:
            if any(
                value is not None
                for value in (
                    self.memory_aware_initiator,
                    self.memory_aware_binding,
                    self.memory_aware_authority_scope,
                )
            ):
                raise TypeError("agent terminalization profile identities cannot be mixed.")
            return
        if self.model_only_prepared is not None:
            raise TypeError("agent terminalization profile identities cannot be mixed.")
        assert self.memory_aware_binding is not None
        assert self.memory_aware_authority_scope is not None
        validate_agent_run_memory_aware_authority_scope_matches_binding(
            self.memory_aware_authority_scope,
            self.memory_aware_binding,
        )

    @property
    def is_memory_aware(self) -> bool:
        return self.memory_aware_binding is not None

    @property
    def initiator(self) -> AgentRunInitiator:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.initiator
        assert self.memory_aware_initiator is not None
        return self.memory_aware_initiator

    @property
    def caller_plugin_id(self) -> str | None:
        return self.initiator.caller_plugin_id

    @property
    def agent_provider_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.agent_provider_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["agent_provider"]["provider_id"]

    @property
    def agent_provider_plugin_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.agent_provider_plugin_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["agent_provider"]["provider_plugin_id"]

    @property
    def model_provider_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.model_provider_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["model_provider"]["provider_id"]

    @property
    def model_provider_plugin_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.model_provider_plugin_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["model_provider"]["provider_plugin_id"]

    @property
    def selected_model_id(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.selected_model_id
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["selected_model_id"]

    @property
    def binding_digest(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.binding.digest
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.digest

    @property
    def agent_authority_scope_digest(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.authority_scope.digest
        assert self.memory_aware_authority_scope is not None
        return self.memory_aware_authority_scope.digest

    @property
    def model_authority_scope_digest(self) -> str:
        if self.model_only_prepared is not None:
            return self.model_only_prepared.model_authority_scope.digest
        assert self.memory_aware_binding is not None
        return self.memory_aware_binding.payload["model_authority_scope_digest"]


def _model_only_terminalization_profile(
    prepared: PreparedAgentRunBinding,
) -> _AgentRunTerminalizationProfile:
    return _AgentRunTerminalizationProfile(model_only_prepared=prepared)


def _memory_aware_terminalization_profile(
    *,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
) -> _AgentRunTerminalizationProfile:
    return _AgentRunTerminalizationProfile(
        memory_aware_initiator=initiator,
        memory_aware_binding=binding,
        memory_aware_authority_scope=authority_scope,
    )


class AgentRunAuthorityUnavailable(RuntimeError):
    """Raised when either exact scoped grant cannot be proven active."""


def invoke_agent_run(
    *,
    home: Path | None,
    caller_plugin_id: str,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
) -> AgentRunInvocationResult:
    return _invoke_agent_run(
        home=home,
        caller_plugin_id=caller_plugin_id,
        direct_operator=False,
        direct_http_authorized=False,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
    )


def invoke_agent_run_from_local_operator(
    *,
    home: Path | None,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
) -> AgentRunInvocationResult:
    return _invoke_agent_run(
        home=home,
        caller_plugin_id=None,
        direct_operator=True,
        direct_http_authorized=False,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
    )


def _invoke_agent_run_from_local_http_with_id(
    *,
    home: Path | None,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    agent_run_invocation_id: str,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
) -> AgentRunInvocationResult:
    return _invoke_agent_run(
        home=home,
        caller_plugin_id=None,
        direct_operator=True,
        direct_http_authorized=True,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        agent_run_invocation_id=agent_run_invocation_id,
        runtime_loading_result=runtime_loading_result,
    )


def _prepare_agent_run_from_local_http(
    *,
    home: Path | None,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
) -> tuple[_AgentRunAdmissionPreview, PluginRuntimeLoadingResult] | AgentRunInvocationResult:
    prepared = _prepare_agent_run_invocation(
        home=home,
        caller_plugin_id=None,
        direct_operator=True,
        direct_http_authorized=True,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
    )
    if isinstance(prepared, AgentRunInvocationResult):
        return prepared
    preview = _AgentRunAdmissionPreview(
        app_home=prepared.app_home,
        decision=prepared.decision,
        request=prepared.request,
        requested_agent_provider_id=prepared.requested_agent_provider_id,
        requested_model_provider_id=prepared.requested_model_provider_id,
        selected_agent_provider_id=prepared.binding.agent_provider_id,
        selected_model_id=prepared.selected_model_id,
    )
    return preview, prepared.runtime_loading_result


def _invoke_agent_run(
    *,
    home: Path | None,
    caller_plugin_id: str | None,
    direct_operator: bool,
    direct_http_authorized: bool,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    vault: SecretVault | None,
    agent_run_invocation_id: str | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
) -> AgentRunInvocationResult:
    preparation = _prepare_agent_run_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        direct_operator=direct_operator,
        direct_http_authorized=direct_http_authorized,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
    )
    if isinstance(preparation, AgentRunInvocationResult):
        return preparation
    return _invoke_prepared_agent_run(
        preparation,
        agent_run_invocation_id=agent_run_invocation_id,
    )


def _prepare_agent_run_invocation(
    *,
    home: Path | None,
    caller_plugin_id: str | None,
    direct_operator: bool,
    direct_http_authorized: bool,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    vault: SecretVault | None,
    runtime_loading_result: PluginRuntimeLoadingResult | None,
) -> _PreparedAgentRunInvocation | AgentRunInvocationResult:
    command_policy = (
        AGENT_RUN_DIRECT_COMMAND_POLICY
        if direct_operator and direct_http_authorized
        else AGENT_RUN_COMMAND_POLICY
    )
    try:
        decision = command_policy.decide(
            CommandRequest(command_name=AGENT_RUN_INVOKE_COMMAND, origin=command_origin)
        )
    except CommandValidationError:
        decision = CommandDecision(
            command_name=AGENT_RUN_INVOKE_COMMAND,
            origin=(
                command_origin
                if isinstance(command_origin, str)
                and command_origin
                and command_origin == command_origin.strip()
                else "invalid"
            ),
            allowed=False,
            reason=COMMAND_DENIED_REASON,
        )
    if not decision.allowed:
        return invocation_result(
            app_home=None,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="command_denied",
            reason=decision.reason,
        )

    try:
        request = AgentRunRequest.from_payload(request_payload)
    except AgentRunContractValidationError:
        return invocation_result(
            app_home=None,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="payload_invalid",
            reason=PAYLOAD_INVALID_REASON,
        )

    source_roots = tuple(Path(root) for root in plugin_source_roots)
    app_home = resolve_home(home)
    if not database_path(app_home).is_file():
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=HOME_UNAVAILABLE_REASON,
        )

    try:
        runtime = runtime_loading_result or load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=source_roots,
        )
        if direct_operator:
            prepared = prepare_agent_run_surface_binding(
                runtime_snapshot=runtime,
                command_origin=decision.origin,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
            )
        else:
            assert caller_plugin_id is not None
            prepared = prepare_agent_run_binding(
                runtime_snapshot=runtime,
                caller_plugin_id=caller_plugin_id,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
            )
    except AgentRunHandlerMissingError:
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="handler_missing",
            reason=HANDLER_MISSING_REASON,
        )
    except AgentRunBindingError, OSError, RuntimeError, ValueError:
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="not_routed",
            reason=NOT_ROUTED_REASON,
        )

    try:
        require_exact_agent_run_grants(app_home=app_home, prepared=prepared)
    except AgentRunAuthorityUnavailable:
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="admission_denied",
            reason=ADMISSION_DENIED_REASON,
        )

    return _PreparedAgentRunInvocation(
        app_home=app_home,
        decision=decision,
        request=request,
        binding=prepared,
        source_roots=source_roots,
        vault=vault,
        runtime_loading_result=runtime,
        requested_agent_provider_id=agent_provider_id,
        requested_model_provider_id=model_provider_id,
        selected_model_id=model_id,
    )


def _invoke_prepared_agent_run(
    preparation: _PreparedAgentRunInvocation,
    *,
    agent_run_invocation_id: str | None = None,
) -> AgentRunInvocationResult:
    app_home = preparation.app_home
    decision = preparation.decision
    request = preparation.request
    prepared = preparation.binding
    source_roots = preparation.source_roots
    vault = preparation.vault
    caller_plugin_id = prepared.caller_plugin_id
    agent_provider_id = preparation.requested_agent_provider_id
    model_provider_id = preparation.requested_model_provider_id
    model_id = preparation.selected_model_id

    if agent_run_invocation_id is None:
        agent_run_invocation_id = str(uuid.uuid4())
    else:
        try:
            if str(uuid.UUID(agent_run_invocation_id)) != agent_run_invocation_id:
                raise ValueError
        except AttributeError, TypeError, ValueError:
            return invocation_result(
                app_home=app_home,
                decision=decision,
                caller_plugin_id=caller_plugin_id,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
                state="payload_invalid",
                reason=PAYLOAD_INVALID_REASON,
            )
    initialized = initialize_agent_run_lifecycle(
        app_home=app_home,
        agent_run_invocation_id=agent_run_invocation_id,
        caller_plugin_id=prepared.caller_plugin_id,
        agent_provider_id=prepared.agent_provider_id,
        agent_provider_plugin_id=prepared.agent_provider_plugin_id,
        model_provider_id=prepared.model_provider_id,
        model_provider_plugin_id=prepared.model_provider_plugin_id,
        selected_model_id=prepared.selected_model_id,
        binding_digest=prepared.binding.digest,
        agent_authority_scope_digest=prepared.authority_scope.digest,
        model_authority_scope_digest=prepared.model_authority_scope.digest,
        initiator=prepared.initiator,
    )
    if initialized.state == "outcome_unknown":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=initialized.lifecycle,
        )
    if initialized.state != "initialized" or initialized.lifecycle is None:
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=INITIALIZATION_UNAVAILABLE_REASON,
        )
    lifecycle = initialized.lifecycle

    try:
        initialized_facts = read_agent_run_facts(
            app_home=app_home,
            job_id=lifecycle.job_id,
        )
    except Exception:
        initialized_facts = None
    if initialized_facts is None or initialized_facts.validation_state == "unavailable":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=INITIALIZATION_UNAVAILABLE_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
        )
    if not agent_run_initialized_prefix_matches(
        initialized_facts,
        identity=lifecycle_identity(
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
        ),
    ):
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=LIFECYCLE_INVALID_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
        )

    current = revalidate_agent_run_operation(
        app_home=app_home,
        prepared=prepared,
        runtime_loading_result=preparation.runtime_loading_result,
    )
    if current is None:
        return close_failed_agent_run(
            app_home=app_home,
            decision=decision,
            prepared=prepared,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            failure_reason="agent_authority_denied",
            attempt=None,
        )

    def host_attempt(payload: Any) -> AgentRunBoundModelAttemptResult:
        return invoke_bound_model_for_agent(
            app_home=app_home,
            source_roots=source_roots,
            vault=vault,
            prepared=prepared,
            runtime_loading_result=preparation.runtime_loading_result,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            payload=payload,
        )

    context = AgentRunProviderInvocationContext(
        operation_binding_context=AgentRunOperationBindingContext(
            schema_version=1,
            execution_profile=AGENT_RUN_EXECUTION_PROFILE,
            binding_digest=prepared.binding.digest,
        ),
        controller=BoundModelAttemptController(host_attempt),
    )
    provider_return: Any = None
    provider_failed = False
    try:
        provider_return = current.agent_handler.handler(request, context)
    except Exception:
        provider_failed = True
    finally:
        snapshot = context._freeze_and_revoke()

    provider_result: AgentRunProviderResult | None = None
    if not provider_failed:
        try:
            provider_result = AgentRunProviderResult.from_payload(provider_return)
        except AgentRunContractValidationError:
            provider_result = None

    try:
        handler_outcome = classify_agent_run_handler_outcome(
            cardinality_violated=snapshot.cardinality_violated,
            attempt_state=(
                snapshot.attempt.attempt_state if snapshot.attempt is not None else None
            ),
            provider_failed=provider_failed,
            provider_result_valid=provider_result is not None,
        )
    except AgentRunContractValidationError:
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=(
                snapshot.attempt.child_model_invocation_id if snapshot.attempt is not None else None
            ),
        )
    if handler_outcome.state == "outcome_unknown":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
        )

    failure_reason = handler_outcome.failure_reason
    if failure_reason is not None:
        return close_failed_agent_run(
            app_home=app_home,
            decision=decision,
            prepared=prepared,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            failure_reason=failure_reason,
            attempt=snapshot.attempt,
        )

    assert provider_result is not None
    assert snapshot.attempt is not None
    terminal = write_success_terminal(
        app_home=app_home,
        prepared=prepared,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=snapshot.attempt,
    )
    if terminal.state == "outcome_unknown":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
        )
    if terminal.state == "structural_invalid":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=LIFECYCLE_INVALID_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
        )
    if terminal.state == "unavailable":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=TERMINALIZATION_UNAVAILABLE_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
        )
    if terminal.state != "succeeded":
        return close_failed_agent_run(
            app_home=app_home,
            decision=decision,
            prepared=prepared,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            failure_reason=terminal.reason,
            attempt=snapshot.attempt,
        )

    response = AgentRunResponse.from_result(
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        provider_result=provider_result,
    )
    return invocation_result(
        app_home=app_home,
        decision=decision,
        caller_plugin_id=caller_plugin_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        state="succeeded",
        reason="agent run completed.",
        agent_run_invocation_id=agent_run_invocation_id,
        lifecycle=lifecycle,
        child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
        response_envelope=response,
        trace_event=terminal.trace_event,
    )


def invoke_bound_model_for_agent(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    vault: SecretVault | None,
    prepared: PreparedAgentRunBinding,
    runtime_loading_result: PluginRuntimeLoadingResult,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    payload: Any,
) -> AgentRunBoundModelAttemptResult:
    try:
        request = build_agent_run_bound_model_inference_request(
            payload,
            selected_model_id=prepared.selected_model_id,
        )
    except AgentRunContractValidationError:
        return incomplete_attempt("request_invalid")

    state, current = revalidate_agent_run_child_authority(
        app_home=app_home,
        prepared=prepared,
        runtime_loading_result=runtime_loading_result,
    )
    if current is None:
        return incomplete_attempt(state)

    child = prepare_model_inference_provider_invocation(
        home=app_home,
        caller_plugin_id=current.agent_provider_plugin_id,
        command_origin=current.initiator.command_origin,
        payload=request.payload,
        provider_id=current.model_provider_id,
        plugin_source_roots=source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
    )
    child_state = child.preparation.preparation_state
    if child_state != "ready":
        if child_state == "payload_invalid":
            return incomplete_attempt("request_invalid")
        if child_state == "admission_denied":
            return incomplete_attempt("authority_denied")
        return incomplete_attempt("unavailable")

    def intent_payload(child_model_invocation_id: str) -> Mapping[str, Any]:
        return agent_run_model_inference_intent_payload_for_initiator(
            agent_run_invocation_id=agent_run_invocation_id,
            child_model_invocation_id=child_model_invocation_id,
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            initiator=current.initiator,
            agent_provider_id=current.agent_provider_id,
            agent_provider_plugin_id=current.agent_provider_plugin_id,
            model_provider_id=current.model_provider_id,
            model_provider_plugin_id=current.model_provider_plugin_id,
            selected_model_id=current.selected_model_id,
            binding_digest=current.binding.digest,
            agent_authority_scope_digest=current.authority_scope.digest,
            model_authority_scope_digest=current.model_authority_scope.digest,
        )

    def revalidate_before_provider() -> str | None:
        state, revalidated = revalidate_agent_run_child_authority(
            app_home=app_home,
            prepared=prepared,
            runtime_loading_result=runtime_loading_result,
        )
        return None if revalidated is not None else state

    return execute_strict_model_child(
        prepared=child,
        intent_actor_id=current.agent_provider_plugin_id,
        intent_payload_factory=intent_payload,
        pre_provider_revalidation=revalidate_before_provider,
    )


def revalidate_agent_run_operation(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
    runtime_loading_result: PluginRuntimeLoadingResult,
) -> PreparedAgentRunBinding | None:
    try:
        current = revalidate_prepared_agent_run_binding(
            runtime_snapshot=runtime_loading_result,
            prepared=prepared,
        )
        require_exact_agent_run_grants(app_home=app_home, prepared=current)
    except AgentRunBindingError, AgentRunAuthorityUnavailable, OSError, RuntimeError, ValueError:
        return None
    return current


def revalidate_agent_run_child_authority(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
    runtime_loading_result: PluginRuntimeLoadingResult,
) -> tuple[str, PreparedAgentRunBinding | None]:
    try:
        current = revalidate_prepared_agent_run_binding(
            runtime_snapshot=runtime_loading_result,
            prepared=prepared,
        )
    except AgentRunBindingError, OSError, RuntimeError, ValueError:
        return "unavailable", None
    try:
        require_exact_agent_run_grants(app_home=app_home, prepared=current)
    except AgentRunAuthorityUnavailable:
        return "authority_denied", None
    return "succeeded", current


def require_exact_agent_run_grants(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
) -> None:
    grants = [
        ScopedPermissionGrant(
            caller_plugin_id=prepared.agent_provider_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=prepared.model_authority_scope.schema_id,
            authority_scope_digest=prepared.model_authority_scope.digest,
        )
    ]
    if prepared.caller_plugin_id is not None:
        grants.insert(
            0,
            ScopedPermissionGrant(
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=prepared.authority_scope.schema_id,
                authority_scope_digest=prepared.authority_scope.digest,
            ),
        )
    try:
        records = read_scoped_permission_grant_snapshot(
            database_path(app_home),
            grants=tuple(grants),
        )
    except ScopedPermissionGrantReadError as exc:
        raise AgentRunAuthorityUnavailable(ADMISSION_DENIED_REASON) from exc
    if prepared.caller_plugin_id is not None:
        agent_record, model_record = records
        if (
            agent_record is None
            or agent_record.status is not ScopedPermissionGrantStatus.ACTIVE
            or agent_record.risk_class is not RiskClass.HIGH
            or agent_record.authority_scope != prepared.authority_scope.payload
        ):
            raise AgentRunAuthorityUnavailable(ADMISSION_DENIED_REASON)
    else:
        (model_record,) = records
    if (
        model_record is None
        or model_record.status is not ScopedPermissionGrantStatus.ACTIVE
        or model_record.risk_class is not RiskClass.HIGH
        or model_record.authority_scope != prepared.model_authority_scope.payload
    ):
        raise AgentRunAuthorityUnavailable(ADMISSION_DENIED_REASON)


def write_success_terminal(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult,
) -> AgentRunTerminalWriteResult:
    return _write_success_terminal_for_profile(
        app_home=app_home,
        profile=_model_only_terminalization_profile(prepared),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=attempt,
    )


def _write_memory_aware_success_terminal(
    *,
    app_home: Path,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult,
) -> AgentRunTerminalWriteResult:
    return _write_success_terminal_for_profile(
        app_home=app_home,
        profile=_memory_aware_terminalization_profile(
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        ),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=attempt,
    )


def _write_success_terminal_for_profile(
    *,
    app_home: Path,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult,
) -> AgentRunTerminalWriteResult:
    relation_participants = None
    if profile.model_only_prepared is not None:
        try:
            relation_participants = relation_participants_from_attempt(
                lifecycle=lifecycle,
                attempt=attempt,
            )
        except ValueError:
            return AgentRunTerminalWriteResult(
                state="failed",
                reason=BOUND_MODEL_PROVENANCE_INVALID_REASON,
            )
    stage = AgentRunTerminalWriteStage.PROVENANCE
    trace: Event | None = None
    transactions: SQLiteUnitOfWork | None = None
    scope: TransactionScope | None = None
    try:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            events = SQLiteEventStore(connection)
            relations = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = SQLiteRuntimeStore(connection)
            service = RuntimeService(
                runtime=runtime,
                events=events,
                transactions=transactions,
            )
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relations,
                events=events,
                transactions=transactions,
            )
            try:
                with transactions.transaction() as active_scope:
                    scope = active_scope
                    facts, eligibility = (
                        _require_closure_eligible_running_facts_for_terminalization_profile(
                            profile=profile,
                            runtime=runtime,
                            events=events,
                            relations=relations,
                            lifecycle=lifecycle,
                            agent_run_invocation_id=agent_run_invocation_id,
                        )
                    )
                    if not _terminalization_profile_matches_durable_parent(profile, facts):
                        raise _StructuralAgentFactInvalid
                    if eligibility.memory_selection_provenance_invalid:
                        raise _MemorySelectionProvenanceInvalid
                    if eligibility.child_provenance_invalid:
                        raise _BoundModelProvenanceInvalid
                    if relation_participants is None:
                        try:
                            relation_participants = relation_participants_from_attempt(
                                lifecycle=lifecycle,
                                attempt=attempt,
                            )
                        except ValueError:
                            raise _BoundModelProvenanceInvalid from None
                    captured = captured_child_facts_from_attempt(attempt)
                    if captured is None or not canonical_captured_child_facts_match(
                        facts,
                        captured,
                        require_success=True,
                    ):
                        raise _BoundModelProvenanceInvalid
                    require_relation_targets_unused(
                        relations=relations,
                        participants=relation_participants,
                    )
                    registry.create_relation_in_current_transaction(
                        scope=active_scope,
                        relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                        participants=relation_participants,
                        actor_id=profile.agent_provider_plugin_id,
                        schema_version=1,
                    )
                    trace = _append_outer_trace_for_terminalization_profile(
                        events=events,
                        transactions=transactions,
                        scope=active_scope,
                        profile=profile,
                        agent_run_invocation_id=agent_run_invocation_id,
                        invocation_state="succeeded",
                        invocation_reason="agent_run_completed",
                    )
                    stage = AgentRunTerminalWriteStage.TERMINALIZATION
                    transition_agent_run_lifecycle_in_current_transaction(
                        service=service,
                        scope=active_scope,
                        lifecycle=lifecycle,
                        terminal_state="completed",
                        caller_plugin_id=profile.caller_plugin_id,
                        agent_provider_plugin_id=profile.agent_provider_plugin_id,
                        initiator=profile.initiator,
                    )
            except TransactionOutcomeUnknownError:
                return AgentRunTerminalWriteResult(
                    state="outcome_unknown",
                    reason=OUTCOME_UNKNOWN_REASON,
                )
            except _BoundModelProvenanceInvalid:
                if not has_confirmed_rollback(transactions=transactions, scope=scope):
                    return AgentRunTerminalWriteResult(
                        state="outcome_unknown",
                        reason=OUTCOME_UNKNOWN_REASON,
                    )
                return AgentRunTerminalWriteResult(
                    state="failed",
                    reason=BOUND_MODEL_PROVENANCE_INVALID_REASON,
                )
            except _MemorySelectionProvenanceInvalid:
                if not has_confirmed_rollback(transactions=transactions, scope=scope):
                    return AgentRunTerminalWriteResult(
                        state="outcome_unknown",
                        reason=OUTCOME_UNKNOWN_REASON,
                    )
                return AgentRunTerminalWriteResult(
                    state="failed",
                    reason=MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
                )
            except _StructuralAgentFactInvalid:
                if not has_confirmed_rollback(transactions=transactions, scope=scope):
                    return AgentRunTerminalWriteResult(
                        state="outcome_unknown",
                        reason=OUTCOME_UNKNOWN_REASON,
                    )
                return AgentRunTerminalWriteResult(
                    state="structural_invalid",
                    reason=LIFECYCLE_INVALID_REASON,
                )
            except Exception:
                if scope is None:
                    return AgentRunTerminalWriteResult(
                        state="unavailable",
                        reason=TERMINALIZATION_UNAVAILABLE_REASON,
                    )
                if not has_confirmed_rollback(transactions=transactions, scope=scope):
                    return AgentRunTerminalWriteResult(
                        state="outcome_unknown",
                        reason=OUTCOME_UNKNOWN_REASON,
                    )
                return AgentRunTerminalWriteResult(
                    state="failed",
                    reason=classify_agent_run_success_terminal_write_failure(stage),
                )
            try:
                readback = validate_agent_run_facts(
                    runtime=runtime,
                    events=events,
                    relations=relations,
                    job_id=lifecycle.job_id,
                )
            except Exception:
                return AgentRunTerminalWriteResult(
                    state="outcome_unknown",
                    reason=OUTCOME_UNKNOWN_REASON,
                )
    except Exception:
        return AgentRunTerminalWriteResult(
            state=("outcome_unknown" if scope is not None else "unavailable"),
            reason=(
                OUTCOME_UNKNOWN_REASON if scope is not None else TERMINALIZATION_UNAVAILABLE_REASON
            ),
        )
    if not agent_run_terminal_readback_matches(
        readback,
        identity=lifecycle_identity(
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
        ),
        expected_state="completed",
        expected_failure_reason=None,
    ):
        return AgentRunTerminalWriteResult(
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
        )
    return AgentRunTerminalWriteResult(
        state="succeeded",
        reason="agent run terminal facts committed.",
        trace_event=readback.outer_trace_event or trace,
    )


def close_failed_agent_run(
    *,
    app_home: Path,
    decision: Any,
    prepared: PreparedAgentRunBinding,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
) -> AgentRunInvocationResult:
    result = write_failure_terminal(
        app_home=app_home,
        prepared=prepared,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
    )
    child_id = None if attempt is None else attempt.child_model_invocation_id
    if result.state == "outcome_unknown":
        state = "outcome_unknown"
        reason = OUTCOME_UNKNOWN_REASON
    elif result.state == "structural_invalid":
        state = "unavailable"
        reason = LIFECYCLE_INVALID_REASON
    elif result.state == "failed":
        state = "failed"
        reason = result.reason
    else:
        state = "unavailable"
        reason = TERMINALIZATION_UNAVAILABLE_REASON
    return invocation_result(
        app_home=app_home,
        decision=decision,
        caller_plugin_id=prepared.caller_plugin_id,
        agent_provider_id=prepared.agent_provider_id,
        model_provider_id=prepared.model_provider_id,
        model_id=prepared.selected_model_id,
        state=state,
        reason=reason,
        agent_run_invocation_id=agent_run_invocation_id,
        lifecycle=lifecycle,
        child_model_invocation_id=child_id,
        trace_event=result.trace_event,
    )


def write_failure_terminal(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
) -> AgentRunTerminalWriteResult:
    return _write_failure_terminal_for_profile(
        app_home=app_home,
        profile=_model_only_terminalization_profile(prepared),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
    )


def _write_memory_aware_failure_terminal(
    *,
    app_home: Path,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
) -> AgentRunTerminalWriteResult:
    return _write_failure_terminal_for_profile(
        app_home=app_home,
        profile=_memory_aware_terminalization_profile(
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        ),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
    )


def _write_failure_terminal_for_profile(
    *,
    app_home: Path,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
) -> AgentRunTerminalWriteResult:
    variants = agent_run_failure_terminal_shapes(
        relation_eligible=(
            (captured := captured_child_facts_from_attempt(attempt)) is not None
            and captured.complete
        )
    )
    for variant in variants:
        try:
            if profile.model_only_prepared is not None:
                trace, committed_reason = attempt_failure_terminal_variant(
                    app_home=app_home,
                    prepared=profile.model_only_prepared,
                    lifecycle=lifecycle,
                    agent_run_invocation_id=agent_run_invocation_id,
                    failure_reason=failure_reason,
                    attempt=attempt,
                    include_relation=variant.include_relation,
                    include_trace=variant.include_trace,
                )
            else:
                trace, committed_reason = _attempt_failure_terminal_variant_for_profile(
                    app_home=app_home,
                    profile=profile,
                    lifecycle=lifecycle,
                    agent_run_invocation_id=agent_run_invocation_id,
                    failure_reason=failure_reason,
                    attempt=attempt,
                    include_relation=variant.include_relation,
                    include_trace=variant.include_trace,
                )
        except TransactionOutcomeUnknownError:
            return AgentRunTerminalWriteResult(
                state="outcome_unknown",
                reason=OUTCOME_UNKNOWN_REASON,
            )
        except _StructuralAgentFactInvalid:
            return AgentRunTerminalWriteResult(
                state="structural_invalid",
                reason=LIFECYCLE_INVALID_REASON,
            )
        except _FailureVariantRetryable:
            continue
        except Exception:
            return AgentRunTerminalWriteResult(
                state="unavailable",
                reason=TERMINALIZATION_UNAVAILABLE_REASON,
            )
        try:
            readback = read_agent_run_facts(
                app_home=app_home,
                job_id=lifecycle.job_id,
            )
        except Exception:
            return AgentRunTerminalWriteResult(
                state="outcome_unknown",
                reason=OUTCOME_UNKNOWN_REASON,
            )
        if not agent_run_terminal_readback_matches(
            readback,
            identity=lifecycle_identity(
                lifecycle=lifecycle,
                agent_run_invocation_id=agent_run_invocation_id,
            ),
            expected_state="failed",
            expected_failure_reason=committed_reason,
        ):
            return AgentRunTerminalWriteResult(
                state="outcome_unknown",
                reason=OUTCOME_UNKNOWN_REASON,
            )
        return AgentRunTerminalWriteResult(
            state="failed",
            reason=committed_reason,
            trace_event=readback.outer_trace_event or trace,
        )
    return AgentRunTerminalWriteResult(
        state="unavailable",
        reason=TERMINALIZATION_UNAVAILABLE_REASON,
    )


class _FailureVariantRetryable(RuntimeError):
    pass


class _StructuralAgentFactInvalid(RuntimeError):
    pass


class _BoundModelProvenanceInvalid(RuntimeError):
    pass


class _MemorySelectionProvenanceInvalid(RuntimeError):
    pass


def attempt_failure_terminal_variant(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    include_relation: bool,
    include_trace: bool,
) -> tuple[Event | None, str]:
    return _attempt_failure_terminal_variant_for_profile(
        app_home=app_home,
        profile=_model_only_terminalization_profile(prepared),
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
        include_relation=include_relation,
        include_trace=include_trace,
    )


def _attempt_failure_terminal_variant_for_profile(
    *,
    app_home: Path,
    profile: _AgentRunTerminalizationProfile,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    include_relation: bool,
    include_trace: bool,
) -> tuple[Event | None, str]:
    stage = (
        AgentRunTerminalWriteStage.RELATION
        if include_relation
        else AgentRunTerminalWriteStage.TRACE
    )
    transactions: SQLiteUnitOfWork | None = None
    scope: TransactionScope | None = None
    try:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            events = SQLiteEventStore(connection)
            relations = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = SQLiteRuntimeStore(connection)
            service = RuntimeService(
                runtime=runtime,
                events=events,
                transactions=transactions,
            )
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relations,
                events=events,
                transactions=transactions,
            )
            with transactions.transaction() as active_scope:
                scope = active_scope
                facts, eligibility = (
                    _require_closure_eligible_running_facts_for_terminalization_profile(
                        profile=profile,
                        runtime=runtime,
                        events=events,
                        relations=relations,
                        lifecycle=lifecycle,
                        agent_run_invocation_id=agent_run_invocation_id,
                    )
                )
                if not _terminalization_profile_matches_durable_parent(profile, facts):
                    raise _StructuralAgentFactInvalid
                captured = captured_child_facts_from_attempt(attempt)
                child_invalid = (
                    eligibility.child_provenance_invalid
                    or captured_child_facts_contradict_durable(
                        facts,
                        captured,
                    )
                )
                memory_selection_invalid = eligibility.memory_selection_provenance_invalid
                active_failures = {failure_reason}
                if memory_selection_invalid:
                    active_failures.add(MEMORY_SELECTION_PROVENANCE_INVALID_REASON)
                if child_invalid:
                    active_failures.add(BOUND_MODEL_PROVENANCE_INVALID_REASON)
                committed_reason = _select_failure_reason_for_terminalization_profile(
                    profile,
                    active_failures,
                )
                if include_relation:
                    assert attempt is not None
                    if (
                        memory_selection_invalid
                        or child_invalid
                        or captured is None
                        or not captured.complete
                    ):
                        raise _FailureVariantRetryable
                    if not canonical_captured_child_facts_match(facts, captured):
                        raise _BoundModelProvenanceInvalid
                    participants = relation_participants_from_attempt(
                        lifecycle=lifecycle,
                        attempt=attempt,
                    )
                    require_relation_targets_unused(
                        relations=relations,
                        participants=participants,
                    )
                    registry.create_relation_in_current_transaction(
                        scope=active_scope,
                        relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                        participants=participants,
                        actor_id=profile.agent_provider_plugin_id,
                        schema_version=1,
                    )
                stage = AgentRunTerminalWriteStage.TRACE
                trace = (
                    _append_outer_trace_for_terminalization_profile(
                        events=events,
                        transactions=transactions,
                        scope=active_scope,
                        profile=profile,
                        agent_run_invocation_id=agent_run_invocation_id,
                        invocation_state="provider_failed",
                        invocation_reason=committed_reason,
                    )
                    if include_trace
                    else None
                )
                stage = AgentRunTerminalWriteStage.CLOSURE
                transactions.require_active(active_scope)
                events.append(
                    event_type=AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
                    actor_id=profile.agent_provider_plugin_id,
                    source=AGENT_RUN_EVENT_SOURCE,
                    payload=_failure_closure_payload_for_terminalization_profile(
                        profile=profile,
                        agent_run_invocation_id=agent_run_invocation_id,
                        lifecycle=lifecycle,
                        failure_reason_code=committed_reason,
                        memory_selection_recorded=(facts.memory_selection_event is not None),
                        model_intent_recorded=facts.intent_event is not None,
                        model_relation_recorded=include_relation,
                        outer_trace_recorded=include_trace,
                    ),
                )
                stage = AgentRunTerminalWriteStage.TERMINALIZATION
                transition_agent_run_lifecycle_in_current_transaction(
                    service=service,
                    scope=active_scope,
                    lifecycle=lifecycle,
                    terminal_state="failed",
                    caller_plugin_id=profile.caller_plugin_id,
                    agent_provider_plugin_id=profile.agent_provider_plugin_id,
                    initiator=profile.initiator,
                )
    except TransactionOutcomeUnknownError:
        raise
    except _StructuralAgentFactInvalid as exc:
        require_confirmed_rollback(
            transactions=transactions,
            scope=scope,
            failure=exc,
        )
        raise
    except _FailureVariantRetryable as exc:
        require_confirmed_rollback(
            transactions=transactions,
            scope=scope,
            failure=exc,
        )
        raise
    except Exception as exc:
        if scope is None:
            raise
        require_confirmed_rollback(
            transactions=transactions,
            scope=scope,
            failure=exc,
        )
        if agent_run_failure_terminal_stage_allows_degraded_retry(stage):
            raise _FailureVariantRetryable from exc
        raise
    return trace, committed_reason


def _select_failure_reason_for_terminalization_profile(
    profile: _AgentRunTerminalizationProfile,
    active_failures: set[str],
) -> str:
    if profile.is_memory_aware:
        return select_agent_run_memory_aware_failure_reason(active_failures)
    return select_agent_run_failure_reason(active_failures)


def _terminalization_profile_matches_durable_parent(
    profile: _AgentRunTerminalizationProfile,
    facts: AgentRunFactValidationResult,
) -> bool:
    if not profile.is_memory_aware:
        return True
    if facts.job is None or facts.move is None:
        return False
    job_payload = facts.job.payload
    move_payload = facts.move.payload
    return all(
        (
            job_payload.get("initiator") == profile.initiator.payload,
            job_payload.get("agent_provider_id") == profile.agent_provider_id,
            job_payload.get("agent_provider_plugin_id") == profile.agent_provider_plugin_id,
            job_payload.get("binding_digest") == profile.binding_digest,
            job_payload.get("agent_authority_scope_digest") == profile.agent_authority_scope_digest,
            move_payload.get("agent_provider_id") == profile.agent_provider_id,
            move_payload.get("agent_provider_plugin_id") == profile.agent_provider_plugin_id,
            move_payload.get("model_provider_id") == profile.model_provider_id,
            move_payload.get("model_provider_plugin_id") == profile.model_provider_plugin_id,
            move_payload.get("selected_model_id") == profile.selected_model_id,
            move_payload.get("binding_digest") == profile.binding_digest,
            move_payload.get("model_authority_scope_digest")
            == profile.model_authority_scope_digest,
        )
    )


def _failure_closure_payload_for_terminalization_profile(
    *,
    profile: _AgentRunTerminalizationProfile,
    agent_run_invocation_id: str,
    lifecycle: AgentRunLifecycle,
    failure_reason_code: str,
    memory_selection_recorded: bool,
    model_intent_recorded: bool,
    model_relation_recorded: bool,
    outer_trace_recorded: bool,
) -> Mapping[str, Any]:
    if profile.is_memory_aware:
        assert profile.memory_aware_binding is not None
        assert profile.memory_aware_authority_scope is not None
        return agent_run_memory_aware_failure_closure_payload(
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            initiator=profile.initiator,
            binding=profile.memory_aware_binding,
            authority_scope=profile.memory_aware_authority_scope,
            failure_reason_code=failure_reason_code,
            memory_selection_recorded=memory_selection_recorded,
            model_intent_recorded=model_intent_recorded,
            model_relation_recorded=model_relation_recorded,
            outer_trace_recorded=outer_trace_recorded,
        )
    return agent_run_failure_closure_payload_for_initiator(
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        initiator=profile.initiator,
        agent_provider_id=profile.agent_provider_id,
        agent_provider_plugin_id=profile.agent_provider_plugin_id,
        model_provider_id=profile.model_provider_id,
        model_provider_plugin_id=profile.model_provider_plugin_id,
        selected_model_id=profile.selected_model_id,
        binding_digest=profile.binding_digest,
        agent_authority_scope_digest=profile.agent_authority_scope_digest,
        model_authority_scope_digest=profile.model_authority_scope_digest,
        failure_reason_code=failure_reason_code,
        model_intent_recorded=model_intent_recorded,
        model_relation_recorded=model_relation_recorded,
        outer_trace_recorded=outer_trace_recorded,
    )


def has_confirmed_rollback(
    *,
    transactions: RollbackVerifyingTransactionManager | None,
    scope: TransactionScope | None,
) -> bool:
    if transactions is None or scope is None:
        return False
    try:
        transactions.require_rolled_back(scope)
    except TransactionScopeError:
        return False
    return True


def require_confirmed_rollback(
    *,
    transactions: RollbackVerifyingTransactionManager | None,
    scope: TransactionScope | None,
    failure: BaseException,
) -> None:
    if has_confirmed_rollback(transactions=transactions, scope=scope):
        return
    raise TransactionOutcomeUnknownError(
        "failure terminal rollback could not be confirmed."
    ) from failure


def append_outer_trace(
    *,
    events: SQLiteEventStore,
    transactions: SQLiteUnitOfWork,
    scope: TransactionScope,
    prepared: PreparedAgentRunBinding,
    agent_run_invocation_id: str,
    invocation_state: str,
    invocation_reason: str,
) -> Event:
    return _append_outer_trace_from_terminalization_profile(
        events=events,
        transactions=transactions,
        scope=scope,
        profile=_model_only_terminalization_profile(prepared),
        agent_run_invocation_id=agent_run_invocation_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
    )


def _append_outer_trace_for_terminalization_profile(
    *,
    events: SQLiteEventStore,
    transactions: SQLiteUnitOfWork,
    scope: TransactionScope,
    profile: _AgentRunTerminalizationProfile,
    agent_run_invocation_id: str,
    invocation_state: str,
    invocation_reason: str,
) -> Event:
    if profile.model_only_prepared is not None:
        return append_outer_trace(
            events=events,
            transactions=transactions,
            scope=scope,
            prepared=profile.model_only_prepared,
            agent_run_invocation_id=agent_run_invocation_id,
            invocation_state=invocation_state,
            invocation_reason=invocation_reason,
        )
    return _append_outer_trace_from_terminalization_profile(
        events=events,
        transactions=transactions,
        scope=scope,
        profile=profile,
        agent_run_invocation_id=agent_run_invocation_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
    )


def _append_outer_trace_from_terminalization_profile(
    *,
    events: SQLiteEventStore,
    transactions: SQLiteUnitOfWork,
    scope: TransactionScope,
    profile: _AgentRunTerminalizationProfile,
    agent_run_invocation_id: str,
    invocation_state: str,
    invocation_reason: str,
) -> Event:
    transactions.require_active(scope)
    trace_arguments = {
        "invocation_id": agent_run_invocation_id,
        "command_name": AGENT_RUN_INVOKE_COMMAND,
        "command_origin": profile.initiator.command_origin,
        "capability_name": AGENT_RUN_CAPABILITY_NAME,
        "requested_provider_id": profile.agent_provider_id,
        "selected_provider_id": profile.agent_provider_id,
        "selected_provider_plugin_id": profile.agent_provider_plugin_id,
        "selected_capability_name": AGENT_RUN_CAPABILITY_NAME,
        "selected_risk_class": RiskClass.HIGH.value,
        "invocation_state": invocation_state,
        "invocation_reason": invocation_reason,
        "provider_error_type": ("provider_error" if invocation_state != "succeeded" else None),
        "provider_error_reason": failure_reason_code(invocation_reason),
        "response_error": None,
    }
    if profile.initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        assert profile.caller_plugin_id is not None
        payload = capability_invocation_trace_payload(
            caller_plugin_id=profile.caller_plugin_id,
            **trace_arguments,
        )
    else:
        payload = capability_invocation_trace_payload_with_agent_run_initiator(
            initiator=profile.initiator.payload,
            **trace_arguments,
        )
    return events.append(
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        actor_id=profile.initiator.actor_id,
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=payload,
    )


def failure_reason_code(reason: str) -> str | None:
    return None if reason == "agent_run_completed" else reason


def lifecycle_identity(
    *,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
) -> AgentRunLifecycleIdentity:
    return AgentRunLifecycleIdentity(
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
    )


def captured_child_facts_from_attempt(
    attempt: AgentRunBoundModelAttemptResult | None,
) -> CapturedAgentRunChildFacts | None:
    if attempt is None:
        return None
    return CapturedAgentRunChildFacts(
        child_model_invocation_id=attempt.child_model_invocation_id,
        attempt_state=attempt.attempt_state,
        provider_invocation_state=attempt.provider_result.invocation_state,
        intent_event=attempt.intent_event,
        started_event=attempt.started_event,
        terminal_event=attempt.terminal_event,
        trace_event=attempt.trace_event,
    )


def relation_participants_from_attempt(
    *,
    lifecycle: AgentRunLifecycle,
    attempt: AgentRunBoundModelAttemptResult,
):
    captured = captured_child_facts_from_attempt(attempt)
    if captured is None:
        raise ValueError("bound model attempt facts are incomplete.")
    return agent_run_model_relation_participants_from_captured(
        move_id=lifecycle.move_id,
        captured=captured,
    )


def require_closure_eligible_running_facts(
    *,
    runtime: SQLiteRuntimeStore,
    events: SQLiteEventStore,
    relations: SQLiteRelationStore,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
) -> tuple[AgentRunFactValidationResult, bool]:
    facts, eligibility = _require_closure_eligible_running_facts(
        runtime=runtime,
        events=events,
        relations=relations,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
    )
    return facts, eligibility.child_provenance_invalid


def _require_closure_eligible_running_facts_for_terminalization_profile(
    *,
    profile: _AgentRunTerminalizationProfile,
    runtime: SQLiteRuntimeStore,
    events: SQLiteEventStore,
    relations: SQLiteRelationStore,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
) -> tuple[AgentRunFactValidationResult, AgentRunTerminalEligibility]:
    if profile.model_only_prepared is not None:
        facts, child_provenance_invalid = require_closure_eligible_running_facts(
            runtime=runtime,
            events=events,
            relations=relations,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
        )
        return facts, AgentRunTerminalEligibility(
            state="eligible",
            child_provenance_invalid=child_provenance_invalid,
        )
    return _require_closure_eligible_running_facts(
        runtime=runtime,
        events=events,
        relations=relations,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
    )


def _require_closure_eligible_running_facts(
    *,
    runtime: SQLiteRuntimeStore,
    events: SQLiteEventStore,
    relations: SQLiteRelationStore,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
) -> tuple[AgentRunFactValidationResult, AgentRunTerminalEligibility]:
    facts = validate_agent_run_running_prefix(
        runtime=runtime,
        events=events,
        relations=relations,
        job_id=lifecycle.job_id,
    )
    eligibility = classify_agent_run_terminal_eligibility(
        facts,
        identity=lifecycle_identity(
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
        ),
    )
    if eligibility.state == "structural_invalid":
        raise _StructuralAgentFactInvalid(LIFECYCLE_INVALID_REASON)
    if eligibility.state != "eligible":
        raise RuntimeError("agent run facts are unavailable for terminalization.")
    return facts, eligibility


def read_agent_run_facts(
    *,
    app_home: Path,
    job_id: str,
) -> AgentRunFactValidationResult:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        return validate_agent_run_facts(
            runtime=SQLiteRuntimeStore(connection),
            events=SQLiteEventStore(connection),
            relations=SQLiteRelationStore(connection),
            job_id=job_id,
        )


def require_relation_targets_unused(
    *,
    relations: SQLiteRelationStore,
    participants: Any,
) -> None:
    try:
        require_agent_run_relation_targets_unused(
            relations,
            participants=participants,
        )
    except AgentRunRelationTargetAlreadyUsed as exc:
        raise _StructuralAgentFactInvalid("agent run relation target is already used.") from exc


def invocation_result(
    *,
    app_home: Path | None,
    decision: Any,
    caller_plugin_id: str | None,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    state: str,
    reason: str,
    agent_run_invocation_id: str | None = None,
    lifecycle: AgentRunLifecycle | None = None,
    child_model_invocation_id: str | None = None,
    response_envelope: Any | None = None,
    trace_event: Event | None = None,
) -> AgentRunInvocationResult:
    initiator_kind = (
        AGENT_RUN_PLUGIN_INITIATOR_KIND
        if caller_plugin_id is not None
        else AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND
    )
    initiator_id = (
        caller_plugin_id if caller_plugin_id is not None else AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID
    )
    return AgentRunInvocationResult(
        app_home=app_home,
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=decision.origin,
        command_allowed=decision.allowed,
        command_reason=decision.reason,
        initiator_kind=initiator_kind,
        initiator_id=initiator_id,
        caller_plugin_id=caller_plugin_id,
        requested_agent_provider_id=agent_provider_id,
        requested_model_provider_id=model_provider_id,
        selected_model_id=model_id,
        invocation_state=state,
        invocation_reason=reason,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=None if lifecycle is None else lifecycle.job_id,
        run_id=None if lifecycle is None else lifecycle.run_id,
        move_id=None if lifecycle is None else lifecycle.move_id,
        child_model_invocation_id=child_model_invocation_id,
        response_envelope=response_envelope,
        trace_event_id=None if trace_event is None else trace_event.id,
        trace_event_sequence=None if trace_event is None else trace_event.sequence,
    )
