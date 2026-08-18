"""Reciprocal retained-result proof for one selected-v2 local CLI fence."""

from __future__ import annotations

import os
from threading import RLock, current_thread
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.response_construction_local_cli_result_retention_receipt import (
    _RECEIPT_GUARD,
    _RuntimeFenceResultRetainedReceipt,
)

_ENDPOINT_GUARD = object()
_BINDING_GUARD = object()
_UNAVAILABLE = "selected v2 local.cli result retention is unavailable."


class _LocalCliSequentialResponseConstructionResultRetentionPublisher:
    """Endpoint retained exclusively by the exact result destination."""

    __slots__ = ("_state",)
    __hash__ = None

    def __init__(self, *, _guard: object, state: _ResultRetentionState) -> None:
        if _guard is not _ENDPOINT_GUARD or type(state) is not _ResultRetentionState:
            del _guard, state
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_state", state)

    def _publish_result_retained(self, *, destination_binding: object) -> None:
        state = self._require_state()
        state._require_exact_result_retained(
            publisher=self,
            destination_binding=destination_binding,
        )
        state._publish_result_retained(
            publisher=self,
            destination_binding=destination_binding,
        )

    def _claim_receipt(
        self,
        *,
        destination_binding: object,
    ) -> _RuntimeFenceResultRetainedReceipt:
        state = self._require_state()
        return state._claim_receipt(
            publisher=self,
            destination_binding=destination_binding,
        )

    def _require_state(self) -> _ResultRetentionState:
        state = self._state
        if type(state) is not _ResultRetentionState or state._publisher is not self:
            raise RuntimeError(_UNAVAILABLE) from None
        return state

    def __copy__(self) -> NoReturn:
        _raise_unavailable()

    def __deepcopy__(self, _memo: object) -> NoReturn:
        _raise_unavailable()

    def __reduce__(self) -> NoReturn:
        _raise_unavailable()

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        _raise_unavailable()

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        _raise_unavailable(AttributeError)

    def __repr__(self) -> str:
        return "<selected v2 local.cli result-retention publisher>"


class _LocalCliSequentialResponseConstructionResultRetentionVerifier:
    """Endpoint deposited only into the exact runtime-fence destination."""

    __slots__ = ("_state",)
    __hash__ = None

    def __init__(self, *, _guard: object, state: _ResultRetentionState) -> None:
        if _guard is not _ENDPOINT_GUARD or type(state) is not _ResultRetentionState:
            del _guard, state
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_state", state)

    def _bind_runtime_fence(
        self,
        *,
        runtime_binding: object,
        fence_owner_seal: object,
    ) -> _LocalCliSequentialResponseConstructionResultRetentionBinding:
        state = self._require_state()
        return state._bind_runtime_fence(
            verifier=self,
            runtime_binding=runtime_binding,
            fence_owner_seal=fence_owner_seal,
        )

    def _publish_destination_binding(
        self,
        *,
        retention_binding: object,
        runtime_binding: object,
        fence_owner_seal: object,
        destination_binding: object,
    ) -> None:
        state = self._require_state()
        state._publish_destination_binding(
            verifier=self,
            retention_binding=retention_binding,
            runtime_binding=runtime_binding,
            fence_owner_seal=fence_owner_seal,
            destination_binding=destination_binding,
        )

    def _transfer_to_runtime_fence(
        self,
        *,
        runtime_binding: object,
        fence_owner: object,
        destination_binding: object,
    ) -> None:
        state = self._state
        if type(state) is not _ResultRetentionState:
            raise RuntimeError(_UNAVAILABLE) from None
        state._transfer_verifier_to_runtime_fence(
            bootstrap_verifier=self,
            runtime_binding=runtime_binding,
            fence_owner=fence_owner,
            destination_binding=destination_binding,
        )

    def _require_transferred_to_runtime_fence(
        self,
        *,
        runtime_binding: object,
        fence_owner: object,
        destination_binding: object,
    ) -> None:
        state = self._state
        if type(state) is not _ResultRetentionState:
            raise RuntimeError(_UNAVAILABLE) from None
        state._require_verifier_transferred(
            bootstrap_verifier=self,
            runtime_binding=runtime_binding,
            fence_owner=fence_owner,
            destination_binding=destination_binding,
        )

    def _claim_result_retained(
        self,
        *,
        fence_owner: object,
        evidence: object,
        receipt: object,
        expected_retention_binding: object,
        expected_destination_binding: object,
    ) -> None:
        from branespace.app.services.agent_runs.sequential import (
            response_construction_local_cli_result_retention_facade as _facade,
        )

        _facade._require_exact_runtime_fence_evidence(
            self,
            fence_owner=fence_owner,
            evidence=evidence,
            receipt=receipt,
            expected_retention_binding=expected_retention_binding,
            expected_destination_binding=expected_destination_binding,
        )
        state = self._require_state()
        state._claim_for_runtime_fence(
            verifier=self,
            fence_owner=fence_owner,
            evidence=evidence,
            receipt=receipt,
            expected_retention_binding=expected_retention_binding,
            expected_destination_binding=expected_destination_binding,
        )

    def _acknowledge_result_retained(
        self,
        *,
        fence_owner: object,
        evidence: object,
        receipt: object,
        expected_retention_binding: object,
        expected_destination_binding: object,
    ) -> None:
        from branespace.app.services.agent_runs.sequential import (
            response_construction_local_cli_result_retention_facade as _facade,
        )

        _facade._require_exact_runtime_fence_evidence(
            self,
            fence_owner=fence_owner,
            evidence=evidence,
            receipt=receipt,
            expected_retention_binding=expected_retention_binding,
            expected_destination_binding=expected_destination_binding,
        )
        state = self._state
        if type(state) is not _ResultRetentionState:
            raise RuntimeError(_UNAVAILABLE) from None
        state._acknowledge_runtime_fence(
            verifier=self,
            fence_owner=fence_owner,
            evidence=evidence,
            receipt=receipt,
            expected_retention_binding=expected_retention_binding,
            expected_destination_binding=expected_destination_binding,
        )

    def _require_state(self) -> _ResultRetentionState:
        state = self._state
        if (
            type(state) is not _ResultRetentionState
            or state._verifier is not self
            or state._verifier_transfer_state == "transfer_pending"
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        return state

    def __copy__(self) -> NoReturn:
        _raise_unavailable()

    def __deepcopy__(self, _memo: object) -> NoReturn:
        _raise_unavailable()

    def __reduce__(self) -> NoReturn:
        _raise_unavailable()

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        _raise_unavailable()

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        _raise_unavailable(AttributeError)

    def __repr__(self) -> str:
        return "<selected v2 local.cli result-retention verifier>"


class _LocalCliSequentialResponseConstructionResultRetentionBinding:
    __slots__ = (
        "_fence_owner_seal",
        "_result_destination",
        "_runtime_binding",
        "_state_seal",
        "_verifier",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        verifier: _LocalCliSequentialResponseConstructionResultRetentionVerifier,
        result_destination: object,
        runtime_binding: object,
        fence_owner_seal: object,
        state_seal: object,
    ) -> None:
        if (
            _guard is not _BINDING_GUARD
            or type(verifier) is not _LocalCliSequentialResponseConstructionResultRetentionVerifier
            or type(verifier._state) is not _ResultRetentionState
            or result_destination is not verifier._state._result_destination
            or runtime_binding is None
            or type(fence_owner_seal) is not object
            or type(state_seal) is not object
        ):
            del (
                _guard,
                verifier,
                result_destination,
                runtime_binding,
                fence_owner_seal,
                state_seal,
            )
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_verifier", verifier)
        object.__setattr__(self, "_result_destination", result_destination)
        object.__setattr__(self, "_runtime_binding", runtime_binding)
        object.__setattr__(self, "_fence_owner_seal", fence_owner_seal)
        object.__setattr__(self, "_state_seal", state_seal)

    def __copy__(self) -> NoReturn:
        _raise_unavailable()

    def _deposit_runtime_fence_verifier(
        self,
        *,
        bootstrap_verifier: object,
        fence_verifier: object,
    ) -> None:
        state = getattr(bootstrap_verifier, "_state", None)
        if type(state) is not _ResultRetentionState:
            raise TypeError(_UNAVAILABLE) from None
        state._require_verifier_deposit(
            bootstrap_verifier=bootstrap_verifier,
            fence_verifier=fence_verifier,
            retention_binding=self,
        )
        retained = self._verifier
        if retained is not bootstrap_verifier and retained is not fence_verifier:
            raise RuntimeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_verifier", fence_verifier)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        _raise_unavailable()

    def __reduce__(self) -> NoReturn:
        _raise_unavailable()

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        _raise_unavailable()

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        _raise_unavailable(AttributeError)

    def __repr__(self) -> str:
        return "<selected v2 local.cli result-retention binding>"


class _ResultRetentionState:
    __slots__ = (
        "_ack_record",
        "_bootstrap_verifier",
        "_destination_binding",
        "_fence_claim_record",
        "_fence_owner",
        "_fence_owner_seal",
        "_lock",
        "_owner_thread",
        "_process_id",
        "_publisher",
        "_receipt",
        "_result_destination",
        "_retention_binding",
        "_runtime_binding",
        "_state",
        "_state_seal",
        "_verifier",
        "_verifier_transfer_record",
        "_verifier_transfer_state",
    )

    def __init__(self, *, result_destination: object) -> None:
        self._process_id = os.getpid()
        self._owner_thread = current_thread()
        self._result_destination = result_destination
        self._state_seal = object()
        self._publisher = None
        self._bootstrap_verifier = None
        self._verifier = None
        self._verifier_transfer_record = None
        self._verifier_transfer_state = "source"
        self._runtime_binding = None
        self._fence_owner = None
        self._fence_owner_seal = None
        self._retention_binding = None
        self._destination_binding = None
        self._receipt = None
        self._fence_claim_record = None
        self._ack_record = None
        self._lock = RLock()
        self._state = "open"

    def _bind_runtime_fence(
        self,
        *,
        verifier: object,
        runtime_binding: object,
        fence_owner_seal: object,
    ) -> _LocalCliSequentialResponseConstructionResultRetentionBinding:
        self._require_owner()
        if runtime_binding is None or type(fence_owner_seal) is not object:
            raise TypeError(_UNAVAILABLE) from None
        with self._lock:
            self._require_owner()
            if verifier is not self._verifier:
                raise RuntimeError(_UNAVAILABLE) from None
            if self._state == "open":
                binding = _LocalCliSequentialResponseConstructionResultRetentionBinding(
                    _guard=_BINDING_GUARD,
                    verifier=verifier,
                    result_destination=self._result_destination,
                    runtime_binding=runtime_binding,
                    fence_owner_seal=fence_owner_seal,
                    state_seal=self._state_seal,
                )
                self._runtime_binding = runtime_binding
                self._fence_owner_seal = fence_owner_seal
                self._retention_binding = binding
                self._state = "bound"
                return binding
            binding = self._retention_binding
            if (
                self._state
                not in {
                    "bound",
                    "destination_published",
                    "result_published",
                    "fence_claimed",
                    "acknowledged",
                }
                or type(binding)
                is not _LocalCliSequentialResponseConstructionResultRetentionBinding
                or runtime_binding is not self._runtime_binding
                or fence_owner_seal is not self._fence_owner_seal
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            return binding

    def _publish_destination_binding(
        self,
        *,
        verifier: object,
        retention_binding: object,
        runtime_binding: object,
        fence_owner_seal: object,
        destination_binding: object,
    ) -> None:
        self._require_owner()
        with self._lock:
            self._require_owner()
            self._require_bound(
                verifier=verifier,
                retention_binding=retention_binding,
                runtime_binding=runtime_binding,
                fence_owner_seal=fence_owner_seal,
            )
            if destination_binding is None:
                raise TypeError(_UNAVAILABLE) from None
            if self._state == "bound":
                self._destination_binding = destination_binding
                self._state = "destination_published"
                return
            if (
                self._state
                not in {
                    "destination_published",
                    "result_published",
                    "fence_claimed",
                    "acknowledged",
                }
                or destination_binding is not self._destination_binding
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _transfer_verifier_to_runtime_fence(
        self,
        *,
        bootstrap_verifier: object,
        runtime_binding: object,
        fence_owner: object,
        destination_binding: object,
    ) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
            _LocalCliSequentialResponseConstructionResultDestinationBinding,
            _LocalCliSequentialResponseConstructionRuntimeFenceOwner,
        )

        self._require_owner()
        if (
            type(fence_owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner
            or type(destination_binding)
            is not _LocalCliSequentialResponseConstructionResultDestinationBinding
        ):
            raise TypeError(_UNAVAILABLE) from None
        arguments = (bootstrap_verifier, runtime_binding, fence_owner, destination_binding)
        with self._lock:
            self._require_owner()
            if (
                bootstrap_verifier is not self._bootstrap_verifier
                or runtime_binding is not self._runtime_binding
                or destination_binding is not self._destination_binding
                or destination_binding._owner is not fence_owner
                or destination_binding._retention_binding is not self._retention_binding
                or self._state not in {"destination_published", "result_published"}
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            record = self._verifier_transfer_record
            if record is None:
                fence_verifier = _LocalCliSequentialResponseConstructionResultRetentionVerifier(
                    _guard=_ENDPOINT_GUARD,
                    state=self,
                )
                record = (*arguments, fence_verifier)
                self._verifier_transfer_state = "transfer_pending"
                self._verifier_transfer_record = record
            elif not _same_identities(record[:4], arguments):
                raise RuntimeError(_UNAVAILABLE) from None
            fence_verifier = record[4]
            retention_binding = self._retention_binding
        retention_binding._deposit_runtime_fence_verifier(
            bootstrap_verifier=bootstrap_verifier,
            fence_verifier=fence_verifier,
        )
        destination_binding._deposit_result_retention_verifier(
            bootstrap_verifier=bootstrap_verifier,
            fence_verifier=fence_verifier,
            retention_binding=retention_binding,
        )
        with self._lock:
            self._require_owner()
            if (
                self._verifier_transfer_record is not record
                or retention_binding._verifier is not fence_verifier
                or destination_binding._retention_verifier is not fence_verifier
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._fence_owner = fence_owner
            self._verifier = fence_verifier
            self._verifier_transfer_state = "transferred"

    def _require_verifier_deposit(
        self,
        *,
        bootstrap_verifier: object,
        fence_verifier: object,
        retention_binding: object,
    ) -> None:
        self._require_owner()
        with self._lock:
            self._require_owner()
            record = self._verifier_transfer_record
            if (
                self._verifier_transfer_state not in {"transfer_pending", "transferred"}
                or type(record) is not tuple
                or len(record) != 5
                or record[0] is not bootstrap_verifier
                or record[4] is not fence_verifier
                or retention_binding is not self._retention_binding
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _require_verifier_transferred(
        self,
        *,
        bootstrap_verifier: object,
        runtime_binding: object,
        fence_owner: object,
        destination_binding: object,
    ) -> None:
        self._require_owner()
        with self._lock:
            self._require_owner()
            record = self._verifier_transfer_record
            if (
                self._verifier_transfer_state != "transferred"
                or not _same_identities(
                    record[:4] if type(record) is tuple and len(record) == 5 else None,
                    (bootstrap_verifier, runtime_binding, fence_owner, destination_binding),
                )
                or record[4] is not self._verifier
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _require_exact_result_retained(
        self,
        *,
        publisher: object,
        destination_binding: object,
    ) -> None:
        self._require_owner()
        with self._lock:
            self._require_owner()
            self._require_publisher(publisher)
            if destination_binding is not self._destination_binding:
                raise RuntimeError(_UNAVAILABLE) from None
            destination = self._result_destination
        destination._require_retained_result_publication(
            publisher=publisher,
            destination_binding=destination_binding,
        )

    def _publish_result_retained(
        self,
        *,
        publisher: object,
        destination_binding: object,
    ) -> None:
        self._require_owner()
        with self._lock:
            self._require_owner()
            self._require_publisher(publisher)
            if destination_binding is not self._destination_binding or self._state not in {
                "destination_published",
                "result_published",
                "fence_claimed",
            }:
                raise RuntimeError(_UNAVAILABLE) from None
            if self._receipt is None:
                self._receipt = _RuntimeFenceResultRetainedReceipt(
                    _guard=_RECEIPT_GUARD,
                    state=self,
                    retention_binding=self._retention_binding,
                    destination_binding=destination_binding,
                )
            if self._state == "destination_published":
                self._state = "result_published"

    def _claim_receipt(
        self,
        *,
        publisher: object,
        destination_binding: object,
    ) -> _RuntimeFenceResultRetainedReceipt:
        self._require_owner()
        with self._lock:
            self._require_owner()
            self._require_publisher(publisher)
            receipt = self._receipt
            if (
                self._state not in {"result_published", "fence_claimed"}
                or destination_binding is not self._destination_binding
                or type(receipt) is not _RuntimeFenceResultRetainedReceipt
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            return receipt

    def _claim_for_runtime_fence(
        self,
        *,
        verifier: object,
        fence_owner: object,
        evidence: object,
        receipt: object,
        expected_retention_binding: object,
        expected_destination_binding: object,
    ) -> None:
        self._require_owner()
        with self._lock:
            self._require_owner()
            self._require_exact_receipt(
                verifier=verifier,
                receipt=receipt,
                expected_retention_binding=expected_retention_binding,
                expected_destination_binding=expected_destination_binding,
            )
            if self._state not in {"result_published", "fence_claimed"}:
                raise RuntimeError(_UNAVAILABLE) from None
            self._fence_claim_record = (
                fence_owner,
                evidence,
                verifier,
                receipt,
                expected_retention_binding,
                expected_destination_binding,
            )
            self._state = "fence_claimed"

    def _acknowledge_runtime_fence(
        self,
        *,
        verifier: object,
        fence_owner: object,
        evidence: object,
        receipt: object,
        expected_retention_binding: object,
        expected_destination_binding: object,
    ) -> None:
        self._require_owner()
        arguments = (
            fence_owner,
            evidence,
            verifier,
            receipt,
            expected_retention_binding,
            expected_destination_binding,
        )
        with self._lock:
            self._require_owner()
            if self._state == "acknowledged":
                if not _same_identities(self._ack_record, arguments):
                    raise RuntimeError(_UNAVAILABLE) from None
                self._scrub_acknowledged()
                return
            if self._ack_record is not None:
                if not _same_identities(self._ack_record, arguments):
                    raise RuntimeError(_UNAVAILABLE) from None
                self._state = "acknowledged"
                self._scrub_acknowledged()
                return
            self._require_exact_receipt(
                verifier=verifier,
                receipt=receipt,
                expected_retention_binding=expected_retention_binding,
                expected_destination_binding=expected_destination_binding,
            )
            if self._state != "fence_claimed" or not _same_identities(
                self._fence_claim_record, arguments
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._ack_record = arguments
            self._state = "acknowledged"
            self._scrub_acknowledged()

    def _require_bound(
        self,
        *,
        verifier: object,
        retention_binding: object,
        runtime_binding: object,
        fence_owner_seal: object,
    ) -> None:
        if (
            verifier is not self._verifier
            or retention_binding is not self._retention_binding
            or retention_binding._state_seal is not self._state_seal
            or retention_binding._result_destination is not self._result_destination
            or runtime_binding is not self._runtime_binding
            or fence_owner_seal is not self._fence_owner_seal
        ):
            raise RuntimeError(_UNAVAILABLE) from None

    def _require_publisher(self, publisher: object) -> None:
        if publisher is not self._publisher:
            raise RuntimeError(_UNAVAILABLE) from None

    def _require_exact_receipt(
        self,
        *,
        verifier: object,
        receipt: object,
        expected_retention_binding: object,
        expected_destination_binding: object,
    ) -> None:
        if (
            verifier is not self._verifier
            or type(receipt) is not _RuntimeFenceResultRetainedReceipt
            or receipt is not self._receipt
            or receipt._state is not self
            or receipt._state_seal is not self._state_seal
            or expected_retention_binding is not self._retention_binding
            or receipt._retention_binding is not expected_retention_binding
            or expected_destination_binding is not self._destination_binding
            or receipt._destination_binding is not expected_destination_binding
        ):
            raise RuntimeError(_UNAVAILABLE) from None

    def _scrub_acknowledged(self) -> None:
        _fence_owner, _evidence, _verifier, receipt, retention_binding, _destination_binding = (
            self._ack_record
        )
        for value, names in (
            (
                receipt,
                ("_state", "_retention_binding", "_destination_binding"),
            ),
            (
                retention_binding,
                (
                    "_verifier",
                    "_result_destination",
                    "_runtime_binding",
                    "_fence_owner_seal",
                ),
            ),
        ):
            for name in names:
                object.__setattr__(value, name, None)
        self._runtime_binding = None
        self._fence_owner_seal = None
        self._result_destination = None
        self._retention_binding = None
        self._destination_binding = None
        self._receipt = None
        self._fence_claim_record = None
        self._publisher = None
        self._bootstrap_verifier = None
        self._verifier = None
        self._verifier_transfer_record = None
        self._verifier_transfer_state = "acknowledged"
        self._fence_owner = None

    def _require_owner(self) -> None:
        if os.getpid() != self._process_id or current_thread() is not self._owner_thread:
            raise RuntimeError(_UNAVAILABLE) from None


def _same_identities(left: object, right: tuple[object, ...]) -> bool:
    return (
        type(left) is tuple
        and len(left) == len(right)
        and all(retained is supplied for retained, supplied in zip(left, right, strict=True))
    )


def _raise_unavailable(error_type: type[BaseException] = TypeError) -> NoReturn:
    raise error_type(_UNAVAILABLE) from None


__all__: tuple[str, ...] = ()
