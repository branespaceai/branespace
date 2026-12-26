"""Private ADR-125-to-ADR-124 response-construction operation adapter."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from threading import Lock
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _revalidate_sequential_response_construction_preflight,
    _SequentialResponseConstructionPreflightEvidence,
)
from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
    _SequentialRunResponseConstructionPlanSeal,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.http.construction.release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from branespace.app.services.construction_flows.claims import (
    _ConstructionFlowClaimRegistry,
)
from branespace.app.services.construction_flows.contracts import (
    _BoundConstructionGate,
    _BoundConstructionSink,
    _BoundConstructionSource,
    _ConstructionAuthorityPhase,
    _ConstructionHostAuthority,
    _ConstructionHostAuthorityCheck,
    _ConstructionSubjectSnapshot,
)
from branespace.app.services.construction_flows.coordinator import (
    _prepare_construction_flow,
    _PreparedConstructionFlow,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    agent_run_sequential_response_construction_authority_binding,
    agent_run_sequential_response_construction_host_role_revision,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    sequential_run_response_construction_plan_fingerprint,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    revalidate_sequential_run_response_construction_supervised_challenge,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_host_roles import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.construction_flows.executions import ConstructionFlowOutcome
from branespace.kernel.domain.construction_flows.plans import (
    SealedConstructionPlan,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionExecutionId,
    ConstructionGateVerdict,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)

from .operators import (
    _seal_response_construction_operators as _seal_operators,
)
from .planning import (
    _seal_operation_plan,
)
from .source import (
    _claim_strict_successful_sequential_response_construction_source,
    _SequentialPublicTextSubjectCodec,
    _SequentialResponseConstructionLifecycle,
    _SequentialResponseSourceAdapter,
    _StrictSequentialResponseConstructionSourceCustody,
)
from .validation import (
    _http_operation_input,
    _plan_matches_operation,
    _require_exact_operation_facts,
)

__all__: tuple[str, ...] = ()

_OPERATION_UNAVAILABLE = "sequential_response_construction_operation_unavailable"
_LOCAL_CLI_ADMISSION = object()
_LOCAL_HTTP_ADMISSION = object()
_VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=12_291,
    max_depth=8,
    max_string_utf8_bytes=1_048_576,
    max_array_items=4_096,
    max_integer_bits=64,
)


class SequentialResponseConstructionOperationUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(_OPERATION_UNAVAILABLE)


class SequentialResponseConstructionOperationConsumed(RuntimeError):
    def __init__(self) -> None:
        super().__init__("sequential_response_construction_operation_consumed")


class SequentialResponseConstructionOperationWithheld(RuntimeError):
    def __init__(self) -> None:
        super().__init__("sequential_response_construction_operation_withheld")


class _SequentialResponseConstructionCurrentness:
    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_http_release_authority",
        "_http_command_input",
        "_binding",
        "_challenge",
        "_origin_admission",
        "_plan",
        "_plan_seal",
        "_preflight",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        preflight: _SequentialResponseConstructionPreflightEvidence,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        consumed_challenge: SequentialRunResponseConstructionSupervisedChallenge,
        plan_seal: _SequentialRunResponseConstructionPlanSeal,
        origin_admission: object,
        http_release_authority: _SequentialHttpResponseConstructionStartReleaseCustody | None,
        http_command_input: SequentialHttpConstructionStartIdempotencyInput | None,
    ) -> None:
        self._app_home = app_home
        self._preflight = preflight
        self._binding = binding
        self._authority_scope = authority_scope
        self._challenge = consumed_challenge
        self._plan_seal = plan_seal
        self._origin_admission = origin_admission
        self._http_release_authority = http_release_authority
        self._http_command_input = http_command_input
        self._plan: SealedConstructionPlan | None = None
        self._require_exact_ceremony()

    def bind_plan(self, plan: SealedConstructionPlan) -> None:
        if type(plan) is not SealedConstructionPlan or self._plan is not None:
            raise ValueError
        self._plan = plan
        if self.current(plan) is not ConstructionAdmissionReason.CURRENT:
            self._plan = None
            raise ValueError

    def current(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        try:
            if type(plan) is not SealedConstructionPlan or plan is not self._plan:
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            preflight_reason = _revalidate_sequential_response_construction_preflight(
                self._preflight
            )
            if preflight_reason is not ConstructionAdmissionReason.CURRENT:
                return preflight_reason
            if not self._scope_is_exact():
                return ConstructionAdmissionReason.AUTHORITY_DENIED
            self._require_exact_ceremony()
            if not _plan_matches_operation(plan, context=self):
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            return ConstructionAdmissionReason.CURRENT
        except BaseException:
            return ConstructionAdmissionReason.UNAVAILABLE

    def revalidate(
        self,
        check: _ConstructionHostAuthorityCheck,
    ) -> ConstructionAdmissionReason:
        try:
            if (
                type(check) is not _ConstructionHostAuthorityCheck
                or check.plan is not self._plan
                or type(check.phase) is not _ConstructionAuthorityPhase
                or check.stage not in check.plan.stages
            ):
                return ConstructionAdmissionReason.IDENTITY_DRIFT
        except BaseException:
            return ConstructionAdmissionReason.UNAVAILABLE
        return self.current(check.plan)

    def admits_http_release_authority(self, value: object) -> bool:
        return (
            self._origin_admission is _LOCAL_HTTP_ADMISSION
            and type(value) is _SequentialHttpResponseConstructionStartReleaseCustody
            and value is self._http_release_authority
            and self._http_release_authority._admits_response_construction_operation(
                self._http_command_input  # type: ignore[arg-type]
            )
        )

    def admits_http_operation(
        self,
        *,
        release_authority: object,
        command_input: object,
    ) -> bool:
        """Recheck the caller's exact input and same live lane custody."""

        reconstructed = self._matching_http_operation_input(
            release_authority=release_authority,
            command_input=command_input,
        )
        return (
            reconstructed is not None
            and release_authority._admits_response_construction_operation(reconstructed)
        )

    def matches_http_operation_affinity(
        self,
        *,
        release_authority: object,
        command_input: object,
    ) -> bool:
        """Check exact identity without claiming that the live lane is current."""

        return (
            self._matching_http_operation_input(
                release_authority=release_authority,
                command_input=command_input,
            )
            is not None
        )

    def _matching_http_operation_input(
        self,
        *,
        release_authority: object,
        command_input: object,
    ) -> SequentialHttpConstructionStartIdempotencyInput | None:
        try:
            if (
                self._origin_admission is not _LOCAL_HTTP_ADMISSION
                or type(release_authority)
                is not _SequentialHttpResponseConstructionStartReleaseCustody
                or release_authority is not self._http_release_authority
                or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
                or type(self._http_command_input)
                is not SequentialHttpConstructionStartIdempotencyInput
            ):
                return None
            reconstructed = SequentialHttpConstructionStartIdempotencyInput(
                command_input.to_payload()
            )
            if reconstructed != command_input or reconstructed != self._http_command_input:
                return None
            return reconstructed
        except BaseException:
            return None

    def _scope_is_exact(self) -> bool:
        exact_binding = SequentialAgentRunBinding(self._binding.payload)
        exact_scope = SequentialAgentRunAuthorityScope(self._authority_scope.payload)
        initiator = AgentRunInitiator.for_local_operator(
            command_origin=self._preflight.command_origin
        )
        expected = sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=exact_binding,
            plan_commitment=self._challenge.payload["plan_commitment"],
        )
        return (
            exact_binding == self._binding
            and exact_scope == self._authority_scope
            and exact_scope == expected
            and exact_scope.digest == expected.digest
        )

    def _require_exact_ceremony(self) -> None:
        local_cli = self._origin_admission is _LOCAL_CLI_ADMISSION
        local_http = (
            self._origin_admission is _LOCAL_HTTP_ADMISSION
            and type(self._http_release_authority)
            is _SequentialHttpResponseConstructionStartReleaseCustody
            and type(self._http_command_input) is SequentialHttpConstructionStartIdempotencyInput
            and self._http_release_authority._admits_response_construction_operation(
                self._http_command_input
            )
        )
        if (
            not isinstance(self._app_home, Path)
            or type(self._preflight) is not _SequentialResponseConstructionPreflightEvidence
            or type(self._binding) is not SequentialAgentRunBinding
            or type(self._authority_scope) is not SequentialAgentRunAuthorityScope
            or type(self._challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or type(self._plan_seal) is not _SequentialRunResponseConstructionPlanSeal
            or not (local_cli or local_http)
            or self._preflight.command_origin
            != (LOCAL_CLI_COMMAND_ORIGIN if local_cli else LOCAL_HTTP_COMMAND_ORIGIN)
            or (local_cli and self._http_release_authority is not None)
            or (local_cli and self._http_command_input is not None)
            or self._preflight._runtime_fence.app_home != self._app_home
            or agent_run_sequential_response_construction_host_role_revision()
            != AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION
        ):
            raise ValueError
        challenge = revalidate_sequential_run_response_construction_supervised_challenge(
            self._challenge
        )
        if (
            challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
            or challenge.payload["command_origin"] != self._preflight.command_origin
            or challenge.payload["authority_scope"] != f"app_home:{self._app_home}"
            or challenge.payload["agent_binding_digest"] != self._binding.digest
            or challenge.payload["response_construction"] != self._preflight.display.payload
            or challenge.payload["response_construction_display_digest"]
            != self._preflight.display_digest
            or self._plan_seal.plan_commitment != challenge.payload["plan_commitment"]
            or self._plan_seal.fingerprint != challenge.payload["fingerprint"]
            or self._plan_seal.display_digest
            != challenge.payload["response_construction_display_digest"]
            or self._plan_seal.fingerprint
            != sequential_run_response_construction_plan_fingerprint(
                self._plan_seal.plan_commitment
            )
            or not self._scope_is_exact()
        ):
            raise ValueError


class _SequentialPublicResponseGateAdapter:
    __slots__ = ("_codec", "_currentness", "_plan", "binding")

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        codec: _SequentialPublicTextSubjectCodec,
        currentness: _SequentialResponseConstructionCurrentness,
    ) -> None:
        if (
            type(plan) is not SealedConstructionPlan
            or type(codec) is not _SequentialPublicTextSubjectCodec
            or type(currentness) is not _SequentialResponseConstructionCurrentness
        ):
            raise ValueError
        self.binding = plan.gate
        self._plan = plan
        self._codec = codec
        self._currentness = currentness

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        if plan is not self._plan or plan.gate is not self.binding:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return self._currentness.current(plan)

    def evaluate(self, snapshot: _ConstructionSubjectSnapshot) -> ConstructionGateVerdict:
        self._codec.validate_snapshot(snapshot)
        if self._currentness.current(self._plan) is not ConstructionAdmissionReason.CURRENT:
            snapshot = None  # type: ignore[assignment]
            self = None  # type: ignore[assignment]
            raise RuntimeError("public response gate is unavailable.")
        return ConstructionGateVerdict.ALLOW


class _SequentialResponseConstructionSinkSlot:
    __slots__ = ("_adapter", "_currentness", "_lock", "_plan", "binding")

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        currentness: _SequentialResponseConstructionCurrentness,
    ) -> None:
        self.binding = plan.sink
        self._plan = plan
        self._currentness = currentness
        self._lock = Lock()
        self._adapter: object | None = None

    def install(self, adapter: object) -> None:
        with self._lock:
            if (
                self._adapter is not None
                or getattr(adapter, "binding", None) is not self.binding
                or not callable(getattr(adapter, "revalidate", None))
                or not callable(getattr(adapter, "claim_and_consume", None))
            ):
                raise ValueError
            self._adapter = adapter

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        with self._lock:
            if plan is not self._plan or plan.sink is not self.binding:
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            adapter = self._adapter
        if adapter is None:
            return self._currentness.current(plan)
        try:
            return adapter.revalidate(plan)  # type: ignore[attr-defined,no-any-return]
        except BaseException:
            return ConstructionAdmissionReason.UNAVAILABLE

    def claim_and_consume(self, **values: object):
        with self._lock:
            adapter = self._adapter
        if adapter is None:
            raise RuntimeError("response-construction sink is unavailable.")
        return adapter.claim_and_consume(**values)  # type: ignore[attr-defined]


class _PreparedSequentialResponseConstructionOperation:
    __slots__ = (
        "_codec",
        "_consumed",
        "_currentness",
        "_execution_id",
        "_lifecycle",
        "_lock",
        "_plan",
        "_prepared",
        "_publication_destination_seal",
        "_sink_slot",
        "_source",
    )

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        execution_id: ConstructionExecutionId,
        source: _BoundConstructionSource,
        prepared: _PreparedConstructionFlow,
        sink_slot: _SequentialResponseConstructionSinkSlot,
        codec: _SequentialPublicTextSubjectCodec,
        currentness: _SequentialResponseConstructionCurrentness,
        lifecycle: _SequentialResponseConstructionLifecycle,
        publication_destination_seal: object | None = None,
    ) -> None:
        if (
            type(execution_id) is not ConstructionExecutionId
            or type(prepared) is not _PreparedConstructionFlow
            or type(sink_slot) is not _SequentialResponseConstructionSinkSlot
        ):
            raise SequentialResponseConstructionOperationUnavailable
        self._plan = plan
        self._execution_id = execution_id
        self._source = source
        self._prepared = prepared
        self._sink_slot = sink_slot
        self._codec = codec
        self._currentness = currentness
        self._lifecycle = lifecycle
        self._publication_destination_seal = publication_destination_seal
        self._lock = Lock()
        self._consumed = False

    @property
    def _sink_plan(self) -> SealedConstructionPlan:
        return self._plan

    @property
    def _sink_lifecycle(self) -> _SequentialResponseConstructionLifecycle:
        return self._lifecycle

    @property
    def _sink_execution_id(self) -> ConstructionExecutionId:
        return self._execution_id

    @property
    def _sink_codec(self) -> _SequentialPublicTextSubjectCodec:
        return self._codec

    @property
    def _sink_currentness(self) -> _SequentialResponseConstructionCurrentness:
        return self._currentness

    def _evaluate_with_sink(self, sink_adapter: object) -> ConstructionFlowOutcome:
        with self._lock:
            if self._consumed:
                del self, sink_adapter
                raise SequentialResponseConstructionOperationConsumed
            self._consumed = True
            outcome: ConstructionFlowOutcome | None = None
            failed = False
            try:
                self._sink_slot.install(sink_adapter)
                outcome = self._prepared.evaluate()
            except BaseException:
                failed = True
            with suppress(BaseException):
                self._source.adapter.revoke()
            sink_adapter = None
            if failed or outcome is None:
                outcome = None
                self = None  # type: ignore[assignment]
                raise SequentialResponseConstructionOperationUnavailable
            return outcome

    def __copy__(self) -> NoReturn:
        with suppress(BaseException):
            self._source.adapter.revoke()
        self = None  # type: ignore[assignment]
        raise SequentialResponseConstructionOperationUnavailable

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        with suppress(BaseException):
            self._source.adapter.revoke()
        self = None  # type: ignore[assignment]
        raise SequentialResponseConstructionOperationUnavailable

    def __reduce__(self) -> NoReturn:
        with suppress(BaseException):
            self._source.adapter.revoke()
        self = None  # type: ignore[assignment]
        raise SequentialResponseConstructionOperationUnavailable

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        with suppress(BaseException):
            self._source.adapter.revoke()
        self = None  # type: ignore[assignment]
        raise SequentialResponseConstructionOperationUnavailable


def _prepare_sequential_response_construction_operation(
    *,
    live_custody: SequentialRunResponseConstructionConsumedLiveCustody,
    execution: SequentialAgentRunExecutionResult,
    destination: object,
) -> None:
    try:
        if (
            _prepare_admitted_sequential_response_construction_operation(
                live_custody=live_custody,
                execution=execution,
                origin_admission=_LOCAL_CLI_ADMISSION,
                http_release_authority=None,
                operation_destination=destination,
            )
            is not None
        ):
            raise SequentialResponseConstructionOperationUnavailable from None
    finally:
        del live_custody, execution, destination


def _prepare_local_http_sequential_response_construction_operation(
    *,
    live_custody: SequentialRunResponseConstructionConsumedLiveCustody,
    execution: SequentialAgentRunExecutionResult,
    http_release_authority: _SequentialHttpResponseConstructionStartReleaseCustody,
    destination: object,
) -> None:
    from branespace.app.services.agents.runs.sequential.construction.local_http.destination import (
        _LocalHttpSequentialResponseConstructionDestination,
    )

    if (
        type(http_release_authority) is not _SequentialHttpResponseConstructionStartReleaseCustody
        or type(destination) is not _LocalHttpSequentialResponseConstructionDestination
    ):
        del live_custody, execution, http_release_authority, destination
        raise SequentialResponseConstructionOperationUnavailable from None
    try:
        destination._require_operation_factory_inputs(
            live=live_custody,
            release_custody=http_release_authority,
        )
        if (
            _prepare_admitted_sequential_response_construction_operation(
                live_custody=live_custody,
                execution=execution,
                origin_admission=_LOCAL_HTTP_ADMISSION,
                http_release_authority=http_release_authority,
                operation_destination=destination,
            )
            is not None
        ):
            raise SequentialResponseConstructionOperationUnavailable from None
    finally:
        del live_custody, execution, destination, http_release_authority


def _prepare_admitted_sequential_response_construction_operation(
    *,
    live_custody: SequentialRunResponseConstructionConsumedLiveCustody,
    execution: SequentialAgentRunExecutionResult,
    origin_admission: object,
    http_release_authority: _SequentialHttpResponseConstructionStartReleaseCustody | None,
    operation_destination: object | None,
) -> _PreparedSequentialResponseConstructionOperation | None:
    operation: _PreparedSequentialResponseConstructionOperation | None = None
    source_custody: _StrictSequentialResponseConstructionSourceCustody | None = None
    publication_live = live_custody
    failed = False
    try:
        if origin_admission is _LOCAL_CLI_ADMISSION:
            from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.result import (
                _LocalCliSequentialResponseConstructionProductionResultHandoff,
            )

            if (
                type(operation_destination)
                is not _LocalCliSequentialResponseConstructionProductionResultHandoff
            ):
                raise ValueError
        elif origin_admission is _LOCAL_HTTP_ADMISSION:
            from branespace.app.services.agents.runs.sequential.construction.local_http.destination import (
                _LocalHttpSequentialResponseConstructionDestination,
            )

            if (
                type(operation_destination)
                is not _LocalHttpSequentialResponseConstructionDestination
            ):
                raise ValueError
            operation_destination._require_operation_factory_inputs(
                live=publication_live,
                release_custody=http_release_authority,
            )
        else:
            raise ValueError
        if type(live_custody) is not SequentialRunResponseConstructionConsumedLiveCustody:
            raise ValueError
        operation_seal = live_custody._claim_for_response_construction()
        live_custody = None  # type: ignore[assignment]
        operation_facts = operation_seal._claim_for_operation_adapter()
        operation_seal = None  # type: ignore[assignment]
        _require_exact_operation_facts(operation_facts)
        http_command_input = (
            _http_operation_input(operation_facts)
            if origin_admission is _LOCAL_HTTP_ADMISSION
            else None
        )
        inspection_reader = operation_facts.inspection_reader
        app_home = operation_facts.app_home
        preflight = operation_facts.preflight
        binding = operation_facts.binding
        authority_scope = operation_facts.authority_scope
        consumed_challenge = operation_facts.consumed_challenge
        plan_seal = operation_facts.plan_seal
        operation_facts = None  # type: ignore[assignment]
        currentness = _SequentialResponseConstructionCurrentness(
            app_home=app_home,
            preflight=preflight,
            binding=binding,
            authority_scope=authority_scope,
            consumed_challenge=consumed_challenge,
            plan_seal=plan_seal,
            origin_admission=origin_admission,
            http_release_authority=http_release_authority,
            http_command_input=http_command_input,
        )
        plan = _seal_operation_plan(
            invocation_id=currentness._challenge.payload["invocation_id"],
            preflight=preflight,
            authority_scope=authority_scope,
        )
        currentness.bind_plan(plan)
        codec = _SequentialPublicTextSubjectCodec()
        authority = _ConstructionHostAuthority(
            initiator=plan.initiator,
            binding=agent_run_sequential_response_construction_authority_binding(authority_scope),
            revalidator=currentness,
        )
        operators = _seal_operators(
            plan=plan,
            preflight=preflight,
            codec=codec,
            authority=authority,
        )
        ceremony = currentness._challenge.payload
        source_custody = _claim_strict_successful_sequential_response_construction_source(
            inspection_reader=inspection_reader,
            invocation_id=ceremony["invocation_id"],
            memory_mode=ceremony["memory_mode"],
            consumed_challenge=consumed_challenge,
            execution=execution,
        )
        execution_id = source_custody.construction_execution_id()
        source_adapter = _SequentialResponseSourceAdapter(
            binding=plan.source,
            _plan=plan,
            _custody=source_custody,
            _currentness=currentness,
        )
        gate_adapter = _SequentialPublicResponseGateAdapter(
            plan=plan,
            codec=codec,
            currentness=currentness,
        )
        source = _BoundConstructionSource(plan.source, source_adapter)
        gate = _BoundConstructionGate(plan.gate, gate_adapter)
        sink_slot = _SequentialResponseConstructionSinkSlot(
            plan=plan,
            currentness=currentness,
        )
        prepared = _prepare_construction_flow(
            plan=plan,
            execution_id=execution_id,
            source=source,
            operators=operators,
            gate=gate,
            sink=_BoundConstructionSink(plan.sink, sink_slot),
            codec=codec,
            claims=_ConstructionFlowClaimRegistry(),
            runtime_fence=preflight._runtime_fence,
        )
        operation = _PreparedSequentialResponseConstructionOperation(
            plan=plan,
            execution_id=execution_id,
            source=source,
            prepared=prepared,
            sink_slot=sink_slot,
            codec=codec,
            currentness=currentness,
            lifecycle=source_custody.lifecycle,
            publication_destination_seal=(
                None
                if operation_destination is None
                else operation_destination._operation_factory_seal(live=publication_live)
            ),
        )
        if operation_destination is not None:
            operation_destination._deposit_operation(
                live=publication_live,
                operation=operation,
            )
            operation_destination._publish_operation(live=publication_live)
    except BaseException:
        if (
            operation_destination is not None
            and operation is not None
            and operation_destination._recover_operation_publication(
                live=publication_live,
                operation=operation,
            )
        ):
            live_custody = None  # type: ignore[assignment]
            publication_live = None  # type: ignore[assignment]
            http_release_authority = None
            execution = None  # type: ignore[assignment]
            source_custody = None
            return None
        failed = True
    if failed or operation is None:
        del publication_live, operation_destination
        inspection_reader = None
        live_custody = None  # type: ignore[assignment]
        http_release_authority = None
        http_command_input = None
        operation_seal = None  # type: ignore[assignment]
        operation_facts = None  # type: ignore[assignment]
        withheld = source_custody is not None
        if source_custody is not None:
            with suppress(BaseException):
                source_custody.revoke()
        app_home = None  # type: ignore[assignment]
        preflight = None  # type: ignore[assignment]
        binding = None  # type: ignore[assignment]
        authority_scope = None  # type: ignore[assignment]
        consumed_challenge = None  # type: ignore[assignment]
        plan_seal = None  # type: ignore[assignment]
        currentness = plan = codec = authority = operators = ceremony = None
        execution_id = source_adapter = gate_adapter = source = gate = None
        sink_slot = prepared = operation = None
        source_custody = None
        execution = None  # type: ignore[assignment]
        if withheld:
            raise SequentialResponseConstructionOperationWithheld
        raise SequentialResponseConstructionOperationUnavailable
    live_custody = None  # type: ignore[assignment]
    http_release_authority = None
    http_command_input = None
    operation_seal = None  # type: ignore[assignment]
    operation_facts = None  # type: ignore[assignment]
    execution = None  # type: ignore[assignment]
    source_custody = None
    publication_live = None  # type: ignore[assignment]
    return None
