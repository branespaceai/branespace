from __future__ import annotations

import unittest
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
    memory_revectorize_authority_scope_digest,
    memory_revectorize_binding_digest,
    revalidate_memory_revectorize_authority_scope,
    validate_memory_revectorize_authority_scope_payload,
    validate_memory_revectorize_binding_payload,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
    is_live_memory_revectorize_job_authorization_state,
    memory_revectorize_job_authorization_digest,
    memory_revectorize_job_metadata_digest,
    revalidate_memory_revectorize_job_authorization,
    revalidate_memory_revectorize_job_metadata,
    validate_memory_revectorize_job_authorization_payload,
    validate_memory_revectorize_job_authorization_state,
    validate_memory_revectorize_job_authorization_transition,
    validate_memory_revectorize_job_metadata_payload,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_BINDING_SCHEMA_VERSION,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_CLOUD_API,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_MEMORY_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_MEMORY_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_MEMORY_SCOPE_DIGEST = "sha256:" + ("3" * 64)
_SOURCE_VECTOR_SPACE_DIGEST = "sha256:" + ("4" * 64)
_MODEL_MANIFEST_DIGEST = "sha256:" + ("5" * 64)
_MODEL_ARTIFACT_REVISION = "sha256:" + ("6" * 64)
_TARGET_VECTOR_SPACE_DIGEST = "sha256:" + ("7" * 64)
_IDEMPOTENCY_REQUEST_DIGEST = "sha256:" + ("8" * 64)
_CONNECTION_TYPE_DIGEST = "sha256:" + ("9" * 64)
_JOB_ID = "123e4567-e89b-42d3-a456-426614174000"


class _StringSubclass(str):
    pass


def _target_binding_payload(
    *,
    caller_plugin_id: str = "ai.branespace.memory.fixture",
    caller_manifest_digest: str = _MEMORY_MANIFEST_DIGEST,
    provider_class: str = PROVIDER_CLASS_LOCAL_RUNTIME,
    data_egress_class: str = DATA_EGRESS_CLASS_LOCAL_PROCESS,
    connection_type_id: str | None = "ollama.local.runtime",
    risk_class: str = MODEL_EMBED_REQUIRED_RISK_CLASS.value,
) -> dict[str, Any]:
    return {
        "schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
        "schema_version": MODEL_EMBED_BINDING_SCHEMA_VERSION,
        "caller": {
            "plugin_id": caller_plugin_id,
            "activated_manifest_digest": caller_manifest_digest,
        },
        "provider": {
            "provider_id": "fixture.ollama.embedding",
            "provider_plugin_id": "ai.branespace.provider.ollama",
            "capability_name": MODEL_EMBED_CAPABILITY_NAME,
            "risk_class": risk_class,
            "activated_manifest_digest": _MODEL_MANIFEST_DIGEST,
            "runtime_artifact_revision": _MODEL_ARTIFACT_REVISION,
            "provider_class": provider_class,
            "data_egress_class": data_egress_class,
            "connection_type_id": connection_type_id,
        },
        "contract": {
            "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MODEL_EMBED_CONTRACT_ID,
            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
        },
        "model": {"model_id": "qwen3-embedding:0.6b"},
        "vector_space": {
            "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            "digest": _TARGET_VECTOR_SPACE_DIGEST,
        },
    }


def _target_scope(
    *,
    provider_id: str = "fixture.ollama.embedding",
    provider_plugin_id: str = "ai.branespace.provider.ollama",
    provider_class: str = PROVIDER_CLASS_LOCAL_RUNTIME,
    model_id: str = "qwen3-embedding:0.6b",
    vector_space_digest: str = _TARGET_VECTOR_SPACE_DIGEST,
    data_egress_class: str = DATA_EGRESS_CLASS_LOCAL_PROCESS,
    connection_type_id: str | None = "ollama.local.runtime",
) -> ModelEmbeddingAuthorityScope:
    return ModelEmbeddingAuthorityScope.from_parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=provider_class,
        model_id=model_id,
        vector_space_digest=vector_space_digest,
        data_egress_class=data_egress_class,
        connection_type_id=connection_type_id,
    )


def _binding(
    *,
    target_binding_payload: Mapping[str, Any] | None = None,
    target_scope: ModelEmbeddingAuthorityScope | None = None,
    target_connection_type_digest: str = _CONNECTION_TYPE_DIGEST,
    desired_settings_revision: str = "settings-revision-7",
) -> MemoryRevectorizeBinding:
    return MemoryRevectorizeBinding.from_parts(
        provider_id="fixture.memory.revectorize",
        provider_plugin_id="ai.branespace.memory.fixture",
        provider_activated_manifest_digest=_MEMORY_MANIFEST_DIGEST,
        provider_runtime_artifact_revision=_MEMORY_ARTIFACT_REVISION,
        memory_scope_id="agent.memory.scope.personal.v1",
        memory_scope_digest=_MEMORY_SCOPE_DIGEST,
        source_embedding_provider_id="fixture.previous.embedding",
        source_embedding_model_id="nomic-embed-text-v2-moe:latest",
        source_vector_space_digest=_SOURCE_VECTOR_SPACE_DIGEST,
        target_embedding_binding_payload=(
            _target_binding_payload() if target_binding_payload is None else target_binding_payload
        ),
        target_embedding_authority_scope=(
            _target_scope() if target_scope is None else target_scope
        ),
        target_connection_type_digest=target_connection_type_digest,
        desired_settings_revision=desired_settings_revision,
    )


def _scope(binding: MemoryRevectorizeBinding | None = None) -> MemoryRevectorizeAuthorityScope:
    return MemoryRevectorizeAuthorityScope.from_binding(_binding() if binding is None else binding)


def _metadata(
    binding: MemoryRevectorizeBinding | None = None,
    scope: MemoryRevectorizeAuthorityScope | None = None,
    *,
    command_origin: str = LOCAL_HTTP_COMMAND_ORIGIN,
    request_digest: str = _IDEMPOTENCY_REQUEST_DIGEST,
) -> MemoryRevectorizeJobMetadata:
    exact_binding = _binding() if binding is None else binding
    exact_scope = _scope(exact_binding) if scope is None else scope
    return MemoryRevectorizeJobMetadata.from_binding(
        command_origin=command_origin,
        idempotency_request_digest=request_digest,
        binding=exact_binding,
        authority_scope=exact_scope,
    )


def _authorization(
    binding: MemoryRevectorizeBinding | None = None,
    scope: MemoryRevectorizeAuthorityScope | None = None,
    metadata: MemoryRevectorizeJobMetadata | None = None,
) -> MemoryRevectorizeJobAuthorization:
    exact_binding = _binding() if binding is None else binding
    exact_scope = _scope(exact_binding) if scope is None else scope
    exact_metadata = _metadata(exact_binding, exact_scope) if metadata is None else metadata
    return MemoryRevectorizeJobAuthorization.from_parts(
        job_id=_JOB_ID,
        job_metadata=exact_metadata,
        binding=exact_binding,
        authority_scope=exact_scope,
    )


def _mutable(payload: Mapping[str, Any]) -> dict[str, Any]:
    compatible = to_json_compatible(payload)
    assert isinstance(compatible, dict)
    return compatible


def _keys(value: Any) -> set[str]:
    if isinstance(value, Mapping):
        return set(value).union(*(_keys(item) for item in value.values()), set())
    if isinstance(value, list):
        return set().union(*(_keys(item) for item in value), set())
    return set()


class MemoryRevectorizationDomainTests(unittest.TestCase):
    def test_exact_public_v1_identities(self) -> None:
        self.assertEqual(MEMORY_REVECTORIZE_BINDING_SCHEMA_ID, "memory.revectorize.binding.v1")
        self.assertEqual(
            MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
            "memory.revectorize.authority_scope.v1",
        )
        self.assertEqual(MEMORY_REVECTORIZE_JOB_TYPE, "memory.revectorize.v1")
        self.assertEqual(
            MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID,
            "memory.revectorize.job_metadata.v1",
        )
        self.assertEqual(
            MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID,
            "memory.revectorize.job_authorization.v1",
        )

    def test_binding_is_closed_frozen_and_seals_exact_dependencies(self) -> None:
        binding = _binding()

        self.assertEqual(
            set(binding.payload),
            {
                "schema_id",
                "schema_version",
                "provider",
                "contract",
                "memory_scope",
                "source",
                "target_embedding",
                "desired_settings_revision",
                "provider_database_facet_id",
            },
        )
        self.assertEqual(binding.payload["schema_id"], MEMORY_REVECTORIZE_BINDING_SCHEMA_ID)
        self.assertEqual(
            binding.payload["provider"],
            {
                "provider_id": "fixture.memory.revectorize",
                "provider_plugin_id": "ai.branespace.memory.fixture",
                "capability_name": MEMORY_REVECTORIZE_CAPABILITY_NAME,
                "risk_class": MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS.value,
                "activated_manifest_digest": _MEMORY_MANIFEST_DIGEST,
                "runtime_artifact_revision": _MEMORY_ARTIFACT_REVISION,
            },
        )
        self.assertEqual(
            binding.payload["contract"],
            {
                "steward_plugin_id": MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
                "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
            },
        )
        self.assertEqual(
            set(binding.payload["source"]),
            {
                "embedding_provider_id",
                "embedding_model_id",
                "vector_space_schema_id",
                "vector_space_digest",
            },
        )
        self.assertEqual(
            binding.payload["provider_database_facet_id"], MEMORY_PROVIDER_DATABASE_FACET_ID
        )
        target_provider = binding.payload["target_embedding"]["binding"]["provider"]
        self.assertEqual(target_provider["provider_class"], PROVIDER_CLASS_LOCAL_RUNTIME)
        self.assertEqual(target_provider["data_egress_class"], DATA_EGRESS_CLASS_LOCAL_PROCESS)
        self.assertEqual(
            binding.payload["target_embedding"]["connection"],
            {
                "connection_type_id": "ollama.local.runtime",
                "connection_type_digest": _CONNECTION_TYPE_DIGEST,
            },
        )
        self.assertRegex(binding.target_embedding_binding_digest, r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(
            binding.target_embedding_authority_scope_digest,
            _target_scope().digest,
        )
        self.assertEqual(binding.digest, memory_revectorize_binding_digest(binding))
        self.assertEqual(
            MemoryRevectorizeBinding.from_payload(binding.payload).digest, binding.digest
        )
        with self.assertRaises(TypeError):
            binding.payload["schema_id"] = "changed"  # type: ignore[index]
        with self.assertRaises(TypeError):
            binding.payload["source"]["embedding_provider_id"] = "changed"  # type: ignore[index]

    def test_authority_scope_is_a_deterministic_projection_of_binding(self) -> None:
        binding = _binding()
        scope = _scope(binding)

        self.assertEqual(scope.payload["binding_digest"], binding.digest)
        self.assertEqual(scope.payload["provider"], binding.payload["provider"])
        self.assertEqual(scope.payload["source"], binding.payload["source"])
        self.assertEqual(
            scope.payload["target_embedding"]["binding"],
            {
                "schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
                "digest": binding.target_embedding_binding_digest,
            },
        )
        self.assertEqual(
            scope.payload["target_embedding"]["authority_scope"],
            {
                "schema_id": MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
                "digest": binding.target_embedding_authority_scope_digest,
            },
        )
        self.assertEqual(
            scope.payload["target_embedding"]["connection"],
            binding.payload["target_embedding"]["connection"],
        )
        self.assertEqual(scope.digest, memory_revectorize_authority_scope_digest(scope))
        self.assertEqual(_scope(binding).digest, scope.digest)
        self.assertIs(
            revalidate_memory_revectorize_authority_scope(scope, binding=binding),
            scope,
        )
        with self.assertRaises(TypeError):
            scope.payload["binding_digest"] = "sha256:" + ("9" * 64)  # type: ignore[index]

    def test_job_metadata_is_closed_content_free_and_revalidates(self) -> None:
        binding = _binding()
        scope = _scope(binding)
        metadata = _metadata(binding, scope)

        self.assertEqual(metadata.payload["schema_id"], MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID)
        self.assertEqual(metadata.payload["job_type"], MEMORY_REVECTORIZE_JOB_TYPE)
        self.assertEqual(metadata.payload["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(metadata.payload["binding"]["digest"], binding.digest)
        self.assertEqual(metadata.payload["authority_scope"]["digest"], scope.digest)
        self.assertEqual(
            metadata.payload["target_embedding"]["connection"]["connection_type_digest"],
            _CONNECTION_TYPE_DIGEST,
        )
        self.assertEqual(
            metadata.payload["idempotency_request_digest"], _IDEMPOTENCY_REQUEST_DIGEST
        )
        self.assertIs(metadata.payload["payload_persisted"], False)
        self.assertIs(metadata.payload["response_data_persisted"], False)
        self.assertEqual(metadata.digest, memory_revectorize_job_metadata_digest(metadata))
        self.assertIs(
            revalidate_memory_revectorize_job_metadata(
                metadata,
                binding=binding,
                authority_scope=scope,
            ),
            metadata,
        )
        cli_metadata = _metadata(
            binding,
            scope,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertEqual(cli_metadata.payload["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)

    def test_job_authorization_uses_job_id_as_the_only_action_identity(self) -> None:
        binding = _binding()
        scope = _scope(binding)
        metadata = _metadata(binding, scope)
        authorization = _authorization(binding, scope, metadata)

        self.assertEqual(
            authorization.payload["schema_id"],
            MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID,
        )
        self.assertEqual(authorization.job_id, _JOB_ID)
        self.assertEqual(authorization.payload["job_type"], MEMORY_REVECTORIZE_JOB_TYPE)
        self.assertEqual(authorization.payload["job_metadata_digest"], metadata.digest)
        self.assertEqual(authorization.payload["binding"], metadata.payload["binding"])
        self.assertEqual(
            authorization.payload["authority_scope"], metadata.payload["authority_scope"]
        )
        self.assertEqual(
            authorization.payload["target_embedding"]["connection"],
            metadata.payload["target_embedding"]["connection"],
        )
        self.assertNotIn("action_id", _keys(authorization.payload))
        self.assertEqual(
            authorization.digest,
            memory_revectorize_job_authorization_digest(authorization),
        )
        self.assertIs(
            revalidate_memory_revectorize_job_authorization(
                authorization,
                job_metadata=metadata,
                binding=binding,
                authority_scope=scope,
            ),
            authorization,
        )

    def test_all_durable_payloads_exclude_forbidden_values_and_keys(self) -> None:
        binding = _binding()
        scope = _scope(binding)
        metadata = _metadata(binding, scope)
        authorization = _authorization(binding, scope, metadata)
        forbidden_keys = {
            "action_id",
            "bearer",
            "bearer_token",
            "content",
            "generation_pin",
            "idempotency_key",
            "opaque_pin",
            "operation_nonce",
        }
        for payload in (
            binding.payload,
            scope.payload,
            metadata.payload,
            authorization.payload,
        ):
            self.assertTrue(forbidden_keys.isdisjoint(_keys(payload)))

    def test_binding_rejects_nonlocal_target_provider_and_egress(self) -> None:
        for replacement in (
            {"provider_class": PROVIDER_CLASS_CLOUD_API},
            {"data_egress_class": DATA_EGRESS_CLASS_EXTERNAL_PROVIDER},
            {"connection_type_id": None},
        ):
            target_binding = _target_binding_payload()
            target_binding["provider"].update(replacement)
            with (
                self.subTest(replacement=replacement),
                self.assertRaises(MemoryRevectorizationValidationError),
            ):
                _binding(target_binding_payload=target_binding)

        cloud_scope = _target_scope(
            provider_class=PROVIDER_CLASS_CLOUD_API,
            data_egress_class=DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
            connection_type_id="openai.cloud.api",
        )
        with self.assertRaises(MemoryRevectorizationValidationError):
            _binding(target_scope=cloud_scope)

    def test_binding_rejects_model_binding_scope_or_memory_caller_mismatch(self) -> None:
        target_binding = _target_binding_payload(caller_plugin_id="other.memory.plugin")
        with self.assertRaises(MemoryRevectorizationValidationError):
            _binding(target_binding_payload=target_binding)

        target_binding = _target_binding_payload(caller_manifest_digest="sha256:" + ("a" * 64))
        with self.assertRaises(MemoryRevectorizationValidationError):
            _binding(target_binding_payload=target_binding)

        for target_scope in (
            _target_scope(provider_id="fixture.other.embedding"),
            _target_scope(model_id="qwen3-embedding:4b"),
            _target_scope(vector_space_digest="sha256:" + ("a" * 64)),
            _target_scope(connection_type_id="another.local.runtime"),
        ):
            with (
                self.subTest(scope=target_scope.payload),
                self.assertRaises(MemoryRevectorizationValidationError),
            ):
                _binding(target_scope=target_scope)

        mismatched_connection = _mutable(_binding().payload)
        mismatched_connection["target_embedding"]["connection"]["connection_type_id"] = (
            "another.local.runtime"
        )
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeBinding.from_payload(mismatched_connection)

    def test_connection_contract_digest_is_closed_validated_and_identity_significant(self) -> None:
        first_binding = _binding()
        first_scope = _scope(first_binding)
        first_metadata = _metadata(first_binding, first_scope)
        first_authorization = _authorization(first_binding, first_scope, first_metadata)

        second_binding = _binding(target_connection_type_digest="sha256:" + ("a" * 64))
        second_scope = _scope(second_binding)
        second_metadata = _metadata(second_binding, second_scope)
        second_authorization = _authorization(
            second_binding,
            second_scope,
            second_metadata,
        )
        self.assertNotEqual(first_binding.digest, second_binding.digest)
        self.assertNotEqual(first_scope.digest, second_scope.digest)
        self.assertNotEqual(first_metadata.digest, second_metadata.digest)
        self.assertNotEqual(first_authorization.digest, second_authorization.digest)
        self.assertEqual(
            second_authorization.payload["target_embedding"]["connection"],
            {
                "connection_type_id": "ollama.local.runtime",
                "connection_type_digest": "sha256:" + ("a" * 64),
            },
        )

        for digest in (
            "sha256:" + ("A" * 64),
            "sha256:short",
            _StringSubclass(_CONNECTION_TYPE_DIGEST),
        ):
            with (
                self.subTest(digest=digest),
                self.assertRaises(MemoryRevectorizationValidationError),
            ):
                _binding(target_connection_type_digest=digest)

        open_connection = _mutable(first_binding.payload)
        open_connection["target_embedding"]["connection"]["route"] = "forbidden"
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeBinding.from_payload(open_connection)

    def test_binding_rejects_wrong_model_contract_risk_and_closed_shape(self) -> None:
        wrong_risk = _target_binding_payload(risk_class="medium")
        with self.assertRaises(MemoryRevectorizationValidationError):
            _binding(target_binding_payload=wrong_risk)

        wrong_contract = _target_binding_payload()
        wrong_contract["contract"]["contract_digest"] = "sha256:" + ("a" * 64)
        with self.assertRaises(MemoryRevectorizationValidationError):
            _binding(target_binding_payload=wrong_contract)

        extra_field = _target_binding_payload()
        extra_field["provider"]["route"] = "forbidden"
        with self.assertRaises(MemoryRevectorizationValidationError):
            _binding(target_binding_payload=extra_field)

    def test_all_payload_validators_reject_extra_fields_and_exact_leaf_subclasses(self) -> None:
        binding = _binding()
        scope = _scope(binding)
        metadata = _metadata(binding, scope)
        authorization = _authorization(binding, scope, metadata)
        validator_payloads = (
            (validate_memory_revectorize_binding_payload, binding.payload),
            (validate_memory_revectorize_authority_scope_payload, scope.payload),
            (validate_memory_revectorize_job_metadata_payload, metadata.payload),
            (validate_memory_revectorize_job_authorization_payload, authorization.payload),
        )
        for validator, payload in validator_payloads:
            extra = _mutable(payload)
            extra["opaque_pin"] = "forbidden"
            with (
                self.subTest(validator=validator.__name__, case="extra"),
                self.assertRaises(MemoryRevectorizationValidationError),
            ):
                validator(extra)

            subclassed = _mutable(payload)
            subclassed["schema_id"] = _StringSubclass(str(subclassed.get("schema_id", "x")))
            if "schema_id" not in payload:
                subclassed["provider"]["provider_id"] = _StringSubclass(
                    subclassed["provider"]["provider_id"]
                )
                subclassed.pop("schema_id")
            with (
                self.subTest(validator=validator.__name__, case="subclass"),
                self.assertRaises(MemoryRevectorizationValidationError),
            ):
                validator(subclassed)

    def test_schema_boolean_uppercase_digest_and_persistence_claims_fail_closed(self) -> None:
        binding_payload = _mutable(_binding().payload)
        binding_payload["schema_version"] = True
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeBinding.from_payload(binding_payload)

        binding_payload = _mutable(_binding().payload)
        binding_payload["source"]["vector_space_digest"] = "sha256:" + ("A" * 64)
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeBinding.from_payload(binding_payload)

        metadata_payload = _mutable(_metadata().payload)
        metadata_payload["payload_persisted"] = True
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeJobMetadata.from_payload(metadata_payload)

        metadata_payload = _mutable(_metadata().payload)
        metadata_payload["response_data_persisted"] = 0
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeJobMetadata.from_payload(metadata_payload)

    def test_settings_revision_is_exact_bounded_and_digest_significant(self) -> None:
        first = _binding(desired_settings_revision="settings-revision-7")
        second = _binding(desired_settings_revision="settings-revision-8")
        self.assertNotEqual(first.digest, second.digest)
        for revision in (
            " settings-revision-7",
            "settings-revision-7 ",
            "",
            "x" * 256,
            _StringSubclass("settings-revision-7"),
        ):
            with (
                self.subTest(revision=revision),
                self.assertRaises(MemoryRevectorizationValidationError),
            ):
                _binding(desired_settings_revision=revision)

    def test_revalidation_detects_validly_shaped_substitution(self) -> None:
        binding = _binding()
        scope = _scope(binding)
        metadata = _metadata(binding, scope)
        authorization = _authorization(binding, scope, metadata)

        changed_scope_payload = _mutable(scope.payload)
        changed_scope_payload["binding_digest"] = "sha256:" + ("a" * 64)
        changed_scope = MemoryRevectorizeAuthorityScope.from_payload(changed_scope_payload)
        with self.assertRaises(MemoryRevectorizationValidationError):
            revalidate_memory_revectorize_authority_scope(changed_scope, binding=binding)

        changed_metadata_payload = _mutable(metadata.payload)
        changed_metadata_payload["provider"]["runtime_artifact_revision"] = "sha256:" + ("b" * 64)
        changed_metadata = MemoryRevectorizeJobMetadata.from_payload(changed_metadata_payload)
        with self.assertRaises(MemoryRevectorizationValidationError):
            revalidate_memory_revectorize_job_metadata(
                changed_metadata,
                binding=binding,
                authority_scope=scope,
            )

        changed_authorization_payload = _mutable(authorization.payload)
        changed_authorization_payload["job_metadata_digest"] = "sha256:" + ("c" * 64)
        changed_authorization = MemoryRevectorizeJobAuthorization.from_payload(
            changed_authorization_payload
        )
        with self.assertRaises(MemoryRevectorizationValidationError):
            revalidate_memory_revectorize_job_authorization(
                changed_authorization,
                job_metadata=metadata,
                binding=binding,
                authority_scope=scope,
            )

    def test_job_authorization_rejects_a_second_identity_and_noncanonical_job_id(self) -> None:
        authorization_payload = _mutable(_authorization().payload)
        authorization_payload["action_id"] = _JOB_ID
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeJobAuthorization.from_payload(authorization_payload)

        for job_id in ("job-1", _JOB_ID.upper(), _StringSubclass(_JOB_ID)):
            authorization_payload = _mutable(_authorization().payload)
            authorization_payload["job_id"] = job_id
            with (
                self.subTest(job_id=job_id),
                self.assertRaises(MemoryRevectorizationValidationError),
            ):
                MemoryRevectorizeJobAuthorization.from_payload(authorization_payload)

    def test_job_authorization_lifecycle_has_cancel_cutover_winner_fence(self) -> None:
        state = MemoryRevectorizeJobAuthorizationState
        valid_transitions = {
            (state.ACTIVE, state.CANCEL_REQUESTED),
            (state.ACTIVE, state.CUTOVER_RESERVED),
            (state.ACTIVE, state.INVALIDATED),
            (state.CANCEL_REQUESTED, state.INVALIDATED),
            (state.CUTOVER_RESERVED, state.INVALIDATED),
        }
        all_states = tuple(state)
        for current in all_states:
            for next_state in all_states:
                if (current, next_state) in valid_transitions:
                    validate_memory_revectorize_job_authorization_transition(current, next_state)
                else:
                    with (
                        self.subTest(current=current, next_state=next_state),
                        self.assertRaises(MemoryRevectorizationValidationError),
                    ):
                        validate_memory_revectorize_job_authorization_transition(
                            current,
                            next_state,
                        )

        self.assertIs(
            validate_memory_revectorize_job_authorization_state("cutover_reserved"),
            state.CUTOVER_RESERVED,
        )
        self.assertTrue(is_live_memory_revectorize_job_authorization_state(state.ACTIVE))
        self.assertTrue(is_live_memory_revectorize_job_authorization_state(state.CANCEL_REQUESTED))
        self.assertTrue(is_live_memory_revectorize_job_authorization_state(state.CUTOVER_RESERVED))
        self.assertFalse(is_live_memory_revectorize_job_authorization_state(state.INVALIDATED))
        with self.assertRaises(MemoryRevectorizationValidationError):
            validate_memory_revectorize_job_authorization_state(_StringSubclass("active"))


if __name__ == "__main__":
    unittest.main()
