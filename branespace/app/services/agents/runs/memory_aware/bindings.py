from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from threading import RLock, get_ident
from typing import Any, NoReturn

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.services.agents.runs.memory_aware.outer_evidence import (
    _exact_activation,
    _require_current_outer_evidence,
    _require_exact_outer_mounted_runtime,
    _require_same_outer_evidence,
    _resolve_outer_evidence,
    _source_evidence,
)
from branespace.app.services.agents.runs.memory_aware.outer_evidence_values import (
    AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON,
    _AgentRunMemoryAwareOuterEvidence,
    _AgentRunMemoryAwareOuterPrebindingUnavailable,
    _required_identifier,
    _required_model_id,
    _snapshot_source_roots,
    _unavailable,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

__all__: tuple[str, ...] = ()
_OUTER_PREBINDING_GUARD = object()

_OUTER_INVOCATION_CUSTODY_GUARD = object()

_OUTER_EXECUTION_OWNER_GUARD = object()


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
        from branespace.app.services.agents.runs.memory_aware.execution import (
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
        from branespace.app.services.agents.runs.memory_aware.context import (
            AgentRunMemoryAwareProviderInvocationContext,
        )
        from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest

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
        from branespace.app.services.agents.runs.memory_aware.execution import (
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
