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
    _inspect_lifecycle_durable_currentness,
    _lineage_matches,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.app.services.agents.sessions.context.artifact_graph import (
    _require_input_artifact_graph,
)
from branespace.app.services.agents.tools.authority.admission import FunctionToolRuntimeEvidence
from branespace.app.services.agents.tools.authority.execution_facts import (
    FunctionToolExecutionFacts,
    require_function_tool_execution_facts,
)
from branespace.app.services.agents.tools.preparation.agent import (
    FunctionToolAgentUnavailable,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileConfigurationChanged,
    FunctionToolProfileUnavailable,
    PreparedFunctionToolProfile,
    _require_typed_authorizations,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_for_run,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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
        connection,
        transactions,
        memory=None,
        execution_facts=None,
    ):
        if (
            type(profile) is not PreparedFunctionToolProfile
            or type(claim) is not InitializedSequentialAgentSessionClaim
            or type(computer_proof) is not SequentialComputerCurrentnessProof
            or type(worker) is not AgentRunSequentialWorkerBootstrapSession
            or type(transactions) is not SQLiteUnitOfWork
            or transactions._connection is not connection
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_binding_invalid")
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
        self._session_id = require_correlation_id(session_id)
        self._worker_generation = worker.worker_generation_id
        self._connection, self._transactions = connection, transactions
        self._runtime = SQLiteRuntimeStore(connection)
        self._delegations = SQLiteSequentialRunDelegationStore(connection)
        self._thread, self._closed = current_thread(), Event()
        self._scope = profile.mounted_runtime.open_operation_scope()
        try:
            profile.require_current()
            self._require_live_worker()
            # Capture lineage only. This object grants nothing: every subsequent
            # admission, effect and delivery check requires the current grants.
            with transactions.transaction():
                self._turn = self._read_turn_claim()
                self._rows()
        except BaseException:
            self.close()
            raise

    def read_current_boundary(self, scope, selected_binding_digests):
        """The admission closure; receives no arguments or provider result material."""
        return self._boundary(scope, selected_binding_digests, allow_cancellation=False)

    def read_settlement_boundary(self, scope, selected_binding_digests):
        """Known in-flight settlement may outlive a turn cancellation request.

        This metadata check cannot reserve or dispatch a Move or release its
        result to the worker. Those paths still require the Running turn.
        """
        return self._boundary(scope, selected_binding_digests, allow_cancellation=True)

    def read_result_release_boundary(self, scope, selected_binding_digests):
        """Check retained-result sources without admitting another invocation."""
        return self._boundary(
            scope, selected_binding_digests, allow_cancellation=False, result_release=True
        )

    def _boundary(
        self, scope, selected_binding_digests, *, allow_cancellation, result_release=False
    ):
        self._check()
        self._transactions.require_active_for_connection(scope, connection=self._connection)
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
        return self._scope._run_while_active(
            lambda: self._read_boundary(
                selected_binding_digests,
                allow_cancellation=allow_cancellation,
                result_release=result_release,
            )
        )

    def _read_boundary(self, selected, *, allow_cancellation=False, result_release=False):
        remote = self._computer._run_resource._remote_presenter_context_for_operation_approval()
        if remote is not None and not allow_cancellation:
            remote.require_in_connection(self._connection)
        self._require_live_worker()
        delegation = self._rows(allow_cancellation=allow_cancellation)
        evidence = self._read_composition(delegation, selected, result_release=result_release)
        self._require_live_worker()
        self._rows(allow_cancellation=allow_cancellation)
        if remote is not None and not allow_cancellation:
            remote.require_in_connection(self._connection)
        return evidence

    def _read_composition(
        self, delegation, selected, *, connection=None, cancellation=False, result_release=False
    ):
        profile = self._profile
        if (
            self._current_binding_digest("function_tool_session_binding_changed")
            != self._execution_facts.binding_digest
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_binding_changed")
        self._require_profile_configuration()
        if self._memory is not None:
            memory = self._memory.currentness.inspect_bound_memory_pair_currentness(
                binding=self._binding,
                authority_scope=self._authority,
                run_id=self._run.id,
                host_generation_id=self._binding.payload["host_generation_id"],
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
                    capability, RiskClass.HIGH, prepared.authority_scope, connection=connection
                )
        computer = self._computer.inspect_fixture_computer_currentness(
            binding=self._binding,
            authority_scope=self._authority,
            delegation=delegation,
            run_id=self._run.id,
            host_generation_id=self._binding.payload["host_generation_id"],
            output_flow_id=SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
            cancellation_active_operation_id=delegation.active_operation_id
            if cancellation
            else None,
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
        remote_observations = {}
        for remote in profile.remote_tools:
            if remote.binding.digest in selected:
                if result_release:
                    remote._require_result_release_with_observations(remote_observations)
                else:
                    remote._require_admitted_run_current_with_observations(remote_observations)
                active_plugins.add(remote.binding.payload["provider_plugin_id"])
        # Configuration metadata is fixed, but changes during the independent
        # Computer, Memory or remote checks must stop this retained Run too.
        self._require_profile_configuration()
        self._require_model_grants(connection=connection)
        manifests = tuple(item for item in profile._manifests if item.plugin_id in active_plugins)
        if {item.plugin_id for item in manifests} != active_plugins:
            raise FunctionToolSessionUnavailable("function_tool_session_source_changed")
        return FunctionToolRuntimeEvidence(profile.agent.generation, manifests)

    def _require_profile_configuration(self):
        try:
            self._profile._require_configuration_current()
        except FunctionToolProfileConfigurationChanged:
            raise FunctionToolSessionUnavailable("function_tool_session_profile_changed") from None
        except FunctionToolProfileUnavailable:
            raise _FunctionToolCurrentnessReadUnavailable(
                "function_tool_profile_unavailable"
            ) from None

    def inspect_lifecycle_currentness(self, *, phase, job, run, delegation):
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
            if self._connection.in_transaction is not (
                phase is not SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            evidence = _require_agent_run_sequential_worker_termination_evidence(
                self._worker, self._worker.termination_evidence
            )
            if (evidence.run_id, evidence.session_id, evidence.worker_generation_id) != (
                self._run.id,
                self._session_id,
                self._worker_generation,
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            durable = _inspect_lifecycle_durable_currentness(
                app_home=self._profile.home,
                captured_job=self._job,
                captured_run=self._run,
                captured_delegation=self._delegation,
                binding=self._binding,
                authority_scope=self._authority,
                phase=phase,
                job=job,
                run=run,
                delegation=delegation,
            )
            if durable is not SEQUENTIAL_EXECUTION_CURRENT:
                return durable
            turn = self._require_turn_current(allow_cancellation=True)
            if phase is SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION and (
                turn is None or turn.state is not AgentSessionTurnState.CANCELLATION_REQUESTED
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            scope = self._profile.mounted_runtime.open_operation_scope()
            scope._run_while_active(lambda: self._read_composition(delegation, ()))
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

    def _require_model_grants(self, *, connection=None):
        for expected in (self._execution_facts.model_scope, self._execution_facts.context_scope):
            record, _ = SQLiteScopedPermissionGrantStore(
                self._connection if connection is None else connection
            ).get_current_with_event_revision(
                caller_plugin_id=self._execution_facts.caller_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=expected.schema_id,
                authority_scope_digest=expected.digest,
            )
            if (
                record is None
                or record.status is not ScopedPermissionGrantStatus.ACTIVE
                or canonical_json_bytes(record.authority_scope) != expected.payload_bytes
            ):
                raise FunctionToolSessionUnavailable("function_tool_session_grant_changed")

    def _require_exact_grant(self, capability, risk, authority, *, connection=None):
        record, _ = SQLiteScopedPermissionGrantStore(
            self._connection if connection is None else connection
        ).get_current_with_event_revision(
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

    def require_callback_admission_in_current_transaction(self, *, scope, role, callback_ordinal):
        self._transactions.require_active(scope)
        self._require_retained_role(role)
        self.read_current_boundary(scope, ())
        moves = tuple(self._runtime.list_moves_for_run(self._run.id))
        if (
            type(callback_ordinal) is not int
            or callback_ordinal != len(moves) + 1
            or any(move.state is not MoveState.COMPLETED for move in moves)
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_native_prefix_invalid")
        revision = self._rows().revision
        # Computer T1 reserves its allowance in the same transaction as the Move.
        return revision + 1 if role is SequentialMoveRole.COMPUTER_EXECUTION else revision

    def prepare_computer_operation(self, *, delegation, run_id, operation_id):
        self._check()
        with runtime_currentness_transaction(self._transactions) as scope:
            self.read_current_boundary(scope, ())
            if run_id != self._run.id or self._rows() != delegation:
                raise FunctionToolSessionUnavailable("function_tool_session_computer_changed")
        return self._scope._run_while_active(
            lambda: self._computer.prepare_computer_operation(
                delegation=delegation,
                run_id=run_id,
                operation_id=operation_id,
            )
        )

    def _require_retained_role(self, role):
        if role is SequentialMoveRole.MEMORY_RECALL:
            if self._memory is None:
                raise FunctionToolSessionUnavailable("function_tool_memory_unavailable")
            return
        if role is not SequentialMoveRole.COMPUTER_EXECUTION:
            self._require_native_role(role)

    def _require_native_role(self, role):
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
        try:
            self._affinity(run_id, binding_digest, worker_generation_id)
            self._require_native_role(role)
            self._require_live_worker(allow_ready=False)
            self._scope._run_while_active(lambda: self._read_boundary(()))
            self._model_move(move_id, callback_ordinal, MoveState.RUNNING, role=role)
            return None
        except FunctionToolSessionUnavailable:
            return "binding_changed"
        except Exception:
            return "outcome_unknown"

    def model_effect_currentness(
        self, *, run_id, move_id, callback_ordinal, binding_digest, worker_generation_id
    ):
        try:
            self._affinity(run_id, binding_digest, worker_generation_id)
            self._require_live_worker(allow_ready=False)
            self._scope._run_while_active(lambda: self._read_boundary(()))
            self._model_move(move_id, callback_ordinal, MoveState.RUNNING)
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
        return self._rows().revision

    def callback_delivery_is_current(self, *, role, callback_ordinal, move_id):
        try:
            self._check()
            if role is not SequentialMoveRole.MODEL_INFERENCE:
                self._require_retained_role(role)
            self._require_live_worker(allow_ready=False)
            with runtime_currentness_transaction(self._transactions) as scope:
                self.read_current_boundary(scope, ())
                terminal_state = MoveState.COMPLETED
                if role is SequentialMoveRole.MEMORY_RECALL:
                    move = self._runtime.get_move(move_id)
                    if move is not None and move.state is MoveState.FAILED:
                        # Return the exact failed receipt to the Memory adapter,
                        # which raises its fatal typed result without any payload.
                        terminal_state = MoveState.FAILED
                self._model_move(move_id, callback_ordinal, terminal_state, role=role)
            return True
        except Exception:
            return False

    def _model_move(self, move_id, ordinal, state, *, role=SequentialMoveRole.MODEL_INFERENCE):
        move = self._runtime.get_move(move_id)
        prefix = self._delegations.get_move_prefix(self._run.id)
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

    def _rows(self, *, allow_cancellation=False):
        self._check()
        job, run = self._runtime.get_job(self._job.id), self._runtime.get_run(self._run.id)
        delegation = self._delegations.get(self._delegation.delegation_id)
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
            or not _lineage_matches(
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
        self._require_turn_current(allow_cancellation=allow_cancellation)
        return delegation

    def _turn_cancellation_requested(self):
        if current_thread() is not self._thread:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed")
        with self._transactions.transaction():
            turn = self._require_turn_current(allow_cancellation=True)
        return turn is not None and turn.state is AgentSessionTurnState.CANCELLATION_REQUESTED

    def _require_turn_current(self, *, allow_cancellation=False, connection=None):
        turn = self._read_turn_claim(allow_cancellation=allow_cancellation, connection=connection)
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

    def _read_turn_claim(self, *, allow_cancellation=False, connection=None):
        # Legacy fixture Runs have no canonical association. Once present, the
        # immutable event prevents a projection edit from erasing this fence.
        try:
            rows = function_tool_turn_for_run(
                self._connection if connection is None else connection,
                job_id=self._job.id,
                run_id=self._run.id,
            )
            if rows is None:
                return None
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
            for attachment in turn.attachments:
                _require_input_artifact_graph(
                    self._connection if connection is None else connection,
                    app_home=self._profile.home,
                    turn_id=turn.turn_id,
                    attachment=attachment,
                )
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

    def _for_live_cancellation(self, connection, *, host, reservation):
        return _FunctionToolLiveCancellationCurrentness(self, connection, host, reservation)

    def __repr__(self):
        return "<private function-tool Run currentness>"

    def __copy__(self):
        raise TypeError("function_tool_session_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("function_tool_session_is_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("function_tool_session_is_nonserializable")


class _FunctionToolLiveCancellationCurrentness:
    """Inspect a requested revocation on the cancellation caller's transaction.

    Callback admission and terminal publication remain with the Run thread.
    This view accepts only the cancellation phase and the exact durable turn
    request; it retains no worker-dispatch or terminalization interface.
    """

    def __init__(self, source, connection, host, reservation):
        from .host_session import FunctionToolWorkerHostSession

        if (
            type(source) is not FunctionToolRunCurrentness
            or connection is source._connection
            or type(host) is not FunctionToolWorkerHostSession
            or host._currentness is not source
        ):
            raise FunctionToolSessionUnavailable("function_tool_cancellation_affinity_invalid")
        self._source, self._connection = source, connection
        self._host, self._reservation = host, reservation
        self._transactions = SQLiteUnitOfWork(connection)
        self._thread = current_thread()
        if not self._attempt_is_live():
            raise FunctionToolSessionUnavailable("function_tool_cancellation_affinity_invalid")

    def _attempt_is_live(self):
        state = self._host._execution_state()
        with state.condition:
            return (
                state.active_reservation is self._reservation
                and self._reservation is not None
                and self._reservation._publisher_thread_id == self._thread.ident
                and state.execution_phase in {"executing", "returned"}
                and not state.handoff_closed
                and not state.handoff_claimed
            )

    def inspect_lifecycle_currentness(self, *, phase, job, run, delegation):
        source = self._source
        if (
            current_thread() is not self._thread
            or phase is not SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION
            or not self._connection.in_transaction
            or not self._attempt_is_live()
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        # Worker return freezes callback admission. The exact already-reserved
        # cancellation must still revalidate and publish on its own transaction;
        # closing callbacks does not revoke this metadata-only handoff.
        operation = None
        try:
            durable = _inspect_lifecycle_durable_currentness(
                app_home=source._profile.home,
                captured_job=source._job,
                captured_run=source._run,
                captured_delegation=source._delegation,
                binding=source._binding,
                authority_scope=source._authority,
                phase=phase,
                job=job,
                run=run,
                delegation=delegation,
            )
            if durable is not SEQUENTIAL_EXECUTION_CURRENT:
                return durable
            turn = source._require_turn_current(
                allow_cancellation=True, connection=self._connection
            )
            if turn is None or turn.state is not AgentSessionTurnState.CANCELLATION_REQUESTED:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            operation = source._profile.mounted_runtime.open_operation_scope()
            operation._run_while_active(
                lambda: source._read_composition(
                    delegation, (), connection=self._connection, cancellation=True
                )
            )
            return SEQUENTIAL_EXECUTION_CURRENT
        except _FunctionToolCurrentnessReadUnavailable:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        except FunctionToolSessionUnavailable, PluginRuntimeOperationScopeUnavailable:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        finally:
            if operation is not None:
                operation.revoke()

    def __repr__(self):
        return "<private function-tool cancellation inspection>"
