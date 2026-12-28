from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.app.services.models.embedding.bindings import (
    MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
    ModelEmbeddingBindingError,
    resolve_model_embedding_binding,
)
from tests.support.models.embedding_invocations import embedding_case
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
)
from tests.support.models.embedding_routes import _OTHER_DIGEST, _runtime


class ModelEmbeddingBindingTests(unittest.TestCase):
    def test_fails_closed_on_missing_duplicate_or_stale_runtime_evidence(self) -> None:
        with embedding_case() as fixture, _runtime(fixture) as runtime:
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
                replace(runtime, model_provider_option_resolvers=()),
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


def _resolve(fixture: ModelEmbeddingProviderFixture, runtime):
    return resolve_model_embedding_binding(
        home=fixture.app_home,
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
