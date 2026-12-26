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
from branespace.app.services.extensions.runtime.loading.contribution_publication import (
    RuntimeContribution,
)
from branespace.kernel.services.capabilities.registry import (
    CapabilityRegistrationError,
)
from tests.unit.app.services.plugin_runtime.test_relevance_provider_facets import (
    PLUGIN_ID,
    PROVIDER_ID,
    activated_fixture,
    external_query_route,
    loaded_result,
    provider_runtime_facets,
    relevance_handler,
    runtime_context,
    runtime_contribution,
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
            _declare_readiness(context)

        declare_external_authority_local_support(context)
        _declare_readiness(context)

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
        _declare_readiness(context)
        with self.assertRaisesRegex(CapabilityRegistrationError, "already declared"):
            _declare_readiness(context)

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

        facets = _readiness(context, activated, snapshot, provider_facets, provenance)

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
        restricted_provider_facets = provider_runtime_facets(
            context,
            activated=restricted_activated,
            snapshot=restricted_snapshot,
            provenance=provenance,
        )
        with self.assertRaisesRegex(
            RelevanceAuthorityLocalReadinessFacetValidationError,
            "provider artifact subset",
        ):
            _readiness(
                context,
                restricted_activated,
                restricted_snapshot,
                restricted_provider_facets,
                provenance,
            )

        facets = _readiness(context, activated, snapshot, provider_facets, provenance)
        result = loaded_result(
            _relevance_provider_runtime_facets=provider_facets,
            _relevance_authority_local_readiness_runtime_facets=facets,
        )
        contribution = runtime_contribution(
            context,
            result=result,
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
                "plugin_result": loaded_result(_relevance_provider_runtime_facets=provider_facets),
            }
        )
        self.assertIn(
            PLUGIN_ID,
            relevance_authority_local_readiness_runtime_facet_validation_failures_for((escaped,)),
        )


def _readiness(context, activated, snapshot, provider_facets, provenance):
    return materialize_relevance_authority_local_readiness_runtime_facets(
        activated,
        provider_facets=provider_facets,
        declarations=context.relevance_authority_local_readiness_declarations,
        runtime_artifact_snapshot=snapshot,
        runtime_import_provenance=provenance,
        entrypoint_module_name="runtime",
        runtime_manifest_path="/fixture/runtime/plugin.json",
    )


def _declare_readiness(context):
    context.declare_relevance_authority_local_readiness(
        provider_id=PROVIDER_ID,
        corpus_id=CORPUS_ID,
        handler=readiness_handler,
    )


def readiness_fixture():
    context = runtime_context()
    declare_external_authority_local_support(context)
    _declare_readiness(context)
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
    facets = provider_runtime_facets(
        context,
        activated=activated,
        snapshot=snapshot,
        provenance=provenance,
    )
    return context, activated, snapshot, facets, provenance


def declare_external_authority_local_support(context) -> None:
    context.declare_relevance_provider_runtime(provider_id=PROVIDER_ID, **external_query_route())


if __name__ == "__main__":
    unittest.main()
