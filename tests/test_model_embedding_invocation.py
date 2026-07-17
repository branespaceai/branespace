from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.model_embedding import commands as model_embedding_commands
from branespace.app.services.model_embedding import (
    grant_model_embedding_authority,
    invoke_model_embedding,
    invoke_model_embedding_with_trace,
    revoke_model_embedding_authority,
)
from branespace.app.services.model_embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.json_values import to_json_compatible
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
)
from branespace.kernel.domain.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.model_embedding_invocations import (
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.model_embedding_provider_fixture import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_DOCUMENT_PREPROCESSING_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_NORMALIZATION,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    FIXTURE_QUERY_PREPROCESSING_ID,
    FIXTURE_REVISION_ID,
    FIXTURE_REVISION_KIND,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
    build_model_embedding_fixture,
    model_embedding_request,
)

MODEL_EMBEDDING_EVENT_SOURCE = "kernel.model.embedding"
MODEL_EMBEDDING_STARTED_EVENT_TYPE = "kernel.model.embedding.started"
MODEL_EMBEDDING_COMPLETED_EVENT_TYPE = "kernel.model.embedding.completed"
MODEL_EMBEDDING_FAILED_EVENT_TYPE = "kernel.model.embedding.failed"
MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE = "kernel.model.embedding.response_invalid"
MODEL_EMBEDDING_EVENT_TYPES = frozenset(
    (
        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    )
)


class ModelEmbeddingInvocationTests(unittest.TestCase):
    def test_typed_non_cli_origin_denies_before_runtime_or_payload_work(self) -> None:
        with patch.object(
            model_embedding_commands,
            "inspect_capability_admission",
        ) as inspect_admission:
            result = invoke_model_embedding(
                home=Path("/must/not/be-resolved"),
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                payload=object(),
                provider_id=FIXTURE_PROVIDER_ID,
                plugin_source_roots=(Path("/must/not/be-read"),),
                vault=FailOnAccessVault(),
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertIsNone(result.app_home)
        inspect_admission.assert_not_called()

    def test_deterministic_staged_provider_passes_the_full_typed_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))

            granted = grant_embedding_authority(fixture)
            self.assertEqual(fixture.provider_call_count, 0)
            traced = invoke_embedding(
                fixture,
                model_embedding_request(
                    "alpha",
                    "longer input",
                    purpose="retrieval_query",
                ),
            )

            self.assertEqual(granted.capability_name, MODEL_EMBED_CAPABILITY_NAME)
            self.assertEqual(granted.provider_id, FIXTURE_PROVIDER_ID)
            self.assertEqual(granted.provider_plugin_id, FIXTURE_PROVIDER_PLUGIN_ID)
            self.assertEqual(granted.provider_class, "deterministic_test")
            self.assertEqual(granted.model_id, FIXTURE_MODEL_ID)
            self.assertEqual(granted.data_egress_class, "none")
            self.assertIsNone(granted.connection_type_id)
            self.assertEqual(
                granted.authority_scope_schema_id,
                "model.embed.authority_scope.v1",
            )
            self.assertEqual(
                granted.vector_space_schema_id,
                MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            )
            self.assertTrue(granted.vector_space_digest.startswith("sha256:"))
            self.assertEqual(fixture.provider_call_count, 1)

            invocation = traced.invocation_result
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertIsNotNone(invocation.response_envelope)
            assert invocation.response_envelope is not None
            response = ModelEmbeddingResponse.from_payload(invocation.response_envelope.data)
            self.assertEqual(
                response.float_vectors,
                (
                    (1.0, 5.0, 1.0, 1.0),
                    (2.0, 12.0, 1.0, 1.0),
                ),
            )
            vector_space = response.payload["vector_space"]
            self.assertEqual(vector_space["provider_id"], FIXTURE_PROVIDER_ID)
            self.assertEqual(
                vector_space["provider_plugin_id"],
                FIXTURE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(vector_space["model_id"], FIXTURE_MODEL_ID)
            self.assertEqual(vector_space["revision_kind"], FIXTURE_REVISION_KIND)
            self.assertEqual(vector_space["revision_id"], FIXTURE_REVISION_ID)
            self.assertEqual(
                vector_space["query_preprocessing_id"],
                FIXTURE_QUERY_PREPROCESSING_ID,
            )
            self.assertEqual(
                vector_space["document_preprocessing_id"],
                FIXTURE_DOCUMENT_PREPROCESSING_ID,
            )
            self.assertEqual(vector_space["normalization"], FIXTURE_NORMALIZATION)
            self.assertEqual(
                vector_space["provider_artifact_digest"],
                runtime_artifact_revision(fixture),
            )
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                ),
            )

    def test_model_inference_scope_cannot_authorize_embedding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_inference_authority_for_embedding_identity(fixture)

            traced = invoke_embedding(
                fixture,
                model_embedding_request("must remain undisclosed"),
            )

            self.assertEqual(
                traced.invocation_result.invocation_state,
                "admission_denied",
            )
            self.assertIsNone(traced.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(embedding_event_types(fixture), ())

    def test_missing_exact_scope_denies_before_payload_or_provider_disclosure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            payload = {
                "model": {"requested_model_id": FIXTURE_MODEL_ID},
                "input": object(),
                "private": "must-not-be-read",
            }
            with (
                patch.object(ModelEmbeddingRequest, "from_payload") as validate_request,
                patch.object(
                    model_embedding_commands,
                    "record_model_embedding_started_event",
                ) as record_started,
            ):
                result = invoke_model_embedding(
                    home=fixture.app_home,
                    caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=payload,
                    provider_id=FIXTURE_PROVIDER_ID,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    vault=FailOnAccessVault(),
                )

            self.assertEqual(result.invocation_state, "admission_denied")
            self.assertIsNone(result.response_envelope)
            validate_request.assert_not_called()
            record_started.assert_not_called()
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(embedding_event_types(fixture), ())

    def test_multiple_nearby_scoped_grants_cannot_authorize_exact_embedding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            runtime = load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
            )
            binding = resolve_model_embedding_operation_binding(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
            )
            scope_parts = {
                "provider_id": binding.provider_id,
                "provider_plugin_id": binding.provider_plugin_id,
                "provider_class": binding.provider_class,
                "model_id": binding.model_id,
                "vector_space_digest": binding.vector_space_digest,
                "data_egress_class": binding.data_egress_class,
                "connection_type_id": binding.connection_type_id,
            }
            exact_scope = ModelEmbeddingAuthorityScope.from_parts(**scope_parts)
            nearby_grants = (
                (
                    "ai.branespace.fixture.other_caller",
                    exact_scope,
                    exact_scope.schema_id,
                    RiskClass.HIGH,
                ),
                (
                    FIXTURE_CALLER_PLUGIN_ID,
                    exact_scope,
                    "model.embed.authority_scope.nearby.v1",
                    RiskClass.HIGH,
                ),
                (
                    FIXTURE_CALLER_PLUGIN_ID,
                    exact_scope,
                    exact_scope.schema_id,
                    RiskClass.LOW,
                ),
                *(
                    (
                        FIXTURE_CALLER_PLUGIN_ID,
                        ModelEmbeddingAuthorityScope.from_parts(**(scope_parts | mutation)),
                        exact_scope.schema_id,
                        RiskClass.HIGH,
                    )
                    for mutation in (
                        {"provider_id": "ai.branespace.fixture.other_provider"},
                        {"model_id": "deterministic.embed.other.v1"},
                        {"vector_space_digest": f"sha256:{'9' * 64}"},
                        {"data_egress_class": "local_process"},
                        {"connection_type_id": "ai.branespace.fixture.other_connection"},
                    )
                ),
            )
            for caller_plugin_id, scope, schema_id, risk_class in nearby_grants:
                grant_raw_embedding_scope(
                    fixture,
                    caller_plugin_id=caller_plugin_id,
                    scope=scope,
                    schema_id=schema_id,
                    risk_class=risk_class,
                )

            traced = invoke_embedding(
                fixture,
                model_embedding_request("exact-scope-required"),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(embedding_event_types(fixture), ())

    def test_revocation_after_started_fact_prevents_provider_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            original_record = model_embedding_commands.record_model_embedding_started_event
            revoked = False

            def record_then_revoke(*args, **kwargs):
                nonlocal revoked
                result = original_record(*args, **kwargs)
                if not revoked:
                    revoked = True
                    revoke_embedding_authority(fixture)
                return result

            with patch.object(
                model_embedding_commands,
                "record_model_embedding_started_event",
                side_effect=record_then_revoke,
            ):
                traced = invoke_embedding(
                    fixture,
                    model_embedding_request("late-revocation sentinel"),
                )

            self.assertNotEqual(traced.invocation_result.invocation_state, "succeeded")
            self.assertIsNone(traced.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )

    def test_runtime_uncertainty_after_started_fact_prevents_provider_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            runtime = load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
            )

            with patch.object(
                model_embedding_commands,
                "load_plugin_runtime_providers",
                return_value=replace(runtime, source_error_count=1),
            ):
                traced = invoke_embedding(
                    fixture,
                    model_embedding_request("late-runtime-uncertainty"),
                )

            self.assertEqual(traced.invocation_result.invocation_state, "unavailable")
            self.assertEqual(
                traced.invocation_result.invocation_reason,
                MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
            )
            self.assertIsNone(traced.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )
            embedding_events = tuple(
                event
                for event in all_events(fixture)
                if event.source == MODEL_EMBEDDING_EVENT_SOURCE
            )
            self.assertEqual(
                embedding_events[-1].payload["terminal_reason"],
                MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
            )

    def test_wrong_fingerprint_and_malformed_vector_are_response_invalid(self) -> None:
        for behavior in ("wrong_fingerprint", "malformed_response"):
            with self.subTest(behavior=behavior), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_model_embedding_fixture(Path(tmpdir), behavior=behavior)
                grant_embedding_authority(fixture)

                traced = invoke_embedding(
                    fixture,
                    model_embedding_request("invalid-provider-result"),
                )

                invocation = traced.invocation_result
                self.assertEqual(traced.trace_state, "recorded")
                self.assertEqual(invocation.invocation_state, "response_invalid")
                self.assertIsNone(invocation.response_envelope)
                self.assertEqual(fixture.provider_call_count, 1)
                self.assertEqual(
                    embedding_event_types(fixture),
                    (
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
                    ),
                )

    def test_raising_provider_is_an_unknown_attempt_with_no_vectors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir), behavior="raises")
            grant_embedding_authority(fixture)

            traced = invoke_embedding(
                fixture,
                model_embedding_request("provider-exception-input"),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "provider_failed")
            self.assertEqual(
                invocation.invocation_reason,
                MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(invocation.response_envelope)
            self.assertEqual(fixture.provider_call_count, 1)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )

    def test_core_persistence_contains_no_input_vector_or_private_revision(self) -> None:
        prompt_marker = "PRIVATE_EMBEDDING_INPUT_c10c24aa-c99d-4d5a-a990-85457dc028fa"
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)

            traced = invoke_embedding(
                fixture,
                model_embedding_request(prompt_marker, purpose="retrieval_document"),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "succeeded")
            assert invocation.response_envelope is not None
            response = ModelEmbeddingResponse.from_payload(invocation.response_envelope.data)
            vector_strings = tuple(vector["data"] for vector in response.payload["vectors"])
            events = all_events(fixture)
            serialized_payloads = json.dumps(
                to_json_compatible([event.payload for event in events]),
                sort_keys=True,
                separators=(",", ":"),
            )
            database_bytes = database_path(fixture.app_home).read_bytes()

            for forbidden_value in (
                prompt_marker,
                "retrieval_document",
                FIXTURE_REVISION_ID,
                *vector_strings,
            ):
                self.assertNotIn(forbidden_value, serialized_payloads)
                self.assertNotIn(forbidden_value.encode("utf-8"), database_bytes)
            for event in events:
                if event.event_type in MODEL_EMBEDDING_EVENT_TYPES or event.event_type == (
                    "kernel.capability.invocation.traced"
                ):
                    self.assertFalse(event.payload["payload_persisted"])
                    self.assertFalse(event.payload["response_data_persisted"])
                    self.assertFalse(
                        forbidden_payload_key_present(
                            event.payload,
                            forbidden=frozenset(
                                (
                                    "input",
                                    "text",
                                    "vectors",
                                    "vector",
                                    "purpose",
                                    "provider_body",
                                    "headers",
                                    "secret",
                                    "content_hash",
                                )
                            ),
                        )
                    )


def grant_embedding_authority(fixture: ModelEmbeddingProviderFixture):
    return grant_model_embedding_authority(
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.plugin_source_root,),
        actor_id="test-user",
    )


def revoke_embedding_authority(fixture: ModelEmbeddingProviderFixture):
    return revoke_model_embedding_authority(
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.plugin_source_root,),
        actor_id="test-user",
    )


def invoke_embedding(fixture: ModelEmbeddingProviderFixture, payload):
    return invoke_model_embedding_with_trace(
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=payload,
        provider_id=FIXTURE_PROVIDER_ID,
        plugin_source_roots=(fixture.plugin_source_root,),
    )


def grant_inference_authority_for_embedding_identity(
    fixture: ModelEmbeddingProviderFixture,
) -> None:
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=FIXTURE_PROVIDER_ID,
        provider_plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
        provider_class="deterministic_test",
        model_id=FIXTURE_MODEL_ID,
        data_egress_class="none",
        connection_type_id=None,
    )
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


def grant_raw_embedding_scope(
    fixture: ModelEmbeddingProviderFixture,
    *,
    caller_plugin_id: str,
    scope: ModelEmbeddingAuthorityScope,
    schema_id: str,
    risk_class: RiskClass,
) -> None:
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=risk_class,
            authority_scope_schema_id=schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


class FailOnAccessVault:
    def has_secret(self, secret_ref):
        raise AssertionError(f"secret access must not occur: {secret_ref}")

    def read_secret(self, secret_ref):
        raise AssertionError(f"secret access must not occur: {secret_ref}")


def runtime_artifact_revision(fixture: ModelEmbeddingProviderFixture) -> str:
    runtime = load_plugin_runtime_providers(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
    )
    identity = next(
        item
        for item in runtime.activated_manifest_digests
        if item.plugin_id == FIXTURE_PROVIDER_PLUGIN_ID
    )
    assert identity.runtime_artifact_revision is not None
    sidecar = next(
        item
        for item in runtime.provider_contract_sidecars
        if item.provider_id == FIXTURE_PROVIDER_ID
    )
    assert sidecar.steward_plugin_id == MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID
    assert sidecar.contract_id == MODEL_EMBED_CONTRACT_ID
    assert sidecar.contract_digest == MODEL_EMBED_CONTRACT_DIGEST
    assert sidecar.runtime_artifact_revision == identity.runtime_artifact_revision
    return identity.runtime_artifact_revision


def all_events(fixture: ModelEmbeddingProviderFixture):
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def embedding_event_types(fixture: ModelEmbeddingProviderFixture) -> tuple[str, ...]:
    return tuple(
        event.event_type
        for event in all_events(fixture)
        if event.source == MODEL_EMBEDDING_EVENT_SOURCE
    )


def forbidden_payload_key_present(value, *, forbidden: frozenset[str]) -> bool:
    if isinstance(value, dict):
        return any(
            key in forbidden or forbidden_payload_key_present(item, forbidden=forbidden)
            for key, item in value.items()
        )
    if isinstance(value, list | tuple):
        return any(forbidden_payload_key_present(item, forbidden=forbidden) for item in value)
    return False


if __name__ == "__main__":
    unittest.main()
