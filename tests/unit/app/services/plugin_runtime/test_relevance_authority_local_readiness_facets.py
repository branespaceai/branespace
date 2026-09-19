from __future__ import annotations

import copy
import pickle
import unittest

from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.app.services.extensions.runtime.facets.relevance_authority_local_readiness_facets import (
    RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID,
    RelevanceAuthorityLocalReadinessFacetValidationError,
    materialize_relevance_authority_local_readiness_runtime_facets,
    relevance_authority_local_readiness_runtime_facet_validation_failures_for,
    typed_relevance_authority_local_readiness_declarations_from_context,
)
from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    materialize_relevance_provider_runtime_facets,
)
from branespace.app.services.extensions.runtime.loading.contribution_publication import (
    RuntimeContribution,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)
from branespace.kernel.services.capabilities.registry import (
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from tests.unit.app.services.plugin_runtime.test_relevance_provider_facets import (
    PLUGIN_ID,
    PROVIDER_ID,
    activated_fixture,
    contract_sidecar,
    relevance_handler,
    runtime_context,
)

CORPUS_ID = "fixture.relevance.records"


def readiness_handler(request: object, context: object) -> tuple[object, object]:
    return request, context


def request_only_handler(request: object) -> object:
    return request


class RelevanceAuthorityLocalReadinessRegistrationTests(unittest.TestCase):
    def test_registration_is_narrow_private_and_requires_exact_route(self) -> None:
        context = runtime_context()
        with self.assertRaisesRegex(CapabilityRegistrationError, "authority-local route"):
            context.declare_relevance_authority_local_readiness(
                provider_id=PROVIDER_ID,
                corpus_id=CORPUS_ID,
                handler=readiness_handler,
            )

        declare_external_authority_local_support(context)
        context.declare_relevance_authority_local_readiness(
            provider_id=PROVIDER_ID,
            corpus_id=CORPUS_ID,
            handler=readiness_handler,
        )

        self.assertEqual(len(context.provider_handlers), 1)
        self.assertIs(context.provider_handlers[0].handler, relevance_handler)
        declaration = context.relevance_authority_local_readiness_declarations[0]
        self.assertEqual(declaration.corpus_id, CORPUS_ID)
        self.assertIs(declaration.handler, readiness_handler)

    def test_registration_rejects_bad_corpus_signature_query_handler_and_duplicates(self) -> None:
        for corpus_id, handler, detail in (
            ("not canonical", readiness_handler, "canonical identifier"),
            (CORPUS_ID, request_only_handler, "request and context"),
            (CORPUS_ID, relevance_handler, "dedicated non-query"),
        ):
            context = runtime_context()
            declare_external_authority_local_support(context)
            with (
                self.subTest(detail=detail),
                self.assertRaisesRegex(
                    CapabilityRegistrationError,
                    detail,
                ),
            ):
                context.declare_relevance_authority_local_readiness(
                    provider_id=PROVIDER_ID,
                    corpus_id=corpus_id,
                    handler=handler,
                )

        context = runtime_context()
        declare_external_authority_local_support(context)
        context.declare_relevance_authority_local_readiness(
            provider_id=PROVIDER_ID,
            corpus_id=CORPUS_ID,
            handler=readiness_handler,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "already declared"):
            context.declare_relevance_authority_local_readiness(
                provider_id=PROVIDER_ID,
                corpus_id=CORPUS_ID,
                handler=readiness_handler,
            )

    def test_typed_extraction_requires_exact_authority_local_provider_coverage(self) -> None:
        context = runtime_context()
        declare_external_authority_local_support(context)
        values, error = typed_relevance_authority_local_readiness_declarations_from_context(
            context,
            relevance_declarations=context.relevance_provider_runtime_declarations,
        )
        self.assertEqual(values, ())
        self.assertEqual(error, "relevance readiness must exactly cover authority-local providers")


class RelevanceAuthorityLocalReadinessMaterializationTests(unittest.TestCase):
    def test_materialization_seals_exact_release_artifact_route_and_callable(self) -> None:
        context, activated, snapshot, provider_facets, provenance = readiness_fixture()

        facets = materialize_relevance_authority_local_readiness_runtime_facets(
            activated,
            provider_facets=provider_facets,
            declarations=context.relevance_authority_local_readiness_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
            entrypoint_module_name="runtime",
            runtime_manifest_path="/fixture/runtime/plugin.json",
        )

        self.assertEqual(len(facets), 1)
        facet = facets[0]
        self.assertEqual(facet.facet_id, RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID)
        self.assertEqual(facet.corpus_id, CORPUS_ID)
        self.assertIs(facet.provider_runtime_facet, provider_facets[0])
        self.assertIs(facet.route_support, provider_facets[0].route_supports[0])
        self.assertEqual(facet.provider_plugin_version, activated.version)
        self.assertEqual(facet.runtime_artifact_revision, activated.runtime_artifact_revision)
        request = object()
        operation_context = object()
        self.assertEqual(facet.invoke(request, operation_context), (request, operation_context))
        with self.assertRaises(TypeError):
            pickle.dumps(facet)
        with self.assertRaises(TypeError):
            copy.copy(facet)

    def test_materialization_and_publication_reject_escaped_artifact_or_custody(self) -> None:
        context, activated, snapshot, provider_facets, provenance = readiness_fixture()
        restricted_activated, restricted_snapshot, _artifact = activated_fixture(
            runtime_paths=("runtime.py", "readiness.py"),
            provider_paths=("runtime.py",),
        )
        restricted_provider_facets = provider_facets_for(
            context,
            activated=restricted_activated,
            snapshot=restricted_snapshot,
            provenance=provenance,
        )
        with self.assertRaisesRegex(
            RelevanceAuthorityLocalReadinessFacetValidationError,
            "provider artifact subset",
        ):
            materialize_relevance_authority_local_readiness_runtime_facets(
                restricted_activated,
                provider_facets=restricted_provider_facets,
                declarations=context.relevance_authority_local_readiness_declarations,
                runtime_artifact_snapshot=restricted_snapshot,
                runtime_import_provenance=provenance,
                entrypoint_module_name="runtime",
                runtime_manifest_path="/fixture/runtime/plugin.json",
            )

        facets = materialize_relevance_authority_local_readiness_runtime_facets(
            activated,
            provider_facets=provider_facets,
            declarations=context.relevance_authority_local_readiness_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
            entrypoint_module_name="runtime",
            runtime_manifest_path="/fixture/runtime/plugin.json",
        )
        result = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            _relevance_provider_runtime_facets=provider_facets,
            _relevance_authority_local_readiness_runtime_facets=facets,
        )
        contribution = RuntimeContribution(
            plugin_result=result,
            active_plugin=ActivePluginDescriptor(PLUGIN_ID),
            provider_descriptors=context.provider_descriptors,
            provider_handlers=context.provider_handlers,
            model_inference_authorities=(),
            model_inference_downstream_requirements=(),
            app_lifecycle_hook_descriptors=(),
            app_lifecycle_hook_handlers=(),
            relevance_provider_runtime_facets=provider_facets,
            relevance_authority_local_readiness_runtime_facets=facets,
        )
        self.assertEqual(
            relevance_authority_local_readiness_runtime_facet_validation_failures_for(
                (contribution,)
            ),
            {},
        )

        escaped = RuntimeContribution(
            **{
                **contribution.__dict__,
                "plugin_result": PluginRuntimeLoadResult(
                    plugin_id=PLUGIN_ID,
                    state=PluginRuntimeLoadState.LOADED,
                    detail="runtime loaded",
                    _relevance_provider_runtime_facets=provider_facets,
                ),
            }
        )
        self.assertIn(
            PLUGIN_ID,
            relevance_authority_local_readiness_runtime_facet_validation_failures_for((escaped,)),
        )


def readiness_fixture():
    context = runtime_context()
    declare_external_authority_local_support(context)
    context.declare_relevance_authority_local_readiness(
        provider_id=PROVIDER_ID,
        corpus_id=CORPUS_ID,
        handler=readiness_handler,
    )
    activated, snapshot, _artifact = activated_fixture(
        runtime_paths=("runtime.py", "readiness.py"),
        provider_paths=("runtime.py", "readiness.py"),
    )
    provenance = RuntimeArtifactImportProvenance(
        code_objects=(relevance_handler.__code__, readiness_handler.__code__),
        code_artifact_paths=(
            (relevance_handler.__code__, "runtime.py"),
            (readiness_handler.__code__, "readiness.py"),
        ),
    )
    facets = provider_facets_for(
        context,
        activated=activated,
        snapshot=snapshot,
        provenance=provenance,
    )
    return context, activated, snapshot, facets, provenance


def declare_external_authority_local_support(context) -> None:
    context.declare_relevance_provider_runtime(
        provider_id=PROVIDER_ID,
        authority_kind="external_provider",
        provider_class="cloud_api",
        route_kind="authority_local_provider",
        query_mode="authority_query",
        connection_type_id="fixture.relevance",
        destination_id=PROVIDER_ID,
        data_egress_class="external_provider",
    )


def provider_facets_for(context, *, activated, snapshot, provenance):
    return materialize_relevance_provider_runtime_facets(
        activated,
        providers=context.provider_descriptors,
        handlers=context.provider_handlers,
        sidecars=(contract_sidecar(),),
        declarations=context.relevance_provider_runtime_declarations,
        runtime_artifact_snapshot=snapshot,
        runtime_import_provenance=provenance,
    )


if __name__ == "__main__":
    unittest.main()
