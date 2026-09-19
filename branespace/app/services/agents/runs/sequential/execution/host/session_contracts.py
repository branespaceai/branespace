"""Content-free process-local contracts for the ADR-123 worker-host bridge."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, NoReturn
from uuid import RFC_4122, UUID

_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_FREEZE_PROOF_SEAL = object()


class SequentialAgentWorkerHostSessionUnavailable(RuntimeError):
    """The exact live worker-host callback session is unavailable."""


@dataclass(frozen=True, slots=True)
class SequentialAgentHostSessionState:
    """Content-free diagnostic state for one process-local callback session."""

    semantic_operation_count: int
    durable_callback_attempt_count: int
    delivered_frame_count: int
    base_handle_count: int
    memory_handle_count: int
    transient_handle_count: int
    memory_recalled: bool
    operation_active: bool
    frame_pending: bool
    frozen: bool
    cancellation_revoked: bool
    poisoned: bool
    outcome_unknown: bool

    def __post_init__(self) -> None:
        for field_name in (
            "semantic_operation_count",
            "durable_callback_attempt_count",
            "delivered_frame_count",
            "base_handle_count",
            "memory_handle_count",
            "transient_handle_count",
        ):
            value = getattr(self, field_name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field_name} must be a nonnegative integer.")
        for field_name in (
            "memory_recalled",
            "operation_active",
            "frame_pending",
            "frozen",
            "cancellation_revoked",
            "poisoned",
            "outcome_unknown",
        ):
            if type(getattr(self, field_name)) is not bool:
                raise TypeError(f"{field_name} must be a bool.")


@dataclass(frozen=True, slots=True, repr=False, init=False)
class SequentialAgentHostCallbacksFreezeProof:
    """Guarded proof that one exact callback affinity is frozen and quiescent."""

    run_id: str
    session_id: str
    worker_generation_id: str
    binding_digest: str
    authority_scope_digest: str
    callbacks_frozen: bool
    no_active_callback: bool

    def __init__(
        self,
        *,
        run_id: str,
        session_id: str,
        worker_generation_id: str,
        binding_digest: str,
        authority_scope_digest: str,
        callbacks_frozen: bool,
        no_active_callback: bool,
        _seal: object,
    ) -> None:
        if _seal is not _FREEZE_PROOF_SEAL:
            raise TypeError("callback freeze proof requires live host-session custody.")
        object.__setattr__(self, "run_id", _require_uuid("run_id", run_id))
        object.__setattr__(self, "session_id", _require_uuid("session_id", session_id))
        object.__setattr__(
            self,
            "worker_generation_id",
            _require_uuid("worker_generation_id", worker_generation_id),
        )
        object.__setattr__(
            self,
            "binding_digest",
            _require_digest("binding_digest", binding_digest),
        )
        object.__setattr__(
            self,
            "authority_scope_digest",
            _require_digest("authority_scope_digest", authority_scope_digest),
        )
        if callbacks_frozen is not True or no_active_callback is not True:
            raise ValueError("callback freeze proof requires exact frozen literals.")
        object.__setattr__(self, "callbacks_frozen", True)
        object.__setattr__(self, "no_active_callback", True)

    def __repr__(self) -> str:
        return "<sequential agent host callbacks freeze proof>"

    def __copy__(self) -> NoReturn:
        raise TypeError("callback freeze proof is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("callback freeze proof is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("callback freeze proof is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("callback freeze proof is nonserializable.")


def _create_host_callbacks_freeze_proof(
    *,
    host_session: object,
) -> SequentialAgentHostCallbacksFreezeProof:
    from branespace.app.services.agents.runs.function_tools.execution.host_session import (
        FunctionToolWorkerHostSession,
    )

    from .callback_protocol import _SequentialHostCallbackProtocol
    from .session import (
        SequentialAgentWorkerHostSession,
    )

    if type(host_session) not in {SequentialAgentWorkerHostSession, FunctionToolWorkerHostSession}:
        raise TypeError("callback freeze proof requires one exact host session.")
    try:
        lock = object.__getattribute__(host_session, "_lock")
        with lock:
            callback_state = host_session
            if type(host_session) is SequentialAgentWorkerHostSession:
                callback_state = object.__getattribute__(host_session, "_callback_protocol")
                if (
                    type(callback_state) is not _SequentialHostCallbackProtocol
                    or object.__getattribute__(callback_state, "_lock") is not lock
                    or object.__getattribute__(callback_state, "_run_id")
                    != object.__getattribute__(host_session, "_run").id
                    or object.__getattribute__(callback_state, "_owner_thread_id")
                    != object.__getattribute__(host_session, "_owner_thread_id")
                    or object.__getattribute__(callback_state, "_predicate")
                    is not object.__getattribute__(host_session, "_predicate")
                ):
                    raise TypeError("callback freeze proof requires exact protocol custody.")
            if (
                object.__getattribute__(callback_state, "_frozen") is not True
                or object.__getattribute__(callback_state, "_operation_active") is not None
            ):
                raise TypeError("callback freeze proof requires quiescent host custody.")
            run = object.__getattribute__(host_session, "_run")
            return SequentialAgentHostCallbacksFreezeProof(
                run_id=run.id,
                session_id=object.__getattribute__(host_session, "_session_id"),
                worker_generation_id=object.__getattribute__(
                    host_session,
                    "_worker_generation_id",
                ),
                binding_digest=object.__getattribute__(host_session, "_binding_digest"),
                authority_scope_digest=object.__getattribute__(
                    host_session,
                    "_authority_scope_digest",
                ),
                callbacks_frozen=True,
                no_active_callback=True,
                _seal=_FREEZE_PROOF_SEAL,
            )
    except TypeError:
        raise
    except Exception:
        raise TypeError("callback freeze proof requires live host custody.") from None


def _require_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a canonical UUID.") from exc
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(f"{field_name} must be a canonical RFC-4122 UUID.")
    return value


def _require_digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a canonical sha256 digest.")
    return value


__all__ = (
    "SequentialAgentHostCallbacksFreezeProof",
    "SequentialAgentHostSessionState",
    "SequentialAgentWorkerHostSessionUnavailable",
)
