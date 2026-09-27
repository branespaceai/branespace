from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from enum import StrEnum

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_AUTHORITY_PATTERN = re.compile(
    r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*/"
    r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
)


class RelevanceQueryOperationState(StrEnum):
    PREPARED = "prepared"
    IN_FLIGHT = "in_flight"
    SUCCEEDED = "succeeded"
    RESPONSE_REJECTED = "response_rejected"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"


class RelevanceQueryOperationKind(StrEnum):
    READINESS = "readiness"
    QUERY = "query"


class RelevanceQueryOperationValidationError(ValueError):
    """Raised when durable relevance-query operation state is malformed."""


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceQueryOperationRecord:
    operation_id: str
    operation_nonce: str
    operation_kind: RelevanceQueryOperationKind
    runtime_generation: str
    route_key_digest: str
    operation_route_digest: str
    source_plugin_id: str
    authority_id: str
    caller_plugin_id: str
    purpose_id: str
    focus_digest: str
    authority_scope_digest: str | None
    state: RelevanceQueryOperationState
    failure_code: str | None
    created_at: str
    updated_at: str
    nonce_consumed_at: str | None
    terminal_at: str | None
    focus_session_id: str | None = None
    availability_proven: bool = False
    provider_plugin_id: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("operation_id", "operation_nonce", "runtime_generation"):
            _uuid(field_name, getattr(self, field_name))
        if self.focus_session_id is not None:
            _uuid("focus_session_id", self.focus_session_id)
        for field_name in (
            "route_key_digest",
            "operation_route_digest",
            "focus_digest",
        ):
            _digest(field_name, getattr(self, field_name))
        try:
            kind = (
                self.operation_kind
                if type(self.operation_kind) is RelevanceQueryOperationKind
                else RelevanceQueryOperationKind(self.operation_kind)
            )
        except (TypeError, ValueError) as exc:
            raise RelevanceQueryOperationValidationError(
                "relevance query operation kind is invalid."
            ) from exc
        object.__setattr__(self, "operation_kind", kind)
        if self.authority_scope_digest is not None:
            _digest("authority_scope_digest", self.authority_scope_digest)
        for field_name in ("source_plugin_id", "caller_plugin_id", "purpose_id"):
            _identifier(field_name, getattr(self, field_name))
        if self.provider_plugin_id is not None:
            _identifier("provider_plugin_id", self.provider_plugin_id)
        if (
            type(self.authority_id) is not str
            or _AUTHORITY_PATTERN.fullmatch(self.authority_id) is None
            or not self.authority_id.startswith(f"{self.source_plugin_id}/")
        ):
            raise RelevanceQueryOperationValidationError("authority_id is invalid.")
        try:
            state = (
                self.state
                if type(self.state) is RelevanceQueryOperationState
                else RelevanceQueryOperationState(self.state)
            )
        except (TypeError, ValueError) as exc:
            raise RelevanceQueryOperationValidationError(
                "relevance query operation state is invalid."
            ) from exc
        object.__setattr__(self, "state", state)
        if type(self.availability_proven) is not bool or (
            self.availability_proven
            and (
                state is not RelevanceQueryOperationState.SUCCEEDED
                or kind is not RelevanceQueryOperationKind.QUERY
            )
        ):
            raise RelevanceQueryOperationValidationError(
                "availability proof requires a successful query operation."
            )
        _timestamp("created_at", self.created_at)
        _timestamp("updated_at", self.updated_at)
        _optional_timestamp("nonce_consumed_at", self.nonce_consumed_at)
        _optional_timestamp("terminal_at", self.terminal_at)
        if self.failure_code is not None:
            _identifier("failure_code", self.failure_code)
        self._validate_lifecycle()

    @property
    def is_terminal(self) -> bool:
        return self.state in {
            RelevanceQueryOperationState.SUCCEEDED,
            RelevanceQueryOperationState.RESPONSE_REJECTED,
            RelevanceQueryOperationState.FAILED,
            RelevanceQueryOperationState.OUTCOME_UNKNOWN,
        }

    def _validate_lifecycle(self) -> None:
        if self.state is RelevanceQueryOperationState.PREPARED:
            if any(
                value is not None
                for value in (self.nonce_consumed_at, self.terminal_at, self.failure_code)
            ):
                raise RelevanceQueryOperationValidationError(
                    "prepared relevance operation lifecycle is inconsistent."
                )
            return
        if self.state is RelevanceQueryOperationState.IN_FLIGHT:
            if (
                self.authority_scope_digest is None
                or self.nonce_consumed_at is None
                or self.terminal_at is not None
                or self.failure_code is not None
            ):
                raise RelevanceQueryOperationValidationError(
                    "in-flight relevance operation lifecycle is inconsistent."
                )
            return
        if self.terminal_at is None:
            raise RelevanceQueryOperationValidationError(
                "terminal relevance operation requires terminal_at."
            )
        if self.state is RelevanceQueryOperationState.SUCCEEDED:
            if (
                self.authority_scope_digest is None
                or self.nonce_consumed_at is None
                or self.failure_code is not None
            ):
                raise RelevanceQueryOperationValidationError(
                    "successful relevance operation lifecycle is inconsistent."
                )
            return
        if self.failure_code is None:
            raise RelevanceQueryOperationValidationError(
                "unsuccessful terminal relevance operation requires a failure code."
            )
        if self.state is RelevanceQueryOperationState.FAILED:
            if self.nonce_consumed_at is not None:
                raise RelevanceQueryOperationValidationError(
                    "a pre-dispatch failure cannot consume its operation nonce."
                )
            return
        if self.state is RelevanceQueryOperationState.RESPONSE_REJECTED:
            if (
                self.operation_kind is not RelevanceQueryOperationKind.QUERY
                or self.authority_scope_digest is None
                or self.nonce_consumed_at is None
            ):
                raise RelevanceQueryOperationValidationError(
                    "a rejected response requires dispatched query operation evidence."
                )
            return
        if self.state is RelevanceQueryOperationState.OUTCOME_UNKNOWN and (
            self.authority_scope_digest is None or self.nonce_consumed_at is None
        ):
            raise RelevanceQueryOperationValidationError(
                "an unknown relevance outcome requires dispatched operation evidence."
            )


def _uuid(field_name: str, value: object) -> str:
    try:
        parsed = uuid.UUID(value) if type(value) is str else None
    except (ValueError, AttributeError, TypeError) as exc:
        raise RelevanceQueryOperationValidationError(f"{field_name} is invalid.") from exc
    if parsed is None or str(parsed) != value or parsed.version != 4:
        raise RelevanceQueryOperationValidationError(f"{field_name} is invalid.")
    return value


def _digest(field_name: str, value: object) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise RelevanceQueryOperationValidationError(f"{field_name} is invalid.")
    return value


def _identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise RelevanceQueryOperationValidationError(f"{field_name} is invalid.")
    return value


def _timestamp(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RelevanceQueryOperationValidationError(f"{field_name} is invalid.")
    return value


def _optional_timestamp(field_name: str, value: object) -> str | None:
    if value is None:
        return None
    return _timestamp(field_name, value)


__all__ = (
    "RelevanceQueryOperationKind",
    "RelevanceQueryOperationRecord",
    "RelevanceQueryOperationState",
    "RelevanceQueryOperationValidationError",
)
