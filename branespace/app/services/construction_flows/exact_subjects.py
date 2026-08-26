"""Closed application values for ADR-141 exact-subject construction."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any, final

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.construction_flows.primitives import (
    MAX_CONSTRUCTION_STAGES,
    ConstructionContractIdentity,
    ConstructionFlowValidationError,
    ConstructionWithholdReason,
    require_namespaced_id,
    require_namespaced_versioned_id,
)
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    to_json_compatible,
)

from .json_custody import _ConstructionCustodyUnavailable

CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID = "construction.subject_envelope.v1"
CONSTRUCTION_EXACT_SUBJECT_REQUEST_SCHEMA_ID = "construction.exact_subject_request.v1"
CONSTRUCTION_EXACT_SUBJECT_RESULT_SCHEMA_ID = "construction.exact_subject_result.v1"
CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION = 1

# ADR-141's numeric ceiling applies to the complete input command. Protected
# custody may grow only by one fixed identifier-role allowance when Core swaps
# the request schema id for the response schema id; the released-result wrapper
# receives one further fixed allowance. Both allowances are independent of
# plugin payload semantics.
MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES = 1_048_576
MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES = MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES + 256
MAX_CONSTRUCTION_EXACT_SUBJECT_RESULT_BYTES = MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES + 256
MAX_CONSTRUCTION_EXACT_SUBJECT_NODES = 12_291
MAX_CONSTRUCTION_EXACT_SUBJECT_DEPTH = 16
MAX_CONSTRUCTION_EXACT_SUBJECT_STRING_UTF8_BYTES = 1_048_576
MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS = 4_096
MAX_CONSTRUCTION_EXACT_SUBJECT_INTEGER_WORK_BITS = 4_096


class ExactConstructionSubjectValidationError(ConstructionFlowValidationError):
    """Raised when an ADR-141 exact-subject value is malformed or over budget."""


class ExactConstructionSubjectDisposition(StrEnum):
    RELEASED = "released"
    WITHHELD = "withheld"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"
    INAPPLICABLE = "inapplicable"


@final
@dataclass(frozen=True, slots=True, repr=False)
class ExactConstructionSubjectCandidate:
    """Bounded but deliberately non-canonical command candidate.

    ADR-117 validation must happen before the protected subject is encoded with
    ``branespace.canonical_json.v1``. This value snapshots untrusted command
    data without exposing canonical bytes. In particular, it does not apply the
    canonical signed-64 rule: the codec first applies ADR-117 instance
    validation and its separate work budget, then classifies any canonical
    integer overflow as operation ineligibility rather than a schema mismatch.
    """

    subject_contract: ConstructionContractIdentity
    contract_schema_id: str
    payload: Mapping[str, object] = field(repr=False)
    schema_id: str = field(init=False, default=CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID)
    schema_version: int = field(
        init=False,
        default=CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION,
    )

    def __post_init__(self) -> None:
        if type(self.subject_contract) is not ConstructionContractIdentity:
            raise ExactConstructionSubjectValidationError(
                "subject_contract must be an exact construction contract identity."
            )
        schema_id = _require_exact_versioned_id(
            "contract_schema_id",
            self.contract_schema_id,
        )
        payload = _freeze_exact_construction_subject_payload(
            self.payload,
            require_signed_64=False,
        )
        object.__setattr__(self, "contract_schema_id", schema_id)
        object.__setattr__(self, "payload", payload)

    def to_payload(self) -> Mapping[str, object]:
        return _subject_envelope_payload(
            subject_contract=self.subject_contract,
            contract_schema_id=self.contract_schema_id,
            payload=self.payload,
        )

    def __repr__(self) -> str:
        return "<exact construction subject candidate>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class ExactConstructionSubjectEnvelope:
    """One canonical package-bound JSON-object subject under host custody."""

    subject_contract: ConstructionContractIdentity
    contract_schema_id: str
    payload: Mapping[str, object] = field(repr=False)
    schema_id: str = field(init=False, default=CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID)
    schema_version: int = field(
        init=False,
        default=CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION,
    )
    _canonical_bytes: bytes = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.subject_contract) is not ConstructionContractIdentity:
            raise ExactConstructionSubjectValidationError(
                "subject_contract must be an exact construction contract identity."
            )
        schema_id = _require_exact_versioned_id(
            "contract_schema_id",
            self.contract_schema_id,
        )
        payload = _freeze_exact_construction_subject_payload(
            self.payload,
            require_signed_64=True,
        )
        canonical = _canonical_exact_subject_bytes(
            _subject_envelope_payload(
                subject_contract=self.subject_contract,
                contract_schema_id=schema_id,
                payload=payload,
            )
        )
        _require_exact_subject_byte_limit(canonical, field_name="subject envelope")
        object.__setattr__(self, "contract_schema_id", schema_id)
        object.__setattr__(self, "payload", payload)
        object.__setattr__(self, "_canonical_bytes", canonical)

    @property
    def canonical_bytes(self) -> bytes:
        return self._canonical_bytes

    def to_payload(self) -> Mapping[str, object]:
        return _subject_envelope_payload(
            subject_contract=self.subject_contract,
            contract_schema_id=self.contract_schema_id,
            payload=self.payload,
        )

    def __repr__(self) -> str:
        return "<exact construction subject envelope>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class ExactConstructionSubjectRequest:
    """Atomic raw host input: one candidate and one explicit total order."""

    subject: ExactConstructionSubjectCandidate = field(repr=False)
    operator_provider_ids: tuple[str, ...]
    schema_id: str = field(init=False, default=CONSTRUCTION_EXACT_SUBJECT_REQUEST_SCHEMA_ID)
    schema_version: int = field(
        init=False,
        default=CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION,
    )

    def __post_init__(self) -> None:
        if type(self.subject) is not ExactConstructionSubjectCandidate:
            raise ExactConstructionSubjectValidationError(
                "subject must be an exact construction subject candidate."
            )
        if type(self.operator_provider_ids) is not tuple:
            raise ExactConstructionSubjectValidationError(
                "operator_provider_ids must be an exact tuple."
            )
        if len(self.operator_provider_ids) > MAX_CONSTRUCTION_STAGES:
            raise ExactConstructionSubjectValidationError(
                "operator_provider_ids exceeds the construction stage limit."
            )
        # Repeated providers are intentional: ADR-124 ordinals make repeated
        # applications of the same exact operator separate stages.
        provider_ids = tuple(
            _require_exact_namespaced_id("operator_provider_id", provider_id)
            for provider_id in self.operator_provider_ids
        )
        object.__setattr__(self, "operator_provider_ids", provider_ids)

    def to_payload(self) -> Mapping[str, object]:
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "subject": self.subject.to_payload(),
            "operator_provider_ids": list(self.operator_provider_ids),
        }

    def __repr__(self) -> str:
        return "<exact construction subject request>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class ExactConstructionSubjectResult:
    """Closed local-return result; only RELEASED may carry subject content."""

    disposition: ExactConstructionSubjectDisposition
    subject: ExactConstructionSubjectEnvelope | None = field(default=None, repr=False)
    withhold_reason: ConstructionWithholdReason | None = None
    schema_id: str = field(init=False, default=CONSTRUCTION_EXACT_SUBJECT_RESULT_SCHEMA_ID)
    schema_version: int = field(
        init=False,
        default=CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION,
    )
    _canonical_bytes: bytes = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.disposition) is not ExactConstructionSubjectDisposition:
            raise ExactConstructionSubjectValidationError(
                "disposition must be an exact construction subject disposition."
            )
        if self.disposition is ExactConstructionSubjectDisposition.RELEASED:
            if type(self.subject) is not ExactConstructionSubjectEnvelope:
                raise ExactConstructionSubjectValidationError(
                    "released exact construction results require one subject."
                )
            if self.withhold_reason is not None:
                raise ExactConstructionSubjectValidationError(
                    "released exact construction results cannot carry a withhold reason."
                )
        elif self.subject is not None:
            raise ExactConstructionSubjectValidationError(
                "unreleased exact construction results cannot carry a subject."
            )
        if self.disposition is ExactConstructionSubjectDisposition.WITHHELD:
            if type(self.withhold_reason) is not ConstructionWithholdReason:
                raise ExactConstructionSubjectValidationError(
                    "withheld exact construction results require one withhold reason."
                )
        elif self.withhold_reason is not None:
            raise ExactConstructionSubjectValidationError(
                "non-withheld exact construction results cannot carry a withhold reason."
            )
        canonical = _canonical_exact_subject_bytes(self.to_payload())
        _require_exact_subject_byte_limit(
            canonical,
            field_name="result envelope",
            maximum=MAX_CONSTRUCTION_EXACT_SUBJECT_RESULT_BYTES,
        )
        object.__setattr__(self, "_canonical_bytes", canonical)

    @classmethod
    def released(
        cls,
        subject: ExactConstructionSubjectEnvelope,
    ) -> ExactConstructionSubjectResult:
        return cls(ExactConstructionSubjectDisposition.RELEASED, subject=subject)

    @classmethod
    def withheld(
        cls,
        reason: ConstructionWithholdReason,
    ) -> ExactConstructionSubjectResult:
        return cls(
            ExactConstructionSubjectDisposition.WITHHELD,
            withhold_reason=reason,
        )

    @classmethod
    def failed(cls) -> ExactConstructionSubjectResult:
        return cls(ExactConstructionSubjectDisposition.FAILED)

    @classmethod
    def outcome_unknown(cls) -> ExactConstructionSubjectResult:
        return cls(ExactConstructionSubjectDisposition.OUTCOME_UNKNOWN)

    @classmethod
    def inapplicable(cls) -> ExactConstructionSubjectResult:
        return cls(ExactConstructionSubjectDisposition.INAPPLICABLE)

    @property
    def canonical_bytes(self) -> bytes:
        return self._canonical_bytes

    def to_payload(self) -> Mapping[str, object]:
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "disposition": self.disposition.value,
            "subject": None if self.subject is None else self.subject.to_payload(),
            "withhold_reason": (
                None if self.withhold_reason is None else self.withhold_reason.value
            ),
        }

    def __repr__(self) -> str:
        return f"<exact construction subject result disposition={self.disposition.value!r}>"


@dataclass(slots=True)
class _ExactJsonBudgetState:
    nodes: int = 0
    string_utf8_bytes: int = 0
    array_items: int = 0


def _freeze_exact_construction_subject_payload(
    value: object,
    *,
    require_signed_64: bool,
) -> Mapping[str, object]:
    state = _ExactJsonBudgetState()
    try:
        frozen = _freeze_exact_json_value(
            value,
            state=state,
            depth=1,
            active_container_ids=set(),
            require_signed_64=require_signed_64,
        )
    except ExactConstructionSubjectValidationError:
        raise
    except _ConstructionCustodyUnavailable:
        raise
    except MemoryError:
        raise _ConstructionCustodyUnavailable from None
    except Exception as exc:
        raise ExactConstructionSubjectValidationError(
            "exact construction subject payload must be a bounded JSON object."
        ) from exc
    except BaseException:
        raise _ConstructionCustodyUnavailable from None
    if type(frozen) is not type(MappingProxyType({})):
        raise ExactConstructionSubjectValidationError(
            "exact construction subject payload must be a bounded JSON object."
        )
    return frozen


def _freeze_exact_json_value(
    value: object,
    *,
    state: _ExactJsonBudgetState,
    depth: int,
    active_container_ids: set[int],
    require_signed_64: bool,
) -> object:
    state.nodes += 1
    if state.nodes > MAX_CONSTRUCTION_EXACT_SUBJECT_NODES:
        raise ExactConstructionSubjectValidationError(
            "exact construction subject exceeds its node budget."
        )
    if depth > MAX_CONSTRUCTION_EXACT_SUBJECT_DEPTH:
        raise ExactConstructionSubjectValidationError(
            "exact construction subject exceeds its depth budget."
        )
    if value is None or type(value) is bool:
        return value
    if isinstance(value, str):
        snapshot = value if type(value) is str else str.__str__(value)
        _consume_exact_json_string(snapshot, state=state)
        return snapshot
    if isinstance(value, int) and not isinstance(value, bool):
        snapshot = value if type(value) is int else int.__int__(value)
        if (
            type(snapshot) is not int
            or snapshot.bit_length() > MAX_CONSTRUCTION_EXACT_SUBJECT_INTEGER_WORK_BITS
        ):
            raise ExactConstructionSubjectValidationError(
                "exact construction subject exceeds its integer work budget."
            )
        if require_signed_64 and not SIGNED_64_MIN <= snapshot <= SIGNED_64_MAX:
            raise ExactConstructionSubjectValidationError(
                "exact construction subject integers must be signed 64-bit values."
            )
        return snapshot
    if isinstance(value, Mapping):
        _enter_exact_json_container(value, active_container_ids=active_container_ids)
        try:
            frozen_object: dict[str, object] = {}
            for key, nested in value.items():
                if not isinstance(key, str):
                    raise ExactConstructionSubjectValidationError(
                        "exact construction subject object keys must be strings."
                    )
                key_snapshot = key if type(key) is str else str.__str__(key)
                _consume_exact_json_string(key_snapshot, state=state)
                if key_snapshot in frozen_object:
                    raise ExactConstructionSubjectValidationError(
                        "exact construction subject object keys must be unique."
                    )
                frozen_object[key_snapshot] = _freeze_exact_json_value(
                    nested,
                    state=state,
                    depth=depth + 1,
                    active_container_ids=active_container_ids,
                    require_signed_64=require_signed_64,
                )
            return MappingProxyType(frozen_object)
        finally:
            active_container_ids.remove(id(value))
    if isinstance(value, list | FrozenJsonArray):
        _enter_exact_json_container(value, active_container_ids=active_container_ids)
        try:
            items: list[object] = []
            for item in value:
                state.array_items += 1
                if state.array_items > MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS:
                    raise ExactConstructionSubjectValidationError(
                        "exact construction subject exceeds its array-item budget."
                    )
                items.append(
                    _freeze_exact_json_value(
                        item,
                        state=state,
                        depth=depth + 1,
                        active_container_ids=active_container_ids,
                        require_signed_64=require_signed_64,
                    )
                )
            return FrozenJsonArray(iter(items))
        finally:
            active_container_ids.remove(id(value))
    raise ExactConstructionSubjectValidationError(
        "exact construction subject must use the ADR-117 JSON value subset."
    )


def _consume_exact_json_string(
    value: str,
    *,
    state: _ExactJsonBudgetState,
) -> None:
    for character in str.__iter__(value):
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise ExactConstructionSubjectValidationError(
                "exact construction subject strings must contain Unicode scalar values."
            )
        state.string_utf8_bytes += _unicode_scalar_utf8_width(code_point)
        if state.string_utf8_bytes > MAX_CONSTRUCTION_EXACT_SUBJECT_STRING_UTF8_BYTES:
            raise ExactConstructionSubjectValidationError(
                "exact construction subject exceeds its string byte budget."
            )


def _enter_exact_json_container(
    value: object,
    *,
    active_container_ids: set[int],
) -> None:
    identity = id(value)
    if identity in active_container_ids:
        raise ExactConstructionSubjectValidationError(
            "exact construction subject must not contain cycles."
        )
    active_container_ids.add(identity)


def _subject_envelope_payload(
    *,
    subject_contract: ConstructionContractIdentity,
    contract_schema_id: str,
    payload: Mapping[str, object],
) -> dict[str, Any]:
    return {
        "schema_id": CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID,
        "schema_version": CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION,
        "subject_contract": {
            "steward_plugin_id": subject_contract.steward_id,
            "contract_id": subject_contract.contract_id,
            "contract_digest": subject_contract.contract_digest.value,
        },
        "contract_schema_id": contract_schema_id,
        "payload": to_json_compatible(payload),
    }


def _canonical_exact_subject_bytes(value: object) -> bytes:
    try:
        return canonical_json_bytes(value)
    except CapabilityContractDeclarationValidationError as exc:
        raise ExactConstructionSubjectValidationError(
            "exact construction subject cannot be canonically encoded."
        ) from exc
    except BaseException:
        raise _ConstructionCustodyUnavailable from None


def _require_exact_subject_byte_limit(
    value: bytes,
    *,
    field_name: str,
    maximum: int = MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES,
) -> None:
    if len(value) > maximum:
        raise ExactConstructionSubjectValidationError(
            f"exact construction {field_name} exceeds its byte limit."
        )


def _require_exact_namespaced_id(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ExactConstructionSubjectValidationError(
            f"{field_name} must be a namespaced identifier."
        )
    try:
        return require_namespaced_id(field_name, value)
    except ConstructionFlowValidationError as exc:
        raise ExactConstructionSubjectValidationError(
            f"{field_name} must be a namespaced identifier."
        ) from exc


def _require_exact_versioned_id(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ExactConstructionSubjectValidationError(
            f"{field_name} must be a namespaced versioned identifier."
        )
    try:
        return require_namespaced_versioned_id(field_name, value)
    except ConstructionFlowValidationError as exc:
        raise ExactConstructionSubjectValidationError(
            f"{field_name} must be a namespaced versioned identifier."
        ) from exc


def _unicode_scalar_utf8_width(code_point: int) -> int:
    if code_point <= 0x7F:
        return 1
    if code_point <= 0x7FF:
        return 2
    if code_point <= 0xFFFF:
        return 3
    return 4


__all__ = (
    "CONSTRUCTION_EXACT_SUBJECT_REQUEST_SCHEMA_ID",
    "CONSTRUCTION_EXACT_SUBJECT_RESULT_SCHEMA_ID",
    "CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION",
    "CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID",
    "ExactConstructionSubjectCandidate",
    "ExactConstructionSubjectDisposition",
    "ExactConstructionSubjectEnvelope",
    "ExactConstructionSubjectRequest",
    "ExactConstructionSubjectResult",
    "ExactConstructionSubjectValidationError",
    "MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS",
    "MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES",
    "MAX_CONSTRUCTION_EXACT_SUBJECT_DEPTH",
    "MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES",
    "MAX_CONSTRUCTION_EXACT_SUBJECT_INTEGER_WORK_BITS",
    "MAX_CONSTRUCTION_EXACT_SUBJECT_NODES",
    "MAX_CONSTRUCTION_EXACT_SUBJECT_RESULT_BYTES",
    "MAX_CONSTRUCTION_EXACT_SUBJECT_STRING_UTF8_BYTES",
)
