from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from branespace.app.runtime.computer_execution_terminal import (
    ComputerExecutionControllingTerminalInputError,
    ComputerExecutionControllingTerminalUnavailableError,
    open_local_computer_execution_controlling_terminal,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)

from .challenge_packets import (
    ParsedComputerExecutionChallengePacket,
    VerifiedComputerExecutionChallengePacket,
    parse_unique_computer_execution_challenge_packet,
    verify_computer_execution_challenge_packet,
)
from .commands import admit_local_cli_supervised_computer_execution_approval
from .persistence import (
    ComputerChallengePresenterDecisionReceipt,
    ComputerChallengePresenterDecisionResult,
    ComputerChallengePresenterDecisionState,
    ComputerExecutionPersistenceOutcomeUnknownError,
    ComputerExecutionPersistenceUnavailableError,
    access_durable_challenge,
    apply_presenter_decision,
    read_durable_challenge,
)

__all__ = (
    "LocalComputerExecutionPresenterState",
    "approve_prepared_supervised_computer_execution_from_local_controlling_terminal",
    "approve_supervised_computer_execution_from_local_controlling_terminal",
)

_MAX_APPROVAL_PACKET_BYTES = 131_072
_MIN_SIGNED_64_BIT_INTEGER = -(1 << 63)
_MAX_SIGNED_64_BIT_INTEGER = (1 << 63) - 1

_TRUSTED_HOST_WARNING = (
    "WARNING: This command will run with your current user account on this trusted "
    "host. It can read, change, or delete files and use the network. Branespace does "
    "not isolate it or guarantee that child processes or side effects stop. Review "
    "every field before approving."
)


class LocalComputerExecutionPresenterState(StrEnum):
    APPROVED = "approved"
    PRESENTER_DENIED = "presenter_denied"
    CHALLENGE_EXPIRED = "challenge_expired"
    APPROVAL_DENIED = "approval_denied"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


def approve_supervised_computer_execution_from_local_controlling_terminal(
    *,
    app_home: Path,
) -> LocalComputerExecutionPresenterState:
    """Present and decide one exact challenge packet from the local terminal."""

    return _approve_from_local_controlling_terminal(
        app_home=app_home,
        prepared_packet_payload=None,
        read_hidden_packet=True,
    )


def approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
    *,
    app_home: Path,
    packet_payload: object,
) -> LocalComputerExecutionPresenterState:
    """Present one just-prepared in-memory packet and read only its phrase."""

    return _approve_from_local_controlling_terminal(
        app_home=app_home,
        prepared_packet_payload=packet_payload,
        read_hidden_packet=False,
    )


def _approve_from_local_controlling_terminal(
    *,
    app_home: Path,
    prepared_packet_payload: object,
    read_hidden_packet: bool,
) -> LocalComputerExecutionPresenterState:
    if not admit_local_cli_supervised_computer_execution_approval():
        return LocalComputerExecutionPresenterState.APPROVAL_DENIED
    if not isinstance(app_home, Path):
        return LocalComputerExecutionPresenterState.UNAVAILABLE

    parsed_in_memory: ParsedComputerExecutionChallengePacket | None = None
    if not read_hidden_packet:
        parsed_in_memory = parse_unique_computer_execution_challenge_packet(prepared_packet_payload)
        if parsed_in_memory is None:
            return LocalComputerExecutionPresenterState.APPROVAL_DENIED

    verified_after_access: VerifiedComputerExecutionChallengePacket | None = None
    presenter_approved: bool | None = None
    persistence_outcome_unknown = False
    try:
        with open_local_computer_execution_controlling_terminal() as terminal:
            if read_hidden_packet:
                packet_bytes = terminal.read_hidden_approval_packet()
                packet_payload = _decode_exact_canonical_packet(packet_bytes)
                packet_bytes = b""
                if packet_payload is None:
                    return LocalComputerExecutionPresenterState.APPROVAL_DENIED
                parsed = parse_unique_computer_execution_challenge_packet(packet_payload)
                packet_payload = {}
                if parsed is None:
                    return LocalComputerExecutionPresenterState.APPROVAL_DENIED
            else:
                parsed = parsed_in_memory

            try:
                immutable_challenge = read_durable_challenge(
                    app_home=app_home,
                    challenge_id=parsed.challenge_id,
                )
            except ComputerExecutionPersistenceOutcomeUnknownError:
                persistence_outcome_unknown = True
                return LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN
            except ComputerExecutionPersistenceUnavailableError:
                return LocalComputerExecutionPresenterState.UNAVAILABLE
            if immutable_challenge is None:
                return LocalComputerExecutionPresenterState.APPROVAL_DENIED

            verified_before_access = verify_computer_execution_challenge_packet(
                parsed=parsed,
                challenge=immutable_challenge,
            )
            if verified_before_access is None:
                return LocalComputerExecutionPresenterState.APPROVAL_DENIED

            try:
                accessed_challenge = access_durable_challenge(
                    app_home=app_home,
                    challenge_id=parsed.challenge_id,
                    now=_current_utc_timestamp(),
                )
            except ComputerExecutionPersistenceOutcomeUnknownError:
                persistence_outcome_unknown = True
                return LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN
            except ComputerExecutionPersistenceUnavailableError:
                return LocalComputerExecutionPresenterState.UNAVAILABLE
            if accessed_challenge is None:
                return LocalComputerExecutionPresenterState.APPROVAL_DENIED

            verified_after_access = verify_computer_execution_challenge_packet(
                parsed=parsed,
                challenge=accessed_challenge,
            )
            if verified_after_access is None:
                return LocalComputerExecutionPresenterState.APPROVAL_DENIED
            if verified_after_access.challenge.state is ComputerSupervisedChallengeState.EXPIRED:
                return LocalComputerExecutionPresenterState.CHALLENGE_EXPIRED
            if (
                verified_after_access.challenge.state
                is not ComputerSupervisedChallengeState.PREPARED
            ):
                return LocalComputerExecutionPresenterState.APPROVAL_DENIED

            display_bytes, expected_phrase = _render_presenter_display(verified_after_access)
            if read_hidden_packet:
                presenter_approved = terminal.present_and_confirm(
                    display_bytes=display_bytes,
                    expected_phrase=expected_phrase,
                )
            else:
                presenter_approved = terminal.present_and_confirm_prepared(
                    display_bytes=display_bytes,
                    expected_phrase=expected_phrase,
                )
    except ComputerExecutionControllingTerminalInputError:
        if persistence_outcome_unknown:
            return LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN
        return LocalComputerExecutionPresenterState.APPROVAL_DENIED
    except ComputerExecutionControllingTerminalUnavailableError:
        if persistence_outcome_unknown:
            return LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN
        return LocalComputerExecutionPresenterState.UNAVAILABLE
    except Exception:
        if persistence_outcome_unknown:
            return LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN
        return LocalComputerExecutionPresenterState.UNAVAILABLE

    if verified_after_access is None or type(presenter_approved) is not bool:
        return LocalComputerExecutionPresenterState.UNAVAILABLE

    try:
        transitioned_at = _current_utc_timestamp()
        decision = apply_presenter_decision(
            app_home=app_home,
            expected=verified_after_access.challenge,
            presenter_approved=presenter_approved,
            transitioned_at=transitioned_at,
        )
    except ComputerExecutionPersistenceOutcomeUnknownError:
        return LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN
    except ComputerExecutionPersistenceUnavailableError:
        return LocalComputerExecutionPresenterState.UNAVAILABLE
    except Exception:
        return LocalComputerExecutionPresenterState.UNAVAILABLE

    return _validated_presenter_state_from_persistence(
        decision=decision,
        expected=verified_after_access.challenge,
        presenter_approved=presenter_approved,
        transitioned_at=transitioned_at,
    )


def _decode_exact_canonical_packet(value: object) -> dict[str, Any] | None:
    if type(value) is not bytes or not value or len(value) > _MAX_APPROVAL_PACKET_BYTES:
        return None
    try:
        decoded = value.decode("utf-8", errors="strict")
        parsed = json.loads(
            decoded,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_int=_parse_signed_64_bit_integer,
            parse_float=_reject_json_number,
            parse_constant=_reject_json_number,
        )
        if type(parsed) is not dict or canonical_json_bytes(parsed) != value:
            return None
    except Exception:
        return None
    return parsed


def _parse_signed_64_bit_integer(token: str) -> int:
    if type(token) is not str or not token or len(token) > 20:
        raise ValueError("JSON integer is outside the accepted range.")
    value = int(token)
    if not _MIN_SIGNED_64_BIT_INTEGER <= value <= _MAX_SIGNED_64_BIT_INTEGER:
        raise ValueError("JSON integer is outside the accepted range.")
    return value


def _reject_json_number(token: str) -> int:
    del token
    raise ValueError("JSON number form is not accepted.")


def _render_presenter_display(
    verified: VerifiedComputerExecutionChallengePacket,
) -> tuple[bytes, bytes]:
    if type(verified) is not VerifiedComputerExecutionChallengePacket:
        raise TypeError("verified challenge packet is invalid.")

    expected_phrase = f"execute {verified.fingerprint}".encode("ascii")
    lines = [
        _TRUSTED_HOST_WARNING.encode("ascii"),
        _render_field("executable", verified.request.executable),
        _render_field("cwd", verified.request.cwd),
    ]
    lines.extend(
        _render_field(f"argument[{index}]", argument)
        for index, argument in enumerate(verified.request.arguments)
    )
    lines.append(
        _render_field(
            "approval_phrase",
            expected_phrase.decode("ascii"),
        )
    )
    return b"\n".join(lines) + b"\n", expected_phrase


def _render_field(label: str, value: str) -> bytes:
    if (
        type(label) is not str
        or not label
        or not label.isascii()
        or any(character < " " or character > "~" for character in label)
    ):
        raise ValueError("presenter field label is invalid.")
    return label.encode("ascii") + b" = " + _quote_display_value(value)


def _quote_display_value(value: str) -> bytes:
    if type(value) is not str:
        raise TypeError("presenter field value is invalid.")
    rendered = ['"']
    for character in value:
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise ValueError("presenter field contains an unpaired surrogate.")
        if 0x20 <= code_point <= 0x7E:
            if character in {'"', "\\"}:
                rendered.append("\\")
            rendered.append(character)
        elif code_point <= 0xFFFF:
            rendered.append(f"\\u{code_point:04X}")
        else:
            supplementary = code_point - 0x10000
            high_surrogate = 0xD800 + (supplementary >> 10)
            low_surrogate = 0xDC00 + (supplementary & 0x3FF)
            rendered.append(f"\\u{high_surrogate:04X}\\u{low_surrogate:04X}")
    rendered.append('"')
    return "".join(rendered).encode("ascii")


def _current_utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validated_presenter_state_from_persistence(
    *,
    decision: object,
    expected: ComputerSupervisedChallenge,
    presenter_approved: bool,
    transitioned_at: str,
) -> LocalComputerExecutionPresenterState:
    try:
        if type(decision) is not ComputerChallengePresenterDecisionResult:
            raise TypeError("presenter decision result is invalid.")
        if decision.receipt is None:
            exact_receipt = None
        else:
            if type(decision.receipt) is not ComputerChallengePresenterDecisionReceipt:
                raise TypeError("presenter decision receipt is invalid.")
            exact_receipt = ComputerChallengePresenterDecisionReceipt(
                challenge=decision.receipt.challenge,
            )
        exact = ComputerChallengePresenterDecisionResult(
            state=decision.state,
            receipt=exact_receipt,
        )
        state = exact.state
        receipt = exact.receipt
        if state is ComputerChallengePresenterDecisionState.APPROVED:
            if presenter_approved is not True or receipt is None:
                raise ValueError("approved presenter result is incoherent.")
            replacement = approve_computer_supervised_challenge(
                expected,
                transitioned_at=transitioned_at,
            )
            if receipt.challenge != replacement:
                raise ValueError("approved presenter receipt is incoherent.")
        elif state is ComputerChallengePresenterDecisionState.PRESENTER_DENIED:
            if presenter_approved is not False or receipt is None:
                raise ValueError("denied presenter result is incoherent.")
            replacement = invalidate_computer_supervised_challenge(
                expected,
                transitioned_at=transitioned_at,
                invalidation_code=(ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED),
            )
            if receipt.challenge != replacement:
                raise ValueError("denied presenter receipt is incoherent.")
        elif state is ComputerChallengePresenterDecisionState.EXPIRED:
            if receipt is None:
                raise ValueError("expired presenter result is incoherent.")
            replacement = expire_computer_supervised_challenge(
                expected,
                transitioned_at=transitioned_at,
            )
            if receipt.challenge != replacement:
                raise ValueError("expired presenter receipt is incoherent.")
    except Exception:
        return LocalComputerExecutionPresenterState.UNAVAILABLE

    if state is ComputerChallengePresenterDecisionState.APPROVED:
        return LocalComputerExecutionPresenterState.APPROVED
    if state is ComputerChallengePresenterDecisionState.PRESENTER_DENIED:
        return LocalComputerExecutionPresenterState.PRESENTER_DENIED
    if state is ComputerChallengePresenterDecisionState.EXPIRED:
        return LocalComputerExecutionPresenterState.CHALLENGE_EXPIRED
    if (
        state is ComputerChallengePresenterDecisionState.MISSING
        or state is ComputerChallengePresenterDecisionState.NOT_PREPARED
        or state is ComputerChallengePresenterDecisionState.CAS_LOST
    ):
        return LocalComputerExecutionPresenterState.APPROVAL_DENIED
    return LocalComputerExecutionPresenterState.UNAVAILABLE
