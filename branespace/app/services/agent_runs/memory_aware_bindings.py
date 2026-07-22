from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock, get_ident
from typing import Any, NoReturn

from branespace.app.runtime.plugin_runtime_artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.memory_operations.plans import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    PluginRuntimeOperationScope,
    ProviderContractSidecarResult,
    ProviderHandler,
    ProviderHandlerReference,
    runtime_admission_unavailable_reason,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AgentRunInitiator,
)
from branespace.kernel.domain.capability_contracts import (
    IDENTIFIER_PATTERN,
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

__all__: tuple[str, ...] = ()

AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON = (
    "Memory-aware agent run outer prebinding unavailable."
)

_MAXIMUM_IDENTIFIER_UTF8_BYTES = 255
_MAXIMUM_MODEL_ID_UTF8_BYTES = 255
_OUTER_PREBINDING_GUARD = object()
_OUTER_INVOCATION_CUSTODY_GUARD = object()
_OUTER_EXECUTION_OWNER_GUARD = object()
_MODEL_INFER_CONTRACT_IDENTITY = (
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_DIGEST,
)


class _AgentRunMemoryAwareOuterPrebindingUnavailable(RuntimeError):
    """Fixed host-only failure for unavailable outer-role evidence."""


class _AgentRunMemoryAwareOuterInvocationCustody:
    """One-use custody of the exact prebound agent handler and outer roles."""

    __slots__ = (
        "__authority_scope",
        "__binding",
        "__execution_owner",
        "__initiator",
        "__lock",
        "__owner",
        "__owner_thread_id",
        "__runtime_scope",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        owner: _AgentRunMemoryAwareOuterPrebinding,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        initiator: AgentRunInitiator,
        runtime_scope: PluginRuntimeOperationScope,
    ) -> None:
        if (
            _guard is not _OUTER_INVOCATION_CUSTODY_GUARD
            or type(owner) is not _AgentRunMemoryAwareOuterPrebinding
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(initiator) is not AgentRunInitiator
            or type(runtime_scope) is not PluginRuntimeOperationScope
        ):
            raise _unavailable()
        self.__authority_scope = authority_scope
        self.__binding = binding
        self.__execution_owner: object | None = None
        self.__initiator = initiator
        self.__lock = RLock()
        self.__owner = owner
        self.__owner_thread_id = get_ident()
        self.__runtime_scope = runtime_scope
        self.__state = "ready"

    def _bind_execution_owner(self, *, _guard: object, execution_owner: object) -> None:
        from branespace.app.services.agent_runs.memory_aware_execution import (
            _PreparedAgentRunMemoryAwareExecution,
        )

        with self.__lock:
            if (
                _guard is not _OUTER_EXECUTION_OWNER_GUARD
                or type(execution_owner) is not _PreparedAgentRunMemoryAwareExecution
                or self.__state != "ready"
                or self.__execution_owner is not None
                or get_ident() != self.__owner_thread_id
            ):
                self.__state = "revoked"
                self.__runtime_scope.revoke()
                self.__owner._release_outer_invocation_custody(self)
                raise _unavailable()
            self.__execution_owner = execution_owner

    def _invoke_agent_handler(
        self,
        *,
        _guard: object,
        execution_owner: object,
        request: object,
        context: object,
    ) -> Any:
        """Invoke the exact sealed agent handler once without exposing it."""
        from branespace.app.services.agent_runs.memory_aware_context import (
            AgentRunMemoryAwareProviderInvocationContext,
        )
        from branespace.kernel.domain.agent_runs import AgentRunRequest

        with self.__lock:
            if (
                self.__state != "ready"
                or _guard is not _OUTER_EXECUTION_OWNER_GUARD
                or execution_owner is not self.__execution_owner
                or get_ident() != self.__owner_thread_id
                or type(request) is not AgentRunRequest
                or type(context) is not AgentRunMemoryAwareProviderInvocationContext
            ):
                self.__state = "revoked"
                self.__owner._release_outer_invocation_custody(self)
                raise _unavailable()
            self.__state = "invoking"

        try:
            result = self.__owner._invoke_agent_handler_for_outer_invocation_custody(
                custody=self,
                binding=self.__binding,
                authority_scope=self.__authority_scope,
                initiator=self.__initiator,
                runtime_scope=self.__runtime_scope,
                request=request,
                context=context,
            )
        except BaseException:
            with self.__lock:
                if self.__state == "invoking":
                    self.__state = "invoked"
            raise

        try:
            self.__owner._revalidate_outer_invocation_custody(
                custody=self,
                binding=self.__binding,
                authority_scope=self.__authority_scope,
                initiator=self.__initiator,
                runtime_scope=self.__runtime_scope,
            )
        except BaseException:
            with self.__lock:
                self.__state = "revoked"
            self.__owner._release_outer_invocation_custody(self)
            raise

        with self.__lock:
            if self.__state != "invoking" or get_ident() != self.__owner_thread_id:
                self.__state = "revoked"
                self.__owner._release_outer_invocation_custody(self)
                raise _unavailable()
            self.__state = "invoked"
        return result

    def _run_while_runtime_active(
        self,
        *,
        _guard: object,
        execution_owner: object,
        work: Callable[[], Any],
    ) -> Any:
        from branespace.app.services.agent_runs.memory_aware_execution import (
            _AgentRunMemoryAwareExecutionUnavailable,
        )

        with self.__lock:
            if (
                _guard is not _OUTER_EXECUTION_OWNER_GUARD
                or execution_owner is not self.__execution_owner
                or self.__state not in {"ready", "invoked"}
                or get_ident() != self.__owner_thread_id
                or not callable(work)
            ):
                self.__state = "revoked"
                self.__runtime_scope.revoke()
                self.__owner._release_outer_invocation_custody(self)
                raise _unavailable()
            runtime_scope = self.__runtime_scope
        try:
            return runtime_scope._run_while_active(work)
        except _AgentRunMemoryAwareExecutionUnavailable:
            raise
        except _AgentRunMemoryAwareOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _revalidate_currentness(self) -> None:
        """Require this exact live custody and the same current outer roles."""
        with self.__lock:
            if (
                self.__state not in {"ready", "invoking", "invoked"}
                or get_ident() != self.__owner_thread_id
            ):
                self.__state = "revoked"
                self.__owner._release_outer_invocation_custody(self)
                raise _unavailable()
        self.__owner._revalidate_outer_invocation_custody(
            custody=self,
            binding=self.__binding,
            authority_scope=self.__authority_scope,
            initiator=self.__initiator,
            runtime_scope=self.__runtime_scope,
        )

    def _quiesce_for_postterminal_observe(
        self,
        *,
        _guard: object,
        execution_owner: object,
    ) -> None:
        """Close the handler/runtime fence while retaining sealed Observe evidence."""

        with self.__lock:
            valid = (
                _guard is _OUTER_EXECUTION_OWNER_GUARD
                and execution_owner is self.__execution_owner
                and self.__state in {"ready", "invoked"}
                and get_ident() == self.__owner_thread_id
            )
            self.__state = "observe_pending" if valid else "revoked"
            runtime_scope = self.__runtime_scope
        try:
            runtime_scope.revoke()
        except BaseException:
            with self.__lock:
                self.__state = "revoked"
            self.__owner._release_outer_invocation_custody(self)
            raise
        if not valid:
            self.__owner._release_outer_invocation_custody(self)
            raise _unavailable()

    def _release(self) -> None:
        with self.__lock:
            if self.__state == "released":
                return
            self.__state = "releasing"
            runtime_scope = self.__runtime_scope
        try:
            runtime_scope.revoke()
        except BaseException:
            with self.__lock:
                if self.__state == "releasing":
                    self.__state = "release_failed"
            self.__owner._release_outer_invocation_custody(self)
            raise
        with self.__lock:
            self.__state = "released"
        self.__owner._release_outer_invocation_custody(self)

    def _matches_exact_owner_evidence(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        initiator: AgentRunInitiator,
        runtime_scope: PluginRuntimeOperationScope,
    ) -> bool:
        with self.__lock:
            return (
                binding is self.__binding
                and authority_scope is self.__authority_scope
                and initiator is self.__initiator
                and runtime_scope is self.__runtime_scope
            )

    def __copy__(self) -> NoReturn:
        raise TypeError(AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory-aware agent run outer invocation custody>"


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareSourceEvidence:
    app_home: Path
    source_roots: tuple[Path, ...]
    records: tuple[SourcePluginRecord, ...] = field(repr=False, compare=False)
    catalog: DeclaredCapabilityContractCatalog = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareAgentRoleEvidence:
    provider: ActiveCapabilityProviderDescriptor = field(repr=False, compare=False)
    provider_snapshot: ActiveCapabilityProviderDescriptor
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    handler_callable: ProviderHandler = field(repr=False, compare=False)
    activation: ActivatedPluginManifestDigest = field(repr=False, compare=False)
    activation_snapshot: ActivatedPluginManifestDigest
    load_result: PluginRuntimeLoadResult = field(repr=False, compare=False)
    load_result_snapshot: PluginRuntimeLoadResult
    runtime_requirement: AgentRunMemoryAwareRuntimeRequirementDescriptor = field(
        repr=False,
        compare=False,
    )
    runtime_requirement_snapshot: AgentRunMemoryAwareRuntimeRequirementDescriptor


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareModelRoleEvidence:
    provider: ActiveCapabilityProviderDescriptor = field(repr=False, compare=False)
    provider_snapshot: ActiveCapabilityProviderDescriptor
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    handler_callable: ProviderHandler = field(repr=False, compare=False)
    activation: ActivatedPluginManifestDigest = field(repr=False, compare=False)
    activation_snapshot: ActivatedPluginManifestDigest
    load_result: PluginRuntimeLoadResult = field(repr=False, compare=False)
    load_result_snapshot: PluginRuntimeLoadResult
    authority: ModelInferenceProviderAuthorityDescriptor = field(repr=False, compare=False)
    authority_snapshot: ModelInferenceProviderAuthorityDescriptor
    contract_sidecar: ProviderContractSidecarResult = field(repr=False, compare=False)
    contract_sidecar_snapshot: ProviderContractSidecarResult
    model_id: str


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareOuterEvidence:
    app_home: Path
    source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False, compare=False)
    loading_result: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    agent: _AgentRunMemoryAwareAgentRoleEvidence = field(repr=False)
    model: _AgentRunMemoryAwareModelRoleEvidence = field(repr=False)


class _AgentRunMemoryAwareOuterPrebinding:
    """Revocable exact agent/model evidence before Memory participant binding."""

    __slots__ = ("__custody", "__evidence", "__lock", "__state")

    def __init__(
        self,
        *,
        _guard: object,
        evidence: _AgentRunMemoryAwareOuterEvidence,
    ) -> None:
        if (
            _guard is not _OUTER_PREBINDING_GUARD
            or type(evidence) is not _AgentRunMemoryAwareOuterEvidence
        ):
            raise _unavailable()
        self.__custody: _AgentRunMemoryAwareOuterInvocationCustody | None = None
        self.__evidence = evidence
        self.__lock = RLock()
        self.__state = "live"

    def _revalidate_currentness(self) -> None:
        """Require the same mounted generation and exact current source/runtime facts."""
        try:
            with self.__lock:
                evidence = self.__live_evidence()
                current = _resolve_outer_evidence(
                    app_home=evidence.app_home,
                    source_roots=evidence.source_roots,
                    mounted_runtime=evidence.mounted_runtime,
                    agent_provider_id=evidence.agent.provider_snapshot.provider_id,
                    model_provider_id=evidence.model.provider_snapshot.provider_id,
                    model_id=evidence.model.model_id,
                )
                _require_same_outer_evidence(current=current, expected=evidence)
        except _AgentRunMemoryAwareOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _caller_activation_for_exact_mounted_runtime(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
        app_home: Path,
        source_roots: tuple[Path, ...],
    ) -> ActivatedPluginManifestDigest:
        """Return the sealed agent activation for this exact mounted generation."""
        try:
            with self.__lock:
                evidence = self.__live_evidence()
                _require_exact_outer_mounted_runtime(
                    evidence=evidence,
                    mounted_runtime=mounted_runtime,
                    app_home=app_home,
                    source_roots=source_roots,
                )
                _require_current_outer_evidence(evidence)
                _require_exact_outer_mounted_runtime(
                    evidence=evidence,
                    mounted_runtime=mounted_runtime,
                    app_home=app_home,
                    source_roots=source_roots,
                )
                return evidence.agent.activation
        except _AgentRunMemoryAwareOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _revalidate_memory_plan_caller_activation(
        self,
        caller_activation: ActivatedPluginManifestDigest,
    ) -> None:
        """Require a Memory plan to retain this exact agent activation object."""
        try:
            with self.__lock:
                evidence = self.__live_evidence()
                _require_current_outer_evidence(evidence)
                if caller_activation is not evidence.agent.activation:
                    raise _unavailable()
        except _AgentRunMemoryAwareOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _revalidate_outer_binding_roles(
        self,
        binding: AgentRunMemoryAwareBinding,
    ) -> None:
        """Match only the agent/model portions of a later complete outer binding."""
        try:
            with self.__lock:
                evidence = self.__live_evidence()
                _require_current_outer_evidence(evidence)
                _require_binding_roles_match(binding=binding, evidence=evidence)
        except _AgentRunMemoryAwareOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _seal_complete_binding(
        self,
        *,
        recall_plan: PreparedMemoryRecallPlan,
        observe_plan: PreparedMemoryObservePlan,
    ) -> tuple[AgentRunMemoryAwareBinding, AgentRunMemoryAwareAuthorityScope]:
        """Seal final outer authority from exact retained roles and admitted plans."""

        try:
            with self.__lock:
                evidence = self.__live_evidence()
                if (
                    type(recall_plan) is not PreparedMemoryRecallPlan
                    or type(observe_plan) is not PreparedMemoryObservePlan
                ):
                    raise _unavailable()
                _require_current_outer_evidence(evidence)
                if (
                    recall_plan.caller_activation is not evidence.agent.activation
                    or observe_plan.caller_activation is not evidence.agent.activation
                ):
                    raise _unavailable()
                authority = evidence.model.authority
                model_scope = ModelInferenceAuthorityScope.from_parts(
                    provider_id=evidence.model.provider_snapshot.provider_id,
                    provider_plugin_id=(evidence.model.provider_snapshot.provider_plugin_id),
                    provider_class=authority.provider_class,
                    model_id=evidence.model.model_id,
                    data_egress_class=authority.data_egress_class,
                    connection_type_id=authority.connection_type_id,
                )
                binding = AgentRunMemoryAwareBinding.from_parts(
                    agent_provider_id=evidence.agent.provider_snapshot.provider_id,
                    agent_provider_plugin_id=(evidence.agent.provider_snapshot.provider_plugin_id),
                    agent_activated_manifest_digest=(
                        evidence.agent.activation_snapshot.manifest_digest
                    ),
                    agent_runtime_artifact_revision=(
                        evidence.agent.activation_snapshot.runtime_artifact_revision
                    ),
                    model_provider_id=evidence.model.provider_snapshot.provider_id,
                    model_provider_plugin_id=(evidence.model.provider_snapshot.provider_plugin_id),
                    model_activated_manifest_digest=(
                        evidence.model.activation_snapshot.manifest_digest
                    ),
                    model_runtime_artifact_revision=(
                        evidence.model.activation_snapshot.runtime_artifact_revision
                    ),
                    model_provider_class=authority.provider_class,
                    model_data_egress_class=authority.data_egress_class,
                    model_connection_type_id=authority.connection_type_id,
                    selected_model_id=evidence.model.model_id,
                    model_authority_scope_digest=model_scope.digest,
                    memory_recall_bindings=tuple(
                        participant.binding for participant in recall_plan.participants
                    ),
                    memory_observe_bindings=tuple(
                        participant.binding for participant in observe_plan.participants
                    ),
                    runtime_requirement_digest=(evidence.agent.runtime_requirement_snapshot.digest),
                )
                authority_scope = AgentRunMemoryAwareAuthorityScope.from_parts(
                    agent_provider_id=evidence.agent.provider_snapshot.provider_id,
                    agent_provider_plugin_id=(evidence.agent.provider_snapshot.provider_plugin_id),
                    model_authority_scope=model_scope,
                    binding=binding,
                )
                _require_current_outer_evidence(evidence)
                _require_binding_roles_match(binding=binding, evidence=evidence)
                return binding, authority_scope
        except _AgentRunMemoryAwareOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _claim_outer_invocation_custody(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        initiator: AgentRunInitiator,
    ) -> _AgentRunMemoryAwareOuterInvocationCustody:
        """Transfer this exact prebinding into one live invocation custody."""
        runtime_scope: PluginRuntimeOperationScope | None = None
        try:
            with self.__lock:
                if (
                    self.__state != "live"
                    or self.__custody is not None
                    or type(binding) is not AgentRunMemoryAwareBinding
                    or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
                    or type(initiator) is not AgentRunInitiator
                ):
                    raise _unavailable()
                evidence = self.__live_evidence()
                current = _resolve_outer_evidence(
                    app_home=evidence.app_home,
                    source_roots=evidence.source_roots,
                    mounted_runtime=evidence.mounted_runtime,
                    agent_provider_id=evidence.agent.provider_snapshot.provider_id,
                    model_provider_id=evidence.model.provider_snapshot.provider_id,
                    model_id=evidence.model.model_id,
                )
                _require_same_outer_evidence(current=current, expected=evidence)
                _require_binding_roles_match(binding=binding, evidence=evidence)
                _require_current_initiator(evidence=evidence, initiator=initiator)
                validate_agent_run_memory_aware_authority_scope_matches_binding(
                    authority_scope,
                    binding,
                )
                runtime_scope = evidence.mounted_runtime.open_operation_scope()
                runtime_scope.ensure_active()
                custody = _AgentRunMemoryAwareOuterInvocationCustody(
                    _guard=_OUTER_INVOCATION_CUSTODY_GUARD,
                    owner=self,
                    binding=binding,
                    authority_scope=authority_scope,
                    initiator=initiator,
                    runtime_scope=runtime_scope,
                )
                self.__custody = custody
                self.__state = "claimed"
                return custody
        except _AgentRunMemoryAwareOuterPrebindingUnavailable:
            if runtime_scope is not None:
                runtime_scope.revoke()
            self._revoke()
            raise
        except Exception:
            if runtime_scope is not None:
                runtime_scope.revoke()
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            if runtime_scope is not None:
                runtime_scope.revoke()
            self._revoke()
            raise

    def _invoke_agent_handler_for_outer_invocation_custody(
        self,
        *,
        custody: _AgentRunMemoryAwareOuterInvocationCustody,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        initiator: AgentRunInitiator,
        runtime_scope: PluginRuntimeOperationScope,
        request: object,
        context: object,
    ) -> Any:
        """Invoke the sealed handler inside the exact live runtime fence."""
        with self.__lock:
            evidence = self.__require_exact_invocation_custody(
                custody=custody,
                binding=binding,
                authority_scope=authority_scope,
                initiator=initiator,
                runtime_scope=runtime_scope,
            )
            _require_current_outer_evidence(evidence)
            _require_binding_roles_match(binding=binding, evidence=evidence)
            _require_current_initiator(evidence=evidence, initiator=initiator)
            handler = evidence.agent.handler_callable
        return runtime_scope._run_while_active(lambda: handler(request, context))

    def _revalidate_outer_invocation_custody(
        self,
        *,
        custody: _AgentRunMemoryAwareOuterInvocationCustody,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        initiator: AgentRunInitiator,
        runtime_scope: PluginRuntimeOperationScope,
    ) -> None:
        """Revalidate one exact live invocation without exposing role evidence."""
        try:
            with self.__lock:
                evidence = self.__require_exact_invocation_custody(
                    custody=custody,
                    binding=binding,
                    authority_scope=authority_scope,
                    initiator=initiator,
                    runtime_scope=runtime_scope,
                )
                runtime_scope.ensure_active()
                current = _resolve_outer_evidence(
                    app_home=evidence.app_home,
                    source_roots=evidence.source_roots,
                    mounted_runtime=evidence.mounted_runtime,
                    agent_provider_id=evidence.agent.provider_snapshot.provider_id,
                    model_provider_id=evidence.model.provider_snapshot.provider_id,
                    model_id=evidence.model.model_id,
                )
                _require_same_outer_evidence(current=current, expected=evidence)
                _require_binding_roles_match(binding=binding, evidence=evidence)
                _require_current_initiator(evidence=evidence, initiator=initiator)
                runtime_scope.ensure_active()
        except _AgentRunMemoryAwareOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _release_outer_invocation_custody(
        self,
        custody: _AgentRunMemoryAwareOuterInvocationCustody,
    ) -> None:
        with self.__lock:
            if custody is self.__custody:
                self.__state = "revoked"

    def __require_exact_invocation_custody(
        self,
        *,
        custody: _AgentRunMemoryAwareOuterInvocationCustody,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        initiator: AgentRunInitiator,
        runtime_scope: PluginRuntimeOperationScope,
    ) -> _AgentRunMemoryAwareOuterEvidence:
        if (
            self.__state != "claimed"
            or type(custody) is not _AgentRunMemoryAwareOuterInvocationCustody
            or custody is not self.__custody
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(initiator) is not AgentRunInitiator
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or not custody._matches_exact_owner_evidence(
                binding=binding,
                authority_scope=authority_scope,
                initiator=initiator,
                runtime_scope=runtime_scope,
            )
        ):
            raise _unavailable()
        validate_agent_run_memory_aware_authority_scope_matches_binding(
            authority_scope,
            binding,
        )
        return self.__live_evidence()

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            custody = self.__custody
        if custody is not None:
            custody._release()

    def __live_evidence(self) -> _AgentRunMemoryAwareOuterEvidence:
        if self.__state not in {"live", "claimed"}:
            raise _unavailable()
        return self.__evidence

    def __copy__(self) -> NoReturn:
        raise TypeError(AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory-aware agent run outer prebinding>"


def _prepare_agent_run_memory_aware_outer_prebinding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
) -> _AgentRunMemoryAwareOuterPrebinding:
    """Seal exact outer roles without resolving or invoking any Memory provider."""
    try:
        app_home = resolve_home(home)
        source_roots = _snapshot_source_roots(plugin_source_roots)
        evidence = _resolve_outer_evidence(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            agent_provider_id=_required_identifier("agent_provider_id", agent_provider_id),
            model_provider_id=_required_identifier("model_provider_id", model_provider_id),
            model_id=_required_model_id(model_id),
        )
        return _AgentRunMemoryAwareOuterPrebinding(
            _guard=_OUTER_PREBINDING_GUARD,
            evidence=evidence,
        )
    except _AgentRunMemoryAwareOuterPrebindingUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _resolve_outer_evidence(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
) -> _AgentRunMemoryAwareOuterEvidence:
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise _unavailable()
    loading_result = mounted_runtime.loading_result_for_host(
        app_home=app_home,
        source_roots=source_roots,
    )
    if (
        type(loading_result) is not PluginRuntimeLoadingResult
        or loading_result is not mounted_runtime.loading_result
    ):
        raise _unavailable()
    if runtime_admission_unavailable_reason(loading_result, caller_plugin_id=None) is not None:
        raise _unavailable()
    registry = loading_result.active_capabilities
    if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
        raise _unavailable()

    agent_provider = _exact_provider(
        runtime=loading_result,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        provider_id=agent_provider_id,
    )
    model_provider = _exact_provider(
        runtime=loading_result,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=model_provider_id,
    )
    if agent_provider.provider_plugin_id == model_provider.provider_plugin_id:
        raise _unavailable()

    source = _source_evidence(
        app_home=app_home,
        source_roots=source_roots,
        selected_plugin_ids=(
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            agent_provider.provider_plugin_id,
            model_provider.provider_plugin_id,
        ),
    )
    _require_exact_model_contract_package(source.catalog)

    agent = _resolve_agent_role(
        runtime=loading_result,
        source=source,
        provider_id=agent_provider_id,
    )
    model = _resolve_model_role(
        runtime=loading_result,
        source=source,
        provider_id=model_provider_id,
        model_id=model_id,
    )
    return _AgentRunMemoryAwareOuterEvidence(
        app_home=app_home,
        source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        loading_result=loading_result,
        agent=agent,
        model=model,
    )


def _resolve_agent_role(
    *,
    runtime: PluginRuntimeLoadingResult,
    source: _AgentRunMemoryAwareSourceEvidence,
    provider_id: str,
) -> _AgentRunMemoryAwareAgentRoleEvidence:
    provider = _exact_provider(
        runtime=runtime,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        provider_id=provider_id,
    )
    plugin_id = provider.provider_plugin_id
    if runtime_admission_unavailable_reason(runtime, caller_plugin_id=plugin_id) is not None:
        raise _unavailable()
    if runtime.active_capabilities.required_by_plugin(plugin_id) != (MODEL_INFER_CAPABILITY_NAME,):
        raise _unavailable()

    activation = _exact_activation(runtime, plugin_id=plugin_id, require_artifact=True)
    record = _require_source_activation(source=source, activation=activation)
    if record.manifest.capabilities.requires != (MODEL_INFER_CAPABILITY_NAME,):
        raise _unavailable()
    _require_exact_model_contract_reference(
        catalog=source.catalog,
        declaring_plugin_id=plugin_id,
        direction=CapabilityContractReferenceDirection.REQUIRES,
    )

    handler = _exact_handler(runtime=runtime, provider=provider)
    if not handler.accepts_context:
        raise _unavailable()
    requirement = _exact_memory_aware_requirement(runtime=runtime, provider=provider)
    if any(
        getattr(candidate, "provider_id", None) == provider.provider_id
        for candidate in runtime.agent_run_model_requirements
    ):
        raise _unavailable()
    load_result = _exact_loaded_result(runtime=runtime, provider=provider)
    return _AgentRunMemoryAwareAgentRoleEvidence(
        provider=provider,
        provider_snapshot=_snapshot_provider(provider),
        handler=handler,
        handler_callable=handler.handler,
        activation=activation,
        activation_snapshot=_snapshot_activation(activation),
        load_result=load_result,
        load_result_snapshot=_snapshot_load_result(load_result),
        runtime_requirement=requirement,
        runtime_requirement_snapshot=_snapshot_memory_aware_requirement(requirement),
    )


def _resolve_model_role(
    *,
    runtime: PluginRuntimeLoadingResult,
    source: _AgentRunMemoryAwareSourceEvidence,
    provider_id: str,
    model_id: str,
) -> _AgentRunMemoryAwareModelRoleEvidence:
    provider = _exact_provider(
        runtime=runtime,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=provider_id,
    )
    plugin_id = provider.provider_plugin_id
    if runtime_admission_unavailable_reason(runtime, caller_plugin_id=plugin_id) is not None:
        raise _unavailable()
    handler = _exact_handler(runtime=runtime, provider=provider)
    activation = _exact_activation(runtime, plugin_id=plugin_id, require_artifact=True)
    _require_source_activation(source=source, activation=activation)
    sidecar = _exact_model_contract_sidecar(
        runtime=runtime,
        provider=provider,
        activation=activation,
    )
    _require_exact_model_contract_reference(
        catalog=source.catalog,
        declaring_plugin_id=plugin_id,
        direction=CapabilityContractReferenceDirection.PROVIDES,
    )
    load_result = _exact_loaded_result(runtime=runtime, provider=provider, sidecar=sidecar)
    authority = _exact_model_authority(runtime=runtime, provider=provider)
    if authority.connection_type_id is not None:
        _required_identifier("model connection_type_id", authority.connection_type_id)
    if (
        authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
        or any(
            getattr(requirement, "provider_id", None) == provider.provider_id
            for requirement in runtime.model_inference_downstream_requirements
        )
    ):
        raise _unavailable()
    ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=model_id,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    return _AgentRunMemoryAwareModelRoleEvidence(
        provider=provider,
        provider_snapshot=_snapshot_provider(provider),
        handler=handler,
        handler_callable=handler.handler,
        activation=activation,
        activation_snapshot=_snapshot_activation(activation),
        load_result=load_result,
        load_result_snapshot=_snapshot_load_result(load_result),
        authority=authority,
        authority_snapshot=_snapshot_model_authority(authority),
        contract_sidecar=sidecar,
        contract_sidecar_snapshot=_snapshot_sidecar(sidecar),
        model_id=model_id,
    )


def _require_current_outer_evidence(evidence: _AgentRunMemoryAwareOuterEvidence) -> None:
    current = _resolve_outer_evidence(
        app_home=evidence.app_home,
        source_roots=evidence.source_roots,
        mounted_runtime=evidence.mounted_runtime,
        agent_provider_id=evidence.agent.provider_snapshot.provider_id,
        model_provider_id=evidence.model.provider_snapshot.provider_id,
        model_id=evidence.model.model_id,
    )
    _require_same_outer_evidence(current=current, expected=evidence)


def _require_current_initiator(
    *,
    evidence: _AgentRunMemoryAwareOuterEvidence,
    initiator: AgentRunInitiator,
) -> None:
    if type(initiator) is not AgentRunInitiator:
        raise _unavailable()
    caller_plugin_id = initiator.caller_plugin_id
    if caller_plugin_id is None:
        return
    runtime = evidence.loading_result
    if runtime_admission_unavailable_reason(runtime, caller_plugin_id=caller_plugin_id) is not None:
        raise _unavailable()
    registry = runtime.active_capabilities
    if (
        type(registry) is not ActiveCapabilityRegistry
        or not registry.sealed
        or not registry.has_plugin(caller_plugin_id)
        or not registry.plugin_requires(caller_plugin_id, AGENT_RUN_CAPABILITY_NAME)
    ):
        raise _unavailable()
    activation = _exact_activation(
        runtime,
        plugin_id=caller_plugin_id,
        require_artifact=False,
    )
    source = _source_evidence(
        app_home=evidence.app_home,
        source_roots=evidence.source_roots,
        selected_plugin_ids=(caller_plugin_id,),
    )
    matches = tuple(record for record in source.records if record.manifest.id == caller_plugin_id)
    if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
        raise _unavailable()
    record = matches[0]
    if (
        manifest_contract_digest(record.manifest) != activation.manifest_digest
        or AGENT_RUN_CAPABILITY_NAME not in record.manifest.capabilities.requires
    ):
        raise _unavailable()
    artifact_revision = activation.runtime_artifact_revision
    if artifact_revision is None:
        if record.manifest.runtime_artifacts:
            raise _unavailable()
        return
    if not record.manifest.runtime_artifacts:
        raise _unavailable()
    stage = verify_plugin_runtime_artifact_stage(
        app_home=evidence.app_home,
        plugin_id=caller_plugin_id,
        runtime_artifact_revision=artifact_revision,
    )
    if tuple(artifact.path for artifact in stage.artifacts) != record.manifest.runtime_artifacts:
        raise _unavailable()


def _require_exact_outer_mounted_runtime(
    *,
    evidence: _AgentRunMemoryAwareOuterEvidence,
    mounted_runtime: MountedPluginRuntime,
    app_home: Path,
    source_roots: tuple[Path, ...],
) -> None:
    if type(source_roots) is not tuple:
        raise _unavailable()
    canonical_home = resolve_home(app_home)
    canonical_source_roots = _canonical_source_roots(source_roots)
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or mounted_runtime is not evidence.mounted_runtime
        or canonical_home != evidence.app_home
        or canonical_source_roots != evidence.source_roots
    ):
        raise _unavailable()
    loading_result = mounted_runtime.loading_result_for_host(
        app_home=canonical_home,
        source_roots=canonical_source_roots,
    )
    if (
        loading_result is not evidence.loading_result
        or mounted_runtime.loading_result is not evidence.loading_result
    ):
        raise _unavailable()


def _require_same_outer_evidence(
    *,
    current: _AgentRunMemoryAwareOuterEvidence,
    expected: _AgentRunMemoryAwareOuterEvidence,
) -> None:
    if (
        current.mounted_runtime is not expected.mounted_runtime
        or current.loading_result is not expected.loading_result
        or current.app_home != expected.app_home
        or current.source_roots != expected.source_roots
    ):
        raise _unavailable()
    _require_same_agent_role(current=current.agent, expected=expected.agent)
    _require_same_model_role(current=current.model, expected=expected.model)


def _require_same_agent_role(
    *,
    current: _AgentRunMemoryAwareAgentRoleEvidence,
    expected: _AgentRunMemoryAwareAgentRoleEvidence,
) -> None:
    if (
        current.provider is not expected.provider
        or current.provider_snapshot != expected.provider_snapshot
        or current.handler is not expected.handler
        or current.handler_callable is not expected.handler_callable
        or current.activation is not expected.activation
        or current.activation_snapshot != expected.activation_snapshot
        or current.load_result is not expected.load_result
        or current.load_result_snapshot != expected.load_result_snapshot
        or current.runtime_requirement is not expected.runtime_requirement
        or current.runtime_requirement_snapshot != expected.runtime_requirement_snapshot
    ):
        raise _unavailable()


def _require_same_model_role(
    *,
    current: _AgentRunMemoryAwareModelRoleEvidence,
    expected: _AgentRunMemoryAwareModelRoleEvidence,
) -> None:
    if (
        current.provider is not expected.provider
        or current.provider_snapshot != expected.provider_snapshot
        or current.handler is not expected.handler
        or current.handler_callable is not expected.handler_callable
        or current.activation is not expected.activation
        or current.activation_snapshot != expected.activation_snapshot
        or current.load_result is not expected.load_result
        or current.load_result_snapshot != expected.load_result_snapshot
        or current.authority is not expected.authority
        or current.authority_snapshot != expected.authority_snapshot
        or current.contract_sidecar is not expected.contract_sidecar
        or current.contract_sidecar_snapshot != expected.contract_sidecar_snapshot
        or current.model_id != expected.model_id
    ):
        raise _unavailable()


def _require_binding_roles_match(
    *,
    binding: AgentRunMemoryAwareBinding,
    evidence: _AgentRunMemoryAwareOuterEvidence,
) -> None:
    if type(binding) is not AgentRunMemoryAwareBinding:
        raise _unavailable()
    agent = evidence.agent
    model = evidence.model
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=model.provider_snapshot.provider_id,
        provider_plugin_id=model.provider_snapshot.provider_plugin_id,
        provider_class=model.authority_snapshot.provider_class,
        model_id=model.model_id,
        data_egress_class=model.authority_snapshot.data_egress_class,
        connection_type_id=model.authority_snapshot.connection_type_id,
    )
    payload = binding.payload
    expected_agent = {
        "role": "agent.run.agent_provider",
        "provider_id": agent.provider_snapshot.provider_id,
        "provider_plugin_id": agent.provider_snapshot.provider_plugin_id,
        "capability_name": AGENT_RUN_CAPABILITY_NAME,
        "risk_class": RiskClass.HIGH.value,
        "activated_manifest_digest": agent.activation_snapshot.manifest_digest,
        "runtime_artifact_revision": agent.activation_snapshot.runtime_artifact_revision,
    }
    expected_model = {
        "role": "agent.run.model_provider",
        "provider_id": model.provider_snapshot.provider_id,
        "provider_plugin_id": model.provider_snapshot.provider_plugin_id,
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "risk_class": RiskClass.HIGH.value,
        "activated_manifest_digest": model.activation_snapshot.manifest_digest,
        "runtime_artifact_revision": model.activation_snapshot.runtime_artifact_revision,
        "provider_class": model.authority_snapshot.provider_class,
        "data_egress_class": model.authority_snapshot.data_egress_class,
        "connection_type_id": model.authority_snapshot.connection_type_id,
    }
    if (
        dict(payload["agent_provider"]) != expected_agent
        or dict(payload["model_provider"]) != expected_model
        or payload["execution_profile"] != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        or payload["selected_model_id"] != model.model_id
        or payload["model_authority_scope_digest"] != model_scope.digest
        or payload["runtime_requirement_digest"] != agent.runtime_requirement_snapshot.digest
    ):
        raise _unavailable()


def _exact_provider(
    *,
    runtime: PluginRuntimeLoadingResult,
    capability_name: str,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor:
    matches = tuple(
        candidate
        for candidate in runtime.active_capabilities.descriptors_for(capability_name)
        if getattr(candidate, "provider_id", None) == provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActiveCapabilityProviderDescriptor:
        raise _unavailable()
    provider = matches[0]
    exact = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=capability_name,
        risk_class=RiskClass.HIGH,
    )
    if provider != exact:
        raise _unavailable()
    return provider


def _exact_handler(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
) -> ProviderHandlerReference:
    matches = tuple(
        candidate
        for candidate in runtime.provider_handlers
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderHandlerReference:
        raise _unavailable()
    handler = matches[0]
    exact = ProviderHandlerReference(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        handler=handler.handler,
    )
    if handler != exact or handler.handler is not exact.handler:
        raise _unavailable()
    return handler


def _exact_activation(
    runtime: PluginRuntimeLoadingResult,
    *,
    plugin_id: str,
    require_artifact: bool,
) -> ActivatedPluginManifestDigest:
    matches = tuple(
        candidate
        for candidate in runtime.activated_manifest_digests
        if getattr(candidate, "plugin_id", None) == plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActivatedPluginManifestDigest:
        raise _unavailable()
    activation = matches[0]
    exact = _snapshot_activation(activation)
    if activation != exact or (require_artifact and exact.runtime_artifact_revision is None):
        raise _unavailable()
    return activation


def _exact_loaded_result(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
    sidecar: ProviderContractSidecarResult | None = None,
) -> PluginRuntimeLoadResult:
    matches = tuple(
        result
        for result in runtime.plugin_results
        if getattr(result, "plugin_id", None) == provider.provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not PluginRuntimeLoadResult:
        raise _unavailable()
    result = matches[0]
    if (
        result.state is not PluginRuntimeLoadState.LOADED
        or type(result.provider_ids) is not tuple
        or type(result.provider_handler_ids) is not tuple
        or type(result.provider_contract_sidecars) is not tuple
        or result.provider_ids.count(provider.provider_id) != 1
        or result.provider_handler_ids.count(provider.provider_id) != 1
        or (sidecar is not None and result.provider_contract_sidecars.count(sidecar) != 1)
    ):
        raise _unavailable()
    _snapshot_load_result(result)
    return result


def _exact_memory_aware_requirement(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
) -> AgentRunMemoryAwareRuntimeRequirementDescriptor:
    matches = tuple(
        candidate
        for candidate in runtime.agent_run_memory_aware_requirements
        if getattr(candidate, "provider_id", None) == provider.provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not AgentRunMemoryAwareRuntimeRequirementDescriptor:
        raise _unavailable()
    requirement = matches[0]
    exact = _snapshot_memory_aware_requirement(requirement)
    if (
        requirement != exact
        or requirement.payload != exact.payload
        or requirement.digest != exact.digest
        or requirement.provider_plugin_id != provider.provider_plugin_id
    ):
        raise _unavailable()
    return requirement


def _exact_model_authority(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
) -> ModelInferenceProviderAuthorityDescriptor:
    matches = tuple(
        candidate
        for candidate in runtime.model_inference_authorities
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
        )
        == (provider.provider_id, provider.provider_plugin_id)
    )
    if len(matches) != 1 or type(matches[0]) is not ModelInferenceProviderAuthorityDescriptor:
        raise _unavailable()
    authority = matches[0]
    exact = _snapshot_model_authority(authority)
    if authority != exact:
        raise _unavailable()
    return authority


def _exact_model_contract_sidecar(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
    activation: ActivatedPluginManifestDigest,
) -> ProviderContractSidecarResult:
    matches = tuple(
        candidate
        for candidate in runtime.provider_contract_sidecars
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
            getattr(candidate, "steward_plugin_id", None),
            getattr(candidate, "contract_id", None),
            getattr(candidate, "contract_digest", None),
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            MODEL_INFER_CONTRACT_ID,
            MODEL_INFER_CONTRACT_DIGEST,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderContractSidecarResult:
        raise _unavailable()
    sidecar = matches[0]
    exact = ProviderContractSidecarResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        activated_manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision or "",
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_CONTRACT_ID,
        contract_digest=MODEL_INFER_CONTRACT_DIGEST,
    )
    if sidecar != exact:
        raise _unavailable()
    return sidecar


def _source_evidence(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    selected_plugin_ids: tuple[str, ...],
) -> _AgentRunMemoryAwareSourceEvidence:
    discovery = discover_source_plugins(source_roots)
    if discovery.errors or discovery.conflicts:
        raise _unavailable()
    records_by_id: dict[str, SourcePluginRecord] = {}
    for plugin_id in dict.fromkeys(selected_plugin_ids):
        matches = tuple(record for record in discovery.records if record.manifest.id == plugin_id)
        if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
            raise _unavailable()
        records_by_id[plugin_id] = matches[0]
    records = tuple(records_by_id.values())
    catalog = DeclaredCapabilityContractCatalog.from_source_records(records)
    return _AgentRunMemoryAwareSourceEvidence(
        app_home=app_home,
        source_roots=source_roots,
        records=records,
        catalog=catalog,
    )


def _require_source_activation(
    *,
    source: _AgentRunMemoryAwareSourceEvidence,
    activation: ActivatedPluginManifestDigest,
) -> SourcePluginRecord:
    matches = tuple(
        record for record in source.records if record.manifest.id == activation.plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
        raise _unavailable()
    record = matches[0]
    if manifest_contract_digest(record.manifest) != activation.manifest_digest:
        raise _unavailable()
    artifact_revision = activation.runtime_artifact_revision
    if artifact_revision is None or not record.manifest.runtime_artifacts:
        raise _unavailable()
    stage = verify_plugin_runtime_artifact_stage(
        app_home=source.app_home,
        plugin_id=activation.plugin_id,
        runtime_artifact_revision=artifact_revision,
    )
    if tuple(artifact.path for artifact in stage.artifacts) != record.manifest.runtime_artifacts:
        raise _unavailable()
    return record


def _require_exact_model_contract_package(
    catalog: DeclaredCapabilityContractCatalog,
) -> DeclaredCapabilityContractPackage:
    matches = tuple(
        package
        for package in catalog.packages()
        if (
            package.declared_steward_plugin_id,
            package.contract_id,
            package.contract_digest,
            package.capability_name,
        )
        == (*_MODEL_INFER_CONTRACT_IDENTITY, MODEL_INFER_CAPABILITY_NAME)
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractPackage:
        raise _unavailable()
    return matches[0]


def _require_exact_model_contract_reference(
    *,
    catalog: DeclaredCapabilityContractCatalog,
    declaring_plugin_id: str,
    direction: CapabilityContractReferenceDirection,
) -> DeclaredCapabilityContractReference:
    matches = tuple(
        reference
        for reference in catalog.references()
        if (
            reference.declaring_plugin_id,
            reference.direction,
            reference.capability_name,
            reference.declared_steward_plugin_id,
            reference.contract_id,
            reference.declared_contract_digest,
        )
        == (
            declaring_plugin_id,
            direction,
            MODEL_INFER_CAPABILITY_NAME,
            *_MODEL_INFER_CONTRACT_IDENTITY,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractReference:
        raise _unavailable()
    reference = matches[0]
    if (
        not reference.reference_resolved
        or reference.failure_codes != ()
        or reference.available_contract_digest != MODEL_INFER_CONTRACT_DIGEST
    ):
        raise _unavailable()
    return reference


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise _unavailable()
    roots = _canonical_source_roots(source_roots)
    if not roots or len(roots) != len(set(roots)) or any(not root.is_dir() for root in roots):
        raise _unavailable()
    return roots


def _canonical_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise _unavailable()
    return tuple(Path(root).expanduser().resolve() for root in source_roots)


def _snapshot_provider(
    provider: ActiveCapabilityProviderDescriptor,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )


def _snapshot_activation(
    activation: ActivatedPluginManifestDigest,
) -> ActivatedPluginManifestDigest:
    return ActivatedPluginManifestDigest(
        plugin_id=activation.plugin_id,
        manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )


def _snapshot_load_result(result: PluginRuntimeLoadResult) -> PluginRuntimeLoadResult:
    return PluginRuntimeLoadResult(
        plugin_id=result.plugin_id,
        state=result.state,
        detail=result.detail,
        provider_ids=tuple(result.provider_ids),
        provider_handler_ids=tuple(result.provider_handler_ids),
        provider_contract_sidecars=tuple(result.provider_contract_sidecars),
    )


def _snapshot_memory_aware_requirement(
    requirement: AgentRunMemoryAwareRuntimeRequirementDescriptor,
) -> AgentRunMemoryAwareRuntimeRequirementDescriptor:
    return AgentRunMemoryAwareRuntimeRequirementDescriptor.from_payload(requirement.payload)


def _snapshot_model_authority(
    authority: ModelInferenceProviderAuthorityDescriptor,
) -> ModelInferenceProviderAuthorityDescriptor:
    return ModelInferenceProviderAuthorityDescriptor(
        provider_id=authority.provider_id,
        provider_plugin_id=authority.provider_plugin_id,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )


def _snapshot_sidecar(sidecar: ProviderContractSidecarResult) -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=sidecar.provider_id,
        provider_plugin_id=sidecar.provider_plugin_id,
        capability_name=sidecar.capability_name,
        activated_manifest_digest=sidecar.activated_manifest_digest,
        runtime_artifact_revision=sidecar.runtime_artifact_revision,
        steward_plugin_id=sidecar.steward_plugin_id,
        contract_id=sidecar.contract_id,
        contract_digest=sidecar.contract_digest,
    )


def _required_text(field_name: str, value: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise _unavailable()
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise _unavailable()
    return value


def _required_identifier(field_name: str, value: str) -> str:
    if type(value) is not str or IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise _unavailable()
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise _unavailable() from None
    if len(encoded) > _MAXIMUM_IDENTIFIER_UTF8_BYTES:
        raise _unavailable()
    return value


def _required_model_id(value: str) -> str:
    value = _required_text("model_id", value)
    if len(value.encode("utf-8")) > _MAXIMUM_MODEL_ID_UTF8_BYTES:
        raise _unavailable()
    return value


def _unavailable() -> _AgentRunMemoryAwareOuterPrebindingUnavailable:
    return _AgentRunMemoryAwareOuterPrebindingUnavailable(
        AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON
    )
