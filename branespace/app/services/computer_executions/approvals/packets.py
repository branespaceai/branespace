from __future__ import annotations

from typing import Any, NoReturn, final

from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    parse_computer_supervised_challenge,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengePacket,
    ComputerExecutionPlan,
    computer_execution_plan_commitment,
    computer_execution_plan_commitment_matches,
    computer_execution_plan_fingerprint,
    parse_computer_execution_challenge_packet,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    ComputerExecutionSupervisionValidationError,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionContractValidationError,
    ComputerExecutionRequest,
)

__all__ = (
    "ParsedComputerExecutionChallengePacket",
    "VerifiedComputerExecutionChallengePacket",
    "parse_unique_computer_execution_challenge_packet",
    "verify_computer_execution_challenge_packet",
)

_SUPPORTED_PACKET_CONTRACT_IDS = (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
_CAPSULE_TRANSFER_ERROR = "Computer execution challenge-packet capsules cannot be transferred."


@final
class ParsedComputerExecutionChallengePacket:
    """One sensitive packet parsed under exactly one accepted platform contract."""

    __slots__ = ("_contract_id", "_packet")

    def __init__(self) -> None:
        raise TypeError("Parsed challenge packets must be verifier-created.")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("ParsedComputerExecutionChallengePacket cannot be subclassed.")

    @property
    def challenge_id(self) -> str:
        return self._packet.challenge_id

    @property
    def packet(self) -> ComputerExecutionChallengePacket:
        return self._packet

    @property
    def contract_id(self) -> str:
        return self._contract_id

    def __repr__(self) -> str:
        return "<ParsedComputerExecutionChallengePacket redacted>"

    def __setattr__(self, name: str, value: object) -> NoReturn:
        del name, value
        raise AttributeError("Parsed computer execution challenge packets are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError(_CAPSULE_TRANSFER_ERROR)

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError(_CAPSULE_TRANSFER_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_CAPSULE_TRANSFER_ERROR)

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError(_CAPSULE_TRANSFER_ERROR)

    def __getstate__(self) -> NoReturn:
        raise TypeError(_CAPSULE_TRANSFER_ERROR)


@final
class VerifiedComputerExecutionChallengePacket:
    """An exact packet/challenge proof with no provider or mutable-runtime authority."""

    __slots__ = (
        "_challenge",
        "_contract_id",
        "_fingerprint",
        "_packet",
        "_plan",
    )

    def __init__(self) -> None:
        raise TypeError("Verified challenge packets must be verifier-created.")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("VerifiedComputerExecutionChallengePacket cannot be subclassed.")

    @property
    def challenge(self) -> ComputerSupervisedChallenge:
        return self._challenge

    @property
    def packet(self) -> ComputerExecutionChallengePacket:
        return self._packet

    @property
    def request(self) -> ComputerExecutionRequest:
        return self._packet.request

    @property
    def contract_id(self) -> str:
        return self._contract_id

    @property
    def plan(self) -> ComputerExecutionPlan:
        return self._plan

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    def __repr__(self) -> str:
        return "<VerifiedComputerExecutionChallengePacket redacted>"

    def __setattr__(self, name: str, value: object) -> NoReturn:
        del name, value
        raise AttributeError("Verified computer execution challenge packets are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError(_CAPSULE_TRANSFER_ERROR)

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError(_CAPSULE_TRANSFER_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_CAPSULE_TRANSFER_ERROR)

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError(_CAPSULE_TRANSFER_ERROR)

    def __getstate__(self) -> NoReturn:
        raise TypeError(_CAPSULE_TRANSFER_ERROR)


def parse_unique_computer_execution_challenge_packet(
    payload: object,
) -> ParsedComputerExecutionChallengePacket | None:
    """Parse one packet only when exactly one accepted transport contract fits."""

    parsed: list[tuple[ComputerExecutionChallengePacket, str]] = []
    for contract_id in _SUPPORTED_PACKET_CONTRACT_IDS:
        try:
            packet = parse_computer_execution_challenge_packet(
                payload,
                contract_id=contract_id,
            )
        except (
            ComputerExecutionContractValidationError,
            ComputerExecutionSupervisionValidationError,
        ):
            continue
        parsed.append((packet, contract_id))
    if len(parsed) != 1:
        return None
    packet, contract_id = parsed[0]
    return _new_parsed_capsule(packet=packet, contract_id=contract_id)


def verify_computer_execution_challenge_packet(
    *,
    parsed: ParsedComputerExecutionChallengePacket,
    challenge: ComputerSupervisedChallenge,
) -> VerifiedComputerExecutionChallengePacket | None:
    """Bind a uniquely parsed packet to one exact durable challenge snapshot."""

    if type(parsed) is not ParsedComputerExecutionChallengePacket:
        return None
    try:
        revalidated_challenge = revalidate_computer_supervised_challenge(challenge)
        exact_challenge = parse_computer_supervised_challenge(revalidated_challenge.to_payload())
        if exact_challenge != revalidated_challenge:
            return None
        packet = parse_computer_execution_challenge_packet(
            parsed.packet.to_transport_payload(),
            contract_id=parsed.contract_id,
        )
        plan = ComputerExecutionPlan(
            schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
            profile_id=exact_challenge.profile_id,
            challenge_id=exact_challenge.challenge_id,
            host_generation_id=exact_challenge.host_generation_id,
            command_name=exact_challenge.command_name,
            command_origin=exact_challenge.command_origin,
            actor_id=exact_challenge.actor_id,
            authority_scope=exact_challenge.authority_scope,
            presenter_id=exact_challenge.presenter_id,
            approval_method=exact_challenge.approval_method,
            resource_reference=packet.resource_reference,
            binding_digest=exact_challenge.binding_digest,
            policy_digest=exact_challenge.policy_digest,
            limits_digest=exact_challenge.limits_digest,
            issued_at=exact_challenge.issued_at,
            expires_at=exact_challenge.expires_at,
            warning_id=exact_challenge.warning_id,
            request_schema_id=exact_challenge.request_schema_id,
            request=packet.request,
        )
        recomputed_plan_commitment = computer_execution_plan_commitment(
            plan,
            packet.challenge_token,
        )
        fingerprint = computer_execution_plan_fingerprint(recomputed_plan_commitment)
        if (
            packet.challenge_id != exact_challenge.challenge_id
            or packet.resource_reference != exact_challenge.resource_reference
            or not computer_execution_plan_commitment_matches(
                plan,
                packet.challenge_token,
                exact_challenge.plan_commitment,
            )
            or exact_challenge.fingerprint != fingerprint
        ):
            return None
    except (
        AttributeError,
        ComputerExecutionContractValidationError,
        ComputerExecutionSupervisionValidationError,
    ):
        return None
    return _new_verified_capsule(
        challenge=exact_challenge,
        packet=packet,
        contract_id=parsed.contract_id,
        plan=plan,
        fingerprint=fingerprint,
    )


def _new_parsed_capsule(
    *,
    packet: ComputerExecutionChallengePacket,
    contract_id: str,
) -> ParsedComputerExecutionChallengePacket:
    capsule = object.__new__(ParsedComputerExecutionChallengePacket)
    object.__setattr__(capsule, "_packet", packet)
    object.__setattr__(capsule, "_contract_id", contract_id)
    return capsule


def _new_verified_capsule(
    *,
    challenge: ComputerSupervisedChallenge,
    packet: ComputerExecutionChallengePacket,
    contract_id: str,
    plan: ComputerExecutionPlan,
    fingerprint: str,
) -> VerifiedComputerExecutionChallengePacket:
    capsule = object.__new__(VerifiedComputerExecutionChallengePacket)
    object.__setattr__(capsule, "_challenge", challenge)
    object.__setattr__(capsule, "_packet", packet)
    object.__setattr__(capsule, "_contract_id", contract_id)
    object.__setattr__(capsule, "_plan", plan)
    object.__setattr__(capsule, "_fingerprint", fingerprint)
    return capsule
