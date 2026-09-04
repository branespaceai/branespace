from __future__ import annotations

import base64
import hashlib
import unittest
from typing import Any

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES,
    MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_ID,
    MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_ID,
    MODEL_EMBED_MULTIMODAL_RASTER_IMAGE_TYPE,
    MODEL_EMBED_MULTIMODAL_RETRIEVAL_PAIRINGS,
    MODEL_EMBED_MULTIMODAL_TEXT_TYPE,
    ModelMultimodalEmbeddingRequest,
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_embedding_multimodal_authority import (
    MODEL_EMBED_MULTIMODAL_MAX_PREREQUISITE_AUTHORITIES,
    ModelMultimodalEmbeddingAuthorityScope,
    ModelMultimodalEmbeddingAuthorityValidationError,
    ModelMultimodalEmbeddingBinding,
    model_embedding_multimodal_authority_scope_digest,
    model_embedding_multimodal_binding_digest,
    revalidate_model_embedding_multimodal_authority_scope,
    revalidate_model_embedding_multimodal_binding,
    validate_model_embedding_multimodal_authorization,
    validate_model_embedding_multimodal_prerequisite_grants,
    validate_model_embedding_multimodal_request_for_binding,
    validate_model_embedding_multimodal_scoped_grant,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_CALLER_ID = "ai.branespace.core.relevance"
_PROVIDER_ID = "ai.branespace.provider.fixture.multimodal_embedding"
_PROVIDER_PLUGIN_ID = "ai.branespace.provider.fixture"
_MODEL_ID = "fixture-text-image-embedding-1"
_OPERATION_ID = "00000000-0000-4000-8000-000000000157"
_OPERATION_NONCE = "00000000-0000-4000-8000-000000000257"
_MANIFEST_DIGEST = "sha256:" + "1" * 64
_PROVIDER_MANIFEST_DIGEST = "sha256:" + "2" * 64
_RUNTIME_ARTIFACT_REVISION = "sha256:" + "3" * 64
_PROVIDER_ARTIFACT_DIGEST = "sha256:" + "a" * 64
_RECIPIENT_DIGEST = "sha256:" + "4" * 64
_CONNECTION_TYPE_DIGEST = "sha256:" + "5" * 64
_CONNECTION_BINDING_DIGEST = "sha256:" + "6" * 64
_PREREQUISITE_SCOPE_DIGEST = "sha256:" + "7" * 64
_OPERATION_CONTEXT_DIGEST = "sha256:" + "9" * 64


def _vector_space(
    *,
    provider_id: str = _PROVIDER_ID,
    provider_plugin_id: str = _PROVIDER_PLUGIN_ID,
    provider_artifact_digest: str = _PROVIDER_ARTIFACT_DIGEST,
    model_id: str = _MODEL_ID,
    revision_id: str = "fixture-text-image-embedding-1@2026-09-04",
    retrieval_pairings: tuple[str, ...] = MODEL_EMBED_MULTIMODAL_RETRIEVAL_PAIRINGS,
) -> ModelMultimodalEmbeddingVectorSpace:
    return ModelMultimodalEmbeddingVectorSpace.from_resolved_target(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_artifact_digest=provider_artifact_digest,
        model_id=model_id,
        resolved_target={
            "revision_kind": "immutable",
            "revision_id": revision_id,
            "dimensions": 3,
            "aligned_modalities": list(MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES),
            "retrieval_pairings": list(retrieval_pairings),
            "text_query_preprocessing_id": "fixture.text.query.v1",
            "text_document_preprocessing_id": "fixture.text.document.v1",
            "raster_query_preprocessing_id": "fixture.raster.query.v1",
            "raster_document_preprocessing_id": "fixture.raster.document.v1",
            "normalization": "unit_l2",
        },
    )


def _prerequisite_grant(
    *,
    caller_plugin_id: str = _CALLER_ID,
    capability_name: str = "relevance.query",
    risk_class: RiskClass = RiskClass.HIGH,
    authority_scope_schema_id: str = "relevance.query.authority_scope.v1",
    authority_scope_digest: str = _PREREQUISITE_SCOPE_DIGEST,
) -> ScopedPermissionGrant:
    return ScopedPermissionGrant(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
        authority_scope_schema_id=authority_scope_schema_id,
        authority_scope_digest=authority_scope_digest,
    )


def _binding(**overrides: Any) -> ModelMultimodalEmbeddingBinding:
    values: dict[str, Any] = {
        "caller_plugin_id": _CALLER_ID,
        "caller_activated_manifest_digest": _MANIFEST_DIGEST,
        "recipient_id": "relevance.projection.host_local",
        "recipient_digest": _RECIPIENT_DIGEST,
        "provider_id": _PROVIDER_ID,
        "provider_plugin_id": _PROVIDER_PLUGIN_ID,
        "provider_activated_manifest_digest": _PROVIDER_MANIFEST_DIGEST,
        "provider_runtime_artifact_revision": _RUNTIME_ARTIFACT_REVISION,
        "provider_artifact_digest": _PROVIDER_ARTIFACT_DIGEST,
        "provider_class": "cloud_api",
        "model_id": _MODEL_ID,
        "permitted_modalities": MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES,
        "purpose": MODEL_EMBED_QUERY_PURPOSE,
        "data_egress_class": "external_provider",
        "connection_type_id": "ai.branespace.provider.fixture.connection.account",
        "connection_type_digest": _CONNECTION_TYPE_DIGEST,
        "connection_binding_digest": _CONNECTION_BINDING_DIGEST,
        "operation_id": _OPERATION_ID,
        "operation_nonce": _OPERATION_NONCE,
        "operation_context_schema_id": "relevance.materialization.operation.v1",
        "operation_context_digest": _OPERATION_CONTEXT_DIGEST,
        "deadline_unix_ms": 1_788_480_000_000,
    }
    values.update(overrides)
    if "egress_destination_id" not in values:
        values["egress_destination_id"] = values["provider_id"]
    if "prerequisite_grants" not in values:
        values["prerequisite_grants"] = (
            _prerequisite_grant(caller_plugin_id=values["caller_plugin_id"]),
        )
    if "vector_space" not in values:
        values["vector_space"] = _vector_space(
            provider_id=values["provider_id"],
            provider_plugin_id=values["provider_plugin_id"],
            provider_artifact_digest=values["provider_artifact_digest"],
            model_id=values["model_id"],
        )
    return ModelMultimodalEmbeddingBinding.from_parts(**values)


def _mutable_payload(
    value: ModelMultimodalEmbeddingBinding | ModelMultimodalEmbeddingAuthorityScope,
) -> dict[str, Any]:
    payload = to_json_compatible(value.payload)
    if not isinstance(payload, dict):
        raise AssertionError("authority value must be an object")
    return payload


def _scope(
    binding: ModelMultimodalEmbeddingBinding,
) -> ModelMultimodalEmbeddingAuthorityScope:
    return ModelMultimodalEmbeddingAuthorityScope.from_binding(
        binding,
        expected_vector_space=_vector_space(),
    )


def _model_grant(
    scope: ModelMultimodalEmbeddingAuthorityScope,
    **overrides: Any,
) -> ScopedPermissionGrant:
    values: dict[str, Any] = {
        "caller_plugin_id": _CALLER_ID,
        "capability_name": MODEL_EMBED_CAPABILITY_NAME,
        "risk_class": RiskClass.HIGH,
        "authority_scope_schema_id": MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": scope.digest,
    }
    values.update(overrides)
    return ScopedPermissionGrant(**values)


def _text_request(
    *,
    model_id: str = _MODEL_ID,
    purpose: str = MODEL_EMBED_QUERY_PURPOSE,
) -> ModelMultimodalEmbeddingRequest:
    return ModelMultimodalEmbeddingRequest.from_payload(
        {
            "schema_version": 1,
            "input": [{"type": MODEL_EMBED_MULTIMODAL_TEXT_TYPE, "text": "find this"}],
            "purpose": purpose,
            "model": {"requested_model_id": model_id},
        }
    )


def _raster_request() -> ModelMultimodalEmbeddingRequest:
    content = b"not-decoded-by-the-payload-validator"
    return ModelMultimodalEmbeddingRequest.from_payload(
        {
            "schema_version": 1,
            "input": [
                {
                    "type": MODEL_EMBED_MULTIMODAL_RASTER_IMAGE_TYPE,
                    "media_type": "image/png",
                    "encoding": "base64_chunks",
                    "data_base64_chunks": [base64.b64encode(content).decode("ascii")],
                    "size_bytes": len(content),
                    "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
                    "width_pixels": 1,
                    "height_pixels": 1,
                }
            ],
            "purpose": MODEL_EMBED_QUERY_PURPOSE,
            "model": {"requested_model_id": _MODEL_ID},
        }
    )


class ModelMultimodalEmbeddingBindingTests(unittest.TestCase):
    def test_binding_is_closed_immutable_content_free_and_canonical(self) -> None:
        binding = _binding()
        equivalent = ModelMultimodalEmbeddingBinding.from_payload(
            dict(reversed(tuple(_mutable_payload(binding).items())))
        )

        self.assertEqual(binding.schema_id, MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_ID)
        self.assertEqual(binding.payload, equivalent.payload)
        self.assertEqual(binding.digest, equivalent.digest)
        self.assertRegex(binding.digest, r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(binding.operation_id, _OPERATION_ID)
        self.assertFalse(hasattr(binding, "__dict__"))
        with self.assertRaises(TypeError):
            binding.payload["model"]["model_id"] = "forged"  # type: ignore[index]

        representation = repr(to_json_compatible(binding.payload)).lower()
        for marker in (
            "must-never-persist-material",
            "must-never-persist-vector",
            "secret://",
            "file://",
        ):
            self.assertNotIn(marker, representation)
        self.assertFalse(
            {"content", "text", "raster", "vectors", "path", "url", "secret"} & set(binding.payload)
        )

    def test_every_authorized_coordinate_changes_the_binding_digest(self) -> None:
        original = _binding()
        second_prerequisite = _prerequisite_grant(
            capability_name="domain.records.external_authority",
            authority_scope_schema_id="domain.records.external_authority_scope.v1",
            authority_scope_digest="sha256:" + "8" * 64,
        )
        variants = (
            _binding(caller_plugin_id="ai.branespace.core.other"),
            _binding(caller_activated_manifest_digest="sha256:" + "a" * 64),
            _binding(recipient_id="relevance.projection.other"),
            _binding(recipient_digest="sha256:" + "b" * 64),
            _binding(provider_id="ai.branespace.provider.other.multimodal_embedding"),
            _binding(provider_plugin_id="ai.branespace.provider.other"),
            _binding(provider_activated_manifest_digest="sha256:" + "c" * 64),
            _binding(provider_runtime_artifact_revision="sha256:" + "d" * 64),
            _binding(provider_artifact_digest="sha256:" + "e" * 64),
            _binding(model_id="fixture-text-image-embedding-2"),
            _binding(vector_space=_vector_space(revision_id="fixture-space-revision-2")),
            _binding(permitted_modalities=(MODEL_EMBED_MULTIMODAL_TEXT_TYPE,)),
            _binding(purpose=MODEL_EMBED_DOCUMENT_PURPOSE),
            _binding(
                provider_class="local_runtime",
                data_egress_class="local_process",
                connection_type_id=None,
                connection_type_digest=None,
                connection_binding_digest=None,
            ),
            _binding(connection_type_id="ai.branespace.provider.fixture.connection.other"),
            _binding(connection_type_digest="sha256:" + "f" * 64),
            _binding(connection_binding_digest="sha256:" + "e" * 64),
            _binding(operation_id="00000000-0000-4000-8000-000000000158"),
            _binding(operation_nonce="00000000-0000-4000-8000-000000000258"),
            _binding(operation_context_digest="sha256:" + "0" * 64),
            _binding(deadline_unix_ms=1_788_480_000_001),
            _binding(prerequisite_grants=(_prerequisite_grant(), second_prerequisite)),
        )
        for variant in variants:
            with self.subTest(payload=variant.payload):
                self.assertNotEqual(original.digest, variant.digest)

    def test_binding_rejects_open_shapes_and_cross_contract_substitution(self) -> None:
        valid = _mutable_payload(_binding())
        invalid_payloads = (
            valid | {"unknown": True},
            {key: value for key, value in valid.items() if key != "recipient"},
            valid | {"caller": dict(valid["caller"]) | {"unknown": True}},
            valid | {"recipient": dict(valid["recipient"]) | {"unknown": True}},
            valid | {"provider": dict(valid["provider"]) | {"unknown": True}},
            valid | {"contract": dict(valid["contract"]) | {"unknown": True}},
            valid | {"permitted_input": dict(valid["permitted_input"]) | {"unknown": True}},
            valid | {"connection": dict(valid["connection"]) | {"unknown": True}},
            valid | {"operation": dict(valid["operation"]) | {"unknown": True}},
            valid | {"schema_id": "model.embed.binding.v1"},
            valid | {"contract": dict(valid["contract"]) | {"contract_id": "model.embed.v1"}},
            valid
            | {
                "vector_space": dict(valid["vector_space"])
                | {"schema_id": "model.embed.vector_space.v1"}
            },
        )
        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError),
            ):
                ModelMultimodalEmbeddingBinding.from_payload(payload)

    def test_binding_rejects_provider_space_egress_connection_and_input_drift(self) -> None:
        invalid_parts = (
            {"vector_space": _vector_space(provider_id="ai.branespace.provider.other")},
            {"vector_space": _vector_space(provider_artifact_digest="sha256:" + "f" * 64)},
            {"vector_space": _vector_space(model_id="other-model")},
            {"data_egress_class": "local_process"},
            {"egress_destination_id": "ai.branespace.provider.other"},
            {"connection_type_id": None},
            {"connection_type_digest": None},
            {"connection_binding_digest": None},
            {"permitted_modalities": ()},
            {
                "permitted_modalities": (
                    MODEL_EMBED_MULTIMODAL_RASTER_IMAGE_TYPE,
                    MODEL_EMBED_MULTIMODAL_TEXT_TYPE,
                )
            },
            {"permitted_modalities": (MODEL_EMBED_MULTIMODAL_TEXT_TYPE,) * 2},
            {"permitted_modalities": ("audio",)},
            {"purpose": "classification"},
            {"operation_id": "not-a-uuid"},
            {"operation_nonce": "not-a-uuid"},
            {"operation_nonce": _OPERATION_ID},
            {"operation_context_schema_id": "invalid schema"},
            {"operation_context_digest": "sha256:" + "A" * 64},
            {"deadline_unix_ms": True},
        )
        for overrides in invalid_parts:
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError),
            ):
                _binding(**overrides)

    def test_connection_presence_is_exact_for_every_egress_class(self) -> None:
        connectionless = {
            "connection_type_id": None,
            "connection_type_digest": None,
            "connection_binding_digest": None,
        }
        local_process = _binding(
            provider_class="local_runtime",
            data_egress_class="local_process",
            **connectionless,
        )
        delegated = _binding(
            provider_class="composite_model",
            data_egress_class="delegated",
            **connectionless,
        )
        self.assertEqual(local_process.payload["connection"], connectionless)
        self.assertEqual(delegated.payload["connection"], connectionless)

        invalid_parts = (
            {
                "provider_class": "local_runtime",
                "data_egress_class": "local_process",
            },
            {
                "provider_class": "composite_model",
                "data_egress_class": "delegated",
            },
            connectionless,
            {
                "provider_class": "local_runtime",
                "data_egress_class": "local_network",
                **connectionless,
            },
            {
                "provider_class": "user_owned_remote_runtime",
                "data_egress_class": "user_owned_remote",
                **connectionless,
            },
        )
        for overrides in invalid_parts:
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError),
            ):
                _binding(**overrides)

    def test_binding_revalidates_the_exact_vector_space_and_request(self) -> None:
        binding = _binding(permitted_modalities=(MODEL_EMBED_MULTIMODAL_TEXT_TYPE,))
        request = _text_request()
        self.assertIs(
            revalidate_model_embedding_multimodal_binding(
                binding,
                expected_vector_space=_vector_space(),
            ),
            binding,
        )
        self.assertIs(
            validate_model_embedding_multimodal_request_for_binding(
                request,
                binding=binding,
                expected_vector_space=_vector_space(),
            ),
            request,
        )
        invalid_requests = (
            _text_request(model_id="other-model"),
            _text_request(purpose=MODEL_EMBED_DOCUMENT_PURPOSE),
            _raster_request(),
        )
        for request in invalid_requests:
            with (
                self.subTest(payload=request.payload),
                self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError),
            ):
                validate_model_embedding_multimodal_request_for_binding(
                    request,
                    binding=binding,
                    expected_vector_space=_vector_space(),
                )
        with self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError):
            revalidate_model_embedding_multimodal_binding(
                binding,
                expected_vector_space=_vector_space(revision_id="other-space"),
            )

    def test_binding_rejects_modalities_unsupported_for_the_vector_space_purpose(self) -> None:
        asymmetric_space = _vector_space(retrieval_pairings=("text:raster_image",))
        query_binding = _binding(
            vector_space=asymmetric_space,
            permitted_modalities=(MODEL_EMBED_MULTIMODAL_TEXT_TYPE,),
        )
        self.assertIs(
            revalidate_model_embedding_multimodal_binding(
                query_binding,
                expected_vector_space=asymmetric_space,
            ),
            query_binding,
        )
        with self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError):
            _binding(
                vector_space=asymmetric_space,
                permitted_modalities=(MODEL_EMBED_MULTIMODAL_TEXT_TYPE,),
                purpose=MODEL_EMBED_DOCUMENT_PURPOSE,
            )

        forged_payload = _mutable_payload(query_binding)
        forged_payload["permitted_input"] = {
            "modalities": [MODEL_EMBED_MULTIMODAL_TEXT_TYPE],
            "purpose": MODEL_EMBED_DOCUMENT_PURPOSE,
        }
        forged = ModelMultimodalEmbeddingBinding.from_payload(forged_payload)
        with self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError):
            validate_model_embedding_multimodal_request_for_binding(
                _text_request(purpose=MODEL_EMBED_DOCUMENT_PURPOSE),
                binding=forged,
                expected_vector_space=asymmetric_space,
            )


class ModelMultimodalEmbeddingAuthorityScopeTests(unittest.TestCase):
    def test_scope_is_exact_immutable_and_derived_from_one_binding(self) -> None:
        binding = _binding()
        scope = _scope(binding)
        equivalent = ModelMultimodalEmbeddingAuthorityScope.from_payload(
            dict(reversed(tuple(_mutable_payload(scope).items())))
        )

        self.assertEqual(scope.schema_id, MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(scope.payload["binding_digest"], binding.digest)
        self.assertEqual(scope.operation_id, binding.operation_id)
        self.assertEqual(scope.payload, equivalent.payload)
        self.assertEqual(scope.digest, equivalent.digest)
        self.assertRegex(scope.digest, r"^sha256:[0-9a-f]{64}$")
        self.assertFalse(hasattr(scope, "__dict__"))
        self.assertIs(
            revalidate_model_embedding_multimodal_authority_scope(
                scope,
                binding=binding,
                expected_vector_space=_vector_space(),
            ),
            scope,
        )

        drifted_payload = _mutable_payload(scope)
        drifted_payload["recipient"] = dict(drifted_payload["recipient"]) | {
            "recipient_digest": "sha256:" + "f" * 64
        }
        drifted = ModelMultimodalEmbeddingAuthorityScope.from_payload(drifted_payload)
        with self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError):
            revalidate_model_embedding_multimodal_authority_scope(
                drifted,
                binding=binding,
                expected_vector_space=_vector_space(),
            )

    def test_scope_rejects_ordinary_embedding_scope_and_open_payloads(self) -> None:
        ordinary = ModelEmbeddingAuthorityScope.from_parts(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PROVIDER_PLUGIN_ID,
            provider_class="cloud_api",
            model_id=_MODEL_ID,
            vector_space_digest="sha256:" + "9" * 64,
            data_egress_class="external_provider",
            connection_type_id="ai.branespace.provider.fixture.connection.account",
        )
        with self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError):
            ModelMultimodalEmbeddingAuthorityScope.from_payload(ordinary.payload)

        valid = _mutable_payload(_scope(_binding()))
        invalid_payloads = (
            valid | {"schema_id": MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_ID},
            {key: value for key, value in valid.items() if key != "binding_digest"},
            valid | {"binding_digest": "sha256:" + "A" * 64},
            valid | {"operation": dict(valid["operation"]) | {"operation_id": "bad"}},
            valid
            | {
                "prerequisite_authorities": [
                    dict(valid["prerequisite_authorities"][0])
                    | {"caller_plugin_id": "ai.branespace.core.other"}
                ]
            },
        )
        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError),
            ):
                ModelMultimodalEmbeddingAuthorityScope.from_payload(payload)

    def test_actual_model_grant_and_prerequisites_must_match_exactly(self) -> None:
        prerequisite = _prerequisite_grant()
        second = _prerequisite_grant(
            capability_name="domain.records.external_authority",
            authority_scope_schema_id="domain.records.external_authority_scope.v1",
            authority_scope_digest="sha256:" + "8" * 64,
        )
        binding = _binding(prerequisite_grants=(second, prerequisite))
        scope = _scope(binding)
        model_grant = _model_grant(scope)

        self.assertIs(
            validate_model_embedding_multimodal_scoped_grant(scope, model_grant),
            model_grant,
        )
        self.assertEqual(
            validate_model_embedding_multimodal_prerequisite_grants(
                scope,
                (prerequisite, second),
            ),
            (prerequisite, second),
        )
        self.assertIs(
            validate_model_embedding_multimodal_authorization(
                scope,
                binding=binding,
                expected_vector_space=_vector_space(),
                grant=model_grant,
                prerequisite_grants=(second, prerequisite),
            ),
            scope,
        )

        invalid_model_grants = (
            _model_grant(scope, caller_plugin_id="ai.branespace.core.other"),
            _model_grant(scope, capability_name="model.infer"),
            _model_grant(scope, risk_class=RiskClass.MEDIUM),
            _model_grant(scope, authority_scope_schema_id=MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID),
            _model_grant(scope, authority_scope_digest="sha256:" + "f" * 64),
        )
        for grant in invalid_model_grants:
            with (
                self.subTest(grant=grant),
                self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError),
            ):
                validate_model_embedding_multimodal_scoped_grant(scope, grant)

        invalid_prerequisites = (
            (prerequisite,),
            (
                _prerequisite_grant(authority_scope_digest="sha256:" + "e" * 64),
                second,
            ),
        )
        for grants in invalid_prerequisites:
            with (
                self.subTest(grants=grants),
                self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError),
            ):
                validate_model_embedding_multimodal_prerequisite_grants(scope, grants)

    def test_prerequisite_coordinates_are_bounded_unique_and_not_model_substitutes(self) -> None:
        duplicate = _prerequisite_grant()
        ordinary_embedding_grant = _prerequisite_grant(
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            authority_scope_schema_id=MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
        )
        invalid_grant_sets = (
            (duplicate, duplicate),
            (ordinary_embedding_grant,),
            tuple(
                _prerequisite_grant(
                    capability_name=f"fixture.authority_{index}",
                    authority_scope_schema_id=f"fixture.authority_scope_{index}.v1",
                    authority_scope_digest="sha256:" + f"{index:064x}",
                )
                for index in range(MODEL_EMBED_MULTIMODAL_MAX_PREREQUISITE_AUTHORITIES + 1)
            ),
        )
        for grants in invalid_grant_sets:
            with (
                self.subTest(count=len(grants)),
                self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError),
            ):
                _binding(prerequisite_grants=grants)

    def test_digest_helpers_require_exact_multimodal_types(self) -> None:
        binding = _binding()
        scope = _scope(binding)
        self.assertEqual(model_embedding_multimodal_binding_digest(binding), binding.digest)
        self.assertEqual(
            model_embedding_multimodal_authority_scope_digest(scope),
            scope.digest,
        )
        with self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError):
            model_embedding_multimodal_binding_digest(scope)  # type: ignore[arg-type]
        with self.assertRaises(ModelMultimodalEmbeddingAuthorityValidationError):
            model_embedding_multimodal_authority_scope_digest(binding)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
