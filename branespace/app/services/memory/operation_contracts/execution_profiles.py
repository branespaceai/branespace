from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_MAX_INPUT_COUNT,
    MEMORY_MAX_INPUT_TEXT_CHARACTERS,
    MEMORY_MAX_INPUT_UTF8_BYTES,
    MEMORY_RECALL_MAX_ITEM_COUNT,
    MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS,
    MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES,
)

from .dtos import (
    MEMORY_LIMITS_PROFILE_SCHEMA_ID,
    MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
    MEMORY_POLICY_PROFILE_SCHEMA_ID,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)

__all__: tuple[str, ...] = ()

_MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON = "Memory execution profile unavailable."

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class _MemoryExecutionProfileUnavailable(RuntimeError):
    """Fixed private failure for an unrecognized or unsealed execution profile."""


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallExecutionProfile:
    """Closed PoC limits for exactly one prepared recall participant."""

    policy_id: str
    limits_id: str
    memory_provider_call_limit: int = 1
    query_embedding_call_limit: int = 1
    deadline_seconds: None = None
    request_block_limit: int = MEMORY_MAX_INPUT_COUNT
    request_text_character_limit: int = MEMORY_MAX_INPUT_TEXT_CHARACTERS
    request_utf8_byte_limit: int = MEMORY_MAX_INPUT_UTF8_BYTES
    response_item_limit: int = MEMORY_RECALL_MAX_ITEM_COUNT
    response_text_character_limit: int = MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS
    response_utf8_byte_limit: int = MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES

    def __post_init__(self) -> None:
        if (
            type(self.policy_id) is not str
            or self.policy_id not in (_PERSISTENCE_ADMITTED_POLICY_ID, _NO_PERSISTENCE_POLICY_ID)
            or type(self.limits_id) is not str
            or self.limits_id != _BOUNDED_LIMITS_ID
            or type(self.memory_provider_call_limit) is not int
            or self.memory_provider_call_limit != 1
            or type(self.query_embedding_call_limit) is not int
            or self.query_embedding_call_limit != 1
            or self.deadline_seconds is not None
            or type(self.request_block_limit) is not int
            or self.request_block_limit != 64
            or type(self.request_text_character_limit) is not int
            or self.request_text_character_limit != 32_768
            or type(self.request_utf8_byte_limit) is not int
            or self.request_utf8_byte_limit != 8_388_608
            or type(self.response_item_limit) is not int
            or self.response_item_limit != 32
            or type(self.response_text_character_limit) is not int
            or self.response_text_character_limit != 8_192
            or type(self.response_utf8_byte_limit) is not int
            or self.response_utf8_byte_limit != 1_048_576
        ):
            raise _unavailable() from None


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObserveExecutionProfile:
    """Closed PoC persistence and callback limits for one observe participant."""

    policy_id: str
    limits_id: str
    persistence_admitted: bool
    memory_provider_call_limit: int = 1
    retention_inference_call_limit: int = 1
    document_embedding_call_limit: int = 1
    deadline_seconds: None = None
    request_block_limit: int = MEMORY_MAX_INPUT_COUNT
    request_text_character_limit: int = MEMORY_MAX_INPUT_TEXT_CHARACTERS
    request_utf8_byte_limit: int = MEMORY_MAX_INPUT_UTF8_BYTES

    def __post_init__(self) -> None:
        expected_persistence = None
        if type(self.policy_id) is str:
            expected_persistence = {
                _PERSISTENCE_ADMITTED_POLICY_ID: True,
                _NO_PERSISTENCE_POLICY_ID: False,
            }.get(self.policy_id)
        if (
            expected_persistence is None
            or type(self.limits_id) is not str
            or self.limits_id != _BOUNDED_LIMITS_ID
            or type(self.persistence_admitted) is not bool
            or self.persistence_admitted is not expected_persistence
            or type(self.memory_provider_call_limit) is not int
            or self.memory_provider_call_limit != 1
            or type(self.retention_inference_call_limit) is not int
            or self.retention_inference_call_limit != 1
            or type(self.document_embedding_call_limit) is not int
            or self.document_embedding_call_limit != 1
            or self.deadline_seconds is not None
            or type(self.request_block_limit) is not int
            or self.request_block_limit != 64
            or type(self.request_text_character_limit) is not int
            or self.request_text_character_limit != 32_768
            or type(self.request_utf8_byte_limit) is not int
            or self.request_utf8_byte_limit != 8_388_608
        ):
            raise _unavailable() from None


def _resolve_memory_recall_execution_profile(
    *,
    participant: PreparedMemoryRecallParticipant,
) -> _MemoryRecallExecutionProfile:
    try:
        policy_id, limits_id = _require_exact_profile_evidence(
            participant=participant,
            participant_type=PreparedMemoryRecallParticipant,
        )
        if policy_id not in (
            _PERSISTENCE_ADMITTED_POLICY_ID,
            _NO_PERSISTENCE_POLICY_ID,
        ):
            raise ValueError
        _require_bounded_limits(limits_id)
        return _MemoryRecallExecutionProfile(
            policy_id=policy_id,
            limits_id=limits_id,
        )
    except Exception:
        raise _unavailable() from None


def _resolve_memory_observe_execution_profile(
    *,
    participant: PreparedMemoryObserveParticipant,
) -> _MemoryObserveExecutionProfile:
    try:
        policy_id, limits_id = _require_exact_profile_evidence(
            participant=participant,
            participant_type=PreparedMemoryObserveParticipant,
        )
        if policy_id == _PERSISTENCE_ADMITTED_POLICY_ID:
            persistence_admitted = True
        elif policy_id == _NO_PERSISTENCE_POLICY_ID:
            persistence_admitted = False
        else:
            raise ValueError
        _require_bounded_limits(limits_id)
        return _MemoryObserveExecutionProfile(
            policy_id=policy_id,
            limits_id=limits_id,
            persistence_admitted=persistence_admitted,
        )
    except Exception:
        raise _unavailable() from None


def _require_exact_profile_evidence(
    *,
    participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    participant_type: type[PreparedMemoryObserveParticipant]
    | type[PreparedMemoryRecallParticipant],
) -> tuple[str, str]:
    if type(participant) is not participant_type:
        raise ValueError
    selection = participant.selection
    policy = selection.policy
    limits = selection.limits
    if type(policy) is not MemoryPolicyProfile or type(limits) is not MemoryLimitsProfile:
        raise ValueError
    binding_payload = participant.binding.payload
    if (
        not isinstance(binding_payload, Mapping)
        or binding_payload["policy_digest"]
        != _profile_digest(
            schema_id=MEMORY_POLICY_PROFILE_SCHEMA_ID,
            identity_field="policy_id",
            identity=policy.policy_id,
        )
        or binding_payload["limits_digest"]
        != _profile_digest(
            schema_id=MEMORY_LIMITS_PROFILE_SCHEMA_ID,
            identity_field="limits_id",
            identity=limits.limits_id,
        )
    ):
        raise ValueError
    return policy.policy_id, limits.limits_id


def _profile_digest(*, schema_id: str, identity_field: str, identity: str) -> str:
    return scoped_authority_scope_digest(
        {
            "schema_id": schema_id,
            "schema_version": MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
            identity_field: identity,
        }
    )


def _require_bounded_limits(limits_id: str) -> None:
    if limits_id != _BOUNDED_LIMITS_ID:
        raise ValueError


def _unavailable() -> _MemoryExecutionProfileUnavailable:
    return _MemoryExecutionProfileUnavailable(_MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON)
