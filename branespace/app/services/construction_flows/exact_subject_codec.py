"""ADR-141 package eligibility and canonical exact-subject custody."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, final

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractSchema,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.capabilities.contract_schema import (
    normalize_capability_contract_schema,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
    ConstructionContractIdentity,
    ConstructionFlowValidationError,
    Sha256Digest,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractPackage,
)

from .contracts import _ConstructionSubjectSnapshot
from .exact_subjects import (
    CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID,
    MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS,
    MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES,
    MAX_CONSTRUCTION_EXACT_SUBJECT_DEPTH,
    MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES,
    MAX_CONSTRUCTION_EXACT_SUBJECT_INTEGER_WORK_BITS,
    MAX_CONSTRUCTION_EXACT_SUBJECT_NODES,
    MAX_CONSTRUCTION_EXACT_SUBJECT_STRING_UTF8_BYTES,
    ExactConstructionSubjectCandidate,
    ExactConstructionSubjectEnvelope,
    ExactConstructionSubjectRequest,
    ExactConstructionSubjectResult,
    ExactConstructionSubjectValidationError,
)
from .json_custody import _ConstructionCustodyUnavailable
from .operator_evidence import _require_contract_package_integrity

EXACT_CONSTRUCTION_SUBJECT_VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=MAX_CONSTRUCTION_EXACT_SUBJECT_NODES,
    max_depth=MAX_CONSTRUCTION_EXACT_SUBJECT_DEPTH,
    max_string_utf8_bytes=MAX_CONSTRUCTION_EXACT_SUBJECT_STRING_UTF8_BYTES,
    max_array_items=MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS,
    max_integer_bits=MAX_CONSTRUCTION_EXACT_SUBJECT_INTEGER_WORK_BITS,
)


class ExactConstructionSubjectCodecError(ConstructionFlowValidationError):
    """Content-free base failure for exact-subject package or custody work."""


class ExactConstructionSubjectPackageEligibilityError(ExactConstructionSubjectCodecError):
    """Raised when an ADR-117 package is not an exact endomorphic V1 package."""


class ExactConstructionSubjectInstanceValidationError(ExactConstructionSubjectCodecError):
    """Raised when a candidate does not satisfy its exact ADR-117 role schema."""


class ExactConstructionSubjectCanonicalizationError(ExactConstructionSubjectCodecError):
    """Raised when a schema-valid value is outside canonical V1 eligibility."""


class ExactConstructionSubjectSnapshotValidationError(ExactConstructionSubjectCodecError):
    """Raised when protected subject custody cannot be reproduced exactly."""


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ExactConstructionSnapshotWitness:
    snapshot: _ConstructionSubjectSnapshot = field(repr=False, compare=False)
    subject_contract: ConstructionContractIdentity = field(repr=False)
    subject_contract_snapshot: tuple[str, str, Sha256Digest, str] = field(repr=False)
    payload: bytes = field(repr=False, compare=False)
    commitment: Sha256Digest = field(repr=False)
    commitment_value: str = field(repr=False)
    envelope: ExactConstructionSubjectEnvelope = field(repr=False, compare=False)
    envelope_contract_schema_id: str = field(repr=False)
    envelope_payload: Mapping[str, object] = field(repr=False, compare=False)
    envelope_schema_id: str = field(repr=False)
    envelope_schema_version: int = field(repr=False)

    def __repr__(self) -> str:
        return "<exact construction snapshot witness>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ExactConstructionReleaseEnvelopeWitness:
    snapshot: _ConstructionSubjectSnapshot = field(repr=False, compare=False)
    snapshot_commitment: Sha256Digest = field(repr=False)
    snapshot_commitment_value: str = field(repr=False)
    envelope: ExactConstructionSubjectEnvelope = field(repr=False, compare=False)
    subject_contract: ConstructionContractIdentity = field(repr=False)
    subject_contract_snapshot: tuple[str, str, Sha256Digest, str] = field(repr=False)
    contract_schema_id: str = field(repr=False)
    payload: Mapping[str, object] = field(repr=False, compare=False)
    schema_id: str = field(repr=False)
    schema_version: int = field(repr=False)
    canonical_bytes: bytes = field(repr=False, compare=False)

    def __repr__(self) -> str:
        return "<exact construction release envelope witness>"


@final
class ExactConstructionSubjectCodec:
    """One exact ADR-117 package as both subject and endomorphic protocol."""

    __slots__ = (
        "_package",
        "_request_schema",
        "_response_schema",
        "_release_envelopes",
        "_snapshot_limit",
        "_snapshot_witnesses",
        "_subject_contract",
    )

    def __init__(self, package: DeclaredCapabilityContractPackage) -> None:
        try:
            if type(package) is not DeclaredCapabilityContractPackage:
                raise ValueError
            _require_contract_package_integrity(package)
            if package.capability_name != CONSTRUCTION_TRANSFORM_CAPABILITY_NAME:
                raise ValueError
            request_schema = CapabilityContractSchema(
                schema_id=package.request_schema_id,
                schema_language=package.request_schema_language,
                schema=package.request_schema,
            )
            response_schema = CapabilityContractSchema(
                schema_id=package.response_schema_id,
                schema_language=package.response_schema_language,
                schema=package.response_schema,
            )
            if (
                request_schema.schema_id == response_schema.schema_id
                or request_schema.schema.get("type") != "object"
                or response_schema.schema.get("type") != "object"
                or canonical_json_bytes(normalize_capability_contract_schema(request_schema.schema))
                != canonical_json_bytes(
                    normalize_capability_contract_schema(response_schema.schema)
                )
            ):
                raise ValueError
            subject_contract = ConstructionContractIdentity(
                steward_id=package.declared_steward_plugin_id,
                contract_id=package.contract_id,
                contract_digest=Sha256Digest(package.contract_digest),
            )
        except ValueError:
            raise ExactConstructionSubjectPackageEligibilityError(
                "construction transform package is not eligible."
            ) from None
        except BaseException:
            raise _ConstructionCustodyUnavailable from None
        self._package = package
        self._request_schema = request_schema
        self._response_schema = response_schema
        self._subject_contract = subject_contract
        self._snapshot_limit: int | None = None
        self._snapshot_witnesses: dict[int, _ExactConstructionSnapshotWitness] = {}
        self._release_envelopes: dict[int, _ExactConstructionReleaseEnvelopeWitness] = {}

    @classmethod
    def from_package(
        cls,
        package: DeclaredCapabilityContractPackage,
    ) -> ExactConstructionSubjectCodec:
        return cls(package)

    @property
    def package(self) -> DeclaredCapabilityContractPackage:
        return self._package

    @property
    def subject_contract(self) -> ConstructionContractIdentity:
        return self._subject_contract

    @property
    def request_schema_id(self) -> str:
        return self._request_schema.schema_id

    @property
    def response_schema_id(self) -> str:
        return self._response_schema.schema_id

    @property
    def validation_budget(self) -> CapabilityContractInstanceValidationBudget:
        return EXACT_CONSTRUCTION_SUBJECT_VALIDATION_BUDGET

    def capture(
        self,
        request: ExactConstructionSubjectRequest,
    ) -> _ConstructionSubjectSnapshot:
        """Validate the raw request first, then create canonical X0 custody."""

        if type(request) is not ExactConstructionSubjectRequest:
            raise ExactConstructionSubjectInstanceValidationError(
                "exact construction request is unavailable."
            )
        candidate = request.subject
        self._require_candidate_identity(candidate)
        self._validate_instance(
            schema=self._request_schema,
            payload=candidate.payload,
        )
        try:
            envelope = ExactConstructionSubjectEnvelope(
                subject_contract=self.subject_contract,
                contract_schema_id=self.request_schema_id,
                payload=candidate.payload,
            )
            canonical_request = canonical_json_bytes(
                {
                    "schema_id": request.schema_id,
                    "schema_version": request.schema_version,
                    "subject": envelope.to_payload(),
                    "operator_provider_ids": list(request.operator_provider_ids),
                }
            )
            _require_whole_envelope_limit(canonical_request)
            snapshot = _ConstructionSubjectSnapshot(
                subject_contract=self.subject_contract,
                payload=envelope.canonical_bytes,
            )
            if self._snapshot_limit is not None:
                raise ExactConstructionSubjectSnapshotValidationError(
                    "exact construction source snapshot is unavailable."
                )
            self._snapshot_limit = len(request.operator_provider_ids) + 1
            self._retain_minted_snapshot(snapshot=snapshot, envelope=envelope)
        except ExactConstructionSubjectSnapshotValidationError:
            raise
        except _ConstructionCustodyUnavailable:
            raise
        except (
            CapabilityContractDeclarationValidationError,
            ConstructionFlowValidationError,
            ExactConstructionSubjectValidationError,
        ):
            raise ExactConstructionSubjectCanonicalizationError(
                "schema-valid construction request is not canonically eligible."
            ) from None
        except BaseException:
            raise _ConstructionCustodyUnavailable from None
        return snapshot

    def validate_snapshot(self, snapshot: _ConstructionSubjectSnapshot) -> None:
        try:
            witness = self._snapshot_witness(snapshot)
            if witness is not None:
                self._require_witness_current(snapshot, witness=witness)
                return
            self._require_snapshot_shape(snapshot)
            envelope = _decode_canonical_subject_envelope(snapshot.payload)
            if envelope.subject_contract != self.subject_contract:
                raise ValueError
            if envelope.contract_schema_id == self.request_schema_id:
                schema = self._request_schema
            elif envelope.contract_schema_id == self.response_schema_id:
                schema = self._response_schema
            else:
                raise ValueError
            validate_capability_contract_instance(
                schema,
                envelope.payload,
                budget=self.validation_budget,
            )
            reproduced = _ConstructionSubjectSnapshot(
                subject_contract=snapshot.subject_contract,
                payload=memoryview(snapshot.payload).tobytes(),
            )
            if reproduced.commitment != snapshot.commitment:
                raise ValueError
            # Full validation of an uncached value preserves bounded hostile
            # input and unexpected-runtime failure semantics, but only this
            # codec's own mint path may enroll an operation snapshot.
            raise ValueError
        except _ConstructionCustodyUnavailable:
            raise
        except (
            CapabilityContractDeclarationValidationError,
            CapabilityContractInstanceBudgetExceeded,
            CapabilityContractInstanceValidationError,
            ConstructionFlowValidationError,
            ExactConstructionSubjectSnapshotValidationError,
            ExactConstructionSubjectValidationError,
            JsonValueValidationError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            TypeError,
            ValueError,
        ):
            raise ExactConstructionSubjectSnapshotValidationError(
                "exact construction subject snapshot is unavailable."
            ) from None
        except BaseException:
            raise _ConstructionCustodyUnavailable from None

    def _retain_operation_snapshot(
        self,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> _ConstructionSubjectSnapshot:
        """Retain only an exact snapshot minted and witnessed by this operation."""

        self.validate_snapshot(snapshot)
        return snapshot

    def encode_request(
        self,
        snapshot: _ConstructionSubjectSnapshot,
        configuration: Mapping[str, object],
    ) -> Mapping[str, object]:
        """Return only the plain frozen payload; host metadata never crosses."""

        if type(configuration) is not type(MappingProxyType({})) or configuration:
            raise ExactConstructionSubjectSnapshotValidationError(
                "exact construction operators do not accept configuration."
            )
        self.validate_snapshot(snapshot)
        witness = self._require_retained_witness(snapshot)
        envelope = witness.envelope
        if type(envelope.payload) is not type(MappingProxyType({})):
            raise ExactConstructionSubjectSnapshotValidationError(
                "exact construction payload custody is unavailable."
            )
        return envelope.payload

    def decode_response(
        self,
        payload: Mapping[str, object],
    ) -> _ConstructionSubjectSnapshot:
        """Validate the raw operator response before canonical role wrapping."""

        if type(payload) is not type(MappingProxyType({})):
            raise ExactConstructionSubjectInstanceValidationError(
                "construction operator response must already be frozen."
            )
        self._validate_instance(schema=self._response_schema, payload=payload)
        try:
            envelope = ExactConstructionSubjectEnvelope(
                subject_contract=self.subject_contract,
                contract_schema_id=self.response_schema_id,
                payload=payload,
            )
            snapshot = _ConstructionSubjectSnapshot(
                subject_contract=self.subject_contract,
                payload=envelope.canonical_bytes,
            )
            self._retain_minted_snapshot(snapshot=snapshot, envelope=envelope)
        except ExactConstructionSubjectSnapshotValidationError:
            raise
        except _ConstructionCustodyUnavailable:
            raise
        except (
            CapabilityContractDeclarationValidationError,
            ConstructionFlowValidationError,
            ExactConstructionSubjectValidationError,
        ):
            raise ExactConstructionSubjectCanonicalizationError(
                "schema-valid construction response is not canonically eligible."
            ) from None
        except BaseException:
            raise _ConstructionCustodyUnavailable from None
        return snapshot

    def release_envelope(
        self,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> ExactConstructionSubjectEnvelope:
        """Perform the host-owned response-role transition, including at zero stages."""

        self.validate_snapshot(snapshot)
        witness = self._require_retained_witness(snapshot)
        cached = self._release_envelopes.get(id(snapshot))
        if cached is not None:
            self._require_release_envelope_current(snapshot, witness=cached)
            return cached.envelope
        current = witness.envelope
        try:
            released = ExactConstructionSubjectEnvelope(
                subject_contract=self.subject_contract,
                contract_schema_id=self.response_schema_id,
                payload=current.payload,
            )
            release_witness = _ExactConstructionReleaseEnvelopeWitness(
                snapshot=snapshot,
                snapshot_commitment=snapshot.commitment,
                snapshot_commitment_value=snapshot.commitment.value,
                envelope=released,
                subject_contract=released.subject_contract,
                subject_contract_snapshot=_subject_contract_snapshot(released.subject_contract),
                contract_schema_id=released.contract_schema_id,
                payload=released.payload,
                schema_id=released.schema_id,
                schema_version=released.schema_version,
                canonical_bytes=released.canonical_bytes,
            )
            self._require_release_envelope_current(snapshot, witness=release_witness)
            self._release_envelopes[id(snapshot)] = release_witness
            return released
        except _ConstructionCustodyUnavailable:
            raise
        except (
            CapabilityContractDeclarationValidationError,
            ConstructionFlowValidationError,
            ExactConstructionSubjectValidationError,
        ):
            raise ExactConstructionSubjectCanonicalizationError(
                "construction release envelope is not canonically eligible."
            ) from None
        except BaseException:
            raise _ConstructionCustodyUnavailable from None

    def release(
        self,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> ExactConstructionSubjectResult:
        """Create the one bounded released result for a locally claimed snapshot."""

        try:
            return ExactConstructionSubjectResult.released(self.release_envelope(snapshot))
        except ExactConstructionSubjectCodecError:
            raise
        except _ConstructionCustodyUnavailable:
            raise
        except (
            CapabilityContractDeclarationValidationError,
            ConstructionFlowValidationError,
            ExactConstructionSubjectValidationError,
        ):
            raise ExactConstructionSubjectCanonicalizationError(
                "construction release result exceeds canonical eligibility."
            ) from None
        except BaseException:
            raise _ConstructionCustodyUnavailable from None

    def _require_candidate_identity(
        self,
        candidate: ExactConstructionSubjectCandidate,
    ) -> None:
        if (
            type(candidate) is not ExactConstructionSubjectCandidate
            or candidate.subject_contract != self.subject_contract
            or candidate.schema_id != CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID
            or candidate.contract_schema_id != self.request_schema_id
        ):
            raise ExactConstructionSubjectInstanceValidationError(
                "construction candidate does not identify the exact request contract."
            )

    def _validate_instance(
        self,
        *,
        schema: CapabilityContractSchema,
        payload: Mapping[str, object],
    ) -> None:
        try:
            validate_capability_contract_instance(
                schema,
                payload,
                budget=self.validation_budget,
            )
        except (
            CapabilityContractDeclarationValidationError,
            CapabilityContractInstanceBudgetExceeded,
            CapabilityContractInstanceValidationError,
        ):
            raise ExactConstructionSubjectInstanceValidationError(
                "construction payload does not satisfy its exact schema and work budget."
            ) from None
        except BaseException:
            raise _ConstructionCustodyUnavailable from None

    def _retain_minted_snapshot(
        self,
        *,
        snapshot: _ConstructionSubjectSnapshot,
        envelope: ExactConstructionSubjectEnvelope,
    ) -> None:
        try:
            if (
                self._snapshot_limit is None
                or len(self._snapshot_witnesses) >= self._snapshot_limit
                or type(snapshot) is not _ConstructionSubjectSnapshot
                or type(envelope) is not ExactConstructionSubjectEnvelope
                or snapshot.subject_contract is not self.subject_contract
                or envelope.subject_contract is not self.subject_contract
                or type(snapshot.payload) is not bytes
                or len(snapshot.payload) > MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES
                or snapshot.payload is not envelope.canonical_bytes
                or type(snapshot.commitment) is not Sha256Digest
                or id(snapshot) in self._snapshot_witnesses
            ):
                raise ValueError
            self._snapshot_witnesses[id(snapshot)] = _ExactConstructionSnapshotWitness(
                snapshot=snapshot,
                subject_contract=snapshot.subject_contract,
                subject_contract_snapshot=_subject_contract_snapshot(snapshot.subject_contract),
                payload=snapshot.payload,
                commitment=snapshot.commitment,
                commitment_value=snapshot.commitment.value,
                envelope=envelope,
                envelope_contract_schema_id=envelope.contract_schema_id,
                envelope_payload=envelope.payload,
                envelope_schema_id=envelope.schema_id,
                envelope_schema_version=envelope.schema_version,
            )
        except ValueError:
            raise ExactConstructionSubjectSnapshotValidationError(
                "exact construction subject snapshot is unavailable."
            ) from None
        except BaseException:
            raise _ConstructionCustodyUnavailable from None

    def _snapshot_witness(
        self,
        snapshot: object,
    ) -> _ExactConstructionSnapshotWitness | None:
        if type(snapshot) is not _ConstructionSubjectSnapshot:
            return None
        witness = self._snapshot_witnesses.get(id(snapshot))
        return witness if witness is not None and witness.snapshot is snapshot else None

    def _require_retained_witness(
        self,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> _ExactConstructionSnapshotWitness:
        witness = self._snapshot_witness(snapshot)
        if witness is None:
            raise ExactConstructionSubjectSnapshotValidationError(
                "exact construction subject snapshot is unavailable."
            )
        self._require_witness_current(snapshot, witness=witness)
        return witness

    def _require_witness_current(
        self,
        snapshot: _ConstructionSubjectSnapshot,
        *,
        witness: _ExactConstructionSnapshotWitness,
    ) -> None:
        if (
            type(witness) is not _ExactConstructionSnapshotWitness
            or witness.snapshot is not snapshot
            or snapshot.subject_contract is not witness.subject_contract
            or snapshot.subject_contract is not self.subject_contract
            or _subject_contract_snapshot(snapshot.subject_contract)
            != witness.subject_contract_snapshot
            or snapshot.payload is not witness.payload
            or snapshot.commitment is not witness.commitment
            or snapshot.commitment.value != witness.commitment_value
            or type(snapshot.payload) is not bytes
            or type(snapshot.commitment) is not Sha256Digest
            or type(witness.envelope) is not ExactConstructionSubjectEnvelope
            or witness.envelope.subject_contract is not self.subject_contract
            or _subject_contract_snapshot(witness.envelope.subject_contract)
            != witness.subject_contract_snapshot
            or witness.envelope.contract_schema_id is not witness.envelope_contract_schema_id
            or witness.envelope.payload is not witness.envelope_payload
            or witness.envelope.schema_id is not witness.envelope_schema_id
            or witness.envelope.schema_version != witness.envelope_schema_version
            or type(witness.envelope.schema_version) is not int
            or object.__getattribute__(witness.envelope, "_canonical_bytes") is not witness.payload
        ):
            raise ExactConstructionSubjectSnapshotValidationError(
                "exact construction subject snapshot is unavailable."
            )

    def _require_release_envelope_current(
        self,
        snapshot: _ConstructionSubjectSnapshot,
        *,
        witness: _ExactConstructionReleaseEnvelopeWitness,
    ) -> None:
        if (
            type(witness) is not _ExactConstructionReleaseEnvelopeWitness
            or witness.snapshot is not snapshot
            or snapshot.commitment is not witness.snapshot_commitment
            or snapshot.commitment.value != witness.snapshot_commitment_value
            or type(witness.envelope) is not ExactConstructionSubjectEnvelope
            or witness.envelope.subject_contract is not witness.subject_contract
            or witness.subject_contract is not self.subject_contract
            or _subject_contract_snapshot(witness.subject_contract)
            != witness.subject_contract_snapshot
            or witness.envelope.contract_schema_id is not witness.contract_schema_id
            or witness.envelope.contract_schema_id != self.response_schema_id
            or witness.envelope.payload is not witness.payload
            or witness.envelope.schema_id is not witness.schema_id
            or witness.envelope.schema_version != witness.schema_version
            or type(witness.envelope.schema_version) is not int
            or object.__getattribute__(witness.envelope, "_canonical_bytes")
            is not witness.canonical_bytes
        ):
            raise ExactConstructionSubjectSnapshotValidationError(
                "exact construction release envelope is unavailable."
            )

    def _require_snapshot_shape(self, snapshot: object) -> None:
        if (
            type(snapshot) is not _ConstructionSubjectSnapshot
            or snapshot.subject_contract != self.subject_contract
            or type(snapshot.payload) is not bytes
            or len(snapshot.payload) > MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES
        ):
            raise ValueError

    def __repr__(self) -> str:
        return "<exact construction subject codec>"


def _subject_contract_snapshot(
    subject_contract: ConstructionContractIdentity,
) -> tuple[str, str, Sha256Digest, str]:
    if type(subject_contract) is not ConstructionContractIdentity:
        raise ValueError
    digest = object.__getattribute__(subject_contract, "contract_digest")
    if type(digest) is not Sha256Digest:
        raise ValueError
    steward_id = object.__getattribute__(subject_contract, "steward_id")
    contract_id = object.__getattribute__(subject_contract, "contract_id")
    digest_value = object.__getattribute__(digest, "value")
    if type(steward_id) is not str or type(contract_id) is not str or type(digest_value) is not str:
        raise ValueError
    return (
        steward_id,
        contract_id,
        digest,
        digest_value,
    )


def _decode_canonical_subject_envelope(
    value: bytes,
) -> ExactConstructionSubjectEnvelope:
    try:
        if type(value) is not bytes or len(value) > MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES:
            raise ValueError
        decoded = json.loads(
            value.decode("utf-8", errors="strict"),
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_int=_parse_canonical_integer,
            parse_float=_reject_non_integer_number,
            parse_constant=_reject_non_integer_number,
        )
        if type(decoded) is not dict or set(decoded) != {
            "schema_id",
            "schema_version",
            "subject_contract",
            "contract_schema_id",
            "payload",
        }:
            raise ValueError
        if (
            decoded["schema_id"] != CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID
            or type(decoded["schema_id"]) is not str
            or decoded["schema_version"] != 1
            or type(decoded["schema_version"]) is not int
            or type(decoded["contract_schema_id"]) is not str
            or type(decoded["subject_contract"]) is not dict
            or set(decoded["subject_contract"])
            != {"steward_plugin_id", "contract_id", "contract_digest"}
            or type(decoded["payload"]) is not dict
        ):
            raise ValueError
        identity = decoded["subject_contract"]
        envelope = ExactConstructionSubjectEnvelope(
            subject_contract=ConstructionContractIdentity(
                steward_id=identity["steward_plugin_id"],
                contract_id=identity["contract_id"],
                contract_digest=Sha256Digest(identity["contract_digest"]),
            ),
            contract_schema_id=decoded["contract_schema_id"],
            payload=decoded["payload"],
        )
        if envelope.canonical_bytes != value:
            raise ValueError
        return envelope
    except (
        ExactConstructionSubjectValidationError,
        JsonValueValidationError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        TypeError,
        ValueError,
    ):
        raise ExactConstructionSubjectSnapshotValidationError(
            "exact construction subject bytes are not canonical."
        ) from None
    except BaseException:
        raise _ConstructionCustodyUnavailable from None


def _parse_canonical_integer(value: str) -> int:
    # A canonical snapshot can only contain signed-64 integers. Bound lexical
    # work before invoking int() so hostile snapshot bytes cannot request a
    # giant integer allocation merely to be rejected.
    if len(value) > 20:
        raise ValueError
    parsed = int(value)
    if not -(2**63) <= parsed <= 2**63 - 1:
        raise ValueError
    return parsed


def _reject_non_integer_number(_value: str) -> Any:
    raise ValueError


def _require_whole_envelope_limit(value: bytes) -> None:
    if len(value) > MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES:
        raise ExactConstructionSubjectCanonicalizationError(
            "exact construction command envelope exceeds its byte limit."
        )


__all__ = (
    "EXACT_CONSTRUCTION_SUBJECT_VALIDATION_BUDGET",
    "ExactConstructionSubjectCanonicalizationError",
    "ExactConstructionSubjectCodec",
    "ExactConstructionSubjectCodecError",
    "ExactConstructionSubjectInstanceValidationError",
    "ExactConstructionSubjectPackageEligibilityError",
    "ExactConstructionSubjectSnapshotValidationError",
)
