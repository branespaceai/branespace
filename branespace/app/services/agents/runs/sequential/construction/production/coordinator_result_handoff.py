"""Caller-retained selected-v2 coordinator-result publication."""

from __future__ import annotations

from typing import NoReturn

from .thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)

_HANDOFF_GUARD = object()
_CLAIM_GUARD = object()
_UNAVAILABLE = "sequential response-construction coordinator result is unavailable."


class _SequentialResponseConstructionCoordinatorResultClaim:
    __slots__ = ("result", "seal")
    __hash__ = None

    def __init__(self, *, _guard: object, result: object, seal: object) -> None:
        if _guard is not _CLAIM_GUARD or result is None or seal is None:
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "result", result)
        object.__setattr__(self, "seal", seal)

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
        return "<sequential coordinator result claim material=redacted>"


class _SequentialResponseConstructionCoordinatorResultHandoff:
    """One caller-retained destination spanning coordinator return loss."""

    __slots__ = ("_binding", "_lock", "_publication", "_thread_guard")
    __hash__ = None

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _HANDOFF_GUARD:
            raise TypeError(_UNAVAILABLE) from None
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=False,
        )
        self._binding = None
        self._publication = None

    def _bind(self, *, source: object, coordinator: object, custody: object) -> None:
        from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
            _SequentialAgentRunExecutionCustody,
        )
        from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
            _SequentialAgentForegroundExecutionOwner,
        )

        if (
            type(source) is not _SequentialAgentForegroundExecutionOwner
            or type(custody) is not _SequentialAgentRunExecutionCustody
            or source._coordinator is not coordinator
            or source._response_construction_coordinator_result_destination is not self
        ):
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            binding = self._binding
            if (
                type(binding) is tuple
                and len(binding) == 3
                and binding[0] is source
                and binding[1] is coordinator
                and binding[2] is custody
            ):
                return
            if binding is not None:
                raise RuntimeError(_UNAVAILABLE) from None
        source._require_exact_local_cli_owner()
        self._require_thread()
        with self._lock:
            self._require_thread()
            binding = self._binding
            if binding is None:
                self._binding = (source, coordinator, custody)
                return
            if (
                type(binding) is not tuple
                or len(binding) != 3
                or binding[0] is not source
                or binding[1] is not coordinator
                or binding[2] is not custody
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _bind_local_http(
        self,
        *,
        source: object,
        coordinator: object,
        custody: object,
        admission: object,
    ) -> None:
        """Bind only through one separately sealed local.http foreground owner."""

        from branespace.app.services.agents.runs.sequential.construction.local_http.destination import (
            _require_exact_local_http_foreground_admission,
        )
        from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
            _SequentialAgentRunExecutionCustody,
        )
        from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
            _SequentialAgentForegroundExecutionOwner,
        )

        if (
            type(source) is not _SequentialAgentForegroundExecutionOwner
            or type(custody) is not _SequentialAgentRunExecutionCustody
            or source._coordinator is not coordinator
            or source._response_construction_coordinator_result_destination is not self
        ):
            raise TypeError(_UNAVAILABLE) from None
        _require_exact_local_http_foreground_admission(source, admission=admission)
        self._require_thread()
        with self._lock:
            self._require_thread()
            binding = self._binding
            if binding is None:
                self._binding = (source, coordinator, custody)
                return
            if (
                type(binding) is not tuple
                or len(binding) != 3
                or binding[0] is not source
                or binding[1] is not coordinator
                or binding[2] is not custody
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _require_bound(self, *, coordinator: object, custody: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            binding = self._binding
            if (
                type(binding) is not tuple
                or len(binding) != 3
                or binding[1] is not coordinator
                or binding[2] is not custody
                or self._publication is not None
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _deposit_from_constructor(self, result: object) -> None:
        from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
            SequentialAgentRunExecutionResult,
        )

        if type(result) is not SequentialAgentRunExecutionResult:
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            binding = self._binding
            publication = self._publication
            if type(binding) is not tuple or len(binding) != 3:
                raise RuntimeError(_UNAVAILABLE) from None
            if publication is None:
                claim = _SequentialResponseConstructionCoordinatorResultClaim(
                    _guard=_CLAIM_GUARD,
                    result=result,
                    seal=object(),
                )
                self._publication = (claim, "deposited")
                return
            if (
                type(publication) is not tuple
                or len(publication) != 2
                or publication[1] not in {"deposited", "published", "claimed"}
                or type(publication[0]) is not _SequentialResponseConstructionCoordinatorResultClaim
                or publication[0].result is not result
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _publish(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._publication
            if (
                type(publication) is not tuple
                or len(publication) != 2
                or publication[1] not in {"deposited", "published", "claimed"}
                or type(publication[0]) is not _SequentialResponseConstructionCoordinatorResultClaim
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication[1] == "deposited":
                self._publication = (publication[0], "published")

    def _recover_publication(self) -> bool:
        try:
            self._require_thread()
            with self._lock:
                self._require_thread()
                publication = self._publication
                if (
                    type(publication) is not tuple
                    or len(publication) != 2
                    or publication[1] not in {"deposited", "published", "claimed"}
                    or type(publication[0])
                    is not _SequentialResponseConstructionCoordinatorResultClaim
                ):
                    return False
            try:
                self._publish()
            except BaseException:
                self._publish()
            return True
        except BaseException:
            return False

    def _publication_state(self) -> str:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._publication
            if publication is None:
                return "absent"
            if type(publication) is not tuple or len(publication) != 2:
                raise RuntimeError(_UNAVAILABLE) from None
            retained, phase = publication
            if phase in {"deposited", "published", "claimed"}:
                if type(retained) is not _SequentialResponseConstructionCoordinatorResultClaim:
                    raise RuntimeError(_UNAVAILABLE) from None
                return phase
            if phase == "acknowledged":
                return phase
            raise RuntimeError(_UNAVAILABLE) from None

    def _claim(self) -> _SequentialResponseConstructionCoordinatorResultClaim:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._publication
            if (
                type(publication) is not tuple
                or len(publication) != 2
                or publication[1] not in {"published", "claimed"}
                or type(publication[0]) is not _SequentialResponseConstructionCoordinatorResultClaim
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._publication = (publication[0], "claimed")
            return publication[0]

    def _acknowledge(self, claim: object, *, destination: object) -> None:
        from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
            _SequentialAgentForegroundExecutionOwner,
        )

        if (
            type(claim) is not _SequentialResponseConstructionCoordinatorResultClaim
            or type(destination) is not _SequentialAgentForegroundExecutionOwner
        ):
            raise TypeError(_UNAVAILABLE) from None
        destination._require_coordinator_result_retained(source=self, claim=claim)
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._publication
            binding = self._binding
            if (
                type(publication) is tuple
                and len(publication) == 2
                and publication[0] is claim.seal
                and publication[1] == "acknowledged"
            ):
                self._binding = None
                return
            if (
                type(publication) is not tuple
                or len(publication) != 2
                or publication[0] is not claim
                or publication[1] != "claimed"
                or type(binding) is not tuple
                or len(binding) != 3
                or binding[0] is not destination
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._publication = (claim.seal, "acknowledged")
            self._binding = None

    def _acknowledge_no_result(self, *, destination: object) -> None:
        from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
            _SequentialAgentForegroundExecutionOwner,
        )

        if type(destination) is not _SequentialAgentForegroundExecutionOwner:
            raise TypeError(_UNAVAILABLE) from None
        destination._require_coordinator_result_absent(source=self)
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._publication
            binding = self._binding
            if publication == (None, "acknowledged"):
                self._binding = None
                return
            if (
                publication is not None
                or type(binding) is not tuple
                or len(binding) != 3
                or binding[0] is not destination
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._publication = (None, "acknowledged")
            self._binding = None

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<sequential coordinator result handoff material=redacted>"


def _open_sequential_response_construction_coordinator_result_handoff() -> (
    _SequentialResponseConstructionCoordinatorResultHandoff
):
    return _SequentialResponseConstructionCoordinatorResultHandoff(_guard=_HANDOFF_GUARD)


def _deposit_sequential_response_construction_coordinator_result(
    destination: object,
    result: object,
) -> None:
    if type(destination) is not _SequentialResponseConstructionCoordinatorResultHandoff:
        raise TypeError(_UNAVAILABLE) from None
    destination._deposit_from_constructor(result)


def _claim_sequential_response_construction_coordinator_result(
    claim: object,
) -> object:
    from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
        SequentialAgentRunExecutionResult,
    )

    if (
        type(claim) is not _SequentialResponseConstructionCoordinatorResultClaim
        or type(claim.result) is not SequentialAgentRunExecutionResult
    ):
        raise TypeError(_UNAVAILABLE) from None
    return claim.result


__all__: tuple[str, ...] = ()
