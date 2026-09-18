from __future__ import annotations

import json
import unittest
from dataclasses import replace
from types import MappingProxyType
from typing import Any
from unittest.mock import patch

from branespace.app.services.construction_flows import (
    exact_subject_codec as exact_subject_codec_module,
)
from branespace.app.services.construction_flows.contracts import (
    _ConstructionSubjectSnapshot,
    _verify_subject_snapshot,
)
from branespace.app.services.construction_flows.exact_subject_codec import (
    EXACT_CONSTRUCTION_SUBJECT_VALIDATION_BUDGET,
    ExactConstructionSubjectCanonicalizationError,
    ExactConstructionSubjectCodec,
    ExactConstructionSubjectInstanceValidationError,
    ExactConstructionSubjectPackageEligibilityError,
    ExactConstructionSubjectSnapshotValidationError,
)
from branespace.app.services.construction_flows.exact_subjects import (
    MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES,
    MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES,
    MAX_CONSTRUCTION_EXACT_SUBJECT_RESULT_BYTES,
    ExactConstructionSubjectCandidate,
    ExactConstructionSubjectDisposition,
    ExactConstructionSubjectRequest,
)
from branespace.app.services.construction_flows.json_custody import (
    _ConstructionCustodyUnavailable,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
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


class ExactConstructionSubjectPackageTests(unittest.TestCase):
    def test_eligible_package_uses_normalized_schema_body_equality(self) -> None:
        request_schema = {
            "type": "object",
            "properties": {
                "a": {"type": "string", "enum": ["z", "a"]},
                "b": {"type": "integer"},
            },
            "required": ["b", "a"],
            "additionalProperties": False,
        }
        response_schema = {
            "additionalProperties": False,
            "required": ["a", "b"],
            "properties": {
                "b": {"type": "integer"},
                "a": {"enum": ["a", "z"], "type": "string"},
            },
            "type": "object",
        }

        codec = ExactConstructionSubjectCodec.from_package(
            _declared_package(
                request_schema_body=request_schema,
                response_schema_body=response_schema,
            )
        )

        self.assertEqual(codec.package.capability_name, _CAPABILITY)
        self.assertNotEqual(codec.request_schema_id, codec.response_schema_id)

    def test_package_rejects_body_drift_wrong_capability_nonobject_and_digest_drift(
        self,
    ) -> None:
        unequal = _default_schema()
        unequal["properties"]["extra"] = {"type": "boolean"}
        fixtures = (
            _declared_package(response_schema_body=unequal),
            _declared_package(capability_name="construction.transformer"),
            _declared_package(
                request_schema_body={
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 0,
                    "maxItems": 4,
                },
                response_schema_body={
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 0,
                    "maxItems": 4,
                },
            ),
            replace(_declared_package(), contract_digest="sha256:" + "f" * 64),
        )

        for package in fixtures:
            with (
                self.subTest(contract_id=package.contract_id),
                self.assertRaises(ExactConstructionSubjectPackageEligibilityError),
            ):
                ExactConstructionSubjectCodec(package)


class ExactConstructionSubjectCodecTests(unittest.TestCase):
    def setUp(self) -> None:
        self.codec = ExactConstructionSubjectCodec(_declared_package())

    def test_capture_encode_decode_and_release_keep_metadata_host_owned(self) -> None:
        provider_id = "com.example.operator.normalizer"
        request = _request(
            self.codec,
            {"text": "before", "value": 1},
            provider_ids=(provider_id, provider_id),
        )

        source = self.codec.capture(request)
        protected_source = json.loads(source.payload)
        encoded = self.codec.encode_request(source, MappingProxyType({}))
        replacement = self.codec.decode_response(MappingProxyType({"text": "after", "value": 2}))
        result = self.codec.release(replacement)

        self.assertEqual(
            protected_source["contract_schema_id"],
            self.codec.request_schema_id,
        )
        self.assertIs(type(encoded), type(MappingProxyType({})))
        self.assertEqual(dict(encoded), {"text": "before", "value": 1})
        self.assertNotIn("subject_contract", encoded)
        self.assertNotIn("contract_schema_id", encoded)
        self.assertEqual(request.operator_provider_ids, (provider_id, provider_id))
        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertIsNotNone(result.subject)
        self.assertEqual(result.subject.contract_schema_id, self.codec.response_schema_id)
        self.assertEqual(dict(result.subject.payload), {"text": "after", "value": 2})
        with self.assertRaises(TypeError):
            encoded["text"] = "mutated"  # type: ignore[index]

    def test_zero_stage_release_performs_host_owned_response_role_transition(self) -> None:
        source = self.codec.capture(_request(self.codec, {"value": 7}))

        released = self.codec.release(source)

        self.assertIs(released.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertEqual(released.subject.contract_schema_id, self.codec.response_schema_id)
        self.assertEqual(dict(released.subject.payload), {"value": 7})

    def test_request_contract_and_role_must_match_exact_package(self) -> None:
        other_codec = ExactConstructionSubjectCodec(
            _declared_package(capability_name="construction.transform")
        )
        wrong_role = ExactConstructionSubjectRequest(
            subject=ExactConstructionSubjectCandidate(
                subject_contract=self.codec.subject_contract,
                contract_schema_id=self.codec.response_schema_id,
                payload={},
            ),
            operator_provider_ids=(),
        )
        wrong_contract = ExactConstructionSubjectRequest(
            subject=ExactConstructionSubjectCandidate(
                subject_contract=replace(
                    other_codec.subject_contract,
                    contract_digest=type(other_codec.subject_contract.contract_digest)(
                        "sha256:" + "1" * 64
                    ),
                ),
                contract_schema_id=self.codec.request_schema_id,
                payload={},
            ),
            operator_provider_ids=(),
        )

        for request in (wrong_role, wrong_contract):
            with self.assertRaises(ExactConstructionSubjectInstanceValidationError):
                self.codec.capture(request)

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

    def test_exact_command_cap_releases_with_maximum_response_role_growth(self) -> None:
        request_schema_id = "construction.transform.request.x.v1"
        response_prefix = "construction.transform.response."
        response_schema_id = (
            response_prefix + "x" * (255 - len(response_prefix) - len(".v1")) + ".v1"
        )
        self.assertEqual(len(response_schema_id.encode("utf-8")), 255)
        codec = ExactConstructionSubjectCodec(
            _declared_package(
                request_schema_id=request_schema_id,
                response_schema_id=response_schema_id,
            )
        )
        empty = _request(codec, {"text": ""})
        empty_size = len(canonical_json_bytes(empty.to_payload()))
        boundary_length = MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES - empty_size
        boundary = _request(codec, {"text": "x" * boundary_length})

        self.assertEqual(
            len(canonical_json_bytes(boundary.to_payload())),
            MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES,
        )
        source = codec.capture(boundary)
        released = codec.release(source)
        self.assertEqual(
            released.subject.contract_schema_id,
            response_schema_id,
        )
        self.assertEqual(
            len(released.subject.canonical_bytes) - len(source.payload),
            len(response_schema_id) - len(request_schema_id),
        )
        self.assertLessEqual(
            len(released.subject.canonical_bytes),
            MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES,
        )
        self.assertLessEqual(
            len(released.canonical_bytes),
            MAX_CONSTRUCTION_EXACT_SUBJECT_RESULT_BYTES,
        )
        with self.assertRaises(ExactConstructionSubjectCanonicalizationError):
            codec.capture(_request(codec, {"text": "x" * (boundary_length + 1)}))
        with self.assertRaises(ExactConstructionSubjectCanonicalizationError):
            codec.capture(
                _request(
                    codec,
                    {"text": "x" * boundary_length},
                    provider_ids=("com.example.operator.one",),
                )
            )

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

    def test_equal_bytes_snapshot_not_minted_by_this_codec_is_rejected(self) -> None:
        source = self.codec.capture(_request(self.codec, {"value": 1}))
        forged = _ConstructionSubjectSnapshot(
            subject_contract=source.subject_contract,
            payload=source.payload,
        )

        self.assertIsNot(forged, source)
        self.assertIs(forged.payload, source.payload)
        with self.assertRaises(ExactConstructionSubjectSnapshotValidationError):
            self.codec.validate_snapshot(forged)

    def test_minted_snapshot_witness_rejects_exact_object_scalar_and_reference_drift(
        self,
    ) -> None:
        def replace_snapshot_payload(snapshot, _witness) -> None:
            object.__setattr__(snapshot, "payload", bytes(bytearray(snapshot.payload)))

        def replace_envelope_payload(_snapshot, witness) -> None:
            object.__setattr__(
                witness.envelope,
                "payload",
                MappingProxyType({"value": 999}),
            )

        def replace_envelope_schema(_snapshot, witness) -> None:
            object.__setattr__(
                witness.envelope,
                "contract_schema_id",
                "construction.transform.response.forged.v1",
            )

        def mutate_contract_scalar(_snapshot, witness) -> None:
            object.__setattr__(
                witness.subject_contract,
                "contract_id",
                "construction.transform.forged.v1",
            )

        def mutate_contract_digest(_snapshot, witness) -> None:
            object.__setattr__(
                witness.subject_contract.contract_digest,
                "value",
                "sha256:" + "a" * 64,
            )

        def mutate_snapshot_commitment(snapshot, _witness) -> None:
            object.__setattr__(snapshot.commitment, "value", "sha256:" + "b" * 64)

        cases = (
            ("snapshot payload identity", replace_snapshot_payload),
            ("envelope payload identity", replace_envelope_payload),
            ("envelope schema role", replace_envelope_schema),
            ("contract scalar", mutate_contract_scalar),
            ("contract digest scalar", mutate_contract_digest),
            ("snapshot commitment scalar", mutate_snapshot_commitment),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                codec = ExactConstructionSubjectCodec(_declared_package())
                source = codec.capture(_request(codec, {"value": 1}))
                witness = codec._snapshot_witnesses[id(source)]

                mutate(source, witness)

                with self.assertRaises(ExactConstructionSubjectSnapshotValidationError):
                    codec.validate_snapshot(source)

    def test_cached_release_envelope_witness_rejects_mutation_before_reuse(self) -> None:
        cases = (
            (
                "payload",
                lambda envelope: object.__setattr__(
                    envelope,
                    "payload",
                    MappingProxyType({"value": 999}),
                ),
            ),
            (
                "schema role",
                lambda envelope: object.__setattr__(
                    envelope,
                    "contract_schema_id",
                    self.codec.request_schema_id,
                ),
            ),
            (
                "canonical bytes",
                lambda envelope: object.__setattr__(
                    envelope,
                    "_canonical_bytes",
                    bytes(bytearray(envelope.canonical_bytes)),
                ),
            ),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                codec = ExactConstructionSubjectCodec(_declared_package())
                source = codec.capture(_request(codec, {"value": 1}))
                released = codec.release_envelope(source)

                mutate(released)

                with self.assertRaises(ExactConstructionSubjectSnapshotValidationError):
                    codec.release_envelope(source)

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

    def test_fixed_validation_budget_is_operation_owned(self) -> None:
        self.assertEqual(EXACT_CONSTRUCTION_SUBJECT_VALIDATION_BUDGET.max_depth, 16)
        self.assertEqual(
            EXACT_CONSTRUCTION_SUBJECT_VALIDATION_BUDGET.max_integer_bits,
            4_096,
        )

    def test_unexpected_codec_runtime_failures_remain_custody_unavailable(self) -> None:
        cases = (
            (
                "instance_validation",
                "validate_capability_contract_instance",
                lambda: self.codec.capture(_request(self.codec, {"value": 1})),
            ),
            (
                "canonical_encoding",
                "canonical_json_bytes",
                lambda: self.codec.capture(_request(self.codec, {"value": 1})),
            ),
        )

        for label, member, invoke in cases:
            with (
                self.subTest(label=label),
                patch.object(
                    exact_subject_codec_module,
                    member,
                    side_effect=MemoryError("host runtime canary"),
                ),
                self.assertRaises(_ConstructionCustodyUnavailable) as failure,
            ):
                invoke()
            self.assertNotIn("canary", str(failure.exception))

        source = self.codec.capture(_request(self.codec, {"value": 1}))
        uncached = _ConstructionSubjectSnapshot(
            subject_contract=source.subject_contract,
            payload=memoryview(source.payload).tobytes(),
        )
        with (
            patch.object(
                exact_subject_codec_module.json,
                "loads",
                side_effect=MemoryError("snapshot runtime canary"),
            ),
            self.assertRaises(_ConstructionCustodyUnavailable) as failure,
        ):
            self.codec.validate_snapshot(uncached)
        self.assertNotIn("canary", str(failure.exception))

        with (
            patch.object(
                ExactConstructionSubjectCodec,
                "validate_snapshot",
                autospec=True,
                side_effect=RuntimeError("validation callback canary"),
            ),
            self.assertRaises(_ConstructionCustodyUnavailable) as failure,
        ):
            _verify_subject_snapshot(
                snapshot=source,
                subject_contract=self.codec.subject_contract,
                codec=self.codec,
            )
        self.assertNotIn("canary", str(failure.exception))


if __name__ == "__main__":
    unittest.main()
