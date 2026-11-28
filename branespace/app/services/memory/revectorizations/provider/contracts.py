from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID

from branespace.app.services.models.embedding.bound_invocations import (
    _PresealedModelEmbeddingChild,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    ModelEmbeddingVectorSpace,
)

__all__: tuple[str, ...] = ()

_CONTEXT_UNAVAILABLE_REASON = "Memory revectorization provider context unavailable."
_CONTEXT_OUTCOME_UNKNOWN_REASON = "Memory revectorization private outcome is unknown."
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_LIVE_AUTHORIZATION_STATES = (
    MemoryRevectorizeJobAuthorizationState.ACTIVE,
    MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
    MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
)


class _MemoryRevectorizationProviderContextPhase(StrEnum):
    BUILD = "build"
    CANCEL_RECONCILIATION = "cancel_reconciliation"
    CUTOVER_RECONCILIATION = "cutover_reconciliation"
    PROMOTION_RECONCILIATION = "promotion_reconciliation"


class _MemoryRevectorizationActiveGenerationRole(StrEnum):
    SOURCE_ACTIVE = "source_active"
    TARGET_ACTIVE = "target_active"


class _MemoryRevectorizationKnownPrivateOutcome(StrEnum):
    PROMOTION_COMMITTED = "promotion_committed"
    PROMOTION_CONFIRMED = "promotion_confirmed"
    ABANDONMENT_COMMITTED = "abandonment_committed"


class _MemoryRevectorizationContextUnavailable(RuntimeError):
    """Fixed provider-visible failure for a denied or revoked context operation."""


class _MemoryRevectorizationContextOutcomeUnknown(RuntimeError):
    """Fixed host-visible failure when a private transaction cannot be classified."""


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationVectorSpaceIdentity:
    """Closed content-free identity for the sealed source vector space."""

    provider_id: str
    model_id: str
    schema_id: str
    digest: str

    def __post_init__(self) -> None:
        try:
            _require_identifier(self.provider_id)
            _require_identifier(self.model_id)
            if self.schema_id != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
                raise ValueError
            _require_sha256_digest(self.digest)
        except Exception:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<Memory revectorization vector-space identity>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationTargetVectorSpace:
    """Closed target identity plus its complete deeply frozen vector-space payload."""

    provider_id: str
    model_id: str
    schema_id: str
    digest: str
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        try:
            _require_identifier(self.provider_id)
            _require_identifier(self.model_id)
            if self.schema_id != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
                raise ValueError
            _require_sha256_digest(self.digest)
            vector_space = ModelEmbeddingVectorSpace.from_payload(self.payload)
            if (
                vector_space.payload["provider_id"] != self.provider_id
                or vector_space.model_id != self.model_id
                or vector_space.digest != self.digest
            ):
                raise ValueError
            object.__setattr__(self, "payload", vector_space.payload)
        except Exception:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

    @classmethod
    def from_vector_space(
        cls,
        *,
        provider_id: str,
        vector_space: ModelEmbeddingVectorSpace,
    ) -> _MemoryRevectorizationTargetVectorSpace:
        if type(vector_space) is not ModelEmbeddingVectorSpace:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON)
        return cls(
            provider_id=provider_id,
            model_id=vector_space.model_id,
            schema_id=MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            digest=vector_space.digest,
            payload=vector_space.payload,
        )

    def __repr__(self) -> str:
        return "<Memory revectorization target vector space>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationContextCheckpoint:
    """Exact host evidence returned by one current Job/settings fence read."""

    job_id: str
    job_authorization_digest: str
    acquisition_generation: int
    memory_scope_id: str
    operation_binding_digest: str
    desired_embedding_settings_revision: str
    target_vector_space_digest: str
    authorization_state: MemoryRevectorizeJobAuthorizationState

    def __post_init__(self) -> None:
        try:
            _require_uuid(self.job_id)
            _require_sha256_digest(self.job_authorization_digest)
            if type(self.acquisition_generation) is not int or self.acquisition_generation < 1:
                raise ValueError
            _require_identifier(self.memory_scope_id)
            _require_sha256_digest(self.operation_binding_digest)
            _require_identifier(self.desired_embedding_settings_revision)
            _require_sha256_digest(self.target_vector_space_digest)
            if (
                type(self.authorization_state) is not MemoryRevectorizeJobAuthorizationState
                or self.authorization_state not in _LIVE_AUTHORIZATION_STATES
            ):
                raise ValueError
        except Exception:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<Memory revectorization context checkpoint>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationPrivateOutcomeProof:
    """Opaque proof issued only after one known private transaction commit."""

    _owner: object = field(repr=False, compare=False)
    job_id: str
    acquisition_generation: int
    operation_binding_digest: str
    outcome: _MemoryRevectorizationKnownPrivateOutcome

    def __post_init__(self) -> None:
        try:
            if type(self._owner) is not object:
                raise ValueError
            _require_uuid(self.job_id)
            if type(self.acquisition_generation) is not int or self.acquisition_generation < 1:
                raise ValueError
            _require_sha256_digest(self.operation_binding_digest)
            if type(self.outcome) is not _MemoryRevectorizationKnownPrivateOutcome:
                raise ValueError
        except Exception:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<Memory revectorization private-outcome proof>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationProviderContextSnapshot:
    """Host-only frozen evidence from one revoked provider-context invocation."""

    failure_state: str | None
    outcome_unknown: bool
    known_private_outcome: _MemoryRevectorizationKnownPrivateOutcome | None
    private_outcome_proof: _MemoryRevectorizationPrivateOutcomeProof | None = field(repr=False)
    fatal_base_exception: BaseException | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    native_preparation_outcome_unknown: bool = False
    native_preparation_readiness_unavailable: bool = False

    def __post_init__(self) -> None:
        if (
            self.failure_state not in (None, "provider_failed", "unavailable")
            or type(self.outcome_unknown) is not bool
            or type(self.native_preparation_outcome_unknown) is not bool
            or type(self.native_preparation_readiness_unavailable) is not bool
            or (self.native_preparation_outcome_unknown and not self.outcome_unknown)
            or (
                self.native_preparation_readiness_unavailable
                and not self.native_preparation_outcome_unknown
            )
            or (self.known_private_outcome is None and self.private_outcome_proof is not None)
            or (
                type(self.known_private_outcome) is _MemoryRevectorizationKnownPrivateOutcome
                and (
                    type(self.private_outcome_proof)
                    is not _MemoryRevectorizationPrivateOutcomeProof
                    or self.private_outcome_proof.outcome is not self.known_private_outcome
                )
            )
            or (
                self.known_private_outcome is not None
                and type(self.known_private_outcome)
                is not _MemoryRevectorizationKnownPrivateOutcome
            )
            or (self.outcome_unknown and self.known_private_outcome is not None)
            or (
                self.fatal_base_exception is not None
                and not isinstance(self.fatal_base_exception, BaseException)
            )
        ):
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory revectorization provider-context snapshot>"


def _validate_phase_role(
    *,
    phase: _MemoryRevectorizationProviderContextPhase,
    role: _MemoryRevectorizationActiveGenerationRole,
) -> None:
    expected_role = {
        _MemoryRevectorizationProviderContextPhase.BUILD: (
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
        ),
        _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION: (
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
        ),
        _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION: (
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
        ),
        _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION: (
            _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE
        ),
    }[phase]
    if role is not expected_role:
        raise ValueError


def _validate_embedding_child(
    *,
    phase: _MemoryRevectorizationProviderContextPhase,
    child: _PresealedModelEmbeddingChild | None,
    target: _MemoryRevectorizationTargetVectorSpace,
) -> None:
    if phase is not _MemoryRevectorizationProviderContextPhase.BUILD:
        if child is not None:
            raise ValueError
        return
    if type(child) is not _PresealedModelEmbeddingChild:
        raise ValueError
    binding = child.binding
    if (
        child.purpose != MODEL_EMBED_DOCUMENT_PURPOSE
        or binding.provider_id != target.provider_id
        or binding.model_id != target.model_id
        or binding.vector_space_digest != target.digest
        or binding.vector_space.payload != target.payload
    ):
        raise ValueError


def _invoke_host_checkpoint_callback(
    callback: Callable[[], _MemoryRevectorizationContextCheckpoint] | None,
) -> _MemoryRevectorizationContextCheckpoint:
    if _rejects_async_or_generator_callable(callback):
        raise _context_unavailable() from None
    result = callback()
    if _is_escaped_async_or_generator(result):
        _close_escaped_callable_result(result)
        raise _context_unavailable() from None
    if type(result) is not _MemoryRevectorizationContextCheckpoint:
        raise _context_unavailable() from None
    return result


def _validate_host_callbacks(
    phase: _MemoryRevectorizationProviderContextPhase,
    host_checkpoint: object,
    host_reserve_cutover: object,
    host_prepare_generation: object,
    host_build_index: object,
    host_embedding_dispatch: object,
) -> None:
    if _rejects_async_or_generator_callable(host_checkpoint):
        raise ValueError
    if phase in (
        _MemoryRevectorizationProviderContextPhase.BUILD,
        _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION,
    ):
        if _rejects_async_or_generator_callable(host_reserve_cutover):
            raise ValueError
    elif host_reserve_cutover is not None:
        raise ValueError
    if (host_prepare_generation is None) != (host_build_index is None):
        raise ValueError
    if any(
        callback is not None and _rejects_async_or_generator_callable(callback)
        for callback in (host_prepare_generation, host_build_index)
    ) or _rejects_embedding_dispatch_fence(host_embedding_dispatch):
        raise ValueError


def _expected_state_for_phase(
    phase: _MemoryRevectorizationProviderContextPhase,
) -> MemoryRevectorizeJobAuthorizationState:
    return {
        _MemoryRevectorizationProviderContextPhase.BUILD: (
            MemoryRevectorizeJobAuthorizationState.ACTIVE
        ),
        _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION: (
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED
        ),
        _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION: (
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
        ),
        _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION: (
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
        ),
    }[phase]


def _rejects_async_or_generator_callable(value: object) -> bool:
    if not callable(value):
        return True
    if (
        inspect.iscoroutinefunction(value)
        or inspect.isgeneratorfunction(value)
        or inspect.isasyncgenfunction(value)
    ):
        return True
    declared_call = inspect.getattr_static(type(value), "__call__", None)
    return bool(
        inspect.iscoroutinefunction(declared_call)
        or inspect.isgeneratorfunction(declared_call)
        or inspect.isasyncgenfunction(declared_call)
    )


def _is_escaped_async_or_generator(value: object) -> bool:
    return inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value)


def _close_escaped_callable_result(value: object) -> None:
    if inspect.isasyncgen(value):
        pending_close = value.aclose()
        try:
            pending_close.send(None)
        except StopIteration:
            pass
        except Exception:
            pass
        finally:
            close = getattr(pending_close, "close", None)
            if callable(close):
                with suppress(Exception):
                    close()
        return
    if inspect.iscoroutine(value) or inspect.isgenerator(value):
        with suppress(Exception):
            value.close()


def _require_source_roots(value: object) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError
    return tuple(root.expanduser() for root in value)


def _embedding_dispatch_settlement(invocation_state: str) -> str:
    if invocation_state == "succeeded":
        return "succeeded"
    if invocation_state in ("unavailable", "authority_denied", "request_invalid"):
        return "not_dispatched"
    return invocation_state


def _rejects_embedding_dispatch_fence(value: object) -> bool:
    return value is not None and any(
        _rejects_async_or_generator_callable(getattr(value, name, None))
        for name in (
            "bind_dispatch",
            "start",
            "settle",
            "settle_non_dispatched_if_started",
            "hold_for_commit",
            "clear_in_tx",
            "confirm_committed",
        )
    )


def _finalize_embedding_dispatch(
    *,
    dispatch: Any,
    attempt_id: str,
    dispatch_recorded: bool,
    dispatch_uncertain: bool,
    result: object,
) -> tuple[str, Any]:
    """Return ('succeeded', response), ('unavailable', None), or ('outcome_unknown', exc|None)."""
    from branespace.app.services.models.embedding.bound_invocations import (
        _BoundModelEmbeddingInvocationResult,
    )
    from branespace.kernel.domain.models.model_embedding import ModelEmbeddingResponse

    try:
        if type(result) is not _BoundModelEmbeddingInvocationResult:
            raise ValueError
        result.__post_init__()
    except Exception:
        return (
            "outcome_unknown" if (dispatch_recorded or dispatch_uncertain) else "unavailable"
        ), None
    if dispatch_uncertain:
        if result.invocation_state == "unavailable" and dispatch is not None:
            try:
                if dispatch.settle_non_dispatched_if_started(attempt_id):
                    return "unavailable", None
            except BaseException as exc:
                return "outcome_unknown", exc
        return "outcome_unknown", None
    if result.invocation_state == "outcome_unknown":
        return "outcome_unknown", None
    if result.invocation_state == "succeeded" and type(result.response) is ModelEmbeddingResponse:
        if dispatch_recorded and dispatch is not None:
            dispatch.hold_for_commit(attempt_id)
        return "succeeded", result.response
    if dispatch_recorded and dispatch is not None:
        try:
            dispatch.settle(attempt_id, _embedding_dispatch_settlement(result.invocation_state))
        except BaseException as exc:
            return "outcome_unknown", exc
    return "unavailable", None


def _require_uuid(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError
    parsed = UUID(value)
    if str(parsed) != value:
        raise ValueError
    return value


def _require_identifier(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > 255
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise ValueError
    return value


def _require_sha256_digest(value: object) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError
    return value


def _context_unavailable() -> _MemoryRevectorizationContextUnavailable:
    return _MemoryRevectorizationContextUnavailable(_CONTEXT_UNAVAILABLE_REASON)


def _context_outcome_unknown() -> _MemoryRevectorizationContextOutcomeUnknown:
    return _MemoryRevectorizationContextOutcomeUnknown(_CONTEXT_OUTCOME_UNKNOWN_REASON)
