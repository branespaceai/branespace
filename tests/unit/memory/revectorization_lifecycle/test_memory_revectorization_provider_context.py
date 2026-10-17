from __future__ import annotations

import base64
import struct
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseContext,
)
from branespace.app.services.memory.revectorizations.provider import context as provider_context
from branespace.app.services.memory.revectorizations.provider.context import (
    _MemoryRevectorizationActiveGenerationRole,
    _MemoryRevectorizationContextCheckpoint,
    _MemoryRevectorizationContextOutcomeUnknown,
    _MemoryRevectorizationContextUnavailable,
    _MemoryRevectorizationKnownPrivateOutcome,
    _MemoryRevectorizationPrivateOutcomeProof,
    _MemoryRevectorizationProviderContextController,
    _MemoryRevectorizationProviderContextPhase,
    _MemoryRevectorizationTargetVectorSpace,
    _MemoryRevectorizationVectorSpaceIdentity,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
)
from branespace.app.services.models.embedding.bound_invocations import (
    _BOUND_EMBEDDING_AUTHORITY_DENIED_REASON,
    _BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
    _BOUND_EMBEDDING_SUCCEEDED_REASON,
    _BoundModelEmbeddingInvocationResult,
    _PresealedModelEmbeddingChild,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)

JOB_ID = "33468a60-f464-4c56-8e98-fbf790b2d22d"
AUTHORIZATION_DIGEST = "sha256:" + "a" * 64
BINDING_DIGEST = "sha256:" + "b" * 64
SOURCE_VECTOR_DIGEST = "sha256:" + "c" * 64
TARGET_PROVIDER_ID = "fixture.ollama.embedding"
TARGET_PROVIDER_PLUGIN_ID = "ai.branespace.provider.ollama"
TARGET_MODEL_ID = "qwen3-embedding:0.6b"
MEMORY_SCOPE_ID = "agent.memory.scope.personal.v1"
SETTINGS_REVISION = "settings-revision-7"
GENERATION_PIN = "private-generation-pin"


def _digest(character: str) -> str:
    return "sha256:" + character * 64


def _target_vector_space() -> ModelEmbeddingVectorSpace:
    return ModelEmbeddingVectorSpace.from_parts(
        provider_id=TARGET_PROVIDER_ID,
        provider_plugin_id=TARGET_PROVIDER_PLUGIN_ID,
        provider_artifact_digest=_digest("d"),
        model_id=TARGET_MODEL_ID,
        revision_kind="immutable",
        revision_id="sha256:" + "e" * 64,
        dimensions=2,
        query_preprocessing_id="fixture.query.v1",
        document_preprocessing_id="fixture.document.v1",
        normalization="unit_l2",
    )


def _embedding_child() -> _PresealedModelEmbeddingChild:
    vector_space = _target_vector_space()
    binding = ModelEmbeddingOperationBindingContext(
        caller_plugin_id="ai.branespace.memory.fixture",
        caller_activated_manifest_digest=_digest("1"),
        provider_id=TARGET_PROVIDER_ID,
        provider_plugin_id=TARGET_PROVIDER_PLUGIN_ID,
        provider_activated_manifest_digest=_digest("2"),
        provider_runtime_artifact_revision=_digest("d"),
        provider_class=PROVIDER_CLASS_LOCAL_RUNTIME,
        data_egress_class=DATA_EGRESS_CLASS_LOCAL_PROCESS,
        connection_type_id="ollama.local.runtime",
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS.value,
        contract_steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
        model_id=TARGET_MODEL_ID,
        vector_space=vector_space,
    )
    authority_scope = ModelEmbeddingAuthorityScope.from_parts(
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        provider_class=binding.provider_class,
        model_id=binding.model_id,
        vector_space_digest=binding.vector_space_digest,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
    )
    return _PresealedModelEmbeddingChild(
        binding=binding,
        authority_scope=authority_scope,
        purpose=MODEL_EMBED_DOCUMENT_PURPOSE,
    )


def _source_identity() -> _MemoryRevectorizationVectorSpaceIdentity:
    return _MemoryRevectorizationVectorSpaceIdentity(
        provider_id="fixture.previous.embedding",
        model_id="nomic-embed-text-v2-moe:latest",
        schema_id=MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
        digest=SOURCE_VECTOR_DIGEST,
    )


def _target_identity() -> _MemoryRevectorizationTargetVectorSpace:
    vector_space = _target_vector_space()
    return _MemoryRevectorizationTargetVectorSpace.from_vector_space(
        provider_id=TARGET_PROVIDER_ID,
        vector_space=vector_space,
    )


def _encoded_vector(*values: float) -> str:
    return base64.b64encode(struct.pack(f"<{len(values)}f", *values)).decode("ascii")


def _embedding_response(count: int) -> ModelEmbeddingResponse:
    vector_space = _target_vector_space()
    return ModelEmbeddingResponse.from_payload(
        {
            "schema_version": 1,
            "vectors": [{"data": _encoded_vector(float(index + 1), 1.0)} for index in range(count)],
            "vector_space": dict(vector_space.payload),
        }
    )


def _successful_embedding_result(count: int) -> _BoundModelEmbeddingInvocationResult:
    return _BoundModelEmbeddingInvocationResult(
        invocation_state="succeeded",
        invocation_reason=_BOUND_EMBEDDING_SUCCEEDED_REASON,
        response=_embedding_response(count),
    )


def _denied_embedding_result() -> _BoundModelEmbeddingInvocationResult:
    return _BoundModelEmbeddingInvocationResult(
        invocation_state="authority_denied",
        invocation_reason=_BOUND_EMBEDDING_AUTHORITY_DENIED_REASON,
        response=None,
    )


def _unknown_embedding_result() -> _BoundModelEmbeddingInvocationResult:
    return _BoundModelEmbeddingInvocationResult(
        invocation_state="outcome_unknown",
        invocation_reason=_BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
        response=None,
    )


class _Harness:
    def __init__(
        self,
        *,
        phase: _MemoryRevectorizationProviderContextPhase = (
            _MemoryRevectorizationProviderContextPhase.BUILD
        ),
        authorization_state: MemoryRevectorizeJobAuthorizationState | None = None,
        prepare_generation=None,
        build_index=None,
    ) -> None:
        self.phase = phase
        self.authorization_state = (
            authorization_state
            or {
                _MemoryRevectorizationProviderContextPhase.BUILD: (
                    MemoryRevectorizeJobAuthorizationState.ACTIVE
                ),
                _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION: (
                    MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED
                ),
                _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION: (
                    MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
                ),
                _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION: (
                    MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
                ),
            }[phase]
        )
        self.role = (
            _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE
            if phase is _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION
            else _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
        )
        self.events: list[str] = []
        self.transaction_calls = 0
        self.database_mode = "normal"
        self.pin = _VolatileMemoryActiveGenerationPin(GENERATION_PIN)
        self.database = MemoryProviderDatabaseContext(self._invoke_transaction)
        # Inert identity only: this unit harness mocks every embedding dispatch.
        self.mounted_runtime = object.__new__(MountedPluginRuntime)
        self.controller = _MemoryRevectorizationProviderContextController(
            app_home=Path("/tmp/branespace-provider-context-test"),
            plugin_source_roots=(),
            job_id=JOB_ID,
            job_authorization_digest=AUTHORIZATION_DIGEST,
            acquisition_generation=7,
            phase=phase,
            memory_scope_id=MEMORY_SCOPE_ID,
            operation_binding_digest=BINDING_DIGEST,
            desired_embedding_settings_revision=SETTINGS_REVISION,
            source_vector_space=_source_identity(),
            target_vector_space=_target_identity(),
            active_generation_role=self.role,
            active_generation_pin=self.pin,
            provider_database=self.database,
            mounted_runtime=self.mounted_runtime,
            document_embedding_child=(
                _embedding_child()
                if phase is _MemoryRevectorizationProviderContextPhase.BUILD
                else None
            ),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            host_checkpoint=self._checkpoint,
            host_prepare_generation=prepare_generation,
            host_build_index=(
                (lambda: None)
                if prepare_generation is not None and build_index is None
                else build_index
            ),
            host_reserve_cutover=(
                self._reserve_cutover
                if phase
                in (
                    _MemoryRevectorizationProviderContextPhase.BUILD,
                    _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION,
                )
                else None
            ),
        )
        self.context = self.controller.claim_provider_context()

    def _checkpoint(self) -> _MemoryRevectorizationContextCheckpoint:
        self.events.append(f"checkpoint:{self.authorization_state.value}")
        return _MemoryRevectorizationContextCheckpoint(
            job_id=JOB_ID,
            job_authorization_digest=AUTHORIZATION_DIGEST,
            acquisition_generation=7,
            memory_scope_id=MEMORY_SCOPE_ID,
            operation_binding_digest=BINDING_DIGEST,
            desired_embedding_settings_revision=SETTINGS_REVISION,
            target_vector_space_digest=_target_vector_space().digest,
            authorization_state=self.authorization_state,
        )

    def _reserve_cutover(self) -> _MemoryRevectorizationContextCheckpoint:
        self.events.append("reserve_cutover")
        if self.authorization_state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
            self.authorization_state = MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
        return self._checkpoint()

    def _invoke_transaction(self, work):
        self.transaction_calls += 1
        self.events.append("database")
        if self.database_mode == "skip_callback":
            return None
        result = work(object())
        if self.database_mode == "invoke_twice":
            return work(object())
        if self.database_mode == "commit_unknown":
            raise TransactionCommitOutcomeUnknownError("injected unknown commit")
        if self.database_mode == "generic_after_callback":
            raise RuntimeError("injected database failure")
        return result

    def confirm_active(self) -> None:
        identity = (
            self.context.target_vector_space
            if self.role is _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE
            else self.context.source_vector_space
        )
        self.context.active_generation.confirm_current(
            generation_pin=GENERATION_PIN,
            embedding_provider_id=identity.provider_id,
            embedding_model_id=identity.model_id,
            vector_space_schema_id=identity.schema_id,
            vector_space_digest=identity.digest,
        )

    def confirmation_work(self, _database):
        self.events.append("work")
        self.confirm_active()
        return "committed"


class MemoryRevectorizationProviderContextTests(unittest.TestCase):
    def test_facade_exposes_only_exact_frozen_operation_identity(self) -> None:
        harness = _Harness()
        context = harness.context

        self.assertEqual(context.job_id, JOB_ID)
        self.assertEqual(context.phase, "build")
        self.assertEqual(context.memory_scope_id, MEMORY_SCOPE_ID)
        self.assertEqual(context.operation_binding_digest, BINDING_DIGEST)
        self.assertEqual(
            context.desired_embedding_settings_revision,
            SETTINGS_REVISION,
        )
        self.assertEqual(context.active_generation.role, "source_active")
        self.assertEqual(context.source_vector_space.provider_id, "fixture.previous.embedding")
        self.assertEqual(context.target_vector_space.provider_id, TARGET_PROVIDER_ID)
        self.assertEqual(
            context.target_vector_space.payload,
            _target_vector_space().payload,
        )
        with self.assertRaises(TypeError):
            context.target_vector_space.payload["model_id"] = "substituted"
        with self.assertRaisesRegex(
            _MemoryRevectorizationContextUnavailable,
            "^Memory revectorization provider context unavailable\\.$",
        ):
            harness.controller.claim_provider_context()

        rendered = repr(context) + repr(context.source_vector_space)
        self.assertNotIn(JOB_ID, rendered)
        self.assertNotIn(SOURCE_VECTOR_DIGEST, rendered)
        harness.controller.freeze()

    def test_cloud_batch_keeps_exact_authority_and_normal_credential_resolution(self) -> None:
        child = _embedding_child()
        binding = replace(
            child.binding, provider_class="cloud_api", data_egress_class="external_provider"
        )
        authority = ModelEmbeddingAuthorityScope.from_parts(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_class=binding.provider_class,
            model_id=binding.model_id,
            vector_space_digest=binding.vector_space_digest,
            data_egress_class=binding.data_egress_class,
            connection_type_id=binding.connection_type_id,
        )
        cloud_child = replace(child, binding=binding, authority_scope=authority)
        with patch(__name__ + "._embedding_child", return_value=cloud_child):
            harness = _Harness()

        def invoke(**kwargs):
            self.assertIs(kwargs["child"], cloud_child)
            self.assertIsNone(kwargs["vault"])
            self.assertIsNone(kwargs["pre_provider_revalidation"]())
            return _successful_embedding_result(1)

        with patch.object(
            provider_context, "_invoke_presealed_model_embedding", side_effect=invoke
        ):
            harness.context.provider_database.with_transaction(harness.confirmation_work)
            result = harness.context.embed_documents(text_inputs=("public test memory",))
            harness.context.provider_database.with_transaction(harness.confirmation_work)
        self.assertEqual(result.float_vectors, ((1.0, 1.0),))
        self.assertIsNone(harness.controller.freeze().failure_state)

    def test_source_confirmation_must_commit_before_every_embedding_batch(self) -> None:
        harness = _Harness()
        observed_inputs: list[tuple[str, ...]] = []

        def invoke(**kwargs):
            self.assertIsNone(kwargs["pre_provider_revalidation"]())
            observed_inputs.append(kwargs["text_inputs"])
            return _successful_embedding_result(len(kwargs["text_inputs"]))

        with patch.object(
            provider_context,
            "_invoke_presealed_model_embedding",
            side_effect=invoke,
        ):
            self.assertEqual(
                harness.context.provider_database.with_transaction(harness.confirmation_work),
                "committed",
            )
            first = harness.context.embed_documents(text_inputs=("first",))
            self.assertEqual(first.float_vectors, ((1.0, 1.0),))

            harness.context.provider_database.with_transaction(harness.confirmation_work)
            second = harness.context.embed_documents(text_inputs=("second", "third"))
            self.assertEqual(len(second.float_vectors), 2)
            harness.context.provider_database.with_transaction(harness.confirmation_work)

        self.assertEqual(observed_inputs, [("first",), ("second", "third")])
        snapshot = harness.controller.freeze()
        self.assertIsNone(snapshot.failure_state)
        self.assertFalse(snapshot.outcome_unknown)

    def test_embedding_without_committed_confirmation_is_sticky_failure(self) -> None:
        harness = _Harness()
        with (
            patch.object(
                provider_context,
                "_invoke_presealed_model_embedding",
            ) as invoke,
            self.assertRaises(_MemoryRevectorizationContextUnavailable),
        ):
            harness.context.embed_documents(text_inputs=("must not leave",))

        invoke.assert_not_called()
        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            harness.context.checkpoint()
        self.assertEqual(harness.controller.freeze().failure_state, "provider_failed")

    def test_generation_confirmation_is_exact_and_private_transaction_only(self) -> None:
        outside = _Harness()
        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            outside.confirm_active()
        self.assertEqual(outside.controller.freeze().failure_state, "provider_failed")

        mismatch = _Harness()

        def wrong_pin(_database) -> None:
            identity = mismatch.context.source_vector_space
            mismatch.context.active_generation.confirm_current(
                generation_pin="nearby-pin",
                embedding_provider_id=identity.provider_id,
                embedding_model_id=identity.model_id,
                vector_space_schema_id=identity.schema_id,
                vector_space_digest=identity.digest,
            )

        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            mismatch.context.provider_database.with_transaction(wrong_pin)
        snapshot = mismatch.controller.freeze()
        self.assertEqual(snapshot.failure_state, "unavailable")
        self.assertFalse(snapshot.outcome_unknown)

    def test_embedding_immediate_checkpoint_allows_only_active_authorization(self) -> None:
        harness = _Harness()
        harness.context.provider_database.with_transaction(harness.confirmation_work)
        harness.authorization_state = MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
        provider_sink_calls = 0

        def invoke(**kwargs):
            nonlocal provider_sink_calls
            state = kwargs["pre_provider_revalidation"]()
            if state is None:
                provider_sink_calls += 1
                return _successful_embedding_result(len(kwargs["text_inputs"]))
            self.assertEqual(state, "authority_denied")
            return _denied_embedding_result()

        with (
            patch.object(
                provider_context,
                "_invoke_presealed_model_embedding",
                side_effect=invoke,
            ),
            self.assertRaises(_MemoryRevectorizationContextUnavailable),
        ):
            harness.context.embed_documents(text_inputs=("blocked",))

        self.assertEqual(provider_sink_calls, 0)
        self.assertEqual(harness.controller.freeze().failure_state, "unavailable")

    def test_embedding_outcome_unknown_is_preserved(self) -> None:
        harness = _Harness()
        harness.context.provider_database.with_transaction(harness.confirmation_work)

        def invoke(**kwargs):
            self.assertIsNone(kwargs["pre_provider_revalidation"]())
            return _unknown_embedding_result()

        with (
            patch.object(
                provider_context,
                "_invoke_presealed_model_embedding",
                side_effect=invoke,
            ),
            self.assertRaises(_MemoryRevectorizationContextOutcomeUnknown),
        ):
            harness.context.embed_documents(text_inputs=("uncertain",))

        snapshot = harness.controller.freeze()
        self.assertTrue(snapshot.outcome_unknown)
        self.assertIsNone(snapshot.known_private_outcome)

    def test_successful_embedding_requires_a_known_followup_private_commit(self) -> None:
        harness = _Harness()
        harness.context.provider_database.with_transaction(harness.confirmation_work)

        def invoke(**kwargs):
            self.assertIsNone(kwargs["pre_provider_revalidation"]())
            return _successful_embedding_result(len(kwargs["text_inputs"]))

        with patch.object(
            provider_context,
            "_invoke_presealed_model_embedding",
            side_effect=invoke,
        ):
            harness.context.embed_documents(text_inputs=("pending vector",))

        snapshot = harness.controller.freeze()
        self.assertEqual(snapshot.failure_state, "provider_failed")
        self.assertFalse(snapshot.outcome_unknown)
        self.assertIsNone(snapshot.known_private_outcome)

    def test_async_generator_and_nested_private_callbacks_are_rejected(self) -> None:
        async_harness = _Harness()

        async def asynchronous(_database):
            return None

        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            async_harness.context.provider_database.with_transaction(asynchronous)
        self.assertEqual(async_harness.transaction_calls, 0)

        generator_harness = _Harness()

        def streaming(_database):
            yield "escaped"

        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            generator_harness.context.provider_database.with_transaction(streaming)
        self.assertEqual(generator_harness.transaction_calls, 0)

        escaped_harness = _Harness()

        def escaped_generator(_database):
            return (value for value in ("escaped",))

        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            escaped_harness.context.provider_database.with_transaction(escaped_generator)
        self.assertEqual(escaped_harness.transaction_calls, 1)
        self.assertEqual(
            escaped_harness.controller.freeze().failure_state,
            "provider_failed",
        )

        nested_harness = _Harness()

        def nested(_database):
            return nested_harness.context.provider_database.with_transaction(
                nested_harness.confirmation_work
            )

        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            nested_harness.context.provider_database.with_transaction(nested)
        self.assertEqual(nested_harness.transaction_calls, 1)
        self.assertEqual(
            nested_harness.controller.freeze().failure_state,
            "provider_failed",
        )

    def test_transaction_callback_is_invoked_exactly_once(self) -> None:
        harness = _Harness()
        harness.database_mode = "invoke_twice"
        work_calls = 0

        def work(_database):
            nonlocal work_calls
            work_calls += 1
            harness.confirm_active()

        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            harness.context.provider_database.with_transaction(work)
        self.assertEqual(work_calls, 1)
        self.assertEqual(harness.transaction_calls, 1)
        self.assertFalse(harness.controller.freeze().outcome_unknown)

    def test_owner_thread_and_revocation_fence_all_retained_callbacks(self) -> None:
        threaded = _Harness()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(threaded.context.checkpoint)
            with self.assertRaises(_MemoryRevectorizationContextUnavailable):
                future.result()
        self.assertEqual(threaded.controller.freeze().failure_state, "provider_failed")

        revoked = _Harness()
        snapshot = revoked.controller.freeze()
        self.assertIsNone(snapshot.failure_state)
        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            revoked.context.checkpoint()
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
            revoked.pin._matches_for_same_provider_context(GENERATION_PIN)

    def test_promote_reserves_cutover_before_private_commit_and_issues_exact_proof(
        self,
    ) -> None:
        harness = _Harness()
        proof = harness.context.promote(harness.confirmation_work)

        self.assertIs(type(proof), _MemoryRevectorizationPrivateOutcomeProof)
        self.assertIs(
            proof.outcome,
            _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED,
        )
        self.assertLess(harness.events.index("reserve_cutover"), harness.events.index("database"))
        self.assertIs(
            harness.authorization_state,
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
        )
        snapshot = harness.controller.freeze()
        self.assertIs(
            snapshot.known_private_outcome,
            _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED,
        )
        self.assertIs(snapshot.private_outcome_proof, proof)
        self.assertIs(
            harness.controller.require_exact_private_outcome_proof(
                snapshot=snapshot,
                expected_outcome=(_MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED),
            ),
            proof,
        )

    def test_cutover_reservation_drift_is_sticky_before_private_callback(self) -> None:
        harness = _Harness()

        def drifted_reservation() -> _MemoryRevectorizationContextCheckpoint:
            exact = harness._checkpoint()
            return _MemoryRevectorizationContextCheckpoint(
                job_id=str(uuid4()),
                job_authorization_digest=exact.job_authorization_digest,
                acquisition_generation=exact.acquisition_generation,
                memory_scope_id=exact.memory_scope_id,
                operation_binding_digest=exact.operation_binding_digest,
                desired_embedding_settings_revision=(exact.desired_embedding_settings_revision),
                target_vector_space_digest=exact.target_vector_space_digest,
                authorization_state=(MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED),
            )

        harness.controller._host_reserve_cutover = drifted_reservation
        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            harness.context.promote(harness.confirmation_work)

        self.assertEqual(harness.transaction_calls, 0)
        snapshot = harness.controller.freeze()
        self.assertEqual(snapshot.failure_state, "unavailable")
        self.assertFalse(snapshot.outcome_unknown)
        self.assertIsNone(snapshot.private_outcome_proof)

    def test_cutover_reconciliation_cannot_embed_and_can_finish_reserved_promotion(
        self,
    ) -> None:
        harness = _Harness(phase=_MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION)
        with (
            patch.object(
                provider_context,
                "_invoke_presealed_model_embedding",
            ) as invoke,
            self.assertRaises(_MemoryRevectorizationContextUnavailable),
        ):
            harness.context.embed_documents(text_inputs=("never",))
        invoke.assert_not_called()

        resumable = _Harness(
            phase=_MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION
        )
        proof = resumable.context.promote(resumable.confirmation_work)
        self.assertIs(
            proof.outcome,
            _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED,
        )

    def test_target_active_confirmation_proves_already_committed_promotion(self) -> None:
        harness = _Harness(
            phase=_MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION
        )
        self.assertEqual(harness.context.active_generation.role, "target_active")

        proof = harness.context.confirm_promoted(harness.confirmation_work)
        snapshot = harness.controller.freeze()

        self.assertIs(
            proof.outcome,
            _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_CONFIRMED,
        )
        self.assertIs(
            snapshot.known_private_outcome,
            _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_CONFIRMED,
        )
        self.assertFalse(snapshot.outcome_unknown)

    def test_abandonment_proof_survives_handler_failure_after_known_commit(self) -> None:
        harness = _Harness(phase=_MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION)
        proof = harness.context.complete_abandonment(harness.confirmation_work)

        try:
            raise RuntimeError("handler intentionally stops after abandonment")
        except RuntimeError:
            harness.controller.interrupt()

        snapshot = harness.controller.freeze()
        self.assertIs(
            snapshot.known_private_outcome,
            _MemoryRevectorizationKnownPrivateOutcome.ABANDONMENT_COMMITTED,
        )
        self.assertIs(snapshot.private_outcome_proof, proof)
        self.assertFalse(snapshot.outcome_unknown)

    def test_uncertain_private_commit_and_base_exception_never_issue_proof(self) -> None:
        uncertain = _Harness()
        uncertain.database_mode = "commit_unknown"
        with self.assertRaises(_MemoryRevectorizationContextOutcomeUnknown):
            uncertain.context.promote(uncertain.confirmation_work)
        uncertain_snapshot = uncertain.controller.freeze()
        self.assertTrue(uncertain_snapshot.outcome_unknown)
        self.assertIsNone(uncertain_snapshot.private_outcome_proof)

        class InjectedCancellation(BaseException):
            pass

        fatal = _Harness()

        def interrupting(_database):
            fatal.confirm_active()
            raise InjectedCancellation

        with self.assertRaises(InjectedCancellation):
            fatal.context.promote(interrupting)
        fatal_snapshot = fatal.controller.freeze()
        self.assertTrue(fatal_snapshot.outcome_unknown)
        self.assertIsNone(fatal_snapshot.private_outcome_proof)
        self.assertIsInstance(fatal_snapshot.fatal_base_exception, InjectedCancellation)

    def test_proof_from_another_controller_or_structural_copy_is_rejected(self) -> None:
        first = _Harness()
        first.context.promote(first.confirmation_work)
        first_snapshot = first.controller.freeze()

        second = _Harness()
        second.context.promote(second.confirmation_work)
        second_snapshot = second.controller.freeze()

        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            first.controller.require_exact_private_outcome_proof(
                snapshot=second_snapshot,
                expected_outcome=(_MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED),
            )
        self.assertIsNot(
            first_snapshot.private_outcome_proof,
            second_snapshot.private_outcome_proof,
        )

        mutated = _Harness()
        mutated_proof = mutated.context.promote(mutated.confirmation_work)
        object.__setattr__(mutated_proof, "job_id", str(uuid4()))
        mutated_snapshot = mutated.controller.freeze()
        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            mutated.controller.require_exact_private_outcome_proof(
                snapshot=mutated_snapshot,
                expected_outcome=(_MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED),
            )

    def test_checkpoint_drift_fails_closed_before_private_callback(self) -> None:
        harness = _Harness()

        def drifted_checkpoint() -> _MemoryRevectorizationContextCheckpoint:
            original = harness._checkpoint()
            return _MemoryRevectorizationContextCheckpoint(
                job_id=str(uuid4()),
                job_authorization_digest=original.job_authorization_digest,
                acquisition_generation=original.acquisition_generation,
                memory_scope_id=original.memory_scope_id,
                operation_binding_digest=original.operation_binding_digest,
                desired_embedding_settings_revision=(original.desired_embedding_settings_revision),
                target_vector_space_digest=original.target_vector_space_digest,
                authorization_state=original.authorization_state,
            )

        harness.controller._host_checkpoint = drifted_checkpoint
        with self.assertRaises(_MemoryRevectorizationContextUnavailable):
            harness.context.provider_database.with_transaction(harness.confirmation_work)
        self.assertEqual(harness.transaction_calls, 0)
        self.assertEqual(harness.controller.freeze().failure_state, "unavailable")

    def test_phase_role_matrix_is_closed(self) -> None:
        valid = {
            _MemoryRevectorizationProviderContextPhase.BUILD: (
                _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
            ),
            _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION: (
                _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
            ),
            _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION: (
                _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
            ),
            _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION: (
                _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE
            ),
        }
        for phase, role in valid.items():
            with self.subTest(phase=phase, role=role):
                provider_context._validate_phase_role(phase=phase, role=role)
                wrong_role = (
                    _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE
                    if role is _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
                    else _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
                )
                with self.assertRaises(ValueError):
                    provider_context._validate_phase_role(
                        phase=phase,
                        role=wrong_role,
                    )


if __name__ == "__main__":
    unittest.main()
