from __future__ import annotations

import os
from threading import RLock, current_thread
from typing import Any, NoReturn

from branespace.app.services.agent_runs.sequential import (
    response_construction_local_cli_result_retention as _retention,
)  # noqa: E501
from branespace.app.services.agent_runs.sequential import (
    response_construction_local_cli_result_retention_facade as _retention_facade,
)  # noqa: E501
from branespace.app.services.agent_runs.sequential import (
    response_construction_local_cli_runtime_fence_settlement as _settlement,
)  # noqa: E501
from branespace.app.services.computer_executions.process_gate_primitives import (
    ComputerExecutionProcessGateShutdownResult,
)
from branespace.app.services.computer_executions.process_gates import ComputerExecutionProcessGates
from branespace.app.services.plugin_runtime.mount import (
    MountedPluginRuntime,
    _MountedPluginRuntimeStopBinding,
    _require_mounted_plugin_runtime_stop_evidence,
    _require_mounted_plugin_runtime_stop_scope,
)
from branespace.app.services.plugin_runtime.scopes import (
    PluginRuntimeOperationScope,
    _PluginRuntimeStopEvidence,
)

_RetentionBinding = _retention._LocalCliSequentialResponseConstructionResultRetentionBinding
_RetentionVerifier = _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier
_RetainedReceipt = _retention._RuntimeFenceResultRetainedReceipt
_finish_exact_process_gates = _settlement._finish_exact_process_gates
_require_local_cli_sequential_response_construction_process_gates = (
    _settlement._require_local_cli_sequential_response_construction_process_gates
)  # noqa: E501
_require_local_cli_sequential_response_construction_runtime_scope = (
    _settlement._require_local_cli_sequential_response_construction_runtime_scope
)  # noqa: E501
_revoke_scope = _settlement._revoke_scope
_shutdown_complete = _settlement._shutdown_complete
_stop_exact_runtime = _settlement._stop_exact_runtime
_ack_result_retained = _retention_facade._acknowledge_local_cli_sequential_response_construction_result_retained_by_runtime_fence  # noqa: E501
_claim_result_retained = _retention_facade._claim_local_cli_sequential_response_construction_result_retained_for_runtime_fence  # noqa: E501
_require_result_destination = _retention_facade._require_local_cli_sequential_response_construction_result_retention_destination  # noqa: E501
_same_identities = _retention._same_identities

# fmt: off
_BINDING_GUARD, _DESTINATION_GUARD, _EVIDENCE_GUARD, _UNAVAILABLE = object(), object(), object(), "selected v2 local.cli runtime fence is unavailable."  # noqa: E501
_RUNTIME_BINDING_SCRUB = ("_owner", "_mounted_runtime", "_runtime_stop_binding", "_runtime_scope", "_process_gates")
_DESTINATION_BINDING_SCRUB = ("_binding", "_bootstrap_retention_verifier", "_result_destination", "_retention_binding", "_retention_verifier")  # noqa: E501
_EVIDENCE_SCRUB = ("_owner", "_binding", "_destination_binding", "_runtime_stop_evidence", "_shutdown_result")
# fmt: on


class _Noncopyable:
    __slots__ = ()

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None


class _ImmutableNoncopyable(_Noncopyable):
    __slots__ = ()

    def __repr__(self) -> str:
        return self._REPR

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError(_UNAVAILABLE) from None


class _LocalCliSequentialResponseConstructionRuntimeBinding(_ImmutableNoncopyable):
    _REPR = "<selected v2 local.cli runtime binding>"
    __slots__ = (
        "_mounted_runtime",
        "_owner",
        "_owner_seal",
        "_process_gates",
        "_runtime_scope",
        "_runtime_stop_binding",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        owner: _LocalCliSequentialResponseConstructionRuntimeFenceOwner,
        mounted_runtime: MountedPluginRuntime,
        runtime_stop_binding: _MountedPluginRuntimeStopBinding,
        runtime_scope: PluginRuntimeOperationScope,
        process_gates: ComputerExecutionProcessGates,
    ) -> None:
        if (
            _guard is not _BINDING_GUARD
            or type(owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_stop_binding) is not _MountedPluginRuntimeStopBinding
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or type(process_gates) is not ComputerExecutionProcessGates
            or runtime_scope.active is not True
        ):
            del _guard, owner, mounted_runtime
            del runtime_stop_binding, runtime_scope, process_gates
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_owner", owner)
        object.__setattr__(self, "_owner_seal", owner._owner_seal)
        object.__setattr__(self, "_mounted_runtime", mounted_runtime)
        object.__setattr__(self, "_runtime_stop_binding", runtime_stop_binding)
        object.__setattr__(self, "_runtime_scope", runtime_scope)
        object.__setattr__(self, "_process_gates", process_gates)


class _LocalCliSequentialResponseConstructionResultDestinationBinding(_ImmutableNoncopyable):
    _REPR = "<selected v2 local.cli result destination binding>"
    __slots__ = (
        "_binding",
        "_bootstrap_retention_verifier",
        "_owner",
        "_owner_seal",
        "_result_destination",
        "_retention_binding",
        "_retention_destination_published",
        "_retention_verifier",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        owner: _LocalCliSequentialResponseConstructionRuntimeFenceOwner,
        binding: _LocalCliSequentialResponseConstructionRuntimeBinding,
        result_destination: object,
        retention_binding: _RetentionBinding,
        bootstrap_retention_verifier: _RetentionVerifier,
    ) -> None:
        if (
            _guard is not _DESTINATION_GUARD
            or type(owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner
            or binding is not owner._binding
            or result_destination is not owner._result_destination
            or type(retention_binding) is not _RetentionBinding
            or retention_binding._result_destination is not result_destination
            or type(bootstrap_retention_verifier) is not _RetentionVerifier
            or retention_binding._verifier is not bootstrap_retention_verifier
        ):
            del _guard, owner, binding
            del result_destination, retention_binding, bootstrap_retention_verifier
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_owner", owner)
        object.__setattr__(self, "_owner_seal", owner._owner_seal)
        object.__setattr__(self, "_binding", binding)
        object.__setattr__(self, "_result_destination", result_destination)
        object.__setattr__(self, "_retention_binding", retention_binding)
        object.__setattr__(self, "_bootstrap_retention_verifier", bootstrap_retention_verifier)
        object.__setattr__(self, "_retention_destination_published", False)
        object.__setattr__(self, "_retention_verifier", None)

    def _deposit_result_retention_verifier(
        self,
        *,
        bootstrap_verifier: object,
        fence_verifier: object,
        retention_binding: object,
    ) -> None:
        owner = self._owner
        if type(owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner:
            raise RuntimeError(_UNAVAILABLE) from None
        owner._require_owner()
        if (
            type(bootstrap_verifier) is not _RetentionVerifier
            or type(fence_verifier) is not _RetentionVerifier
            or bootstrap_verifier is fence_verifier
            or bootstrap_verifier._state is not fence_verifier._state
            or type(retention_binding) is not _RetentionBinding
        ):
            raise TypeError(_UNAVAILABLE) from None
        with owner._lock:
            owner._require_owner()
            retained = self._retention_verifier
            if (
                self is not owner._destination_binding
                or self._owner_seal is not owner._owner_seal
                or bootstrap_verifier is not self._bootstrap_retention_verifier
                or retention_binding is not self._retention_binding
                or retention_binding._verifier is not fence_verifier
                or (retained is not None and retained is not fence_verifier)
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            object.__setattr__(self, "_retention_verifier", fence_verifier)


class _LocalCliSequentialResponseConstructionRuntimeFencedEvidence(_ImmutableNoncopyable):
    _REPR = "<selected v2 local.cli runtime-fenced evidence>"
    __slots__ = (
        "_binding",
        "_destination_binding",
        "_owner",
        "_owner_seal",
        "_runtime_stop_evidence",
        "_shutdown_result",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        owner: _LocalCliSequentialResponseConstructionRuntimeFenceOwner,
        binding: _LocalCliSequentialResponseConstructionRuntimeBinding,
        destination_binding: _LocalCliSequentialResponseConstructionResultDestinationBinding,
        shutdown_result: ComputerExecutionProcessGateShutdownResult,
        runtime_stop_evidence: _PluginRuntimeStopEvidence,
    ) -> None:
        if (
            _guard is not _EVIDENCE_GUARD
            or binding is not owner._binding
            or destination_binding is not owner._destination_binding
            or type(shutdown_result) is not ComputerExecutionProcessGateShutdownResult
            or not _shutdown_complete(shutdown_result)
            or type(runtime_stop_evidence) is not _PluginRuntimeStopEvidence
        ):
            del _guard, owner, binding
            del destination_binding, shutdown_result, runtime_stop_evidence
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_owner", owner)
        object.__setattr__(self, "_owner_seal", owner._owner_seal)
        object.__setattr__(self, "_binding", binding)
        object.__setattr__(self, "_destination_binding", destination_binding)
        object.__setattr__(self, "_shutdown_result", shutdown_result)
        object.__setattr__(self, "_runtime_stop_evidence", runtime_stop_evidence)


class _LocalCliSequentialResponseConstructionRuntimeFenceOwner(_Noncopyable):
    __slots__ = (
        "_ack_record",
        "_ack_retention_material",
        "_acknowledged",
        "_bind_inputs",
        "_binding",
        "_destination_binding",
        "_evidence",
        "_evidence_claimed",
        "_lock",
        "_owner_seal",
        "_owner_thread",
        "_process_id",
        "_result_destination",
        "_runtime_stop_evidence",
        "_shutdown_result",
    )
    __hash__ = None

    def __init__(self) -> None:
        self._process_id = os.getpid()
        self._owner_thread = current_thread()
        self._owner_seal = object()
        self._lock = RLock()
        self._bind_inputs = None
        self._binding = None
        self._destination_binding = None
        self._result_destination = None
        self._shutdown_result = None
        self._runtime_stop_evidence = None
        self._evidence = None
        self._evidence_claimed = False
        self._ack_record = None
        self._ack_retention_material = None
        self._acknowledged = False

    def _bind(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
        process_gates: ComputerExecutionProcessGates,
    ) -> _LocalCliSequentialResponseConstructionRuntimeBinding:
        self._require_owner()
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(process_gates) is not ComputerExecutionProcessGates
        ):
            raise TypeError(_UNAVAILABLE) from None
        with self._lock:
            self._require_owner()
            inputs = self._bind_inputs
            if inputs is None:
                self._bind_inputs = (mounted_runtime, process_gates)
            elif not _same_identities(inputs, (mounted_runtime, process_gates)):
                raise RuntimeError(_UNAVAILABLE) from None
            binding = self._binding
            if binding is not None:
                self._require_binding(binding)
                return binding
        runtime_stop_binding = mounted_runtime._open_stop_binding()
        runtime_scope = _require_mounted_plugin_runtime_stop_scope(
            mounted_runtime=mounted_runtime,
            binding=runtime_stop_binding,
        )
        candidate = _LocalCliSequentialResponseConstructionRuntimeBinding(
            _guard=_BINDING_GUARD,
            owner=self,
            mounted_runtime=mounted_runtime,
            runtime_stop_binding=runtime_stop_binding,
            runtime_scope=runtime_scope,
            process_gates=process_gates,
        )
        with self._lock:
            self._require_owner()
            binding = self._binding
            if binding is None:
                self._binding = candidate
                return candidate
            self._require_binding(binding)
            return binding

    def _settle(
        self,
        *,
        binding: _LocalCliSequentialResponseConstructionRuntimeBinding,
        destination_binding: _LocalCliSequentialResponseConstructionResultDestinationBinding,
        mounted_runtime: MountedPluginRuntime,
        runtime_scope: PluginRuntimeOperationScope,
        process_gates: ComputerExecutionProcessGates,
    ) -> bool:
        self._require_exact_inputs(
            binding=binding,
            destination_binding=destination_binding,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            process_gates=process_gates,
        )
        with self._lock:
            if self._acknowledged:
                raise RuntimeError(_UNAVAILABLE) from None
            if self._evidence is not None:
                return True
            shutdown = self._shutdown_result
        if shutdown is None:
            shutdown = _finish_exact_process_gates(process_gates)
            if shutdown is None:
                return False
            with self._lock:
                self._require_owner()
                if self._shutdown_result is None:
                    self._shutdown_result = shutdown
                elif self._shutdown_result is not shutdown:
                    shutdown = self._shutdown_result
        if not _revoke_scope(runtime_scope):
            return False
        with self._lock:
            runtime_stop_evidence = self._runtime_stop_evidence
        if runtime_stop_evidence is None:
            runtime_stop_evidence = _stop_exact_runtime(
                mounted_runtime,
                runtime_stop_binding=binding._runtime_stop_binding,
            )
            if runtime_stop_evidence is None:
                return False
            with self._lock:
                self._require_owner()
                if self._runtime_stop_evidence is None:
                    self._runtime_stop_evidence = runtime_stop_evidence
                elif self._runtime_stop_evidence is not runtime_stop_evidence:
                    return False
        with self._lock:
            self._require_owner()
            if self._evidence is None:
                self._evidence = _LocalCliSequentialResponseConstructionRuntimeFencedEvidence(
                    _guard=_EVIDENCE_GUARD,
                    owner=self,
                    binding=binding,
                    destination_binding=destination_binding,
                    shutdown_result=shutdown,
                    runtime_stop_evidence=runtime_stop_evidence,
                )
            return True

    def _claim_fenced_evidence(
        self,
        *,
        binding: _LocalCliSequentialResponseConstructionRuntimeBinding,
        destination_binding: _LocalCliSequentialResponseConstructionResultDestinationBinding,
    ) -> _LocalCliSequentialResponseConstructionRuntimeFencedEvidence:
        self._require_owner()
        with self._lock:
            self._require_owner()
            evidence = self._evidence
            if (
                self._acknowledged
                or binding is not self._binding
                or destination_binding is not self._destination_binding
                or type(evidence)
                is not _LocalCliSequentialResponseConstructionRuntimeFencedEvidence
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._evidence_claimed = True
            return evidence

    def _acknowledge_fenced_evidence(
        self,
        *,
        binding: _LocalCliSequentialResponseConstructionRuntimeBinding,
        destination_binding: _LocalCliSequentialResponseConstructionResultDestinationBinding,
        evidence: _LocalCliSequentialResponseConstructionRuntimeFencedEvidence,
        result_retained_receipt: _RetainedReceipt,
    ) -> None:
        self._require_owner()
        arguments = (binding, destination_binding, evidence, result_retained_receipt)
        with self._lock:
            self._require_owner()
            if self._acknowledged:
                if _same_identities(self._ack_record, arguments):
                    self._scrub_acknowledged()
                    return
                raise RuntimeError(_UNAVAILABLE) from None
            first_claim = self._ack_record is None
            if first_claim:
                self._require_claimed_evidence(
                    binding=binding,
                    destination_binding=destination_binding,
                    evidence=evidence,
                )
            elif not _same_identities(self._ack_record, arguments):
                raise RuntimeError(_UNAVAILABLE) from None
            retention_material = self._ack_retention_material
            if first_claim:
                retention_verifier = destination_binding._retention_verifier
                retention_binding = destination_binding._retention_binding
            elif type(retention_material) is tuple and len(retention_material) == 2:
                retention_verifier, retention_binding = retention_material
            else:
                raise RuntimeError(_UNAVAILABLE) from None
        if first_claim:
            _claim_result_retained(
                retention_verifier,
                fence_owner=self,
                evidence=evidence,
                receipt=result_retained_receipt,
                expected_retention_binding=retention_binding,
                expected_destination_binding=destination_binding,
            )
            with self._lock:
                self._require_owner()
                if self._ack_record is None:
                    self._require_claimed_evidence(
                        binding=binding,
                        destination_binding=destination_binding,
                        evidence=evidence,
                    )
                    retention_material = (retention_verifier, retention_binding)
                    if self._ack_retention_material is None:
                        self._ack_retention_material = retention_material
                    elif not _same_identities(
                        self._ack_retention_material,
                        retention_material,
                    ):
                        raise RuntimeError(_UNAVAILABLE) from None
                    self._ack_record = arguments
                elif not _same_identities(self._ack_record, arguments):
                    raise RuntimeError(_UNAVAILABLE) from None
        _ack_result_retained(
            retention_verifier,
            fence_owner=self,
            evidence=evidence,
            receipt=result_retained_receipt,
            expected_retention_binding=retention_binding,
            expected_destination_binding=destination_binding,
        )
        with self._lock:
            self._require_owner()
            if not _same_identities(self._ack_record, arguments):
                raise RuntimeError(_UNAVAILABLE) from None
            self._acknowledged = True
            self._scrub_acknowledged()

    def _require_binding(self, binding: object) -> None:
        if (
            type(binding) is not _LocalCliSequentialResponseConstructionRuntimeBinding
            or binding._owner is not self
            or binding._owner_seal is not self._owner_seal
        ):
            raise RuntimeError(_UNAVAILABLE) from None

    def _require_exact_inputs(
        self,
        *,
        binding: object,
        destination_binding: object,
        mounted_runtime: object,
        runtime_scope: object,
        process_gates: object,
    ) -> None:
        self._require_owner()
        with self._lock:
            self._require_owner()
            self._require_binding(binding)
            if (
                binding is not self._binding
                or destination_binding is not self._destination_binding
                or type(destination_binding)
                is not _LocalCliSequentialResponseConstructionResultDestinationBinding
                or mounted_runtime is not binding._mounted_runtime
                or runtime_scope is not binding._runtime_scope
                or process_gates is not binding._process_gates
                or destination_binding._binding is not binding
                or destination_binding._owner_seal is not self._owner_seal
                or destination_binding._result_destination is not self._result_destination
                or destination_binding._bootstrap_retention_verifier is not None
                or destination_binding._retention_destination_published is not True
                or type(destination_binding._retention_verifier) is not _RetentionVerifier
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            _require_result_destination(
                destination_binding._retention_binding,
                expected_runtime_binding=binding,
                expected_fence_owner_seal=self._owner_seal,
                expected_destination_binding=destination_binding,
                expected_result_destination=self._result_destination,
            )

    def _require_claimed_evidence(
        self,
        *,
        binding: object,
        destination_binding: object,
        evidence: object,
    ) -> None:
        if (
            not self._evidence_claimed
            or binding is not self._binding
            or destination_binding is not self._destination_binding
            or evidence is not self._evidence
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        _require_fenced_locked(self, evidence=evidence)

    def _scrub_acknowledged(self) -> None:
        binding, destination_binding, evidence, _receipt = self._ack_record
        for value, names in (
            (binding, _RUNTIME_BINDING_SCRUB),
            (destination_binding, _DESTINATION_BINDING_SCRUB),
            (evidence, _EVIDENCE_SCRUB),
        ):
            for name in names:
                object.__setattr__(value, name, None)
        self._bind_inputs = None
        self._binding = None
        self._destination_binding = None
        self._result_destination = None
        self._shutdown_result = None
        self._runtime_stop_evidence = None
        self._evidence = None
        self._evidence_claimed = False
        self._ack_retention_material = None

    def _require_owner(self) -> None:
        if os.getpid() != self._process_id or current_thread() is not self._owner_thread:
            raise RuntimeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        state = "acknowledged" if self._acknowledged else "retained"
        return f"<selected v2 local.cli runtime fence state={state}>"


def _open_local_cli_sequential_response_construction_runtime_fence():
    return _LocalCliSequentialResponseConstructionRuntimeFenceOwner()


def _bind_local_cli_sequential_response_construction_result_destination(
    binding: object,
    *,
    destination: object,
) -> _LocalCliSequentialResponseConstructionResultDestinationBinding:
    from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result import (
        _LocalCliSequentialResponseConstructionProductionResultHandoff,
    )

    if type(binding) is not _LocalCliSequentialResponseConstructionRuntimeBinding:
        raise TypeError(_UNAVAILABLE) from None
    if type(destination) is not _LocalCliSequentialResponseConstructionProductionResultHandoff:
        raise TypeError(_UNAVAILABLE) from None
    owner = binding._owner
    if type(owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner:
        raise RuntimeError(_UNAVAILABLE) from None
    owner._require_owner()
    with owner._lock:
        owner._require_owner()
        owner._require_binding(binding)
        if binding is not owner._binding or owner._evidence is not None:
            raise RuntimeError(_UNAVAILABLE) from None
        retained_destination = owner._result_destination
        if retained_destination is None:
            owner._result_destination = destination
        elif retained_destination is not destination:
            raise RuntimeError(_UNAVAILABLE) from None
    with owner._lock:
        owner._require_owner()
        if owner._result_destination is not destination:
            raise RuntimeError(_UNAVAILABLE) from None
        destination_binding = owner._destination_binding
    if destination_binding is None:
        bootstrap_verifier = destination._result_retention_verifier_for_runtime_fence(
            runtime_binding=binding,
        )
        if type(bootstrap_verifier) is not _RetentionVerifier:
            raise RuntimeError(_UNAVAILABLE) from None
        retention_binding = bootstrap_verifier._bind_runtime_fence(
            runtime_binding=binding,
            fence_owner_seal=owner._owner_seal,
        )
        candidate = _LocalCliSequentialResponseConstructionResultDestinationBinding(
            _guard=_DESTINATION_GUARD,
            owner=owner,
            binding=binding,
            result_destination=destination,
            retention_binding=retention_binding,
            bootstrap_retention_verifier=bootstrap_verifier,
        )
        with owner._lock:
            owner._require_owner()
            if owner._result_destination is not destination:
                raise RuntimeError(_UNAVAILABLE) from None
            destination_binding = owner._destination_binding
            if destination_binding is None:
                owner._destination_binding = candidate
                destination_binding = candidate
    if (
        type(destination_binding)
        is not _LocalCliSequentialResponseConstructionResultDestinationBinding
        or destination_binding._owner is not owner
        or destination_binding._owner_seal is not owner._owner_seal
        or destination_binding._binding is not binding
        or destination_binding._result_destination is not destination
        or type(destination_binding._retention_binding) is not _RetentionBinding
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    retention_binding = destination_binding._retention_binding
    bootstrap_verifier = destination_binding._bootstrap_retention_verifier
    if bootstrap_verifier is None:
        _require_result_destination(
            retention_binding,
            expected_runtime_binding=binding,
            expected_fence_owner_seal=owner._owner_seal,
            expected_destination_binding=destination_binding,
            expected_result_destination=destination,
        )
        return destination_binding
    if type(bootstrap_verifier) is not _RetentionVerifier:
        raise RuntimeError(_UNAVAILABLE) from None
    if not destination_binding._retention_destination_published:
        bootstrap_verifier._publish_destination_binding(
            retention_binding=retention_binding,
            runtime_binding=binding,
            fence_owner_seal=owner._owner_seal,
            destination_binding=destination_binding,
        )
        with owner._lock:
            owner._require_owner()
            if owner._destination_binding is not destination_binding:
                raise RuntimeError(_UNAVAILABLE) from None
            object.__setattr__(
                destination_binding,
                "_retention_destination_published",
                True,
            )
    bootstrap_verifier._transfer_to_runtime_fence(
        runtime_binding=binding,
        fence_owner=owner,
        destination_binding=destination_binding,
    )
    bootstrap_verifier._require_transferred_to_runtime_fence(
        runtime_binding=binding,
        fence_owner=owner,
        destination_binding=destination_binding,
    )
    _require_result_destination(
        retention_binding,
        expected_runtime_binding=binding,
        expected_fence_owner_seal=owner._owner_seal,
        expected_destination_binding=destination_binding,
        expected_result_destination=destination,
    )
    destination._acknowledge_result_retention_verifier_transfer(
        runtime_binding=binding,
        destination_binding=destination_binding,
        bootstrap_verifier=bootstrap_verifier,
    )
    with owner._lock:
        owner._require_owner()
        if owner._destination_binding is not destination_binding or (
            destination_binding._bootstrap_retention_verifier is not bootstrap_verifier
            and destination_binding._bootstrap_retention_verifier is not None
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        object.__setattr__(destination_binding, "_bootstrap_retention_verifier", None)
    return destination_binding


def _require_local_cli_sequential_response_construction_runtime_fenced(
    evidence: object,
    *,
    expected_binding: object,
    expected_destination_binding: object,
) -> None:
    if type(evidence) is not _LocalCliSequentialResponseConstructionRuntimeFencedEvidence:
        raise TypeError(_UNAVAILABLE) from None
    owner = evidence._owner
    if type(owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner:
        raise RuntimeError(_UNAVAILABLE) from None
    owner._require_owner()
    with owner._lock:
        owner._require_owner()
        if (
            not owner._evidence_claimed
            or expected_binding is not owner._binding
            or expected_destination_binding is not owner._destination_binding
            or evidence is not owner._evidence
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        _require_fenced_locked(owner, evidence=evidence)


def _require_local_cli_sequential_response_construction_runtime_fence_acknowledged(
    destination_binding: object,
    *,
    result_retained_receipt: object,
) -> None:
    if (
        type(destination_binding)
        is not _LocalCliSequentialResponseConstructionResultDestinationBinding
        or type(result_retained_receipt) is not _RetainedReceipt
    ):
        raise TypeError(_UNAVAILABLE) from None
    owner = destination_binding._owner
    if type(owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner:
        raise RuntimeError(_UNAVAILABLE) from None
    owner._require_owner()
    with owner._lock:
        owner._require_owner()
        record = owner._ack_record
        if (
            owner._acknowledged is not True
            or type(record) is not tuple
            or len(record) != 4
            or record[1] is not destination_binding
            or record[3] is not result_retained_receipt
            or destination_binding._owner is not owner
            or destination_binding._owner_seal is not owner._owner_seal
            or any(
                getattr(destination_binding, name) is not None
                for name in _DESTINATION_BINDING_SCRUB
            )
            or owner._ack_retention_material is not None
            or owner._binding is not None
            or owner._destination_binding is not None
            or owner._evidence is not None
            or owner._result_destination is not None
            or result_retained_receipt._state is not None
            or result_retained_receipt._retention_binding is not None
            or result_retained_receipt._destination_binding is not None
            or type(result_retained_receipt._state_seal) is not object
        ):
            raise RuntimeError(_UNAVAILABLE) from None


def _require_fenced_locked(
    owner: _LocalCliSequentialResponseConstructionRuntimeFenceOwner,
    *,
    evidence: object,
) -> None:
    binding = owner._binding
    if (
        type(binding) is not _LocalCliSequentialResponseConstructionRuntimeBinding
        or evidence._owner is not owner
        or evidence._owner_seal is not owner._owner_seal
        or evidence._binding is not binding
        or evidence._destination_binding is not owner._destination_binding
        or evidence._shutdown_result is not owner._shutdown_result
        or evidence._runtime_stop_evidence is not owner._runtime_stop_evidence
        or not _shutdown_complete(evidence._shutdown_result)
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    _require_mounted_plugin_runtime_stop_evidence(
        mounted_runtime=binding._mounted_runtime,
        binding=binding._runtime_stop_binding,
        evidence=evidence._runtime_stop_evidence,
    )
    destination_binding = owner._destination_binding
    _require_result_destination(
        destination_binding._retention_binding,
        expected_runtime_binding=binding,
        expected_fence_owner_seal=owner._owner_seal,
        expected_destination_binding=destination_binding,
        expected_result_destination=destination_binding._result_destination,
    )
