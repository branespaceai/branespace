"""Content-free sequential HTTP idempotency inputs and digests."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.sequential_contract_primitives import (
    SIGNED_64_MAX,
    AgentRunSequentialContractValidationError,
    exact_object,
    freeze,
    integer,
    literal,
    sha256,
    text,
    uuid,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import to_json_compatible

SEQUENTIAL_HTTP_START_REQUEST_DIGEST_PROTOCOL = "agent.run.http_start_request_digest.sequential.v1"
SEQUENTIAL_HTTP_CONSTRUCTION_START_REQUEST_DIGEST_PROTOCOL = (
    "agent.run.http_start_request_digest.sequential.v2"
)
SEQUENTIAL_HTTP_CANCEL_REQUEST_DIGEST_PROTOCOL = (
    "agent.run.http_cancel_request_digest.sequential.v1"
)
SEQUENTIAL_HTTP_MAX_AUTHORITY_SCOPE_UTF8_BYTES = 8_192

_START_INPUT_FIELDS = frozenset(
    {
        "command_origin",
        "authority_scope",
        "challenge_id",
        "invocation_id",
        "execution_profile",
        "binding_digest",
        "plan_commitment",
    }
)
_CONSTRUCTION_START_INPUT_FIELDS = frozenset(
    {
        "command_origin",
        "authority_scope",
        "challenge_id",
        "invocation_id",
        "execution_profile",
        "binding_digest",
        "plan_commitment",
        "response_construction_display_digest",
        "sink_adapter_id",
    }
)
_CANCEL_INPUT_FIELDS = frozenset(
    {
        "command_origin",
        "authority_scope",
        "job_id",
        "run_id",
        "delegation_id",
        "expected_delegation_revision",
    }
)
_HMAC_SHA256_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)

SequentialHttpIdempotencyValidationError = AgentRunSequentialContractValidationError


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpStartIdempotencyInput:
    """The exact content-free input committed by an HTTP start digest."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_http_start_idempotency_input(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SequentialHttpStartIdempotencyInput:
        return cls(payload)

    @property
    def authority_scope(self) -> str:
        return self.payload["authority_scope"]

    @property
    def challenge_id(self) -> str:
        return self.payload["challenge_id"]

    @property
    def invocation_id(self) -> str:
        return self.payload["invocation_id"]

    @property
    def execution_profile(self) -> str:
        return self.payload["execution_profile"]

    @property
    def binding_digest(self) -> str:
        return self.payload["binding_digest"]

    @property
    def plan_commitment(self) -> str:
        return self.payload["plan_commitment"]

    def to_payload(self) -> dict[str, Any]:
        payload = to_json_compatible(self.payload)
        if type(payload) is not dict:  # pragma: no cover - frozen invariant
            raise SequentialHttpIdempotencyValidationError("HTTP start input is invalid.")
        return payload

    def __repr__(self) -> str:
        return "<SequentialHttpStartIdempotencyInput content-free>"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpConstructionStartIdempotencyInput:
    """The exact content-free ADR-125 input committed by an HTTP start digest."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_http_construction_start_idempotency_input(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SequentialHttpConstructionStartIdempotencyInput:
        return cls(payload)

    @property
    def authority_scope(self) -> str:
        return self.payload["authority_scope"]

    @property
    def challenge_id(self) -> str:
        return self.payload["challenge_id"]

    @property
    def invocation_id(self) -> str:
        return self.payload["invocation_id"]

    @property
    def execution_profile(self) -> str:
        return self.payload["execution_profile"]

    @property
    def binding_digest(self) -> str:
        return self.payload["binding_digest"]

    @property
    def plan_commitment(self) -> str:
        return self.payload["plan_commitment"]

    @property
    def response_construction_display_digest(self) -> str:
        return self.payload["response_construction_display_digest"]

    @property
    def sink_adapter_id(self) -> str:
        return self.payload["sink_adapter_id"]

    def to_payload(self) -> dict[str, Any]:
        payload = to_json_compatible(self.payload)
        if type(payload) is not dict:  # pragma: no cover - frozen invariant
            raise SequentialHttpIdempotencyValidationError(
                "HTTP construction start input is invalid."
            )
        return payload

    def __repr__(self) -> str:
        return "<SequentialHttpConstructionStartIdempotencyInput content-free>"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpCancelIdempotencyInput:
    """The exact content-free input committed by an HTTP cancel digest."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_http_cancel_idempotency_input(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SequentialHttpCancelIdempotencyInput:
        return cls(payload)

    @property
    def authority_scope(self) -> str:
        return self.payload["authority_scope"]

    @property
    def job_id(self) -> str:
        return self.payload["job_id"]

    @property
    def run_id(self) -> str:
        return self.payload["run_id"]

    @property
    def delegation_id(self) -> str:
        return self.payload["delegation_id"]

    @property
    def expected_delegation_revision(self) -> int:
        return self.payload["expected_delegation_revision"]

    def to_payload(self) -> dict[str, Any]:
        payload = to_json_compatible(self.payload)
        if type(payload) is not dict:  # pragma: no cover - frozen invariant
            raise SequentialHttpIdempotencyValidationError("HTTP cancel input is invalid.")
        return payload

    def __repr__(self) -> str:
        return "<SequentialHttpCancelIdempotencyInput content-free>"


def validate_sequential_http_start_idempotency_input(value: Any) -> Mapping[str, Any]:
    exact = exact_object(value, _START_INPUT_FIELDS, "HTTP start idempotency input")
    literal("command_origin", exact["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
    exact["authority_scope"] = text(
        "authority_scope",
        exact["authority_scope"],
        maximum=SEQUENTIAL_HTTP_MAX_AUTHORITY_SCOPE_UTF8_BYTES,
    )
    exact["challenge_id"] = uuid("challenge_id", exact["challenge_id"])
    exact["invocation_id"] = uuid("invocation_id", exact["invocation_id"])
    literal(
        "execution_profile",
        exact["execution_profile"],
        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    )
    exact["binding_digest"] = sha256("binding_digest", exact["binding_digest"])
    exact["plan_commitment"] = _plan_commitment(exact["plan_commitment"])
    return freeze(exact)


def validate_sequential_http_construction_start_idempotency_input(
    value: Any,
) -> Mapping[str, Any]:
    exact = exact_object(
        value,
        _CONSTRUCTION_START_INPUT_FIELDS,
        "HTTP construction start idempotency input",
    )
    literal("command_origin", exact["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
    exact["authority_scope"] = text(
        "authority_scope",
        exact["authority_scope"],
        maximum=SEQUENTIAL_HTTP_MAX_AUTHORITY_SCOPE_UTF8_BYTES,
    )
    exact["challenge_id"] = uuid("challenge_id", exact["challenge_id"])
    exact["invocation_id"] = uuid("invocation_id", exact["invocation_id"])
    literal(
        "execution_profile",
        exact["execution_profile"],
        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    )
    exact["binding_digest"] = sha256("binding_digest", exact["binding_digest"])
    exact["plan_commitment"] = _plan_commitment(exact["plan_commitment"])
    exact["response_construction_display_digest"] = sha256(
        "response_construction_display_digest",
        exact["response_construction_display_digest"],
    )
    literal(
        "sink_adapter_id",
        exact["sink_adapter_id"],
        AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
    )
    return freeze(exact)


def validate_sequential_http_cancel_idempotency_input(value: Any) -> Mapping[str, Any]:
    exact = exact_object(value, _CANCEL_INPUT_FIELDS, "HTTP cancel idempotency input")
    literal("command_origin", exact["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
    exact["authority_scope"] = text(
        "authority_scope",
        exact["authority_scope"],
        maximum=SEQUENTIAL_HTTP_MAX_AUTHORITY_SCOPE_UTF8_BYTES,
    )
    for field_name in ("job_id", "run_id", "delegation_id"):
        exact[field_name] = uuid(field_name, exact[field_name])
    exact["expected_delegation_revision"] = integer(
        "expected_delegation_revision",
        exact["expected_delegation_revision"],
        minimum=1,
        maximum=SIGNED_64_MAX,
    )
    return freeze(exact)


def sequential_http_start_request_digest(
    value: SequentialHttpStartIdempotencyInput,
) -> str:
    exact = _revalidate_start(value)
    return _digest(
        protocol=SEQUENTIAL_HTTP_START_REQUEST_DIGEST_PROTOCOL,
        member_name="start_request",
        payload=exact.to_payload(),
    )


def sequential_http_construction_start_request_digest(
    value: SequentialHttpConstructionStartIdempotencyInput,
) -> str:
    exact = _revalidate_construction_start(value)
    return _digest(
        protocol=SEQUENTIAL_HTTP_CONSTRUCTION_START_REQUEST_DIGEST_PROTOCOL,
        member_name="start_request",
        payload=exact.to_payload(),
    )


def sequential_http_cancel_request_digest(
    value: SequentialHttpCancelIdempotencyInput,
) -> str:
    exact = _revalidate_cancel(value)
    return _digest(
        protocol=SEQUENTIAL_HTTP_CANCEL_REQUEST_DIGEST_PROTOCOL,
        member_name="cancel_request",
        payload=exact.to_payload(),
    )


def _digest(*, protocol: str, member_name: str, payload: Mapping[str, Any]) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": protocol,
        member_name: payload,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _revalidate_start(
    value: SequentialHttpStartIdempotencyInput,
) -> SequentialHttpStartIdempotencyInput:
    if type(value) is not SequentialHttpStartIdempotencyInput:
        raise SequentialHttpIdempotencyValidationError(
            "HTTP start idempotency input must be exact."
        )
    exact = SequentialHttpStartIdempotencyInput(value.payload)
    if exact != value:
        raise SequentialHttpIdempotencyValidationError("HTTP start idempotency input drifted.")
    return exact


def _revalidate_cancel(
    value: SequentialHttpCancelIdempotencyInput,
) -> SequentialHttpCancelIdempotencyInput:
    if type(value) is not SequentialHttpCancelIdempotencyInput:
        raise SequentialHttpIdempotencyValidationError(
            "HTTP cancel idempotency input must be exact."
        )
    exact = SequentialHttpCancelIdempotencyInput(value.payload)
    if exact != value:
        raise SequentialHttpIdempotencyValidationError("HTTP cancel idempotency input drifted.")
    return exact


def _revalidate_construction_start(
    value: SequentialHttpConstructionStartIdempotencyInput,
) -> SequentialHttpConstructionStartIdempotencyInput:
    if type(value) is not SequentialHttpConstructionStartIdempotencyInput:
        raise SequentialHttpIdempotencyValidationError(
            "HTTP construction start idempotency input must be exact."
        )
    exact = SequentialHttpConstructionStartIdempotencyInput(value.payload)
    if exact != value:
        raise SequentialHttpIdempotencyValidationError(
            "HTTP construction start idempotency input drifted."
        )
    return exact


def _plan_commitment(value: Any) -> str:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialHttpIdempotencyValidationError(
            "plan_commitment must be a canonical HMAC-SHA-256 commitment."
        )
    return value
