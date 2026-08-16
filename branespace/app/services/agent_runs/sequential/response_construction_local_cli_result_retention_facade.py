"""Exact destination/fence facade for selected-v2 retained-result proof."""

from __future__ import annotations

from branespace.app.services.agent_runs.sequential import (
    response_construction_local_cli_result_retention as _retention,
)

_UNAVAILABLE = "selected v2 local.cli result retention is unavailable."


def _install_result_retention_pair_into_exact_destination(destination: object) -> None:
    from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result import (
        _LocalCliSequentialResponseConstructionProductionResultHandoff,
    )

    if type(destination) is not _LocalCliSequentialResponseConstructionProductionResultHandoff:
        raise TypeError(_UNAVAILABLE) from None
    destination._require_thread()
    with destination._lock:
        destination._require_thread()
        pair = destination._result_retention_pair
        if pair is not None:
            if not _valid_pair(pair, destination=destination):
                raise RuntimeError(_UNAVAILABLE) from None
            return
    state = _retention._ResultRetentionState(result_destination=destination)
    publisher = _retention._LocalCliSequentialResponseConstructionResultRetentionPublisher(
        _guard=_retention._ENDPOINT_GUARD,
        state=state,
    )
    verifier = _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier(
        _guard=_retention._ENDPOINT_GUARD,
        state=state,
    )
    state._publisher = publisher
    state._bootstrap_verifier = verifier
    state._verifier = verifier
    pair = (publisher, verifier)
    with destination._lock:
        destination._require_thread()
        retained = destination._result_retention_pair
        if retained is None:
            destination._result_retention_pair = pair
            return
        if not _retention._same_identities(retained, pair):
            raise RuntimeError(_UNAVAILABLE) from None


def _require_local_cli_sequential_response_construction_result_retention_destination(
    retention_binding: object,
    *,
    expected_runtime_binding: object,
    expected_fence_owner_seal: object,
    expected_destination_binding: object,
    expected_result_destination: object,
) -> None:
    if (
        type(retention_binding)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionBinding
    ):
        raise TypeError(_UNAVAILABLE) from None
    verifier = retention_binding._verifier
    if (
        type(verifier)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    state = verifier._require_state()
    state._require_owner()
    with state._lock:
        state._require_owner()
        state._require_bound(
            verifier=verifier,
            retention_binding=retention_binding,
            runtime_binding=expected_runtime_binding,
            fence_owner_seal=expected_fence_owner_seal,
        )
        if (
            expected_destination_binding is not state._destination_binding
            or expected_result_destination is not state._result_destination
            or retention_binding._result_destination is not expected_result_destination
        ):
            raise RuntimeError(_UNAVAILABLE) from None


def _claim_local_cli_sequential_response_construction_result_retained_for_runtime_fence(
    verifier: object,
    *,
    fence_owner: object,
    evidence: object,
    receipt: object,
    expected_retention_binding: object,
    expected_destination_binding: object,
) -> None:
    if (
        type(verifier)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier
    ):
        raise TypeError(_UNAVAILABLE) from None
    verifier._claim_result_retained(
        fence_owner=fence_owner,
        evidence=evidence,
        receipt=receipt,
        expected_retention_binding=expected_retention_binding,
        expected_destination_binding=expected_destination_binding,
    )


def _acknowledge_local_cli_sequential_response_construction_result_retained_by_runtime_fence(
    verifier: object,
    *,
    fence_owner: object,
    evidence: object,
    receipt: object,
    expected_retention_binding: object,
    expected_destination_binding: object,
) -> None:
    if (
        type(verifier)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier
    ):
        raise TypeError(_UNAVAILABLE) from None
    verifier._acknowledge_result_retained(
        fence_owner=fence_owner,
        evidence=evidence,
        receipt=receipt,
        expected_retention_binding=expected_retention_binding,
        expected_destination_binding=expected_destination_binding,
    )


def _require_exact_runtime_fence_evidence(
    verifier: object,
    *,
    fence_owner: object,
    evidence: object,
    receipt: object,
    expected_retention_binding: object,
    expected_destination_binding: object,
) -> None:
    from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
        _LocalCliSequentialResponseConstructionRuntimeFenceOwner,
        _require_local_cli_sequential_response_construction_runtime_fenced,
    )

    if type(fence_owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner:
        raise TypeError(_UNAVAILABLE) from None
    if (
        type(verifier)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier
    ):
        raise TypeError(_UNAVAILABLE) from None
    state = verifier._state
    if type(state) is not _retention._ResultRetentionState:
        raise RuntimeError(_UNAVAILABLE) from None
    expected = (
        fence_owner,
        evidence,
        verifier,
        receipt,
        expected_retention_binding,
        expected_destination_binding,
    )
    state._require_owner()
    with state._lock:
        state._require_owner()
        if state._state == "acknowledged":
            if not _retention._same_identities(state._ack_record, expected):
                raise RuntimeError(_UNAVAILABLE) from None
            return
        if (
            type(expected_retention_binding)
            is not _retention._LocalCliSequentialResponseConstructionResultRetentionBinding
            or state._fence_owner is not fence_owner
            or expected_destination_binding is not state._destination_binding
            or expected_destination_binding._owner is not fence_owner
            or expected_retention_binding._runtime_binding
            is not expected_destination_binding._binding
        ):
            raise RuntimeError(_UNAVAILABLE) from None
    _require_local_cli_sequential_response_construction_runtime_fenced(
        evidence,
        expected_binding=expected_retention_binding._runtime_binding,
        expected_destination_binding=expected_destination_binding,
    )


def _valid_pair(pair: object, *, destination: object) -> bool:
    if type(pair) is not tuple or len(pair) != 2:
        return False
    publisher, verifier = pair
    if (
        type(publisher)
        is not _retention._LocalCliSequentialResponseConstructionResultRetentionPublisher
    ):
        return False
    if verifier is None:
        state = publisher._state
        return (
            type(state) is _retention._ResultRetentionState
            and state._result_destination is destination
            and state._verifier_transfer_state == "transferred"
        )
    return (
        type(verifier) is _retention._LocalCliSequentialResponseConstructionResultRetentionVerifier
        and publisher._state is verifier._state
        and publisher._state._result_destination is destination
    )


__all__: tuple[str, ...] = ()
