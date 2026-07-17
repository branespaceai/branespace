from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import fields, replace
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.model_embedding.bindings import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
    ModelEmbeddingBindingError,
    resolve_model_embedding_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
    ModelEmbeddingTargetResolverReference,
    ProviderContractSidecarResult,
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest
from tests.model_embedding_provider_fixture import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_DIMENSIONS,
    FIXTURE_DOCUMENT_PREPROCESSING_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_NORMALIZATION,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    FIXTURE_QUERY_PREPROCESSING_ID,
    FIXTURE_REVISION_ID,
    FIXTURE_REVISION_KIND,
    ModelEmbeddingProviderFixture,
    build_model_embedding_fixture,
)

_OTHER_DIGEST = "sha256:" + "f" * 64


class ModelEmbeddingBindingTests(unittest.TestCase):
    def test_resolves_callable_free_exact_binding_without_running_provider_handler(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)

            resolution = _resolve(fixture, runtime)
            repeated = _resolve(fixture, runtime)

            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(resolution.binding, repeated.binding)
            self.assertEqual(resolution.binding.digest, repeated.binding.digest)
            self.assertEqual(resolution.provider_descriptor.provider_id, FIXTURE_PROVIDER_ID)
            self.assertEqual(resolution.authority.provider_class, "deterministic_test")
            self.assertIs(resolution.vector_space, resolution.binding.vector_space)

            binding = resolution.binding
            self.assertEqual(binding.schema_id, MODEL_EMBED_BINDING_SCHEMA_ID)
            self.assertEqual(binding.schema_version, 1)
            self.assertEqual(binding.capability_name, MODEL_EMBED_CAPABILITY_NAME)
            self.assertEqual(binding.risk_class, RiskClass.HIGH.value)
            self.assertEqual(binding.caller_plugin_id, FIXTURE_CALLER_PLUGIN_ID)
            self.assertEqual(binding.provider_id, FIXTURE_PROVIDER_ID)
            self.assertEqual(binding.provider_plugin_id, FIXTURE_PROVIDER_PLUGIN_ID)
            self.assertEqual(binding.model_id, FIXTURE_MODEL_ID)
            self.assertEqual(binding.vector_space.dimensions, FIXTURE_DIMENSIONS)
            self.assertEqual(
                binding.vector_space.payload["provider_artifact_digest"],
                binding.provider_runtime_artifact_revision,
            )
            self.assertEqual(
                binding.payload["vector_space"],
                {
                    "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                    "digest": binding.vector_space_digest,
                },
            )
            self.assertTrue(binding.digest.startswith("sha256:"))
            with self.assertRaises(TypeError):
                binding.payload["model"]["model_id"] = "changed"

            callable_fields = tuple(
                item.name for item in fields(binding) if callable(getattr(binding, item.name))
            )
            self.assertEqual(callable_fields, ())
            for marker in (
                "resolve_embedding_target",
                "handle_model_embed",
                FIXTURE_MODEL_ID,
            ):
                self.assertNotIn(marker, repr(binding))

    def test_target_resolver_receives_only_model_and_host_injects_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            calls: list[tuple[object, ...]] = []

            def resolver(model_id: str) -> dict[str, object]:
                calls.append((model_id,))
                return {
                    "revision_kind": FIXTURE_REVISION_KIND,
                    "revision_id": FIXTURE_REVISION_ID,
                    "dimensions": FIXTURE_DIMENSIONS,
                    "query_preprocessing_id": FIXTURE_QUERY_PREPROCESSING_ID,
                    "document_preprocessing_id": FIXTURE_DOCUMENT_PREPROCESSING_ID,
                    "normalization": FIXTURE_NORMALIZATION,
                }

            runtime = replace(
                runtime,
                model_embedding_target_resolvers=(
                    ModelEmbeddingTargetResolverReference(
                        provider_id=FIXTURE_PROVIDER_ID,
                        provider_plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                        resolver=resolver,
                    ),
                ),
            )

            binding = resolve_model_embedding_operation_binding(
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
            )

            self.assertEqual(calls, [(FIXTURE_MODEL_ID,)])
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(binding.vector_space.payload["provider_id"], FIXTURE_PROVIDER_ID)
            self.assertEqual(
                binding.vector_space.payload["provider_plugin_id"],
                FIXTURE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(binding.vector_space.payload["model_id"], FIXTURE_MODEL_ID)
            self.assertEqual(
                binding.vector_space.payload["provider_artifact_digest"],
                binding.provider_runtime_artifact_revision,
            )
            self.assertEqual(binding.vector_space.payload["encoding"], "base64-f32le")
            self.assertEqual(binding.vector_space.payload["distance_metric"], "cosine")

    def test_fails_closed_on_missing_duplicate_or_stale_runtime_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            provider_activation = next(
                item
                for item in runtime.activated_manifest_digests
                if item.plugin_id == FIXTURE_PROVIDER_PLUGIN_ID
            )
            caller_activation = next(
                item
                for item in runtime.activated_manifest_digests
                if item.plugin_id == FIXTURE_CALLER_PLUGIN_ID
            )
            sidecar = next(
                item
                for item in runtime.provider_contract_sidecars
                if item.provider_id == FIXTURE_PROVIDER_ID
            )

            invalid_runtimes = (
                replace(
                    runtime,
                    model_embedding_authorities=(
                        *runtime.model_embedding_authorities,
                        runtime.model_embedding_authorities[0],
                    ),
                ),
                replace(runtime, model_embedding_target_resolvers=()),
                replace(runtime, provider_contract_sidecars=()),
                replace(
                    runtime,
                    provider_contract_sidecars=(
                        replace(sidecar, runtime_artifact_revision=_OTHER_DIGEST),
                    ),
                ),
                replace(
                    runtime,
                    activated_manifest_digests=tuple(
                        replace(item, runtime_artifact_revision=None)
                        if item == provider_activation
                        else item
                        for item in runtime.activated_manifest_digests
                    ),
                ),
                replace(
                    runtime,
                    activated_manifest_digests=tuple(
                        replace(item, manifest_digest=_OTHER_DIGEST)
                        if item == caller_activation
                        else item
                        for item in runtime.activated_manifest_digests
                    ),
                ),
            )

            for index, invalid_runtime in enumerate(invalid_runtimes):
                with self.subTest(case=index):
                    _assert_binding_denied(self, fixture, invalid_runtime)
            self.assertEqual(fixture.provider_call_count, 0)

    def test_requires_high_risk_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            low_risk_registry = ActiveCapabilityRegistry.from_descriptors(
                active_plugins=(
                    ActivePluginDescriptor(
                        plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                        required_capabilities=(MODEL_EMBED_CAPABILITY_NAME,),
                    ),
                    ActivePluginDescriptor(plugin_id=FIXTURE_PROVIDER_PLUGIN_ID),
                ),
                providers=(
                    ActiveCapabilityProviderDescriptor(
                        provider_id=FIXTURE_PROVIDER_ID,
                        provider_plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                        capability_name=MODEL_EMBED_CAPABILITY_NAME,
                        risk_class=RiskClass.LOW,
                    ),
                ),
            )
            low_risk_registry.seal()

            _assert_binding_denied(
                self,
                fixture,
                replace(runtime, active_capabilities=low_risk_registry),
            )
            self.assertEqual(fixture.provider_call_count, 0)

    def test_requires_callers_resolved_requirement_from_current_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            caller_manifest = json.loads(fixture.caller_manifest_path.read_text(encoding="utf-8"))
            caller_manifest["capabilities"]["contract_requirements"] = []
            fixture.caller_manifest_path.write_text(
                json.dumps(caller_manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            discovery = discover_source_plugins((fixture.plugin_source_root,))
            caller_record = next(
                item for item in discovery.records if item.manifest.id == FIXTURE_CALLER_PLUGIN_ID
            )
            current_digest = manifest_contract_digest(caller_record.manifest)
            runtime = replace(
                runtime,
                activated_manifest_digests=tuple(
                    replace(item, manifest_digest=current_digest)
                    if item.plugin_id == FIXTURE_CALLER_PLUGIN_ID
                    else item
                    for item in runtime.activated_manifest_digests
                ),
            )

            _assert_binding_denied(self, fixture, runtime)
            self.assertEqual(fixture.provider_call_count, 0)

    def test_rejects_resolver_identity_override_or_exception_without_leaking_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)

            def identity_override(model_id: str) -> dict[str, object]:
                return {
                    "revision_kind": FIXTURE_REVISION_KIND,
                    "revision_id": FIXTURE_REVISION_ID,
                    "dimensions": FIXTURE_DIMENSIONS,
                    "query_preprocessing_id": FIXTURE_QUERY_PREPROCESSING_ID,
                    "document_preprocessing_id": FIXTURE_DOCUMENT_PREPROCESSING_ID,
                    "normalization": FIXTURE_NORMALIZATION,
                    "provider_id": "must-not-escape",
                }

            def raises_secret(model_id: str) -> dict[str, object]:
                raise RuntimeError("must-not-escape")

            class PrivateResolverFailure(Exception):
                pass

            def raises_custom_secret(model_id: str) -> dict[str, object]:
                raise PrivateResolverFailure("custom-must-not-escape")

            for resolver in (identity_override, raises_secret, raises_custom_secret):
                with self.subTest(resolver=resolver.__name__):
                    invalid_runtime = replace(
                        runtime,
                        model_embedding_target_resolvers=(
                            ModelEmbeddingTargetResolverReference(
                                provider_id=FIXTURE_PROVIDER_ID,
                                provider_plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                                resolver=resolver,
                            ),
                        ),
                    )
                    with self.assertRaises(ModelEmbeddingBindingError) as raised:
                        _resolve(fixture, invalid_runtime)
                    self.assertEqual(
                        str(raised.exception),
                        MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
                    )
                    self.assertNotIn("must-not-escape", str(raised.exception))

            self.assertEqual(fixture.provider_call_count, 0)

    def test_rejects_sidecar_with_wrong_exact_contract_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            sidecar = next(
                item
                for item in runtime.provider_contract_sidecars
                if item.provider_id == FIXTURE_PROVIDER_ID
            )
            wrong_sidecar = ProviderContractSidecarResult(
                provider_id=sidecar.provider_id,
                provider_plugin_id=sidecar.provider_plugin_id,
                capability_name=sidecar.capability_name,
                activated_manifest_digest=sidecar.activated_manifest_digest,
                runtime_artifact_revision=sidecar.runtime_artifact_revision,
                steward_plugin_id=sidecar.steward_plugin_id,
                contract_id=sidecar.contract_id,
                contract_digest=_OTHER_DIGEST,
            )

            _assert_binding_denied(
                self,
                fixture,
                replace(runtime, provider_contract_sidecars=(wrong_sidecar,)),
            )
            self.assertEqual(fixture.provider_call_count, 0)


def _runtime(fixture: ModelEmbeddingProviderFixture):
    return load_plugin_runtime_providers(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
    )


def _resolve(fixture: ModelEmbeddingProviderFixture, runtime):
    return resolve_model_embedding_binding(
        plugin_source_roots=(fixture.plugin_source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
    )


def _assert_binding_denied(
    test_case: unittest.TestCase,
    fixture: ModelEmbeddingProviderFixture,
    runtime,
) -> None:
    with test_case.assertRaises(ModelEmbeddingBindingError) as raised:
        _resolve(fixture, runtime)
    test_case.assertEqual(
        str(raised.exception),
        MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
    )


if __name__ == "__main__":
    unittest.main()
