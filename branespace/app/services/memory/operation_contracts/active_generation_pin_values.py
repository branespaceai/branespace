from __future__ import annotations

import inspect
import re
from dataclasses import dataclass, field
from enum import StrEnum
from threading import RLock
from typing import Any
from uuid import UUID

from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDocumentEmbeddingDependency,
    MemoryRetentionInferenceDependency,
    _snapshot_memory_retention_inference_dependency,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID,
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryOperationProfileValidationError,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
    validate_memory_operation_profile_id,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MEMORY_ACTIVE_GENERATION_PIN_FACET_ID,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OPERATION_MAX_PARTICIPANTS,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)

MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID = MEMORY_ACTIVE_GENERATION_PIN_FACET_ID
MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON = "Memory active-generation pin unavailable."
MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_REASON = (
    "Memory active-generation vector space mismatch."
)

_ACTIVE_GENERATION_PIN_RESULT_FIELDS = frozenset(
    {
        "schema_id",
        "state",
        "generation_pin",
        "embedding_provider_id",
        "embedding_model_id",
        "vector_space_schema_id",
        "vector_space_digest",
    }
)
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAX_PIN_UTF8_BYTES = 1_024
_MAX_TARGET_ID_UTF8_BYTES = 255


class _MemoryActiveGenerationPinUnavailable(RuntimeError):
    """Fixed internal failure before final Memory binding or disclosure."""


class _MemoryActiveGenerationVectorSpaceMismatch(_MemoryActiveGenerationPinUnavailable):
    """The active generation does not match the current embedding vector space."""


class _MemoryActiveGenerationPinState(StrEnum):
    EMPTY = "empty"
    ACTIVE = "active"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallPrebindingSelection:
    provider_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope: MemoryScopeProfile
    recipient: MemoryRecipientProfile
    downstream_flow: MemoryDownstreamFlowProfile
    policy: MemoryPolicyProfile
    limits: MemoryLimitsProfile
    dependency_id: str

    def __post_init__(self) -> None:
        _validate_prebinding_selection(self)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObservePrebindingSelection:
    provider_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope: MemoryScopeProfile
    recipient: MemoryRecipientProfile
    downstream_flow: MemoryDownstreamFlowProfile
    policy: MemoryPolicyProfile
    limits: MemoryLimitsProfile
    dependency_id: str
    retention_inference: MemoryRetentionInferenceDependency | None = field(
        default=None,
        repr=False,
    )

    def __post_init__(self) -> None:
        _validate_prebinding_selection(self)
        if self.retention_inference is not None and (
            type(self.retention_inference) is not MemoryRetentionInferenceDependency
        ):
            raise _pin_unavailable()


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallPrebindingPlan:
    caller_plugin_id: str
    selections: tuple[_MemoryRecallPrebindingSelection, ...]

    def __post_init__(self) -> None:
        _validate_prebinding_plan(
            caller_plugin_id=self.caller_plugin_id,
            selections=self.selections,
            selection_type=_MemoryRecallPrebindingSelection,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObservePrebindingPlan:
    caller_plugin_id: str
    selections: tuple[_MemoryObservePrebindingSelection, ...]

    def __post_init__(self) -> None:
        _validate_prebinding_plan(
            caller_plugin_id=self.caller_plugin_id,
            selections=self.selections,
            selection_type=_MemoryObservePrebindingSelection,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryActiveGenerationPinQuery:
    memory_scope_id: str
    operation_nonce: str

    def __post_init__(self) -> None:
        try:
            validate_memory_operation_profile_id(
                "memory_scope_id",
                self.memory_scope_id,
            )
            _validate_operation_nonce(self.operation_nonce)
        except MemoryOperationProfileValidationError, ValueError:
            raise _pin_unavailable() from None


@dataclass(slots=True, repr=False, eq=False)
class _MemoryActiveGenerationPinResolverContext:
    _provider_database: Any = field(repr=False)
    _revoked: bool = field(default=False, init=False, repr=False)
    _lock: RLock = field(default_factory=RLock, init=False, repr=False)

    @property
    def provider_database(self) -> Any:
        with self._lock:
            if self._revoked:
                raise _pin_unavailable() from None
            return self._provider_database

    def _revoke(self) -> None:
        with self._lock:
            self._revoked = True
            self._provider_database = None

    def __repr__(self) -> str:
        return "<Memory active-generation pin resolver context>"


class _VolatileMemoryActiveGenerationPin:
    __slots__ = ("__lock", "__revoked", "__value")

    def __init__(self, value: str) -> None:
        self.__value = _validate_bounded_text(
            value,
            maximum_utf8_bytes=_MAX_PIN_UTF8_BYTES,
        )
        self.__revoked = False
        self.__lock = RLock()

    def _reveal_for_same_provider_context(self) -> str:
        with self.__lock:
            if self.__revoked:
                raise _pin_unavailable() from None
            return self.__value

    def _matches_for_same_provider_context(self, value: Any) -> bool:
        with self.__lock:
            if self.__revoked:
                raise _pin_unavailable() from None
            return type(value) is str and value == self.__value

    def _revoke(self) -> None:
        with self.__lock:
            self.__revoked = True
            self.__value = ""

    def __repr__(self) -> str:
        return "<volatile Memory active-generation pin>"


class _VolatileMemorySemanticInvocationClaim:
    """One-shot, repr-hidden claim joining preflight to one semantic invocation."""

    __slots__ = ("__lock", "__owner", "__state")

    def __init__(self) -> None:
        self.__lock = RLock()
        self.__owner: (
            tuple[
                object,
                str,
                _MemoryActiveGenerationPinState | None,
                object | None,
            ]
            | None
        ) = None
        self.__state = "ready"

    def _bind_materialized_wrapper(
        self,
        *,
        participant: object,
        operation_nonce: str,
        pin_state: _MemoryActiveGenerationPinState,
        active_pin: object | None,
    ) -> None:
        with self.__lock:
            candidate = (participant, operation_nonce, pin_state, active_pin)
            owner = self.__owner
            if owner is None:
                self.__owner = candidate
                return
            if (
                owner[0] is not participant
                or owner[1] != operation_nonce
                or owner[2] is not pin_state
                or owner[3] is not active_pin
            ):
                raise _pin_unavailable() from None

    def _bind_certified_unpinned_wrapper(
        self,
        *,
        participant: object,
        operation_nonce: str,
    ) -> None:
        with self.__lock:
            candidate = (participant, operation_nonce, None, None)
            owner = self.__owner
            if owner is None:
                self.__owner = candidate
                return
            if (
                owner[0] is not participant
                or owner[1] != operation_nonce
                or owner[2] is not None
                or owner[3] is not None
            ):
                raise _pin_unavailable() from None

    def _claim_for_semantic_invocation(self) -> None:
        with self.__lock:
            if self.__state != "ready":
                raise _pin_unavailable() from None
            self.__state = "claimed"

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"

    def __repr__(self) -> str:
        return "<volatile Memory semantic-invocation claim>"


@dataclass(frozen=True, slots=True, repr=False)
class _ResolvedMemoryActiveGenerationPin:
    state: _MemoryActiveGenerationPinState
    embedding_provider_id: str | None
    embedding_model_id: str | None
    vector_space_digest: str | None
    _active_pin: _VolatileMemoryActiveGenerationPin | None = field(
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryActiveGenerationPinState:
            raise _pin_unavailable()
        if self.state is _MemoryActiveGenerationPinState.EMPTY:
            if any(
                value is not None
                for value in (
                    self.embedding_provider_id,
                    self.embedding_model_id,
                    self.vector_space_digest,
                    self._active_pin,
                )
            ):
                raise _pin_unavailable()
            return
        _validate_bounded_text(
            self.embedding_provider_id,
            maximum_utf8_bytes=_MAX_TARGET_ID_UTF8_BYTES,
        )
        _validate_bounded_text(
            self.embedding_model_id,
            maximum_utf8_bytes=_MAX_TARGET_ID_UTF8_BYTES,
        )
        if (
            type(self._active_pin) is not _VolatileMemoryActiveGenerationPin
            or type(self.vector_space_digest) is not str
            or _SHA256_DIGEST_PATTERN.fullmatch(self.vector_space_digest) is None
        ):
            raise _pin_unavailable()


@dataclass(frozen=True, slots=True, repr=False)
class _MaterializedMemoryRecallParticipant:
    participant: PreparedMemoryRecallParticipant
    operation_nonce: str
    pin_state: _MemoryActiveGenerationPinState
    _active_pin: _VolatileMemoryActiveGenerationPin | None = field(
        repr=False,
        compare=False,
    )
    _claim: _VolatileMemorySemanticInvocationClaim = field(
        default_factory=_VolatileMemorySemanticInvocationClaim,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        _validate_materialized_wrapper(
            participant=self.participant,
            participant_type=PreparedMemoryRecallParticipant,
            operation_nonce=self.operation_nonce,
            pin_state=self.pin_state,
            active_pin=self._active_pin,
            claim=self._claim,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _MaterializedMemoryObserveParticipant:
    participant: PreparedMemoryObserveParticipant
    operation_nonce: str
    pin_state: _MemoryActiveGenerationPinState
    _active_pin: _VolatileMemoryActiveGenerationPin | None = field(
        repr=False,
        compare=False,
    )
    _claim: _VolatileMemorySemanticInvocationClaim = field(
        default_factory=_VolatileMemorySemanticInvocationClaim,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        _validate_materialized_wrapper(
            participant=self.participant,
            participant_type=PreparedMemoryObserveParticipant,
            operation_nonce=self.operation_nonce,
            pin_state=self.pin_state,
            active_pin=self._active_pin,
            claim=self._claim,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _CertifiedUnpinnedMemoryRecallParticipant:
    """One-shot host proof that this Recall lane has no generation resolver."""

    participant: PreparedMemoryRecallParticipant
    operation_nonce: str
    _claim: _VolatileMemorySemanticInvocationClaim = field(
        default_factory=_VolatileMemorySemanticInvocationClaim,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        _validate_certified_unpinned_wrapper(
            participant=self.participant,
            participant_type=PreparedMemoryRecallParticipant,
            operation_nonce=self.operation_nonce,
            claim=self._claim,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _CertifiedUnpinnedMemoryObserveParticipant:
    """One-shot host proof that this Observe lane needs no generation pin."""

    participant: PreparedMemoryObserveParticipant
    operation_nonce: str
    _claim: _VolatileMemorySemanticInvocationClaim = field(
        default_factory=_VolatileMemorySemanticInvocationClaim,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        _validate_certified_unpinned_wrapper(
            participant=self.participant,
            participant_type=PreparedMemoryObserveParticipant,
            operation_nonce=self.operation_nonce,
            claim=self._claim,
        )


def _validate_pin_result(raw_result: Any) -> _ResolvedMemoryActiveGenerationPin:
    if (
        type(raw_result) is not dict
        or len(raw_result) != len(_ACTIVE_GENERATION_PIN_RESULT_FIELDS)
        or any(type(key) is not str for key in raw_result)
        or frozenset(raw_result) != _ACTIVE_GENERATION_PIN_RESULT_FIELDS
    ):
        _close_rejected_result_no_raise(raw_result)
        raise _pin_unavailable()
    if (
        type(raw_result["schema_id"]) is not str
        or raw_result["schema_id"] != MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID
    ):
        raise _pin_unavailable()
    state = raw_result["state"]
    if type(state) is not str:
        raise _pin_unavailable()
    if state == _MemoryActiveGenerationPinState.EMPTY.value:
        if any(
            raw_result[field_name] is not None
            for field_name in (
                "generation_pin",
                "embedding_provider_id",
                "embedding_model_id",
                "vector_space_schema_id",
                "vector_space_digest",
            )
        ):
            raise _pin_unavailable()
        return _ResolvedMemoryActiveGenerationPin(
            state=_MemoryActiveGenerationPinState.EMPTY,
            embedding_provider_id=None,
            embedding_model_id=None,
            vector_space_digest=None,
            _active_pin=None,
        )
    if state != _MemoryActiveGenerationPinState.ACTIVE.value:
        raise _pin_unavailable()
    if (
        type(raw_result["vector_space_schema_id"]) is not str
        or raw_result["vector_space_schema_id"] != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID
    ):
        raise _pin_unavailable()
    provider_id = _validate_bounded_text(
        raw_result["embedding_provider_id"],
        maximum_utf8_bytes=_MAX_TARGET_ID_UTF8_BYTES,
    )
    model_id = _validate_bounded_text(
        raw_result["embedding_model_id"],
        maximum_utf8_bytes=_MAX_TARGET_ID_UTF8_BYTES,
    )
    vector_space_digest = raw_result["vector_space_digest"]
    if (
        type(vector_space_digest) is not str
        or _SHA256_DIGEST_PATTERN.fullmatch(vector_space_digest) is None
    ):
        raise _pin_unavailable()
    return _ResolvedMemoryActiveGenerationPin(
        state=_MemoryActiveGenerationPinState.ACTIVE,
        embedding_provider_id=provider_id,
        embedding_model_id=model_id,
        vector_space_digest=vector_space_digest,
        _active_pin=_VolatileMemoryActiveGenerationPin(raw_result["generation_pin"]),
    )


def _validate_prebinding_selection(
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
) -> None:
    if type(selection) not in (
        _MemoryRecallPrebindingSelection,
        _MemoryObservePrebindingSelection,
    ):
        raise _pin_unavailable()
    try:
        validate_memory_operation_profile_id("provider_id", selection.provider_id)
        validate_memory_operation_profile_id("dependency_id", selection.dependency_id)
    except MemoryOperationProfileValidationError:
        raise _pin_unavailable() from None
    if (
        type(selection.participant_ordinal) is not int
        or selection.participant_ordinal < 0
        or selection.participant_ordinal >= MEMORY_OPERATION_MAX_PARTICIPANTS
        or type(selection.participant_required) is not bool
        or type(selection.memory_scope) is not MemoryScopeProfile
        or type(selection.recipient) is not MemoryRecipientProfile
        or type(selection.downstream_flow) is not MemoryDownstreamFlowProfile
        or type(selection.policy) is not MemoryPolicyProfile
        or type(selection.limits) is not MemoryLimitsProfile
        or (
            type(selection) is _MemoryObservePrebindingSelection
            and selection.retention_inference is not None
            and type(selection.retention_inference) is not MemoryRetentionInferenceDependency
        )
    ):
        raise _pin_unavailable()


def _validate_prebinding_plan(
    *,
    caller_plugin_id: str,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
    selection_type: type[_MemoryRecallPrebindingSelection]
    | type[_MemoryObservePrebindingSelection],
) -> None:
    try:
        validate_memory_operation_profile_id("caller_plugin_id", caller_plugin_id)
    except MemoryOperationProfileValidationError:
        raise _pin_unavailable() from None
    if (
        type(selections) is not tuple
        or len(selections) > MEMORY_OPERATION_MAX_PARTICIPANTS
        or any(type(selection) is not selection_type for selection in selections)
    ):
        raise _pin_unavailable()
    provider_ids = tuple(selection.provider_id for selection in selections)
    ordinals = tuple(selection.participant_ordinal for selection in selections)
    if len(provider_ids) != len(set(provider_ids)) or len(ordinals) != len(set(ordinals)):
        raise _pin_unavailable()


def _snapshot_prebinding_selection(
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
) -> _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection:
    """Rematerialize caller-owned evidence before the one-shot private read."""

    _validate_prebinding_selection(selection)
    try:
        common = {
            "provider_id": selection.provider_id,
            "participant_ordinal": selection.participant_ordinal,
            "participant_required": selection.participant_required,
            "memory_scope": MemoryScopeProfile(selection.memory_scope.memory_scope_id),
            "recipient": MemoryRecipientProfile(selection.recipient.recipient_id),
            "downstream_flow": MemoryDownstreamFlowProfile(
                selection.downstream_flow.downstream_flow_id
            ),
            "policy": MemoryPolicyProfile(selection.policy.policy_id),
            "limits": MemoryLimitsProfile(selection.limits.limits_id),
            "dependency_id": selection.dependency_id,
        }
        if type(selection) is _MemoryRecallPrebindingSelection:
            snapshot: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection = (
                _MemoryRecallPrebindingSelection(**common)
            )
        else:
            snapshot = _MemoryObservePrebindingSelection(
                **common,
                retention_inference=_snapshot_retention_inference_dependency(
                    selection.retention_inference
                ),
            )
    except Exception:
        raise _pin_unavailable() from None
    if snapshot != selection:
        raise _pin_unavailable()
    return snapshot


def _snapshot_retention_inference_dependency(
    dependency: MemoryRetentionInferenceDependency | None,
) -> MemoryRetentionInferenceDependency | None:
    try:
        return _snapshot_memory_retention_inference_dependency(dependency)
    except Exception:
        raise _pin_unavailable() from None


def _validate_materialized_wrapper(
    *,
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    participant_type: type[PreparedMemoryRecallParticipant]
    | type[PreparedMemoryObserveParticipant],
    operation_nonce: str,
    pin_state: _MemoryActiveGenerationPinState,
    active_pin: _VolatileMemoryActiveGenerationPin | None,
    claim: _VolatileMemorySemanticInvocationClaim,
) -> None:
    if (
        type(participant) is not participant_type
        or type(pin_state) is not (_MemoryActiveGenerationPinState)
        or type(claim) is not _VolatileMemorySemanticInvocationClaim
    ):
        raise _pin_unavailable()
    _validate_operation_nonce(operation_nonce)
    if (pin_state is _MemoryActiveGenerationPinState.ACTIVE) is not (
        type(active_pin) is _VolatileMemoryActiveGenerationPin
    ):
        raise _pin_unavailable()
    claim._bind_materialized_wrapper(
        participant=participant,
        operation_nonce=operation_nonce,
        pin_state=pin_state,
        active_pin=active_pin,
    )
    if type(participant) is PreparedMemoryRecallParticipant and (
        (pin_state is _MemoryActiveGenerationPinState.ACTIVE)
        is not (participant.selection.dependency.query_embedding is not None)
    ):
        raise _pin_unavailable()
    dependency = participant.selection.dependency
    if type(participant) is PreparedMemoryRecallParticipant:
        if (
            dependency.desired_embedding_settings_revision is not None
            or dependency.payload["schema_id"] != MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID
        ):
            raise _pin_unavailable()
        return
    if type(dependency.document_embedding) is not MemoryDocumentEmbeddingDependency:
        raise _pin_unavailable()
    revision = dependency.desired_embedding_settings_revision
    if pin_state is _MemoryActiveGenerationPinState.ACTIVE:
        if revision is not None or dependency.payload["schema_id"] != (
            MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID
        ):
            raise _pin_unavailable()
        return
    if type(revision) is not str or dependency.payload["schema_id"] != (
        MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID
    ):
        raise _pin_unavailable()


def _validate_certified_unpinned_wrapper(
    *,
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    participant_type: type[PreparedMemoryRecallParticipant]
    | type[PreparedMemoryObserveParticipant],
    operation_nonce: str,
    claim: _VolatileMemorySemanticInvocationClaim,
) -> None:
    if type(participant) is not participant_type or type(claim) is not (
        _VolatileMemorySemanticInvocationClaim
    ):
        raise _pin_unavailable()
    _validate_operation_nonce(operation_nonce)
    claim._bind_certified_unpinned_wrapper(
        participant=participant,
        operation_nonce=operation_nonce,
    )
    dependency = participant.selection.dependency
    if (
        dependency.desired_embedding_settings_revision is not None
        or dependency.payload["schema_id"] != MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID
    ):
        raise _pin_unavailable()
    if type(participant) is PreparedMemoryRecallParticipant:
        if dependency.query_embedding is not None:
            raise _pin_unavailable()
        return
    if dependency.document_embedding is not None:
        raise _pin_unavailable()


def _validate_operation_nonce(value: Any) -> str:
    if type(value) is not str:
        raise ValueError
    try:
        parsed = UUID(value)
    except ValueError, AttributeError, TypeError:
        raise ValueError from None
    if str(parsed) != value:
        raise ValueError
    return value


def _validate_bounded_text(value: Any, *, maximum_utf8_bytes: int) -> str:
    if type(value) is not str or not value or value.strip() != value:
        raise _pin_unavailable()
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise _pin_unavailable() from None
    if len(encoded) > maximum_utf8_bytes:
        raise _pin_unavailable()
    return value


def _close_rejected_result_no_raise(value: Any) -> None:
    if not (inspect.iscoroutine(value) or inspect.isgenerator(value)):
        return
    try:
        value.close()
    except BaseException:
        return


def _revoke_resolved_pin_no_raise(
    resolved: _ResolvedMemoryActiveGenerationPin | None,
) -> None:
    if type(resolved) is not _ResolvedMemoryActiveGenerationPin:
        return
    active_pin = resolved._active_pin
    if type(active_pin) is not _VolatileMemoryActiveGenerationPin:
        return
    try:
        active_pin._revoke()
    except BaseException:
        return


def _should_sanitize_pin_failure(error: BaseException) -> bool:
    # Match the raised type before cleanup, without consulting an overridden __class__.
    return issubclass(type(error), Exception) and not issubclass(
        type(error), _MemoryActiveGenerationPinUnavailable
    )


def _pin_unavailable() -> _MemoryActiveGenerationPinUnavailable:
    return _MemoryActiveGenerationPinUnavailable(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)


def _active_generation_vector_space_mismatch() -> _MemoryActiveGenerationVectorSpaceMismatch:
    return _MemoryActiveGenerationVectorSpaceMismatch(
        MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_REASON
    )


__all__: tuple[str, ...] = ()
