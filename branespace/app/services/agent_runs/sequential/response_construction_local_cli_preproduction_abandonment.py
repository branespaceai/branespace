"""Proof-bearing local.cli fence retirement before selected-v2 production."""

from __future__ import annotations

from typing import NoReturn

from branespace.app.services.agent_runs.sequential import (
    response_construction_local_cli_result_retention as _retention,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_local_cli_runtime_fence as _fence,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result import (
    _LocalCliSequentialResponseConstructionProductionResultHandoff,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.plugin_runtime.mount import MountedPluginRuntime
from branespace.app.services.plugin_runtime.scopes import PluginRuntimeOperationScope

_EVIDENCE_GUARD = object()
_ABANDONMENT_KIND = object()
_UNAVAILABLE = "selected v2 local.cli preproduction abandonment is unavailable."


class _LocalCliSequentialResponseConstructionPreproductionAbandonmentEvidence:
    """Opaque proof claimed only after the exact runtime fence settles."""

    __slots__ = ("_owner_seal", "_seal")
    __hash__ = None

    def __init__(self, *, _guard: object, owner_seal: object) -> None:
        if _guard is not _EVIDENCE_GUARD or type(owner_seal) is not object:
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_owner_seal", owner_seal)
        object.__setattr__(self, "_seal", object())

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        raise AttributeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 local.cli preproduction abandonment evidence>"


def _abandon_local_cli_sequential_response_construction_preproduction(
    owner: object,
    *,
    binding: object,
    destination_binding: object,
    result_destination: object,
    mounted_runtime: object,
    runtime_scope: object,
    process_gates: object,
) -> bool:
    """Settle the exact fence and retain one replayable abandonment proof."""

    _require_input_types(
        owner=owner,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        process_gates=process_gates,
    )
    owner._require_owner()
    with owner._lock:
        owner._require_owner()
        record = owner._ack_record
        if record is not None and not _record_matches(
            record,
            binding=binding,
            destination_binding=destination_binding,
            result_destination=result_destination,
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        if owner._acknowledged:
            raise RuntimeError(_UNAVAILABLE) from None
    owner._require_exact_inputs(
        binding=binding,
        destination_binding=destination_binding,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        process_gates=process_gates,
    )
    retained_journal = _retained_result_abandonment_journal(
        owner=owner,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
        expected=record,
    )
    if record is not None:
        if retained_journal is not record:
            raise RuntimeError(_UNAVAILABLE) from None
        return True
    if retained_journal is not None:
        owner._require_owner()
        with owner._lock:
            owner._require_owner()
            if owner._ack_record is None:
                _require_open_owner_locked(
                    owner,
                    binding=binding,
                    destination_binding=destination_binding,
                    result_destination=result_destination,
                )
                _require_runtime_fenced_locked(owner)
                owner._ack_record = retained_journal
            elif owner._ack_record is not retained_journal:
                raise RuntimeError(_UNAVAILABLE) from None
        return True
    with owner._lock:
        owner._require_owner()
        _require_open_owner_locked(
            owner,
            binding=binding,
            destination_binding=destination_binding,
            result_destination=result_destination,
        )
    before = _pristine_retention_material(
        owner=owner,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
    )
    if not owner._settle(
        binding=binding,
        destination_binding=destination_binding,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        process_gates=process_gates,
    ):
        return False
    after = _pristine_retention_material(
        owner=owner,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
    )
    if not _retention._same_identities(before, after):
        raise RuntimeError(_UNAVAILABLE) from None
    evidence = _LocalCliSequentialResponseConstructionPreproductionAbandonmentEvidence(
        _guard=_EVIDENCE_GUARD,
        owner_seal=owner._owner_seal,
    )
    candidate = (
        _ABANDONMENT_KIND,
        binding,
        destination_binding,
        result_destination,
        evidence,
        after,
    )
    _deposit_result_abandonment_journal(
        result_destination,
        binding=binding,
        destination_binding=destination_binding,
        journal=candidate,
    )
    owner._require_owner()
    with owner._lock:
        owner._require_owner()
        record = owner._ack_record
        if record is None:
            _require_open_owner_locked(
                owner,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
            )
            _require_runtime_fenced_locked(owner)
            owner._ack_record = candidate
            return True
        if record is not candidate:
            raise RuntimeError(_UNAVAILABLE) from None
        return True


def _claim_local_cli_sequential_response_construction_preproduction_abandonment(
    owner: object,
    *,
    binding: object,
    destination_binding: object,
    result_destination: object,
) -> _LocalCliSequentialResponseConstructionPreproductionAbandonmentEvidence:
    _require_claim_types(
        owner=owner,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
    )
    owner._require_owner()
    with owner._lock:
        owner._require_owner()
        record = owner._ack_record
        if owner._acknowledged or not _record_matches(
            record,
            binding=binding,
            destination_binding=destination_binding,
            result_destination=result_destination,
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        evidence = record[4]
        if (
            type(evidence)
            is not _LocalCliSequentialResponseConstructionPreproductionAbandonmentEvidence
            or evidence._owner_seal is not owner._owner_seal
            or record[5] is None
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        owner._evidence_claimed = True
        return evidence


def _acknowledge_local_cli_sequential_response_construction_preproduction_abandonment(
    owner: object,
    *,
    binding: object,
    destination_binding: object,
    result_destination: object,
    evidence: object,
) -> None:
    _require_claim_types(
        owner=owner,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
    )
    if (
        type(evidence)
        is not _LocalCliSequentialResponseConstructionPreproductionAbandonmentEvidence
    ):
        raise TypeError(_UNAVAILABLE) from None
    owner._require_owner()
    with owner._lock:
        owner._require_owner()
        record = owner._ack_record
        if (
            not _record_matches(
                record,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
            )
            or record[4] is not evidence
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        if owner._acknowledged:
            _scrub_owner_locked(owner)
            return
        material = record[5]
        if material is None:
            terminal_record = record
        else:
            if not owner._evidence_claimed or evidence._owner_seal is not owner._owner_seal:
                raise RuntimeError(_UNAVAILABLE) from None
            terminal_record = (*record[:5], None)
    if material is not None:
        _acknowledge_retention_abandonment(
            material=material,
            evidence=evidence,
            destination_binding=destination_binding,
            result_destination=result_destination,
        )
        _acknowledge_result_destination_abandonment(
            result_destination,
            binding=binding,
            destination_binding=destination_binding,
            material=material,
            evidence=evidence,
        )
    owner._require_owner()
    with owner._lock:
        owner._require_owner()
        record = owner._ack_record
        if record == terminal_record:
            pass
        elif (
            _record_matches(
                record,
                binding=binding,
                destination_binding=destination_binding,
                result_destination=result_destination,
            )
            and record[4] is evidence
        ):
            owner._ack_record = terminal_record
        else:
            raise RuntimeError(_UNAVAILABLE) from None
        owner._acknowledged = True
        _scrub_owner_locked(owner)


def _retained_result_abandonment_journal(
    *,
    owner: object,
    binding: object,
    destination_binding: object,
    result_destination: object,
    expected: object,
) -> tuple[object, ...] | None:
    result_destination._require_thread()
    with result_destination._lock:
        result_destination._require_thread()
        retained = result_destination._result_transfer_seal
        state = result_destination._state
        if retained is None and state == "new":
            if expected is not None:
                raise RuntimeError(_UNAVAILABLE) from None
            return None
        if expected is not None and (
            retained is expected or (retained is expected[4]._seal and state == "abandoned")
        ):
            journal = expected
        elif _record_matches(
            retained,
            binding=binding,
            destination_binding=destination_binding,
            result_destination=result_destination,
        ):
            journal = retained
        else:
            raise RuntimeError(_UNAVAILABLE) from None
        if (
            journal[4]._owner_seal is not owner._owner_seal
            or journal[5] is None
            or state not in {"new", "abandonment_pending", "abandoned"}
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        if state == "new":
            result_destination._state = "abandonment_pending"
        return journal


def _deposit_result_abandonment_journal(
    result_destination: object,
    *,
    binding: object,
    destination_binding: object,
    journal: tuple[object, ...],
) -> None:
    result_destination._require_thread()
    with result_destination._lock:
        result_destination._require_thread()
        retained = result_destination._result_transfer_seal
        if retained is None:
            _require_pristine_result_locked(
                result_destination,
                binding=binding,
                destination_binding=destination_binding,
            )
            result_destination._result_transfer_seal = journal
        elif retained is not journal:
            raise RuntimeError(_UNAVAILABLE) from None
        if result_destination._state == "new":
            result_destination._state = "abandonment_pending"
        elif result_destination._state != "abandonment_pending":
            raise RuntimeError(_UNAVAILABLE) from None


def _require_runtime_fenced_locked(owner: object) -> None:
    runtime_evidence = owner._evidence
    if (
        type(runtime_evidence)
        is not _fence._LocalCliSequentialResponseConstructionRuntimeFencedEvidence
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    _fence._require_fenced_locked(owner, evidence=runtime_evidence)


def _pristine_retention_material(
    *,
    owner: object,
    binding: object,
    destination_binding: object,
    result_destination: object,
) -> tuple[object, ...]:
    result_destination._require_thread()
    with result_destination._lock:
        result_destination._require_thread()
        pair = _require_pristine_result_locked(
            result_destination,
            binding=binding,
            destination_binding=destination_binding,
        )
        publisher = pair[0]
    retention_binding = destination_binding._retention_binding
    verifier = destination_binding._retention_verifier
    state = publisher._state
    if (
        type(publisher)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionPublisher
        or type(verifier)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier
        or type(retention_binding)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionBinding
        or type(state) is not _retention._ResultRetentionState
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    state._require_owner()
    with state._lock:
        state._require_owner()
        transfer = state._verifier_transfer_record
        if (
            state._state != "destination_published"
            or state._result_destination is not result_destination
            or state._runtime_binding is not binding
            or state._destination_binding is not destination_binding
            or state._retention_binding is not retention_binding
            or state._publisher is not publisher
            or state._verifier is not verifier
            or state._fence_owner is not owner
            or state._fence_owner_seal is not owner._owner_seal
            or state._verifier_transfer_state != "transferred"
            or type(transfer) is not tuple
            or len(transfer) != 5
            or transfer[0] is not state._bootstrap_verifier
            or type(transfer[0])
            is not _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier
            or transfer[0]._state is not state
            or transfer[1] is not binding
            or transfer[2] is not owner
            or transfer[3] is not destination_binding
            or transfer[4] is not verifier
            or verifier._state is not state
            or state._receipt is not None
            or state._fence_claim_record is not None
            or state._ack_record is not None
            or retention_binding._verifier is not verifier
            or retention_binding._result_destination is not result_destination
            or retention_binding._runtime_binding is not binding
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        bootstrap_verifier = transfer[0]
    return publisher, verifier, retention_binding, state, bootstrap_verifier


def _require_pristine_result_locked(
    result_destination: object,
    *,
    binding: object,
    destination_binding: object,
) -> tuple[object, object]:
    pair = result_destination._result_retention_pair
    material = result_destination._runtime_fence_material
    if (
        result_destination._state != "new"
        or result_destination._source is not None
        or result_destination._live is not None
        or result_destination._foreground is not None
        or result_destination._foreground_publication is not None
        or result_destination._gates is not None
        or result_destination._cleanup is not None
        or result_destination._cleanup_projection is not None
        or result_destination._operation_publication is not None
        or result_destination._result_publication is not None
        or result_destination._result_retained_receipt is not None
        or result_destination._result_transfer_seal is not None
        or result_destination._result_ack_source_seal is not None
        or result_destination._source_ack_seal is not None
        or result_destination._runtime_bind_input is not binding
        or not _retention._same_identities(material, (binding, destination_binding))
        or type(pair) is not tuple
        or len(pair) != 2
        or pair[1] is not None
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    return pair


def _acknowledge_retention_abandonment(
    *,
    material: tuple[object, ...],
    evidence: object,
    destination_binding: object,
    result_destination: object,
) -> None:
    publisher, verifier, retention_binding, state, bootstrap_verifier = material
    arguments = (
        _ABANDONMENT_KIND,
        evidence,
        publisher,
        verifier,
        retention_binding,
        destination_binding,
        result_destination,
    )
    state._require_owner()
    with state._lock:
        state._require_owner()
        if state._state == "destination_published":
            if state._ack_record is None:
                state._ack_record = arguments
            elif not _retention._same_identities(state._ack_record, arguments):
                raise RuntimeError(_UNAVAILABLE) from None
            state._state = "abandoned"
        elif state._state != "abandoned":
            raise RuntimeError(_UNAVAILABLE) from None
        terminal = (_ABANDONMENT_KIND, evidence._seal, state._state_seal)
        if state._ack_record != terminal and not _retention._same_identities(
            state._ack_record,
            arguments,
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        for endpoint in (publisher, verifier, bootstrap_verifier):
            if endpoint is not None:
                object.__setattr__(endpoint, "_state", None)
        for name in (
            "_verifier",
            "_result_destination",
            "_runtime_binding",
            "_fence_owner_seal",
        ):
            object.__setattr__(retention_binding, name, None)
        state._runtime_binding = None
        state._fence_owner_seal = None
        state._result_destination = None
        state._retention_binding = None
        state._destination_binding = None
        state._receipt = None
        state._fence_claim_record = None
        state._publisher = None
        state._bootstrap_verifier = None
        state._verifier = None
        state._verifier_transfer_record = None
        state._verifier_transfer_state = "abandoned"
        state._fence_owner = None
        state._ack_record = terminal


def _acknowledge_result_destination_abandonment(
    result_destination: object,
    *,
    binding: object,
    destination_binding: object,
    material: tuple[object, ...],
    evidence: object,
) -> None:
    result_destination._require_thread()
    with result_destination._lock:
        result_destination._require_thread()
        state = result_destination._state
        retained = result_destination._result_transfer_seal
        journal = (
            _ABANDONMENT_KIND,
            binding,
            destination_binding,
            result_destination,
            evidence,
            material,
        )
        if state == "abandonment_pending":
            pair = result_destination._result_retention_pair
            if (
                not _retention._same_identities(retained, journal)
                or type(pair) is not tuple
                or len(pair) != 2
                or pair[0] is not material[0]
                or pair[1] is not None
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            result_destination._state = "abandoned"
            result_destination._result_transfer_seal = evidence._seal
        elif state == "abandoned":
            if retained is not evidence._seal and not _retention._same_identities(
                retained,
                journal,
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            result_destination._result_transfer_seal = evidence._seal
        else:
            raise RuntimeError(_UNAVAILABLE) from None
        result_destination._operation_publication_seal = None
        result_destination._result_retention_pair = None
        result_destination._runtime_bind_input = None
        result_destination._runtime_fence_material = None


def _scrub_owner_locked(owner: object) -> None:
    record = owner._ack_record
    if type(record) is not tuple or len(record) != 6 or record[0] is not _ABANDONMENT_KIND:
        raise RuntimeError(_UNAVAILABLE) from None
    _kind, binding, destination_binding, _result_destination, evidence, material = record
    if material is not None or not owner._acknowledged:
        raise RuntimeError(_UNAVAILABLE) from None
    for value, names in (
        (binding, _fence._RUNTIME_BINDING_SCRUB),
        (destination_binding, _fence._DESTINATION_BINDING_SCRUB),
        (owner._evidence, _fence._EVIDENCE_SCRUB),
    ):
        if value is not None:
            for name in names:
                object.__setattr__(value, name, None)
    object.__setattr__(evidence, "_owner_seal", None)
    owner._bind_inputs = None
    owner._binding = None
    owner._destination_binding = None
    owner._result_destination = None
    owner._shutdown_result = None
    owner._runtime_stop_evidence = None
    owner._evidence = None
    owner._evidence_claimed = False
    owner._ack_retention_material = None


def _require_open_owner_locked(
    owner: object,
    *,
    binding: object,
    destination_binding: object,
    result_destination: object,
) -> None:
    owner._require_binding(binding)
    if (
        owner._acknowledged
        or owner._ack_record is not None
        or binding is not owner._binding
        or destination_binding is not owner._destination_binding
        or result_destination is not owner._result_destination
        or destination_binding._owner is not owner
        or destination_binding._binding is not binding
        or destination_binding._result_destination is not result_destination
    ):
        raise RuntimeError(_UNAVAILABLE) from None


def _record_matches(
    record: object,
    *,
    binding: object,
    destination_binding: object,
    result_destination: object,
) -> bool:
    return (
        type(record) is tuple
        and len(record) == 6
        and record[0] is _ABANDONMENT_KIND
        and record[1] is binding
        and record[2] is destination_binding
        and record[3] is result_destination
        and type(record[4])
        is _LocalCliSequentialResponseConstructionPreproductionAbandonmentEvidence
        and (record[5] is None or (type(record[5]) is tuple and len(record[5]) == 5))
    )


def _require_claim_types(
    *,
    owner: object,
    binding: object,
    destination_binding: object,
    result_destination: object,
) -> None:
    if (
        type(owner) is not _fence._LocalCliSequentialResponseConstructionRuntimeFenceOwner
        or type(binding) is not _fence._LocalCliSequentialResponseConstructionRuntimeBinding
        or type(destination_binding)
        is not _fence._LocalCliSequentialResponseConstructionResultDestinationBinding
        or type(result_destination)
        is not _LocalCliSequentialResponseConstructionProductionResultHandoff
    ):
        raise TypeError(_UNAVAILABLE) from None


def _require_input_types(
    *,
    owner: object,
    binding: object,
    destination_binding: object,
    result_destination: object,
    mounted_runtime: object,
    runtime_scope: object,
    process_gates: object,
) -> None:
    _require_claim_types(
        owner=owner,
        binding=binding,
        destination_binding=destination_binding,
        result_destination=result_destination,
    )
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or type(runtime_scope) is not PluginRuntimeOperationScope
        or type(process_gates) is not ComputerExecutionProcessGates
    ):
        raise TypeError(_UNAVAILABLE) from None


__all__: tuple[str, ...] = ()
