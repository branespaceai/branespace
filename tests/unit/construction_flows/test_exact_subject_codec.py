from __future__ import annotations

import unittest
from types import MappingProxyType
from typing import Any

from branespace.app.services.construction_flows.contracts import (
    _ConstructionSubjectSnapshot,
)
from branespace.app.services.construction_flows.exact_subject_codec import (
    ExactConstructionSubjectCanonicalizationError,
    ExactConstructionSubjectCodec,
    ExactConstructionSubjectInstanceValidationError,
    ExactConstructionSubjectSnapshotValidationError,
)
from branespace.app.services.construction_flows.exact_subjects import (
    ExactConstructionSubjectCandidate,
    ExactConstructionSubjectDisposition,
    ExactConstructionSubjectRequest,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
    CapabilityContractSchemaRole,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractPackage,
)

_CAPABILITY = "construction.transform"
_STEWARD = "com.example.steward"


def _default_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "minLength": 0,
                "maxLength": 1_048_576,
            },
            "value": {"type": "integer"},
        },
        "required": [],
        "additionalProperties": False,
    }


def _declared_package(
    *,
    capability_name: str = _CAPABILITY,
    request_schema_id: str | None = None,
    response_schema_id: str | None = None,
    request_schema_body: dict[str, Any] | None = None,
    response_schema_body: dict[str, Any] | None = None,
) -> DeclaredCapabilityContractPackage:
    contract_id = f"{capability_name}.subject.v1"
    semantic_profile = CapabilityContractSemanticProfile(
        profile_id=f"{capability_name}.semantics.subject.v1",
        media_type=CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
        document="# Exact test subject\n\nA bounded endomorphic test subject.",
    )
    request_schema = CapabilityContractSchema(
        schema_id=(
            f"{capability_name}.request.subject.v1"
            if request_schema_id is None
            else request_schema_id
        ),
        schema_language=CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
        schema=_default_schema() if request_schema_body is None else request_schema_body,
    )
    response_schema = CapabilityContractSchema(
        schema_id=(
            f"{capability_name}.response.subject.v1"
            if response_schema_id is None
            else response_schema_id
        ),
        schema_language=CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
        schema=(_default_schema() if response_schema_body is None else response_schema_body),
    )
    package = CapabilityContractPackage(
        contract_id=contract_id,
        capability_name=capability_name,
        semantic_profile=semantic_profile,
        request_schema=request_schema,
        response_schema=response_schema,
    )
    return DeclaredCapabilityContractPackage(
        source_root="/test/source",
        manifest_path="/test/source/plugin.json",
        declared_steward_plugin_id=_STEWARD,
        contract_id=contract_id,
        capability_name=capability_name,
        contract_digest=capability_contract_digest(
            steward_plugin_id=_STEWARD,
            package=package,
        ),
        profile_id=semantic_profile.profile_id,
        media_type=semantic_profile.media_type,
        semantic_profile_document=semantic_profile.document,
        semantic_profile_digest=capability_semantic_profile_digest(
            steward_plugin_id=_STEWARD,
            capability_name=capability_name,
            profile=semantic_profile,
        ),
        request_schema_id=request_schema.schema_id,
        request_schema_language=request_schema.schema_language,
        request_schema=request_schema.schema,
        request_schema_digest=capability_contract_schema_digest(
            steward_plugin_id=_STEWARD,
            capability_name=capability_name,
            schema_role=CapabilityContractSchemaRole.REQUEST,
            schema=request_schema,
        ),
        response_schema_id=response_schema.schema_id,
        response_schema_language=response_schema.schema_language,
        response_schema=response_schema.schema,
        response_schema_digest=capability_contract_schema_digest(
            steward_plugin_id=_STEWARD,
            capability_name=capability_name,
            schema_role=CapabilityContractSchemaRole.RESPONSE,
            schema=response_schema,
        ),
    )


def _request(
    codec: ExactConstructionSubjectCodec,
    payload: dict[str, object] | None = None,
    *,
    provider_ids: tuple[str, ...] = (),
) -> ExactConstructionSubjectRequest:
    return ExactConstructionSubjectRequest(
        subject=ExactConstructionSubjectCandidate(
            subject_contract=codec.subject_contract,
            contract_schema_id=codec.request_schema_id,
            payload={} if payload is None else payload,
        ),
        operator_provider_ids=provider_ids,
    )


class ExactConstructionSubjectCodecTests(unittest.TestCase):
    def setUp(self) -> None:
        self.codec = ExactConstructionSubjectCodec(_declared_package())

    def test_zero_stage_release_performs_host_owned_response_role_transition(self) -> None:
        source = self.codec.capture(_request(self.codec, {"value": 7}))

        released = self.codec.release(source)

        self.assertIs(released.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertEqual(released.subject.contract_schema_id, self.codec.response_schema_id)
        self.assertEqual(dict(released.subject.payload), {"value": 7})

    def test_schema_validation_precedes_signed64_canonical_eligibility(self) -> None:
        for value in (2**63, 2**100):
            with self.subTest(integer_bits=value.bit_length()):
                request = _request(self.codec, {"value": value})
                with self.assertRaises(ExactConstructionSubjectCanonicalizationError):
                    self.codec.capture(request)

        with self.assertRaises(ExactConstructionSubjectInstanceValidationError):
            self.codec.capture(_request(self.codec, {"value": "not-an-integer"}))

    def test_schema_valid_operator_overflow_is_invalid_canonical_response(self) -> None:
        for value in (2**63, 2**100):
            with (
                self.subTest(integer_bits=value.bit_length()),
                self.assertRaises(ExactConstructionSubjectCanonicalizationError),
            ):
                self.codec.decode_response(MappingProxyType({"value": value}))

    def test_snapshot_rejects_noncanonical_bytes_and_wrong_commitment(self) -> None:
        source = self.codec.capture(_request(self.codec, {"value": 1}))
        padded = _ConstructionSubjectSnapshot(
            subject_contract=source.subject_contract,
            payload=b" " + source.payload,
        )
        object.__setattr__(source, "commitment", padded.commitment)

        with self.assertRaises(ExactConstructionSubjectSnapshotValidationError):
            self.codec.validate_snapshot(padded)
        with self.assertRaises(ExactConstructionSubjectSnapshotValidationError):
            self.codec.validate_snapshot(source)

    def test_operation_snapshot_and_release_witnesses_are_bounded_to_stage_count(self) -> None:
        codec = ExactConstructionSubjectCodec(_declared_package())
        source = codec.capture(
            _request(
                codec,
                {"value": 0},
                provider_ids=("com.example.first", "com.example.second"),
            )
        )
        first = codec.decode_response(MappingProxyType({"value": 1}))
        second = codec.decode_response(MappingProxyType({"value": 2}))
        uncached = _ConstructionSubjectSnapshot(
            subject_contract=source.subject_contract,
            payload=source.payload,
        )

        self.assertEqual(codec._snapshot_limit, 3)
        self.assertEqual(len(codec._snapshot_witnesses), 3)
        with self.assertRaises(ExactConstructionSubjectSnapshotValidationError):
            codec.validate_snapshot(uncached)
        self.assertEqual(len(codec._snapshot_witnesses), 3)
        with self.assertRaises(ExactConstructionSubjectSnapshotValidationError):
            codec.decode_response(MappingProxyType({"value": 3}))
        self.assertEqual(len(codec._snapshot_witnesses), 3)

        for snapshot in (source, first, second, source, first, second):
            codec.release_envelope(snapshot)
        self.assertEqual(len(codec._release_envelopes), 3)
        self.assertLessEqual(
            len(codec._release_envelopes),
            len(codec._snapshot_witnesses),
        )


if __name__ == "__main__":
    unittest.main()
