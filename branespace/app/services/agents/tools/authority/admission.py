"""Exact durable-authority joins for the dedicated Run tool path.

The outer Run owns worker lifetime, source/artifact trust, options, connection
and capability-specific scope preparation. Its required currentness callback
rechecks those boundaries; neither this service nor a plugin can invent a leaf
scope. This service adds registration/package/policy joins and explicit grants.
It cannot dispatch, approve, grant, or expose a provider to an Agent worker.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import get_ident
from types import FunctionType
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    RunStorage,
    RunStoragePhase,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    FunctionToolExecutionFacts,
    FunctionToolGrantFacts,
    require_function_tool_execution_facts,
)
from branespace.app.services.agents.tools.authority.grants import (
    model_release_grant_selectors,
    original_grant_validators,
    require_grant_scope_pairs,
    require_grant_set,
    scope_grant_requirements,
)
from branespace.app.services.agents.tools.authority.leaf import typed_read_leaf_scope
from branespace.app.services.agents.tools.preparation.agent import (
    require_function_tool_model_consumer,
)
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_model_tool_contract_compatibility,
    resolve_typed_tool_projection,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    AgentRunSequentialWorkerHandlerDeclaration,
)
from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.governance.connections.catalog.bindings import (
    PreparedRemoteFunctionTool,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AgentRunSequentialRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.run_admission import (
    ToolLeafConsumerRequirement,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FunctionToolContextEgressAuthorityScope,
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_identifier,
)
from branespace.kernel.ports.extensions.runtime import read_job_and_run
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest


class FunctionToolAdmissionError(RuntimeError):
    """Fixed, content-free evidence of no admission; never evidence of no effect."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolLeafScope:
    """Snapshot of the exact Accepted, pre-Run derived leaf scope.

    Construction validates bytes only. The mandatory outer currentness check
    must establish exact typed scope eligibility and derivation. There is no
    argument-dependent derivation or plugin resolver. Ordinary typed reads use
    the closed ADR-159 read scope; dedicated capability scopes stay separate.
    """

    schema_id: str
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        require_identifier(self.schema_id, versioned=True)
        value = bounded_json_value(self.payload, maximum_bytes=65_536)
        if not isinstance(value, Mapping):
            raise FunctionToolAdmissionError("tool_leaf_scope_invalid")
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return scoped_authority_scope_digest(self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolRuntimeEvidence:
    runtime: PluginRuntimeLoadingResult
    activated_manifests: tuple[ActivatedPluginManifest, ...]


class FunctionToolRunAdmission:
    """Run-affine conjunctive gate; ordinary invocation admission is unchanged.

    ``read_initial_boundary`` owns the initial disclosure's coherent observation
    after resource preparation; constructors confer no current authority.
    ``read_current_boundary`` is a host composition closure, never a contributed
    callable. It must prove the live worker/outer binding, exact options and
    source/artifact trust, and each supplied existing leaf scope before returning
    current runtime and source evidence for the requested binding-digest tuple
    (empty for model-only checks). It receives no model arguments. A
    missing capability-specific scope preparer makes this closure fail closed.
    """

    def __init__(
        self,
        *,
        connection: Any = None,
        transactions: ScopedTransactionManager | None = None,
        storage: RunStorage,
        expected_history: CoreHistoryAdmission | None = None,
        binding: SequentialAgentRunBinding,
        job_id: str,
        run_id: str,
        worker_generation: str,
        leaf_scopes: tuple[FunctionToolLeafScope, ...],
        read_initial_boundary: Callable[..., FunctionToolRuntimeEvidence],
        read_current_boundary: Callable[..., FunctionToolRuntimeEvidence],
        remote_tools: tuple[PreparedRemoteFunctionTool, ...] = (),
        execution_facts: FunctionToolExecutionFacts | None = None,
        read_settlement_boundary: Callable[..., FunctionToolRuntimeEvidence] | None = None,
        read_result_release_boundary: Callable[..., FunctionToolRuntimeEvidence] | None = None,
    ) -> None:
        if (
            (type(binding) is not SequentialAgentRunBinding)
            or (binding.payload["schema_version"] != 2)
            or (not callable(read_initial_boundary))
            or (not callable(read_current_boundary))
            or (read_settlement_boundary is not None and not callable(read_settlement_boundary))
            or (
                read_result_release_boundary is not None
                and not callable(read_result_release_boundary)
            )
        ):
            raise FunctionToolAdmissionError("tool_run_admission_binding_invalid")
        self._storage, self._history = storage, expected_history
        if (
            connection is not None
            or transactions is not None
            or type(expected_history) is not CoreHistoryAdmission
            or type(storage) is not RunStorage
            or storage.history != expected_history
        ):
            raise FunctionToolAdmissionError("tool_run_admission_binding_invalid")
        self._binding = binding
        self._execution_facts = require_function_tool_execution_facts(binding, execution_facts)
        self._bindings = SavedToolBindingSet(
            tuple(SavedToolBinding(item) for item in binding.payload["function_tool_bindings"])
        )
        if any(
            item.payload["authentication_class"]
            not in (
                {"none", "static_bearer", "oauth_bearer"}
                if item.payload["source_class"] == "remote_mcp"
                else {"none", "oauth_bearer"}
            )
            for item in self._bindings.bindings
        ):
            raise FunctionToolAdmissionError("tool_run_admission_lane_unavailable")
        if (
            type(leaf_scopes) is not tuple
            or len(leaf_scopes) != len(self._bindings.bindings)
            or any(type(item) is not FunctionToolLeafScope for item in leaf_scopes)
        ):
            raise FunctionToolAdmissionError("tool_run_admission_binding_invalid")
        selected_remote = tuple(
            item for item in self._bindings.bindings if item.payload["source_class"] == "remote_mcp"
        )
        if (
            type(remote_tools) is not tuple
            or any(type(item) is not PreparedRemoteFunctionTool for item in remote_tools)
            or tuple(item.binding for item in remote_tools) != selected_remote
        ):
            raise FunctionToolAdmissionError("tool_remote_preparation_required")
        self._remote_tools = {item.binding.digest: item for item in remote_tools}
        if any(
            item.payload["authentication_class"]
            not in (
                {"none", "static_bearer", "oauth_bearer"}
                if item.payload["source_class"] == "remote_mcp"
                else {"none", "oauth_bearer"}
            )
            or (
                item.payload["source_class"] == "typed_capability"
                and (item.payload["connection_binding_digest"] is not None)
                != (item.payload["authentication_class"] == "oauth_bearer")
            )
            for item in self._bindings.bindings
        ):
            raise FunctionToolAdmissionError("tool_run_admission_lane_unavailable")
        self._job_id, self._run_id, self._worker_generation = (
            require_correlation_id(item) for item in (job_id, run_id, worker_generation)
        )
        self._model_scope = ModelToolsAuthorityScope(
            self._execution_facts.model_scope.schema_id,
            json.loads(self._execution_facts.model_scope.payload_bytes),
        )
        self._model_scope.require_binding_set(self._bindings)
        self._leaf_scopes = leaf_scopes
        self._use_scopes = tuple(
            ToolUseAuthorityScope.from_binding_set(
                execution_profile=binding.payload["execution_profile"],
                agent_provider={
                    "provider_id": binding.payload["agent_provider_id"],
                    "provider_plugin_id": binding.payload["agent_provider_plugin_id"],
                    "runtime_artifact_revision": binding.payload["agent_runtime_artifact_revision"],
                },
                bindings=self._bindings,
                binding_id=item.payload["binding_id"],
            )
            for item in self._bindings.bindings
        )
        self._read_initial_boundary = read_initial_boundary
        self._read_current_boundary = read_current_boundary
        self._read_settlement_boundary = (
            read_current_boundary if read_settlement_boundary is None else read_settlement_boundary
        )
        self._read_result_release_boundary = (
            read_current_boundary
            if read_result_release_boundary is None
            else read_result_release_boundary
        )
        self._owner_thread = get_ident()
        self._checking = False
        self._closed = False
        self._prompt_observations = self._history_observations = None
        self._remote_presenter = None
        self._requirements: tuple[ToolLeafConsumerRequirement, ...] | None = None

    @property
    def agent_use_scopes(self) -> tuple[ToolUseAuthorityScope, ...]:
        return self._use_scopes

    @property
    def model_scope(self) -> ModelToolsAuthorityScope:
        facts = self._execution_facts.model_scope
        return ModelToolsAuthorityScope(facts.schema_id, json.loads(facts.payload_bytes))

    @property
    def context_egress_scope(self) -> FunctionToolContextEgressAuthorityScope:
        return FunctionToolContextEgressAuthorityScope(
            json.loads(self._execution_facts.context_scope.payload_bytes)
        )

    def require_model_session(
        self,
        *,
        connection: Any = None,
        transactions: ScopedTransactionManager | None = None,
        storage: RunStorage,
        expected_history: CoreHistoryAdmission | None = None,
        binding_digest: str,
        job_id: str,
        run_id: str,
        worker_generation: str,
    ) -> SequentialAgentRunBinding:
        """Join host-private custody to this exact owner; grants still require a fresh check."""
        if (
            (self._closed)
            or (get_ident() != self._owner_thread)
            or (storage is not self._storage)
            or (
                connection is not None
                or transactions is not None
                or expected_history != self._history
            )
            or (
                (binding_digest, job_id, run_id, worker_generation)
                != (self._binding.digest, self._job_id, self._run_id, self._worker_generation)
            )
        ):
            raise FunctionToolAdmissionError("tool_model_session_invalid")
        return self._binding

    def _require_persistence(self, phase, scope):
        self._storage.require_phase(phase, scope=scope)
        if self._history != self._storage.history:
            raise FunctionToolAdmissionError("tool_run_admission_binding_invalid")
        return phase.session

    def derive_requirements(
        self, *, phase: RunStoragePhase, scope: TransactionScope
    ) -> tuple[ToolLeafConsumerRequirement, ...]:
        """Called once before definition disclosure or any model proposal."""
        if self._requirements is not None:
            raise FunctionToolAdmissionError("tool_leaf_requirements_already_bound")
        requirements = self._check(phase=phase, scope=scope, selected=None, initial=True)
        self._requirements = requirements
        return requirements

    def require_initial_disclosure(
        self, *, phase: RunStoragePhase, scope: TransactionScope
    ) -> None:
        """Revalidate the bound definitions after callbacks, before the first worker frame."""
        if self._requirements is None:
            raise FunctionToolAdmissionError("tool_leaf_requirements_unbound")
        self._check(phase=phase, scope=scope, selected=None, initial=True)

    def require_current(
        self,
        scope: TransactionScope,
        approval: ToolOperationApproval,
        *,
        phase: RunStoragePhase,
        _pending_sources=None,
        _provider_binding=None,
    ) -> None:
        """Journal hook, before reservation and again before the dispatch marker."""
        return self._require_approval_current(
            phase,
            scope,
            approval,
            settlement=False,
            **({} if _pending_sources is None else {"_pending_sources": _pending_sources}),
            **({} if _provider_binding is None else {"_provider_binding": _provider_binding}),
        )

    def require_settlement_current(
        self, scope: TransactionScope, approval: ToolOperationApproval, *, phase: RunStoragePhase
    ) -> None:
        """Post-marker settlement only; this never authorizes another effect."""
        return self._require_approval_current(phase, scope, approval, settlement=True)

    def _require_approval_current(
        self, phase, scope, approval, *, settlement, _pending_sources=None, _provider_binding=None
    ):
        self._require_persistence(phase, scope)
        if type(approval) is not ToolOperationApproval or self._requirements is None:
            raise FunctionToolAdmissionError("tool_leaf_requirements_unbound")
        value = approval.payload
        if approval.remote != (self._remote_presenter is not None):
            raise FunctionToolAdmissionError("tool_remote_presenter_required")
        if self._remote_presenter is not None and not settlement:
            try:
                self._remote_presenter.require_in_transaction(
                    phase.session,
                    scope,
                    approval=approval,
                )
            except Exception:
                raise FunctionToolAdmissionError("tool_remote_presenter_unavailable") from None
        if (
            value["job_id"],
            value["run_id"],
            value["worker_generation"],
            value["execution_profile"],
            value["saved_profile_tool_binding_set_digest"],
        ) != (
            self._job_id,
            self._run_id,
            self._worker_generation,
            self._binding.payload["execution_profile"],
            self._bindings.digest,
        ):
            raise FunctionToolAdmissionError("tool_run_admission_binding_stale")
        selected = value["saved_profile_tool_binding_digest"]
        requirements = self._check(
            phase=phase,
            scope=scope,
            selected=selected,
            settlement=settlement,
            **({} if _pending_sources is None else {"_pending_sources": _pending_sources}),
            **({} if _provider_binding is None else {"_provider_binding": _provider_binding}),
        )
        matches = [
            item
            for item in requirements
            if item.payload["saved_profile_tool_binding_digest"] == selected
        ]
        if len(matches) != 1 or matches[0].digest != value["leaf_consumer_requirement_digest"]:
            raise FunctionToolAdmissionError("tool_leaf_requirement_stale")
        ordinal = next(
            i for i, item in enumerate(self._bindings.bindings) if item.digest == selected
        )
        leaf = self._leaf_scopes[ordinal]
        approval.require_context(
            bindings=self._bindings,
            requirement=matches[0],
            agent_use=self._use_scopes[ordinal],
            model=self._model_scope,
            leaf_scope_schema_id=leaf.schema_id,
            leaf_scope_digest=leaf.digest,
            canonical_request_digest=value["canonical_request_digest"],
        )

    def require_model_release(
        self,
        *,
        phase: RunStoragePhase,
        scope: TransactionScope,
        source_binding_digests: tuple[str, ...],
    ) -> None:
        """Recheck the model and every actual result source; a disabled unused tool cannot block others."""
        if self._requirements is None:
            raise FunctionToolAdmissionError("tool_leaf_requirements_unbound")
        if (
            type(source_binding_digests) is not tuple
            or len(source_binding_digests) > len(self._bindings.bindings)
            or any(type(item) is not str for item in source_binding_digests)
            or len(set(source_binding_digests)) != len(source_binding_digests)
            or not set(source_binding_digests) <= {item.digest for item in self._bindings.bindings}
        ):
            raise FunctionToolAdmissionError("tool_result_source_binding_invalid")
        if not source_binding_digests:
            self._check(phase=phase, scope=scope, selected=None, model_only=True)
            return
        # One conjunctive boundary checks the common Run/model once and every
        # exact source below. Nothing is retained across calls or transactions.
        self._check(phase=phase, scope=scope, selected=source_binding_digests, result_release=True)

    def model_release_grant_selectors(self, source_binding_digests):
        return model_release_grant_selectors(self, source_binding_digests)

    def require_rejection_record_current(
        self, *, phase: RunStoragePhase, scope: TransactionScope
    ) -> None:
        """Admit content-free refusal metadata after a known no-Move decision.

        A turn cancellation does not erase that decision. The receipt writer
        separately proves the exact source Move and absence of a tool Move;
        worker delivery still requires ordinary model-release currentness.
        """
        if self._requirements is None:
            raise FunctionToolAdmissionError("tool_leaf_requirements_unbound")
        self._check(phase=phase, scope=scope, selected=None, model_only=True, settlement=True)

    def _check(
        self,
        *,
        phase: RunStoragePhase,
        scope: TransactionScope,
        selected: str | tuple[str, ...] | None,
        model_only: bool = False,
        settlement: bool = False,
        result_release: bool = False,
        initial: bool = False,
        _pending_sources=None,
        _provider_binding=None,
    ) -> tuple[ToolLeafConsumerRequirement, ...]:
        if self._closed or get_ident() != self._owner_thread or self._checking:
            raise FunctionToolAdmissionError("tool_run_admission_unavailable")
        self._require_persistence(phase, scope)
        if self._remote_presenter is not None and not settlement:
            try:
                self._remote_presenter.require_in_transaction(
                    phase.session,
                    scope,
                )
            except Exception:
                raise FunctionToolAdmissionError("tool_remote_presenter_unavailable") from None
        self._checking = True
        try:
            if model_only:
                selected_bindings = ()
            elif selected is None:
                selected_bindings = tuple(item.digest for item in self._bindings.bindings)
            elif type(selected) is tuple:
                selected_bindings = selected
            else:
                selected_bindings = (selected,)
            boundary = (
                self._read_initial_boundary
                if initial
                else self._read_result_release_boundary
                if result_release
                else self._read_settlement_boundary
                if settlement
                else self._read_current_boundary
            )
            from .binding_observation import binding_observation_transfer

            with binding_observation_transfer(
                self,
                boundary,
                phase,
                scope,
                selected_bindings,
                result_release=result_release,
                pending_sources=_pending_sources,
            ) as transfer:
                if transfer is not None and _provider_binding is not None:
                    transfer.provider_binding = _provider_binding
                from branespace.app.services.agents.tools.execution.provider_entry import (
                    TypedProviderRead,
                )

                observations = None if transfer is None else transfer.acquired
                if type(_provider_binding) is TypedProviderRead:
                    observations = _provider_binding
                evidence = boundary(
                    scope,
                    selected_bindings,
                    phase=phase,
                    **({} if observations is None else {"_remote_observations": observations}),
                )
                if type(evidence) is not FunctionToolRuntimeEvidence:
                    raise FunctionToolAdmissionError("tool_runtime_evidence_invalid")
                runtime = evidence.runtime
                caller = self._binding.payload["agent_provider_plugin_id"]
                if (
                    type(runtime) is not PluginRuntimeLoadingResult
                    or not runtime.active_capabilities.sealed
                    or not runtime.active_capabilities.has_plugin(caller)
                    or runtime_admission_unavailable_reason(runtime, caller_plugin_id=caller)
                    is not None
                ):
                    raise FunctionToolAdmissionError("tool_runtime_unavailable")
                self._require_live_parents(phase)
                release = self._require_agent(runtime, evidence.activated_manifests)
                # Fixed scope checks only inspect registered metadata. Any remote,
                # Computer or typed validation completes before the final grant set.
                has_remote = any(key in self._remote_tools for key in selected_bindings)
                grouped = original_grant_validators(self) and (
                    not has_remote or transfer is not None
                )
                if grouped:
                    self._require_model_contract(runtime, evidence.activated_manifests)
                else:
                    self._require_model(phase, runtime, evidence.activated_manifests)
                leaf_grants = []
                chosen = []
                remote_observations = {}
                for binding, use, leaf in zip(
                    self._bindings.bindings, self._use_scopes, self._leaf_scopes, strict=True
                ):
                    if binding.digest not in selected_bindings:
                        continue
                    if transfer is not None and binding.payload["source_class"] == "remote_mcp":
                        remote_observations = transfer.for_leaf()
                    risk = self._require_leaf(
                        phase,
                        evidence,
                        binding,
                        leaf,
                        remote_observations,
                        result_release=result_release,
                    )
                    provider_manifest = _exact_manifest(
                        evidence,
                        binding.payload["provider_plugin_id"],
                        binding.payload["activated_manifest_digest"],
                        binding.payload["runtime_artifact_revision"],
                    )
                    if (
                        binding.payload["source_class"] == "typed_capability"
                        and binding.payload["schema_version"] == 1
                        and binding.payload["authentication_class"] != "oauth_bearer"
                        and provider_manifest.manifest.connection_types
                    ):
                        raise FunctionToolAdmissionError("tool_connection_scope_unavailable")
                    _require_provided_package(
                        provider_manifest,
                        capability=binding.payload["capability_name"],
                        steward=binding.payload["contract_steward_plugin_id"],
                        contract_id=binding.payload["contract_id"],
                        contract_digest=binding.payload["contract_digest"],
                        risk=risk,
                    )
                    pair = (
                        ("agent.run.tool_use", RiskClass.CRITICAL, use),
                        (
                            binding.payload["capability_name"],
                            RiskClass(binding.payload["effective_policy"]["risk_floor"]),
                            leaf,
                        ),
                    )
                    if grouped:
                        leaf_grants.extend(pair)
                    else:
                        require_grant_scope_pairs(self, phase, pair)
                    chosen.append(binding.payload["binding_id"])
                if grouped:
                    if not original_grant_validators(self):
                        raise FunctionToolAdmissionError("tool_run_admission_unavailable")
                    require_grant_set(
                        self,
                        phase,
                        (
                            ("model.infer", RiskClass.HIGH, self._execution_facts.model_scope),
                            ("model.infer", RiskClass.HIGH, self._execution_facts.context_scope),
                            *scope_grant_requirements(leaf_grants),
                        ),
                    )
                requirements = (
                    ToolLeafConsumerRequirement.for_bound_run(
                        bindings=self._bindings,
                        binding_ids=tuple(chosen),
                        execution_profile=self._binding.payload["execution_profile"],
                        job_id=self._job_id,
                        run_id=self._run_id,
                        worker_generation=self._worker_generation,
                        agent_release=release,
                    )
                    if chosen
                    else ()
                )
                if len(requirements) != len(selected_bindings):
                    raise FunctionToolAdmissionError("tool_selection_unavailable")
                if self._requirements is not None:
                    pinned = {
                        item.payload["saved_profile_tool_binding_digest"]: item.digest
                        for item in self._requirements
                    }
                    if any(
                        pinned[item.payload["saved_profile_tool_binding_digest"]] != item.digest
                        for item in requirements
                    ):
                        raise FunctionToolAdmissionError("tool_leaf_requirement_stale")
                self._require_persistence(phase, scope)
                return tuple(requirements)
        except FunctionToolAdmissionError:
            raise
        except Exception:
            raise FunctionToolAdmissionError("tool_run_admission_unavailable") from None
        finally:
            self._checking = False

    def _require_leaf(
        self, phase, evidence, binding, leaf, remote_observations, *, result_release=False
    ):
        value = binding.payload
        if value["source_class"] == "remote_mcp":
            prepared = self._remote_tools[binding.digest]
            publication = prepared._route._runtime_snapshot._publication_metadata
            if publication is None or publication.history != self._history:
                raise FunctionToolAdmissionError("tool_remote_storage_mismatch")
            if result_release:
                prepared._require_result_release_with_observations(
                    remote_observations,
                    _storage_session=phase.session,
                    _transaction_scope=phase.scope,
                )
            elif self._requirements is not None:
                prepared._require_admitted_run_current_with_observations(
                    remote_observations,
                    _storage_session=phase.session,
                    _transaction_scope=phase.scope,
                )
            else:
                # Only successful fresh initial admission establishes the Run path.
                prepared._require_current_with_observations(
                    remote_observations,
                    _storage_session=phase.session,
                    _transaction_scope=phase.scope,
                )
        return self._require_leaf_metadata(evidence, binding, leaf)

    def _require_leaf_metadata(self, evidence, binding, leaf):
        """Pure registered contracts; the caller separately proves remote currentness."""
        value = binding.payload
        if value["source_class"] == "remote_mcp":
            prepared = self._remote_tools[binding.digest]
            publication = prepared._route._runtime_snapshot._publication_metadata
            if publication is None or publication.history != self._history:
                raise FunctionToolAdmissionError("tool_remote_storage_mismatch")
            expected = prepared.authority_scope
            if prepared._route._runtime_snapshot is not evidence.runtime or (
                leaf.schema_id,
                leaf.digest,
                leaf.payload,
            ) != (expected.schema_id, expected.digest, expected.payload):
                raise FunctionToolAdmissionError("tool_remote_scope_stale")
            return prepared._route._provider.risk_class
        resolved = resolve_typed_tool_projection(
            evidence.runtime, projection_id=value["projection_id"]
        )
        resolved.require_saved_binding(binding)
        expected = typed_read_leaf_scope(binding, resolved)
        if (leaf.schema_id, leaf.payload) != (expected.schema_id, expected.payload):
            raise FunctionToolAdmissionError("tool_typed_scope_stale")
        _exact_manifest(
            evidence,
            value["contract_steward_plugin_id"],
            value["steward_activated_manifest_digest"],
            value["steward_runtime_artifact_revision"],
        )
        return resolved.provider.risk_class

    def _require_live_parents(self, phase) -> None:
        from branespace.app.services.agents.tools.execution.model_claim_inputs import (
            current_claim_inputs,
        )

        inputs = current_claim_inputs(phase)
        if inputs is None:
            store = phase.session.runtime
            job, run = read_job_and_run(store, self._job_id, self._run_id, run_first=True)
        else:
            job, run = inputs.parents(self)
        if (
            run is None
            or job is None
            or run.job_id != job.id
            or run.state is not RunState.RUNNING
            or job.state is not JobState.RUNNING
            or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
        ):
            raise FunctionToolAdmissionError("tool_run_not_live")

    def _require_agent(
        self,
        runtime: PluginRuntimeLoadingResult,
        manifests: tuple[ActivatedPluginManifest, ...],
    ) -> Mapping[str, str]:
        value = self._binding.payload
        evidence = FunctionToolRuntimeEvidence(runtime, manifests)
        activated = _exact_manifest(
            evidence,
            value["agent_provider_plugin_id"],
            value["agent_manifest_digest"],
            value["agent_runtime_artifact_revision"],
        )
        provider = _exact_provider(
            runtime, "agent.run", value["agent_provider_id"], activated.plugin_id
        )
        if provider.risk_class is not RiskClass.HIGH:
            raise FunctionToolAdmissionError("tool_agent_provider_stale")
        _require_provided_package(
            activated,
            capability="agent.run",
            steward=value["agent_contract_steward_plugin_id"],
            contract_id=value["agent_contract_id"],
            contract_digest=value["agent_contract_digest"],
            risk=provider.risk_class,
        )
        _require_sidecar(runtime, value, "agent", "agent.run")
        try:
            if "model.infer" not in runtime.active_capabilities.required_by_plugin(
                activated.plugin_id
            ):
                raise ValueError
            require_function_tool_model_consumer(
                activated.manifest,
                AgentRunSequentialRuntimeRequirementDescriptor(
                    provider_id=provider.provider_id,
                    provider_plugin_id=provider.provider_plugin_id,
                    execution_profile=value["execution_profile"],
                ),
            )
        except ValueError:
            raise FunctionToolAdmissionError("tool_model_consumer_requirement_missing") from None
        facets = [
            item
            for item in runtime.agent_run_sequential_worker_facets
            if (
                item.provider_id,
                item.provider_plugin_id,
                item.runtime_requirement.execution_profile,
            )
            == (provider.provider_id, provider.provider_plugin_id, value["execution_profile"])
        ]
        if len(facets) != 1:
            raise FunctionToolAdmissionError("tool_worker_facet_unavailable")
        facet = facets[0]
        recipe = facet.worker_launch_recipe
        if (
            facet.provider != provider
            or facet.runtime_requirement.digest != value["runtime_requirement_digest"]
            or recipe.facet_id != "agent.run.worker_handler.sequential.v2"
            or recipe.activated_manifest_digest != activated.manifest_digest
            or recipe.runtime_artifact_revision != activated.runtime_artifact_revision
        ):
            raise FunctionToolAdmissionError("tool_worker_facet_stale")
        declaration = AgentRunSequentialWorkerHandlerDeclaration(
            provider_id=recipe.provider_id,
            provider_plugin_id=recipe.provider_plugin_id,
            execution_profile=recipe.execution_profile,
            staged_module_name=recipe.staged_module_name,
            handler_name=recipe.handler_name,
            schema_id=recipe.facet_id,
            schema_version=2,
            host_derived_tool_leaf_requirements=True,
        )
        return {
            "agent_provider_id": provider.provider_id,
            "agent_provider_plugin_id": provider.provider_plugin_id,
            "agent_plugin_version": activated.version,
            "agent_activated_manifest_digest": activated.manifest_digest,
            "agent_runtime_artifact_revision": activated.runtime_artifact_revision,
            "agent_worker_facet_digest": tool_value_digest(recipe.facet_id, declaration.payload),
        }

    def _require_model(
        self,
        phase: RunStoragePhase,
        runtime: PluginRuntimeLoadingResult,
        manifests: tuple[ActivatedPluginManifest, ...],
    ) -> None:
        self._require_model_contract(runtime, manifests)
        require_grant_set(
            self,
            phase,
            (
                ("model.infer", RiskClass.HIGH, self._execution_facts.model_scope),
                ("model.infer", RiskClass.HIGH, self._execution_facts.context_scope),
            ),
        )

    def _require_model_contract(self, runtime, manifests):
        value = self._binding.payload
        activated = _exact_manifest(
            FunctionToolRuntimeEvidence(runtime, manifests),
            value["model_provider_plugin_id"],
            value["model_manifest_digest"],
            value["model_runtime_artifact_revision"],
        )
        provider = _exact_provider(
            runtime, "model.infer", value["model_provider_id"], activated.plugin_id
        )
        if provider.risk_class is not RiskClass.HIGH:
            raise FunctionToolAdmissionError("tool_model_provider_stale")
        _require_provided_package(
            activated,
            capability="model.infer",
            steward=value["model_contract_steward_plugin_id"],
            contract_id=value["model_contract_id"],
            contract_digest=value["model_contract_digest"],
            risk=provider.risk_class,
        )
        _require_sidecar(runtime, value, "model", "model.infer")
        owner, compatibility = resolve_model_tool_contract_compatibility(
            runtime,
            provider_id=provider.provider_id,
            model_id=value["model_id"],
            contract_id=value["model_contract_id"],
        )
        if owner.plugin_id != provider.provider_plugin_id or any(
            item.payload["model_tool_compatibility_digest"] != compatibility.digest
            for item in self._bindings.bindings
        ):
            raise FunctionToolAdmissionError("tool_model_compatibility_stale")
        handlers = [
            item
            for item in runtime.provider_handlers
            if (item.provider_id, item.provider_plugin_id, item.capability_name)
            == (provider.provider_id, provider.provider_plugin_id, "model.infer")
        ]
        if len(handlers) != 1 or not callable(handlers[0].handler):
            raise FunctionToolAdmissionError("tool_model_handler_unavailable")

    def _require_grant(
        self,
        phase: RunStoragePhase,
        capability: str,
        risk: RiskClass,
        schema_id: str,
        payload: Mapping[str, Any],
    ) -> None:
        self._require_grant_facts(
            phase,
            capability,
            risk,
            FunctionToolGrantFacts(
                schema_id, scoped_authority_scope_digest(payload), canonical_json_bytes(payload)
            ),
        )

    def _require_grant_facts(
        self,
        phase: RunStoragePhase,
        capability: str,
        risk: RiskClass,
        facts: FunctionToolGrantFacts,
        *,
        _current=None,
    ) -> None:
        # Only fixed expected bytes are retained. Grant status and the complete
        # stored payload are still observed afresh at each authority boundary.
        key = dict(
            caller_plugin_id=self._execution_facts.caller_plugin_id,
            capability_name=capability,
            risk_class=risk,
            authority_scope_schema_id=facts.schema_id,
            authority_scope_digest=facts.digest,
        )
        store = phase.session.scoped_permissions
        record, _ = store.get_current_with_event_revision(**key) if _current is None else _current
        if record is None or record.status is not ScopedPermissionGrantStatus.ACTIVE:
            raise FunctionToolAdmissionError("tool_scoped_grant_required")
        if canonical_json_bytes(record.authority_scope) != facts.payload_bytes:
            raise FunctionToolAdmissionError("tool_scoped_grant_invalid")

    def close(self) -> None:
        if get_ident() != self._owner_thread or self._checking:
            raise FunctionToolAdmissionError("tool_run_admission_unavailable")
        self._closed = True
        from .binding_observation import discard_admission_observations

        discard_admission_observations(self, close=True)
        self._requirements = None
        self._read_initial_boundary = self._read_current_boundary = None
        self._read_settlement_boundary = None
        self._read_result_release_boundary = None

    def __copy__(self):
        raise TypeError("tool_run_admission_is_nonserializable")

    def __deepcopy__(self, memo):
        raise TypeError("tool_run_admission_is_nonserializable")

    def __reduce__(self):
        raise TypeError("tool_run_admission_is_nonserializable")


def _exact_manifest(evidence, plugin_id, manifest_digest, artifact_revision):
    matches = [item for item in evidence.activated_manifests if item.plugin_id == plugin_id]
    activations = [
        item for item in evidence.runtime.activated_manifest_digests if item.plugin_id == plugin_id
    ]
    if (
        len(matches) != 1
        or len(activations) != 1
        or not evidence.runtime.active_capabilities.has_plugin(plugin_id)
        or runtime_admission_unavailable_reason(evidence.runtime, caller_plugin_id=plugin_id)
        is not None
    ):
        raise FunctionToolAdmissionError("tool_source_unavailable")
    record, activation = matches[0], activations[0]
    if (
        record.manifest.id != plugin_id
        or record.manifest.version != record.version
        or manifest_contract_digest(record.manifest) != manifest_digest
        or (record.manifest_digest, record.runtime_artifact_revision)
        != (manifest_digest, artifact_revision)
        or (activation.manifest_digest, activation.runtime_artifact_revision)
        != (manifest_digest, artifact_revision)
    ):
        raise FunctionToolAdmissionError("tool_source_stale")
    return record


def _exact_provider(runtime, capability, provider_id, plugin_id):
    matches = [
        item
        for item in runtime.active_capabilities.descriptors_for(capability)
        if (item.provider_id, item.provider_plugin_id) == (provider_id, plugin_id)
    ]
    if len(matches) != 1:
        raise FunctionToolAdmissionError("tool_provider_unavailable")
    return matches[0]


def _require_provided_package(
    activated, *, capability, steward, contract_id, contract_digest, risk
):
    provided = [
        item for item in activated.manifest.capabilities.provides if item.name == capability
    ]
    if (
        len(provided) != 1
        or provided[0].risk_class != risk
        or (steward, contract_id, contract_digest)
        not in {
            (item.steward_plugin_id, item.contract_id, item.contract_digest)
            for item in provided[0].contract_references
        }
    ):
        raise FunctionToolAdmissionError("tool_provider_package_unavailable")


def _require_sidecar(runtime, binding, prefix, capability):
    matches = [
        item
        for item in runtime.provider_contract_sidecars
        if (item.provider_id, item.provider_plugin_id, item.capability_name, item.contract_id)
        == (
            binding[prefix + "_provider_id"],
            binding[prefix + "_provider_plugin_id"],
            capability,
            binding[prefix + "_contract_id"],
        )
    ]
    if len(matches) != 1 or (
        matches[0].activated_manifest_digest,
        matches[0].runtime_artifact_revision,
        matches[0].steward_plugin_id,
        matches[0].contract_digest,
    ) != (
        binding[prefix + "_manifest_digest"],
        binding[prefix + "_runtime_artifact_revision"],
        binding[prefix + "_contract_steward_plugin_id"],
        binding[prefix + "_contract_digest"],
    ):
        raise FunctionToolAdmissionError("tool_provider_sidecar_unavailable")


_REVALIDATION_IMPLEMENTATIONS = tuple(
    (name, getattr(FunctionToolRunAdmission, name))
    for name in (
        "require_current",
        "require_settlement_current",
        "_require_approval_current",
        "_check",
    )
)

_GRANT_FACT_CHECK = FunctionToolRunAdmission._require_grant_facts
_GRANT_SCOPE_CHECK = FunctionToolRunAdmission._require_grant

_GROUP_GRANT_METHODS = tuple(
    (name, getattr(FunctionToolRunAdmission, name))
    for name in (
        "_check",
        "_require_grant",
        "_require_grant_facts",
        "_require_model",
        "_require_model_contract",
        "_require_leaf",
        "_require_leaf_metadata",
        "_require_live_parents",
        "_require_agent",
    )
)


_PENDING_FACTS_DISPATCH = tuple(
    (name, value)
    for name, value in vars(FunctionToolRunAdmission).items()
    if callable(value) or isinstance(value, (property, staticmethod, classmethod))
)

_MODEL_CLAIM_DISPATCH = tuple(
    (name, value)
    for name, value in vars(FunctionToolRunAdmission).items()
    if type(value) in (FunctionType, staticmethod, classmethod, property)
)
