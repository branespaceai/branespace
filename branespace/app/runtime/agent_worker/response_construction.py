"""Caller-retained selected-v2 destination for one launched worker."""

from __future__ import annotations

import os
import socket
import threading
from contextlib import suppress
from typing import NoReturn

_HANDOFF_GUARD = object()
_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE = (
    "selected v2 worker launch handoff is unavailable."
)


class _AgentRunSequentialWorkerResponseConstructionHandoff:
    __slots__ = (
        "_lock",
        "_owner_thread",
        "_owner_thread_id",
        "_process_id",
        "_session",
        "_state",
    )
    __hash__ = None

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _HANDOFF_GUARD:
            raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
        self._owner_thread_id = threading.get_ident()
        self._owner_thread = threading.current_thread()
        self._process_id = os.getpid()
        self._lock = threading.RLock()
        self._session = None
        self._state = "new"

    def _bind(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "new":
                self._state = "bound"
                return
            if self._state != "bound":
                raise RuntimeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)

    def _deposit(self, session: object) -> None:
        from .session import AgentRunSequentialWorkerBootstrapSession

        if type(session) is not AgentRunSequentialWorkerBootstrapSession:
            raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._session
            if self._state == "bound" and publication is None:
                self._session = (session, "deposited")
                return
            if (
                self._state != "bound"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[0] is not session
                or publication[1] not in {"deposited", "published", "claimed"}
            ):
                raise RuntimeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)

    def _publish(self, session: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._session
            if (
                self._state != "bound"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[0] is not session
                or publication[1] not in {"deposited", "published", "claimed"}
            ):
                raise RuntimeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
            if publication[1] == "deposited":
                self._session = (session, "published")

    def _recover_publication(self, session: object) -> bool:
        try:
            self._deposit(session)
            self._publish(session)
            return True
        except BaseException:
            return False

    def _claim(self):
        from .session import AgentRunSequentialWorkerBootstrapSession

        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._session
            if (
                self._state != "bound"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[1] not in {"published", "claimed"}
                or type(publication[0]) is not AgentRunSequentialWorkerBootstrapSession
            ):
                raise RuntimeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
            self._session = (publication[0], "claimed")
            return publication[0]

    def _acknowledge(self, session: object) -> None:
        from .session import AgentRunSequentialWorkerBootstrapSession

        if type(session) is not AgentRunSequentialWorkerBootstrapSession:
            raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._session
            if (
                type(publication) is tuple
                and len(publication) == 2
                and publication[1] == "acknowledged"
                and publication[0] is session._identity
            ):
                return
            if (
                self._state != "bound"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[1] != "claimed"
                or session is not publication[0]
            ):
                raise RuntimeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
            self._session = (session._identity, "acknowledged")

    def _require_thread(self) -> None:
        if (
            os.getpid() != self._process_id
            or threading.current_thread() is not self._owner_thread
            or threading.get_ident() != self._owner_thread_id
        ):
            raise RuntimeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)

    def __copy__(self) -> NoReturn:
        raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<selected v2 worker launch handoff material=redacted>"


def _open_agent_run_sequential_worker_response_construction_handoff() -> (
    _AgentRunSequentialWorkerResponseConstructionHandoff
):
    return _AgentRunSequentialWorkerResponseConstructionHandoff(_guard=_HANDOFF_GUARD)


def _launch_agent_run_sequential_worker_into_response_construction_handoff(
    *,
    app_home: object,
    recipe: object,
    destination: _AgentRunSequentialWorkerResponseConstructionHandoff,
) -> None:
    from .session import (
        AgentRunSequentialWorkerUnavailableError,
        _launch_agent_run_sequential_worker,
    )

    if type(destination) is not _AgentRunSequentialWorkerResponseConstructionHandoff:
        raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
    launched = _launch_agent_run_sequential_worker(
        app_home=app_home,
        recipe=recipe,
        response_construction_handoff=destination,
    )
    if launched is not None:
        raise AgentRunSequentialWorkerUnavailableError from None


def _retry_agent_run_sequential_worker_response_construction_cleanup(session: object) -> None:
    from .session import (
        AgentRunSequentialWorkerBootstrapSession,
        AgentRunSequentialWorkerUnavailableError,
        _bounded_finish_process,
        _require_agent_run_sequential_worker_termination_evidence,
        _termination_evidence_for,
    )

    if type(session) is not AgentRunSequentialWorkerBootstrapSession:
        raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
    with session._lock:
        evidence = session._termination_evidence
        if evidence is not None:
            _require_agent_run_sequential_worker_termination_evidence(session, evidence)
            return
        object.__setattr__(session, "_state", "aborting")
    with suppress(OSError):
        session._control.shutdown(socket.SHUT_RDWR)
    with suppress(OSError):
        session._control.close()
    termination = _bounded_finish_process(session._process)
    with suppress(OSError):
        session._liveness.close()
    with session._lock:
        if termination.reaped:
            object.__setattr__(
                session,
                "_termination_evidence",
                _termination_evidence_for(
                    process=session._process,
                    identity=session._identity,
                    affinity=session._semantic_affinity,
                    termination=termination,
                ),
            )
        object.__setattr__(session, "_state", "closed")
        session._shutdown_condition.notify_all()
        evidence = session._termination_evidence
    if evidence is None:
        raise AgentRunSequentialWorkerUnavailableError from None
    _require_agent_run_sequential_worker_termination_evidence(session, evidence)


__all__: tuple[str, ...] = ()
