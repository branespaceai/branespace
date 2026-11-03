"""Live Profile, worker and canonical session checks for function-tool callbacks.

This composition admits disabled Memory and exact optional native roles. The
computer proof retains the selected resource boundary, but this owner cannot
execute computer operations. Leaf eligibility remains in Run admission; an
empty selected set checks the model/retained boundary without rediscovery of
unused remote tools. No check here grants consent or terminalizes a Run.
"""

from __future__ import annotations

from dataclasses import replace
from threading import Event, current_thread

from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerBootstrapSession,
    _require_agent_run_sequential_worker_termination_evidence,
)
from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    SelectedFunctionToolCurrentness,
    _capture_invocation_implementations,
    invocation_parent_rows,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialComputerCurrentnessProof,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.durable import (
    SequentialRunLineage,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.tools.authority.admission import FunctionToolRuntimeEvidence
from branespace.app.services.agents.tools.authority.binding_observation import (
    _capture_currentness_implementations,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    FunctionToolExecutionFacts,
    require_function_tool_execution_facts,
)
from branespace.app.services.agents.tools.authority.grants import read_model_grants
from branespace.app.services.agents.tools.preparation.agent import (
    FunctionToolAgentUnavailable,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileConfigurationChanged,
    PreparedFunctionToolProfile,
    _require_typed_authorizations,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id


class FunctionToolSessionUnavailable(RuntimeError):
    """No current callback authority could be established; not an effect result."""


class _FunctionToolCurrentnessReadUnavailable(FunctionToolSessionUnavailable):
    """A failed observation cannot be used as proof of binding/authority loss."""


class FunctionToolRunCurrentness:
    """Exact live claim and process affinity, owned by one Run thread."""

    def __init__(
        self,
        *,
        profile,
        claim,
        computer_proof,
        worker,
        session_id,
        storage,
        phase,
        expected_history=None,
        memory=None,
        execution_facts=None,
    ):
        if (
            type(profile) is not PreparedFunctionToolProfile
            or type(claim) is not InitializedSequentialAgentSessionClaim
            or type(computer_proof) is not SequentialComputerCurrentnessProof
            or type(worker) is not AgentRunSequentialWorkerBootstrapSession
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_binding_invalid")
        self._selected = SelectedFunctionToolCurrentness(
            storage=storage,
            history=expected_history,
            profile=profile,
            authority_scope=claim.authority_scope,
            computer=computer_proof,
            remote_context=computer_proof._run_resource._remote_presenter_context_for_operation_approval(),
        )
        binding, authority = claim.binding, claim.authority_scope
        self._execution_facts = require_function_tool_execution_facts(binding, execution_facts)
        document = profile.record.document
        if (
            binding.payload["memory_mode"] != document.memory_mode.value
            or binding.payload["execution_profile"] != document.execution_profile
            or (binding.payload["agent_provider_id"], binding.payload["agent_provider_plugin_id"])
            != (document.agent_provider_id, document.agent_provider_plugin_id)
            or binding.payload["agent_manifest_digest"]
            != profile.agent.caller_activation.manifest_digest
            or binding.payload["agent_runtime_artifact_revision"]
            != profile.agent.caller_activation.runtime_artifact_revision
            or tuple(binding.payload["function_tool_bindings"])
            != tuple(item.payload for item in document.function_tool_bindings.bindings)
            or binding.payload["model_tools_authority_scope"]
            != profile.agent.model.authority_scope.payload
            or binding.payload["agent_settings_revision"]
            != profile.worker_settings.payload["revision"]
            or binding.payload["computer_binding"]["resource_reference"]
            != profile.computer_resource_reference
            or computer_proof._binding is not binding
            or computer_proof._authority_scope is not authority
            or computer_proof._mounted_runtime is not profile.mounted_runtime
            or computer_proof._app_home != profile.home
            or not worker.is_ready
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_binding_invalid")
        for name in ("image_generation", "web_search"):
            prepared = getattr(profile, name)
            if binding.payload[name + "_binding"] != (
                None if prepared is None else prepared.binding.payload
            ):
                raise FunctionToolSessionUnavailable("function_tool_session_native_binding_invalid")
        self._profile, self._claim, self._computer, self._worker = (
            profile,
            claim,
            computer_proof,
            worker,
        )
        self._binding, self._authority = binding, authority
        self._memory = memory
        if document.memory_mode.value == "bound":
            from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
                _SequentialBoundMemoryRuntimeTransfer,
            )

            if type(memory) is not _SequentialBoundMemoryRuntimeTransfer:
                raise FunctionToolSessionUnavailable("function_tool_memory_unavailable")
            memory.currentness._require_exact_bound_owners(
                recall_owner=memory.recall_owner,
                observe_owner=memory.observe_owner,
            )
        elif memory is not None:
            raise FunctionToolSessionUnavailable("function_tool_memory_unavailable")
        self._job, self._run, self._delegation = claim.job, claim.run, claim.delegation
        self._lineage = SequentialRunLineage(claim.job, claim.run, claim.delegation, binding, authority)
        self._session_id = require_correlation_id(session_id)
        self._worker_generation = worker.worker_generation_id
        self._storage = storage
        self._closed_observing = False
        self._thread, self._closed = current_thread(), Event()
        self._scope = profile.mounted_runtime.open_operation_scope()
        try:
            self._require_persistence(phase, phase.scope)
            profile.require_current()
            self._require_live_worker()
            # Current records still have to match the captured lineage.
            self._principal = require_personal_scope(phase.session)
            self._turn = self._read_turn_claim(phase=phase)
            self._rows(phase=phase)
        except BaseException:
            self.close()
            raise

    def read_current_boundary(self, scope, selected_binding_digests, *, phase, _remote_observations=None):
        """The admission closure; receives no arguments or provider result material."""
        return self._boundary(
            scope, selected_binding_digests, phase=phase, allow_cancellation=False,
            _remote_observations=_remote_observations,
        )

    def require_closed_model_currentness(
        self, *, admission, moves, parents, model_policy, model_round_ordinal, sources,
        read_steering_inputs=False, context_request=None,
    ):
        """One host boundary, with fresh facts on both sides of runtime callbacks."""
        self._check()
        if (
            self._closed_observing or admission._checking
            or admission._binding is not self._binding or admission._storage is not self._storage
            or admission._history != self._storage.history
            or admission._execution_facts != self._execution_facts
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_unavailable")
        selectors = admission.model_release_grant_selectors(sources)
        self._closed_observing, admission._checking = True, True
        try:
            return self._scope._run_while_active(
                lambda: self._selected.observe_model_currentness(
                    self, admission=admission, moves=moves, parents=parents,
                    model_policy=model_policy, model_round_ordinal=model_round_ordinal,
                    sources=sources, selectors=selectors,
                    read_steering_inputs=read_steering_inputs, context_request=context_request,
                )
            )
        finally:
            self._closed_observing, admission._checking = False, False

    def read_settlement_boundary(self, scope, selected_binding_digests, *, phase, _remote_observations=None):
        """Known in-flight settlement may outlive a turn cancellation request.

        This metadata check cannot reserve or dispatch a Move or release its
        result to the worker. Those paths still require the Running turn.
        """
        return self._boundary(scope, selected_binding_digests, phase=phase, allow_cancellation=True,
                              _remote_observations=_remote_observations)

    def read_result_release_boundary(self, scope, selected_binding_digests, *, phase):
        """Check retained-result sources without admitting another invocation."""
        return self._boundary(
            scope,
            selected_binding_digests,
            phase=phase,
            allow_cancellation=False,
            result_release=True,
        )

    def _boundary(
        self, scope, selected_binding_digests, *, phase, allow_cancellation, result_release=False,
        _remote_observations=None,
    ):
        self._check()
        self._require_persistence(phase, scope)
        if (
            type(selected_binding_digests) is not tuple
            or len(set(selected_binding_digests)) != len(selected_binding_digests)
            or not set(selected_binding_digests)
            <= {
                tool.digest
                for tool in self._profile.record.document.function_tool_bindings.bindings
            }
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_selection_invalid")
        result = self._scope._run_while_active(
            lambda: self._read_boundary(
                selected_binding_digests,
                phase=phase,
                allow_cancellation=allow_cancellation,
                result_release=result_release, _remote_observations=_remote_observations,
            )
        )
        self._require_persistence(phase, scope)
        return result

    def _require_persistence(self, phase, scope):
        self._selected.require(phase, scope)

    def _read_boundary(self, selected, *, phase, allow_cancellation=False, result_release=False,
                       _remote_observations=None):
        remote = self._computer._run_resource._remote_presenter_context_for_operation_approval()
        if remote is not None and not allow_cancellation:
            remote.require_in_session(phase.session)
        self._require_live_worker()
        with invocation_parent_rows(self, phase) as row_read:
            delegation = self._rows(
                phase=phase, allow_cancellation=allow_cancellation, row_read=row_read,
            )
            evidence = self._read_composition(
                delegation, selected, phase=phase, result_release=result_release,
                _remote_observations=_remote_observations,
            )
            self._require_live_worker()
            self._rows(phase=phase, allow_cancellation=allow_cancellation, row_read=row_read)
        if remote is not None and not allow_cancellation:
            remote.require_in_session(phase.session)
        return evidence

    def _read_composition(
        self,
        delegation,
        selected,
        *,
        phase,
        connection=None,
        cancellation=False,
        result_release=False,
        persistence=None,
        _remote_observations=None,
        resolve_computer=True,
    ):
        profile = self._profile
        if (
            self._current_binding_digest("function_tool_session_binding_changed")
            != self._execution_facts.binding_digest
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_binding_changed")
        self._require_profile_configuration(cancellation=cancellation, phase=phase)
        if self._memory is not None:
            memory = self._memory.currentness.inspect_bound_memory_pair_currentness(
                binding=self._binding,
                authority_scope=self._authority,
                run_id=self._run.id,
                host_generation_id=self._binding.payload["host_generation_id"],
                storage_session=phase.session, transaction_scope=phase.scope,
            )
            if memory is SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED:
                raise FunctionToolSessionUnavailable("function_tool_memory_changed")
            if memory is not SEQUENTIAL_EXECUTION_CURRENT:
                raise _FunctionToolCurrentnessReadUnavailable("function_tool_memory_unavailable")
        for name, capability in (
            ("image_generation", "image.generate"),
            ("web_search", "web.search"),
        ):
            prepared = getattr(profile, name)
            if prepared is not None:
                self._require_exact_grant(
                    capability,
                    RiskClass.HIGH,
                    prepared.authority_scope,
                    phase=phase,
                    connection=connection,
                    persistence=persistence,
                )
        computer = self._computer.inspect_fixture_computer_currentness(
            binding=self._binding,
            authority_scope=self._authority,
            delegation=delegation,
            run_id=self._run.id,
            host_generation_id=self._binding.payload["host_generation_id"],
            output_flow_id=SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
            resolve_resource=resolve_computer,
            cancellation_active_operation_id=delegation.active_operation_id
            if cancellation
            else None,
            **({} if phase.scope is None else {
                "storage_session": phase.session, "transaction_scope": phase.scope,
            }),
        )
        if computer is SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED:
            raise FunctionToolSessionUnavailable("function_tool_session_computer_changed")
        if computer is not SEQUENTIAL_EXECUTION_CURRENT:
            raise _FunctionToolCurrentnessReadUnavailable(
                "function_tool_session_computer_unavailable"
            )
        active_plugins = {
            self._binding.payload["agent_provider_plugin_id"],
            self._binding.payload["model_provider_plugin_id"],
        }
        _require_typed_authorizations(profile, selected=selected)
        for binding in profile.record.document.function_tool_bindings.bindings:
            if binding.digest in selected and binding.payload["source_class"] == "typed_capability":
                active_plugins.update(
                    (
                        binding.payload["provider_plugin_id"],
                        binding.payload["contract_steward_plugin_id"],
                    )
                )
        remote_observations = {} if _remote_observations is None else _remote_observations
        for remote in profile.remote_tools:
            if remote.binding.digest in selected:
                if result_release:
                    remote._require_result_release_with_observations(
                        remote_observations,
                        _storage_session=phase.session,
                    )
                else:
                    remote._require_admitted_run_current_with_observations(
                        remote_observations,
                        _storage_session=phase.session,
                    )
                active_plugins.add(remote.binding.payload["provider_plugin_id"])
        # The Computer resource resolver is a plugin callback; inspect current
        # configuration again after it and the remaining participant callbacks.
        self._require_profile_configuration(cancellation=cancellation, phase=phase)
        self._require_model_grants(phase=phase, connection=connection, persistence=persistence)
        manifests = tuple(item for item in profile._manifests if item.plugin_id in active_plugins)
        if {item.plugin_id for item in manifests} != active_plugins:
            raise FunctionToolSessionUnavailable("function_tool_session_source_changed")
        return FunctionToolRuntimeEvidence(profile.agent.generation, manifests)

    def _require_profile_configuration(self, *, cancellation=False, phase=None):
        self._selected.require_profile_configuration(self, cancellation=cancellation, phase=phase)

    def inspect_lifecycle_currentness(
        self, *, phase, job, run, delegation, transaction_scope=None, storage_phase
    ):
        """Read exact terminal authority after worker reap; cannot reopen callbacks.

        The fresh runtime scope is for metadata inspection of the same captured
        composition. The revoked callback scope remains revoked. Cancellation
        is admitted only after reap and the exact turn's durable request.
        """
        if (
            current_thread() is not self._thread
            or not self._closed.is_set()
            or type(phase) is not SequentialExecutionLifecycleCurrentnessPhase
            or phase
            not in {
                SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
                SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
                SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK,
            }
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        scope = None
        try:
            evidence = _require_agent_run_sequential_worker_termination_evidence(
                self._worker, self._worker.termination_evidence
            )
            if (evidence.run_id, evidence.session_id, evidence.worker_generation_id) != (
                self._run.id,
                self._session_id,
                self._worker_generation,
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            durable, rows = self._selected.lifecycle(
                self,
                phase=phase,
                scope=transaction_scope,
                storage_phase=storage_phase,
                job=job,
                run=run,
                delegation=delegation,
            )
            if durable is not SEQUENTIAL_EXECUTION_CURRENT:
                return durable
            turn = self._require_turn_current(phase=storage_phase, allow_cancellation=True, rows=rows)
            if phase is SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION and (
                turn is None or turn.state is not AgentSessionTurnState.CANCELLATION_REQUESTED
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            scope = self._profile.mounted_runtime.open_operation_scope()
            scope._run_while_active(
                lambda: self._read_composition(delegation, (), phase=storage_phase,
                    resolve_computer=phase is SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION)
            )
            return SEQUENTIAL_EXECUTION_CURRENT
        except _FunctionToolCurrentnessReadUnavailable:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        except FunctionToolSessionUnavailable, PluginRuntimeOperationScopeUnavailable:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        except FunctionToolAgentUnavailable as exc:
            return (
                SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
                if str(exc) == "function_tool_agent_stale"
                else SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            )
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        finally:
            if scope is not None:
                scope.revoke()

    def _require_model_grants(self, *, phase, connection=None, persistence=None):
        selected = self._selected if persistence is None else persistence
        selected.storage.require_phase(phase)
        facts = self._execution_facts
        records = read_model_grants(phase.session.scoped_permissions, facts)
        for expected, (record, _) in zip((facts.model_scope, facts.context_scope), records, strict=True):
            if (
                record is None
                or record.status is not ScopedPermissionGrantStatus.ACTIVE
                or canonical_json_bytes(record.authority_scope) != expected.payload_bytes
            ):
                raise FunctionToolSessionUnavailable("function_tool_session_grant_changed")

    def _require_exact_grant(
        self, capability, risk, authority, *, phase, connection=None, persistence=None
    ):
        selected = self._selected if persistence is None else persistence
        selected.storage.require_phase(phase)
        grants = phase.session.scoped_permissions
        record, _ = grants.get_current_with_event_revision(
            caller_plugin_id=self._binding.payload["agent_provider_plugin_id"],
            capability_name=capability,
            risk_class=risk,
            authority_scope_schema_id=authority.schema_id,
            authority_scope_digest=authority.digest,
        )
        if (
            record is None
            or record.status is not ScopedPermissionGrantStatus.ACTIVE
            or record.authority_scope != authority.payload
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_grant_changed")

    def require_callback_admission_in_current_transaction(
        self, *, scope, role, callback_ordinal, storage_phase
    ):
        phase = storage_phase
        self._storage.require_phase(phase, scope=scope)
        phase.session.transactions.require_active(scope)
        self._require_retained_role(role)
        self.read_current_boundary(scope, (), phase=phase)
        moves = tuple(phase.session.runtime.list_moves_for_run(self._run.id))
        if (
            type(callback_ordinal) is not int
            or callback_ordinal != len(moves) + 1
            or any(move.state is not MoveState.COMPLETED for move in moves)
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_native_prefix_invalid")
        revision = self._rows(phase=phase).revision
        # Computer T1 reserves its allowance in the same transaction as the Move.
        return revision + 1 if role is SequentialMoveRole.COMPUTER_EXECUTION else revision

    def prepare_computer_operation(self, *, delegation, run_id, operation_id):
        self._check()
        self._require_retained_role(SequentialMoveRole.COMPUTER_EXECUTION)
        with self._storage.read("run.currentness.read") as phase:
            scope = phase.scope
            self.read_current_boundary(scope, (), phase=phase)
            if run_id != self._run.id or self._rows(phase=phase) != delegation:
                raise FunctionToolSessionUnavailable("function_tool_session_computer_changed")
        return self._scope._run_while_active(
            lambda: self._computer.prepare_computer_operation(
                delegation=delegation,
                run_id=run_id,
                operation_id=operation_id,
            )
        )

    def _require_retained_role(self, role):
        if role not in {
            SequentialMoveRole.MEMORY_RECALL,
            SequentialMoveRole.COMPUTER_EXECUTION,
            SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
            SequentialMoveRole.WEB_SEARCH,
            SequentialMoveRole.IMAGE_GENERATION,
        }:
            raise FunctionToolSessionUnavailable("function_tool_session_native_unavailable")
        if role is SequentialMoveRole.MEMORY_RECALL:
            if self._memory is None:
                raise FunctionToolSessionUnavailable("function_tool_memory_unavailable")
            return
        if role is not SequentialMoveRole.COMPUTER_EXECUTION:
            self._require_native_role(role)

    def _require_native_role(self, role):
        if role not in {
            SequentialMoveRole.WEB_SEARCH,
            SequentialMoveRole.IMAGE_GENERATION,
            SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
        }:
            raise FunctionToolSessionUnavailable("function_tool_session_native_unavailable")
        if role is SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION:
            if self._profile.record.document.execution_profile not in {
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            }:
                raise FunctionToolSessionUnavailable("function_tool_session_native_unavailable")
            return
        if (
            role not in (SequentialMoveRole.IMAGE_GENERATION, SequentialMoveRole.WEB_SEARCH)
            or getattr(self._profile, role.value) is None
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_native_unavailable")

    def native_tool_effect_currentness(
        self, *, role, run_id, move_id, callback_ordinal, binding_digest, worker_generation_id
    ):
        return self._native_tool_effect_currentness_generic(
            role=role, run_id=run_id, move_id=move_id, callback_ordinal=callback_ordinal,
            binding_digest=binding_digest, worker_generation_id=worker_generation_id,
        )

    def _native_tool_effect_currentness_generic(
        self, *, role, run_id, move_id, callback_ordinal, binding_digest, worker_generation_id
    ):
        try:
            self._affinity(run_id, binding_digest, worker_generation_id)
            self._require_native_role(role)
            self._require_live_worker(allow_ready=False)
            with self._storage.read("run.currentness.read") as phase:
                scope = phase.scope
                self.read_current_boundary(scope, (), phase=phase)
                self._model_move(
                    move_id, callback_ordinal, MoveState.RUNNING, phase=phase, role=role
                )
            return None
        except FunctionToolSessionUnavailable:
            return "binding_changed"
        except Exception:
            return "outcome_unknown"

    def _native_tool_effect_currentness_closed(
        self, *, role, run_id, move_id, callback_ordinal, binding_digest, worker_generation_id
    ):
        """Candidate native effect boundary; ordinary routing remains unchanged."""
        from .selected_currentness import _ClosedCurrentnessNeedsGeneric

        values = dict(role=role, run_id=run_id, move_id=move_id, callback_ordinal=callback_ordinal,
                      binding_digest=binding_digest, worker_generation_id=worker_generation_id)
        profile = self._profile
        if (
            type(self) is not FunctionToolRunCurrentness
            or role not in (SequentialMoveRole.WEB_SEARCH, SequentialMoveRole.IMAGE_GENERATION)
            or profile._configuration is None or not profile._configuration.cacheable
            or self._selected._remote_context is not None
        ):
            return self._native_tool_effect_currentness_generic(**values)
        try:
            self._affinity(run_id, binding_digest, worker_generation_id)
            self._require_native_role(role)
            self._require_live_worker(allow_ready=False)
            if self._closed_observing:
                raise FunctionToolSessionUnavailable("function_tool_session_unavailable")
            self._closed_observing = True
            try:
                self._scope._run_while_active(lambda: self._selected.observe_move_currentness(
                    self, role=role, move_id=move_id, callback_ordinal=callback_ordinal,
                ))
            finally:
                self._closed_observing = False
            return None
        except _ClosedCurrentnessNeedsGeneric:
            return self._native_tool_effect_currentness_generic(**values)
        except (FunctionToolSessionUnavailable, FunctionToolProfileConfigurationChanged):
            return "binding_changed"
        except Exception:
            return "outcome_unknown"

    def model_effect_currentness(
        self, *, run_id, move_id, callback_ordinal, binding_digest, worker_generation_id, phase
    ):
        try:
            self._affinity(run_id, binding_digest, worker_generation_id)
            self._require_live_worker(allow_ready=False)
            self._selected.require(phase, phase.scope)
            self._scope._run_while_active(lambda: self._read_boundary((), phase=phase))
            self._model_move(move_id, callback_ordinal, MoveState.RUNNING, phase=phase)
            self._selected.require(phase, phase.scope)
            return None
        except FunctionToolSessionUnavailable:
            return "binding_changed"
        except Exception:
            return "outcome_unknown"

    def require_callback_delegation_revision(
        self,
        *,
        run_id,
        delegation_id,
        delegation_scope_digest,
        storage_phase,
        binding_digest,
        worker_generation_id,
    ):
        self._affinity(run_id, binding_digest, worker_generation_id)
        self._require_live_worker(allow_ready=False)
        if (delegation_id, delegation_scope_digest) != (
            self._delegation.delegation_id,
            self._delegation.delegation_scope_digest,
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_delegation_changed")
        self._storage.require_phase(storage_phase)
        with invocation_parent_rows(self, storage_phase) as rows:
            return self._rows(phase=storage_phase, row_read=rows).revision

    def callback_delivery_is_current(self, *, role, callback_ordinal, move_id, storage_phase=None):
        try:
            if storage_phase is not None:
                raise FunctionToolSessionUnavailable("function_tool_delivery_requires_its_own_observation")
            if role is not SequentialMoveRole.MODEL_INFERENCE:
                self._require_retained_role(role)
            self._delivery_facts(role=role, move_id=move_id, callback_ordinal=callback_ordinal)
            return True
        except Exception:
            return False

    def require_frame_delivery_currentness(self, moves):
        """One fresh release observation of the original acknowledged prefix."""
        if type(moves) is not tuple or not moves:
            raise FunctionToolSessionUnavailable("function_tool_delivery_prefix_unavailable")
        return self._delivery_facts(role=None, move_id=moves[-1].id,
                                    callback_ordinal=len(moves), expected_moves=moves)

    def _delivery_facts(self, **selectors):
        self._check()
        self._require_live_worker(allow_ready=False)
        if self._closed_observing:
            raise FunctionToolSessionUnavailable("function_tool_session_unavailable")
        self._closed_observing = True
        try:
            facts = self._scope._run_while_active(lambda: self._selected.observe_move_currentness(
                self, delivery=True, **selectors,
            ))
            self._require_live_worker(allow_ready=False)
            return facts
        finally:
            self._closed_observing = False

    def _model_move(
        self, move_id, ordinal, state, *, phase, role=SequentialMoveRole.MODEL_INFERENCE
    ):
        move = phase.session.runtime.get_move(move_id)
        prefix = phase.session.sequential_delegations.get_move_prefix(self._run.id)
        self._require_model_move_facts(move, prefix, move_id, ordinal, state, role=role)

    def _require_model_move_facts(
        self, move, prefix, move_id, ordinal, state, *, role=SequentialMoveRole.MODEL_INFERENCE
    ):
        if (
            type(ordinal) is not int
            or ordinal < 1
            or move is None
            or prefix is None
            or move.run_id != self._run.id
            or move.sequence != ordinal
            or move.move_type != role.move_type
            or move.state is not state
            or move.payload.get("binding_digest")
            != self._current_binding_digest("function_tool_session_model_move_changed")
            or prefix.delegation_id != self._delegation.delegation_id
            or prefix.move_count != ordinal
            or prefix.last_move_id != move_id
            or prefix.last_move_state is not state
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_model_move_changed")

    def _rows(self, *, phase, allow_cancellation=False, row_read=None):
        self._check()
        facts = None if row_read is None else row_read.read()
        if facts is not None:
            row_read.require_facts(facts)
            self._require_parent_facts(facts.job, facts.run, facts.delegation)
            self._require_turn_current(
                phase=phase, allow_cancellation=allow_cancellation, rows=facts.turn,
            )
            # A callback never receives the retained delegation instance.
            return replace(facts.delegation)
        job, run = (
            phase.session.runtime.get_job(self._job.id),
            phase.session.runtime.get_run(self._run.id),
        )
        delegation = phase.session.sequential_delegations.get(self._delegation.delegation_id)
        self._require_parent_facts(job, run, delegation)
        self._require_turn_current(phase=phase, allow_cancellation=allow_cancellation)
        return delegation

    def _require_parent_facts(self, job, run, delegation):
        self._check()
        if (
            job is None
            or run is None
            or delegation is None
            or job.state is not JobState.RUNNING
            or run.state is not RunState.RUNNING
            or delegation.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXPIRED,
                SequentialRunDelegationState.EXHAUSTED,
            }
            or delegation.active_operation_id is not None
            or delegation.revision < self._delegation.revision
            or not self._lineage.matches(
                captured_job=self._job,
                captured_run=self._run,
                captured_delegation=self._delegation,
                binding=self._binding,
                authority_scope=self._authority,
                job=job,
                run=run,
                delegation=delegation,
            )
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_lineage_changed")

    def _turn_cancellation_requested(self, *, storage_phase=None):
        if current_thread() is not self._thread:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed")
        if storage_phase is None:
            with self._storage.read("artifact.cancellation") as phase:
                return self._turn_cancellation_requested(storage_phase=phase)
        self._require_persistence(storage_phase, storage_phase.scope)
        turn = self._require_turn_current(phase=storage_phase, allow_cancellation=True)
        return turn is not None and turn.state is AgentSessionTurnState.CANCELLATION_REQUESTED

    def _require_turn_current(
        self, *, phase, allow_cancellation=False, connection=None, persistence=None, rows=None
    ):
        turn = self._read_turn_claim(
            phase=phase,
            allow_cancellation=allow_cancellation,
            connection=connection,
            persistence=persistence, rows=rows,
        )
        current = turn
        if (
            allow_cancellation
            and turn is not None
            and self._turn is not None
            and turn.state is AgentSessionTurnState.CANCELLATION_REQUESTED
            and turn.revision == self._turn.revision + 1
            and turn.latest_event_sequence > self._turn.latest_event_sequence
        ):
            current = replace(
                turn,
                **{
                    key: getattr(self._turn, key)
                    for key in (
                        "state",
                        "revision",
                        "latest_event_id",
                        "latest_event_sequence",
                        "reason_code",
                        "reason",
                        "updated_at",
                    )
                },
            )
        if current != self._turn:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed")
        return turn

    def _read_turn_claim(
        self, *, phase, allow_cancellation=False, connection=None, persistence=None, rows=None
    ):
        # Legacy fixture Runs have no canonical association. Once present, the
        # immutable event prevents a projection edit from erasing this fence.
        try:
            selected = self._selected if persistence is None else persistence
            if connection is not None:
                raise ValueError
            if rows is None:
                rows = selected.turn(job_id=self._job.id, run_id=self._run.id, phase=phase)
            if rows is None:
                return None
            return self._require_turn_claim_rows(rows, allow_cancellation=allow_cancellation)
        except ValueError, StopIteration:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed") from None

    def _require_turn_claim_rows(self, rows, *, allow_cancellation=False):
        try:
            turn = require_function_tool_turn(rows)
            bound = next(
                event
                for event in rows.lifecycle
                if event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
            )
            metadata = self._job.payload
            if (
                turn.state is not AgentSessionTurnState.RUNNING
                and not (
                    allow_cancellation
                    and turn.state is AgentSessionTurnState.CANCELLATION_REQUESTED
                )
                or turn.selection.preset_id != self._profile.record.preset_id
                or turn.selection.preset_revision != self._profile.record.revision
                or turn.execution_profile != self._binding.payload["execution_profile"]
                or (turn.job_id, turn.run_id, turn.agent_run_invocation_id)
                != (self._job.id, self._run.id, metadata["invocation_id"])
                or bound.payload["agent_binding_digest"]
                != self._current_binding_digest("function_tool_session_turn_changed")
                or bound.payload["host_generation_id"]
                != self._binding.payload["host_generation_id"]
                or bound.payload["plan_commitment"] != metadata["plan_commitment"]
                or rows.challenge.payload["delegation_id"] != self._delegation.delegation_id
                or any(
                    getattr(turn.selection, key) != self._binding.payload[key]
                    for key in (
                        "agent_provider_id",
                        "agent_provider_plugin_id",
                        "model_provider_id",
                        "model_provider_plugin_id",
                        "model_id",
                    )
                )
            ):
                raise ValueError
            return turn
        except ValueError, StopIteration:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed") from None

    def _current_binding_digest(self, reason):
        """Join current payload bytes; entry owners retain their custody checks."""
        binding, facts = self._binding, self._execution_facts
        if (
            type(binding) is not SequentialAgentRunBinding
            or type(facts) is not FunctionToolExecutionFacts
            or type(facts.binding_bytes) is not bytes
            or type(facts.binding_digest) is not str
        ):
            raise FunctionToolSessionUnavailable(reason)
        try:
            if canonical_json_bytes(binding.payload) == facts.binding_bytes:
                return facts.binding_digest
        except Exception:
            pass
        # Preserve the original validation and failure classification when the
        # admitted bytes cannot be established. Changed DTOs are not cached.
        return binding.digest

    def _affinity(self, run_id, binding_digest, worker_generation):
        self._check()
        if (run_id, binding_digest, worker_generation) != (
            self._run.id,
            self._current_binding_digest("function_tool_session_affinity_changed"),
            self._worker_generation,
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_affinity_changed")

    def _require_live_worker(self, *, allow_ready=True):
        self._check()
        worker, recipe = self._worker, self._profile.agent.worker_recipe
        with worker._lock:
            affinity = worker._semantic_affinity
            if (
                worker._process.poll() is not None
                or worker._state not in ({"ready", "executing"} if allow_ready else {"executing"})
                or worker.worker_generation_id != self._worker_generation
                or worker.provider_identity != (recipe.provider_id, recipe.provider_plugin_id)
                or worker.launch_identity[:9]
                != (
                    recipe.activated_manifest_digest,
                    recipe.runtime_artifact_revision,
                    *recipe.contract_sidecar_identity,
                    recipe.execution_profile,
                    recipe.facet_id,
                    recipe.staged_module_name,
                    recipe.handler_name,
                )
                or (
                    worker._state == "executing"
                    and (
                        affinity is None
                        or affinity.run_id != self._run.id
                        or affinity.session_id != self._session_id
                    )
                )
            ):
                raise FunctionToolSessionUnavailable("function_tool_session_worker_changed")

    def _check(self):
        if current_thread() is not self._thread or self._closed.is_set():
            raise FunctionToolSessionUnavailable("function_tool_session_unavailable")

    def close(self):
        self._closed.set()
        self._scope.revoke()

    def require_model_start_lifetime(self, identity):
        self._scope._run_while_active(lambda: self._selected.require_start_lifetime(self, identity))

    def _for_live_cancellation(self, *, host, reservation, storage):
        from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
            _FunctionToolLiveCancellationCurrentness,
        )

        return _FunctionToolLiveCancellationCurrentness(self, host, reservation, storage=storage)

    def __repr__(self):
        return "<private function-tool Run currentness>"

    def __copy__(self):
        raise TypeError("function_tool_session_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("function_tool_session_is_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("function_tool_session_is_nonserializable")


_REVALIDATION_IMPLEMENTATIONS = _capture_currentness_implementations(FunctionToolRunCurrentness)


_INVOCATION_IMPLEMENTATIONS = _capture_invocation_implementations(FunctionToolRunCurrentness)
