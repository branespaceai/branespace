from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, fields
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelEmbeddingProviderRuntimeArtifactFacet,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    RuntimeRegistrationContext,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.loading import commands as plugin_runtime_commands
from branespace.app.services.extensions.runtime.loading import (
    contribution_materialization as plugin_runtime_materialization,
)
from branespace.app.services.extensions.runtime.loading import contribution_publication
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    derive_provider_runtime_artifact_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MODELS_SOURCE = PROJECT_ROOT / "plugins" / "core.models"
MODEL_EMBED_CONTRACT_DIGEST = (
    "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfccf9ec02b948c89a9776a1cc33"
)
PLUGIN_ID = "ai.branespace.fixture.embedding_provider"
PROVIDER_ID = "ai.branespace.fixture.embedding_provider.default"
CONNECTION_TYPE_ID = "ai.branespace.fixture.embedding_provider.connection.runtime"


def valid_target() -> dict[str, object]:
    return {
        "revision_kind": "immutable",
        "revision_id": "sha256:" + "3" * 64,
        "dimensions": 4,
        "query_preprocessing_id": "fixture.query.v1",
        "document_preprocessing_id": "fixture.document.v1",
        "normalization": "unit_l2",
    }


def context_aware_handler(request: object, context: object) -> dict[str, object]:
    raise AssertionError("embedding handler must not run during registration")


def legacy_handler(request: object) -> dict[str, object]:
    raise AssertionError("embedding handler must not run during registration")


def valid_options_envelope() -> dict[str, object]:
    return {
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": MODEL_EMBED_CAPABILITY_NAME,
        "options": [
            {
                "model_id": "fixture-embedding-1",
                "availability": "available",
                "resolved_target": valid_target(),
            }
        ],
    }


def options_resolver(query: object, context: object) -> dict[str, object]:
    return valid_options_envelope()


class ModelEmbeddingRuntimeRegistrationTests(unittest.TestCase):
    def test_authority_descriptor_is_data_only_and_resolver_is_separate(self) -> None:
        descriptor = ModelEmbeddingProviderAuthorityDescriptor(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            provider_class="local_runtime",
            data_egress_class="local_process",
            connection_type_id=CONNECTION_TYPE_ID,
        )
        resolver = ModelProviderOptionsResolverReference(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            resolver=options_resolver,
        )

        self.assertEqual(
            {field.name for field in fields(descriptor)},
            {
                "provider_id",
                "provider_plugin_id",
                "provider_class",
                "data_egress_class",
                "connection_type_id",
            },
        )
        self.assertFalse(
            any(callable(getattr(descriptor, field.name)) for field in fields(descriptor))
        )
        self.assertEqual(
            {field.name for field in fields(resolver)},
            {"provider_id", "provider_plugin_id", "capability_name", "resolver"},
        )
        self.assertNotIn("options_resolver", repr(descriptor))
        self.assertNotIn("options_resolver", repr(resolver))
        self.assertNotIn("fixture-embedding-1", repr(resolver))

    def test_registration_collects_one_high_risk_authority_and_resolver(self) -> None:
        context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        context.provide_capability(
            provider_id=PROVIDER_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            handler=context_aware_handler,
        )
        context.declare_model_embedding_authority(
            provider_id=PROVIDER_ID,
            provider_class="local_runtime",
            data_egress_class="local_process",
            connection_type_id=CONNECTION_TYPE_ID,
        )
        context.declare_model_provider_options(
            provider_id=PROVIDER_ID,
            resolver=options_resolver,
        )

        self.assertEqual(len(context.model_embedding_authorities), 1)
        self.assertEqual(len(context.model_provider_option_resolvers), 1)
        authority = context.model_embedding_authorities[0]
        resolver = context.model_provider_option_resolvers[0]
        self.assertIs(type(authority), ModelEmbeddingProviderAuthorityDescriptor)
        self.assertIs(type(resolver), ModelProviderOptionsResolverReference)
        self.assertEqual(authority.provider_id, PROVIDER_ID)
        self.assertEqual(authority.provider_plugin_id, PLUGIN_ID)
        self.assertEqual(resolver.provider_id, PROVIDER_ID)
        self.assertEqual(resolver.provider_plugin_id, PLUGIN_ID)
        self.assertEqual(resolver.capability_name, MODEL_EMBED_CAPABILITY_NAME)

    def test_rematerialization_rejects_forged_options_resolver_atomically(self) -> None:
        cases = (
            (
                {"provider_plugin_id": "ai.branespace.fixture.other"},
                "plugin id",
            ),
            (
                {"provider_id": "ai.branespace.fixture.missing"},
                "no unique matching model provider",
            ),
            ({"capability_name": "model.infer"}, "capability does not match"),
            ({"resolver": lambda query: valid_options_envelope()}, "invalid"),
        )
        for updates, expected_detail in cases:
            with self.subTest(updates=updates):
                context = embedding_context()
                context.declare_model_embedding_authority(
                    provider_id=PROVIDER_ID,
                    provider_class="local_runtime",
                    data_egress_class="local_process",
                    connection_type_id=CONNECTION_TYPE_ID,
                )
                context._model_provider_option_resolvers.append(forged_options_resolver(**updates))

                authorities, resolvers, error = (
                    plugin_runtime_commands.typed_model_embedding_contributions_from_context(
                        context,
                        providers=context.provider_descriptors,
                        handlers=context.provider_handlers,
                    )
                )

                self.assertEqual(authorities, ())
                self.assertEqual(resolvers, ())
                self.assertIsNotNone(error)
                assert error is not None
                self.assertIn(expected_detail, error)

    def test_registration_rejects_composite_or_delegated_embedding_authority(self) -> None:
        context = embedding_context()

        with self.assertRaisesRegex(ValueError, "not supported"):
            context.declare_model_embedding_authority(
                provider_id=PROVIDER_ID,
                provider_class="composite_model",
                data_egress_class="delegated",
                connection_type_id=None,
            )

        self.assertEqual(context.model_embedding_authorities, ())
        self.assertEqual(context.model_provider_option_resolvers, ())

    def test_options_resolver_reference_uses_closed_two_argument_envelope(self) -> None:
        expected = valid_options_envelope()
        reference = ModelProviderOptionsResolverReference(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            resolver=lambda query, context: expected,
        )

        self.assertEqual(reference.resolve(object(), object()), expected)

    def test_resolver_callable_equality_is_never_executed_during_rematerialization(
        self,
    ) -> None:
        class ResolverWithHostileEquality:
            def __call__(self, query: object, context: object) -> dict[str, object]:
                return valid_options_envelope()

            def __eq__(self, other: object) -> bool:
                raise AssertionError("plugin-owned resolver equality must not execute")

        context = embedding_context()
        context.declare_model_embedding_authority(
            provider_id=PROVIDER_ID,
            provider_class="local_runtime",
            data_egress_class="local_process",
            connection_type_id=CONNECTION_TYPE_ID,
        )
        context.declare_model_provider_options(
            provider_id=PROVIDER_ID,
            resolver=ResolverWithHostileEquality(),
        )

        authorities, resolvers, error = (
            plugin_runtime_commands.typed_model_embedding_contributions_from_context(
                context,
                providers=context.provider_descriptors,
                handlers=context.provider_handlers,
            )
        )

        self.assertIsNone(error)
        self.assertEqual(len(authorities), 1)
        self.assertEqual(len(resolvers), 1)

    def test_retained_options_resolver_executes_inside_runtime_import_scope(
        self,
    ) -> None:
        scope_active = False

        @contextmanager
        def runtime_scope(*args: object, **kwargs: object) -> Iterator[None]:
            nonlocal scope_active
            self.assertFalse(scope_active)
            scope_active = True
            try:
                yield
            finally:
                scope_active = False

        def scoped_resolver(query: object, context: object) -> dict[str, object]:
            self.assertTrue(scope_active)
            return valid_options_envelope()

        with patch.object(
            plugin_runtime_commands,
            "runtime_import_scope",
            new=runtime_scope,
        ):
            retained = plugin_runtime_commands.retained_model_provider_options_resolver_with_runtime_import_scope(
                scoped_resolver,
                module_name="fixture_runtime",
                manifest_path="/fixture/plugin.json",
                runtime_artifact_snapshot=None,
            )
            resolved = ModelProviderOptionsResolverReference(
                provider_id=PROVIDER_ID,
                provider_plugin_id=PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                resolver=retained,
            ).resolve(object(), object())

        self.assertFalse(scope_active)
        self.assertEqual(resolved, valid_options_envelope())

    def test_registration_rejects_missing_wrong_or_low_risk_provider(self) -> None:
        cases = (
            (None, None, context_aware_handler),
            ("web.search", RiskClass.HIGH, context_aware_handler),
            (MODEL_EMBED_CAPABILITY_NAME, RiskClass.LOW, context_aware_handler),
        )
        for capability_name, risk_class, handler in cases:
            with self.subTest(capability_name=capability_name, risk_class=risk_class):
                context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
                if capability_name is not None and risk_class is not None:
                    context.provide_capability(
                        provider_id=PROVIDER_ID,
                        capability_name=capability_name,
                        risk_class=risk_class,
                        handler=handler,
                    )

                with self.assertRaises(ValueError):
                    context.declare_model_embedding_authority(
                        provider_id=PROVIDER_ID,
                        provider_class="local_runtime",
                        data_egress_class="local_process",
                        connection_type_id=CONNECTION_TYPE_ID,
                    )

                self.assertEqual(context.model_embedding_authorities, ())
                self.assertEqual(context.model_provider_option_resolvers, ())

    def test_registration_requires_exactly_one_context_aware_handler(self) -> None:
        for handler in (None, legacy_handler):
            with self.subTest(handler=handler):
                context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
                context.provide_capability(
                    provider_id=PROVIDER_ID,
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    risk_class=RiskClass.HIGH,
                    handler=handler,
                )

                with self.assertRaises(ValueError):
                    context.declare_model_embedding_authority(
                        provider_id=PROVIDER_ID,
                        provider_class="local_runtime",
                        data_egress_class="local_process",
                        connection_type_id=CONNECTION_TYPE_ID,
                    )

                self.assertEqual(context.model_embedding_authorities, ())
                self.assertEqual(context.model_provider_option_resolvers, ())

    def test_registration_rejects_invalid_options_resolver_signatures_and_duplicates(
        self,
    ) -> None:
        async def async_resolver(query: object, context: object) -> dict[str, object]:
            return valid_options_envelope()

        invalid_resolvers = (
            None,
            lambda: valid_options_envelope(),
            lambda query: valid_options_envelope(),
            lambda query, context, extra: valid_options_envelope(),
            lambda *args: valid_options_envelope(),
            async_resolver,
        )
        for resolver in invalid_resolvers:
            with self.subTest(resolver=resolver):
                context = embedding_context()
                with self.assertRaises((TypeError, ValueError)):
                    context.declare_model_provider_options(
                        provider_id=PROVIDER_ID,
                        resolver=resolver,
                    )
                self.assertEqual(context.model_embedding_authorities, ())
                self.assertEqual(context.model_provider_option_resolvers, ())

        context = embedding_context()
        context.declare_model_embedding_authority(
            provider_id=PROVIDER_ID,
            provider_class="local_runtime",
            data_egress_class="local_process",
            connection_type_id=CONNECTION_TYPE_ID,
        )
        with self.assertRaises(ValueError):
            context.declare_model_embedding_authority(
                provider_id=PROVIDER_ID,
                provider_class="local_runtime",
                data_egress_class="local_process",
                connection_type_id=CONNECTION_TYPE_ID,
            )
        context.declare_model_provider_options(
            provider_id=PROVIDER_ID,
            resolver=options_resolver,
        )
        with self.assertRaises(ValueError):
            context.declare_model_provider_options(
                provider_id=PROVIDER_ID,
                resolver=options_resolver,
            )
        self.assertEqual(len(context.model_embedding_authorities), 1)
        self.assertEqual(len(context.model_provider_option_resolvers), 1)


class ModelEmbeddingRuntimeLoadingTests(unittest.TestCase):
    def test_runtime_contract_rejects_noncanonical_embedding_sidecar_digest(self) -> None:
        manifest = PluginManifest.from_mapping(embedding_manifest(declare_runtime_artifacts=True))
        manifest_digest = "sha256:" + "a" * 64
        runtime_artifact_revision = "sha256:" + "b" * 64
        activated = ActivatedPluginManifest(
            plugin_id=PLUGIN_ID,
            name=manifest.name,
            version=manifest.version,
            manifest_path="/fixture/plugin.json",
            manifest_digest=manifest_digest,
            manifest=manifest,
            runtime_artifact_revision=runtime_artifact_revision,
        )
        context = embedding_context()
        context.declare_model_embedding_authority(
            provider_id=PROVIDER_ID,
            provider_class="local_runtime",
            data_egress_class="local_process",
            connection_type_id=CONNECTION_TYPE_ID,
        )
        context.declare_model_provider_options(
            provider_id=PROVIDER_ID,
            resolver=options_resolver,
        )
        wrong_sidecar = ProviderContractSidecarResult(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            activated_manifest_digest=manifest_digest,
            runtime_artifact_revision=runtime_artifact_revision,
            steward_plugin_id="ai.branespace.core.models",
            contract_id="model.embed.v1",
            contract_digest="sha256:" + "c" * 64,
        )

        error = contribution_publication.validate_model_embedding_runtime_contract(
            activated,
            providers=context.provider_descriptors,
            authorities=context.model_embedding_authorities,
            option_resolvers=context.model_provider_option_resolvers,
            sidecars=(wrong_sidecar,),
        )

        self.assertIsNotNone(error)
        assert error is not None
        self.assertIn("exact supported embedding contract sidecar", error)
        self.assertIn(PROVIDER_ID, error)

    def test_diagnostic_plugin_result_excludes_executable_embedding_contributions(
        self,
    ) -> None:
        self.assertNotIn(
            "model_embedding_authorities",
            {field.name for field in fields(PluginRuntimeLoadResult)},
        )
        self.assertNotIn(
            "model_provider_option_resolvers",
            {field.name for field in fields(PluginRuntimeLoadResult)},
        )

    def test_loading_publishes_one_coherent_embedding_contribution_without_calling_it(
        self,
    ) -> None:
        source = embedding_runtime_source(resolver_raises=True)
        with activated_embedding_runtime(runtime_source=source) as runtime:
            self.assertEqual(
                embedding_plugin_result(runtime).state,
                PluginRuntimeLoadState.LOADED,
            )
            self.assertEqual(len(runtime.model_embedding_authorities), 1)
            self.assertEqual(len(runtime.model_provider_option_resolvers), 1)
            self.assertEqual(len(runtime.provider_contract_sidecars), 1)
            self.assertEqual(len(runtime.model_embedding_runtime_artifact_facets), 1)
            authority = runtime.model_embedding_authorities[0]
            resolver = runtime.model_provider_option_resolvers[0]
            sidecar = runtime.provider_contract_sidecars[0]
            artifact_facet = runtime.model_embedding_runtime_artifact_facets[0]
            identity = next(
                item for item in runtime.activated_manifest_digests if item.plugin_id == PLUGIN_ID
            )

            self.assertEqual(authority.provider_id, PROVIDER_ID)
            self.assertEqual(resolver.provider_id, PROVIDER_ID)
            self.assertEqual(resolver.capability_name, MODEL_EMBED_CAPABILITY_NAME)
            self.assertEqual(sidecar.provider_id, PROVIDER_ID)
            self.assertEqual(sidecar.capability_name, MODEL_EMBED_CAPABILITY_NAME)
            self.assertEqual(sidecar.contract_id, "model.embed.v1")
            self.assertEqual(sidecar.contract_digest, MODEL_EMBED_CONTRACT_DIGEST)
            self.assertIsNotNone(identity.runtime_artifact_revision)
            self.assertEqual(sidecar.runtime_artifact_revision, identity.runtime_artifact_revision)
            self.assertIs(type(artifact_facet), ModelEmbeddingProviderRuntimeArtifactFacet)
            self.assertEqual(artifact_facet.provider_id, PROVIDER_ID)
            self.assertEqual(artifact_facet.capability_name, MODEL_EMBED_CAPABILITY_NAME)
            self.assertEqual(
                artifact_facet.runtime_artifact_revision,
                identity.runtime_artifact_revision,
            )
            self.assertEqual(
                artifact_facet.provider_artifact_digest,
                identity.runtime_artifact_revision,
            )
            self.assertEqual(artifact_facet.artifact_paths, ("embedding_runtime.py",))
            with self.assertRaises(FrozenInstanceError):
                artifact_facet.provider_artifact_digest = "sha256:" + "0" * 64  # type: ignore[misc]
            handlers = tuple(
                handler
                for handler in runtime.provider_handlers
                if handler.provider_id == PROVIDER_ID
            )
            self.assertEqual(len(handlers), 1)
            self.assertTrue(handlers[0].accepts_context)
            providers = runtime.active_capabilities.descriptors_for(MODEL_EMBED_CAPABILITY_NAME)
            self.assertEqual(len(providers), 1)
            self.assertIs(providers[0].risk_class, RiskClass.HIGH)

    def test_scoped_artifact_digest_ignores_unrelated_runtime_artifact_changes(self) -> None:
        runtime_source = embedding_runtime_source(resolver_raises=True)
        observed: list[tuple[str, str]] = []
        for unrelated_source in ("VALUE = 1\n", "VALUE = 2\n"):
            with activated_embedding_runtime(
                runtime_source=runtime_source,
                additional_runtime_sources={"unrelated.py": unrelated_source},
                provider_runtime_artifact_paths=("embedding_runtime.py",),
            ) as runtime:
                self.assertEqual(
                    embedding_plugin_result(runtime).state, PluginRuntimeLoadState.LOADED
                )
                facet = runtime.model_embedding_runtime_artifact_facets[0]
                sidecar = runtime.provider_contract_sidecars[0]
                expected = derive_provider_runtime_artifact_digest(
                    plugin_id=PLUGIN_ID,
                    provider_id=PROVIDER_ID,
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    artifacts=(runtime_artifact_file("embedding_runtime.py", runtime_source),),
                )
                self.assertEqual(facet.provider_artifact_digest, expected)
                self.assertEqual(facet.artifact_paths, ("embedding_runtime.py",))
                self.assertEqual(facet.runtime_artifact_revision, sidecar.runtime_artifact_revision)
                self.assertNotEqual(
                    facet.provider_artifact_digest,
                    facet.runtime_artifact_revision,
                )
                observed.append((facet.provider_artifact_digest, facet.runtime_artifact_revision))

        self.assertEqual(observed[0][0], observed[1][0])
        self.assertNotEqual(observed[0][1], observed[1][1])

    def test_loading_rejects_direct_callable_outside_declared_subset(self) -> None:
        handler_source = (
            "def handle(request, context):\n"
            "    raise AssertionError('embedding provider must not run during loading')\n"
        )
        resolver_source = (
            "def resolve_options(query, context):\n"
            "    raise AssertionError('options resolver must not run during loading')\n"
        )
        runtime_source = embedding_runtime_source(
            artifact_handler_module="handler_impl",
            artifact_resolver_module="resolver_impl",
        )
        cases = (
            (("embedding_runtime.py", "resolver_impl.py"), "handler"),
            (("embedding_runtime.py", "handler_impl.py"), "options resolver"),
        )
        for subset, expected_detail in cases:
            with (
                self.subTest(subset=subset),
                activated_embedding_runtime(
                    runtime_source=runtime_source,
                    additional_runtime_sources={
                        "handler_impl.py": handler_source,
                        "resolver_impl.py": resolver_source,
                    },
                    provider_runtime_artifact_paths=subset,
                ) as runtime,
            ):
                assert_embedding_contribution_rejected(self, runtime)
                self.assertEqual(runtime.model_embedding_runtime_artifact_facets, ())
                self.assertIn(expected_detail, embedding_plugin_result(runtime).detail)

    def test_loading_rejects_scoped_declarations_without_exact_provider_coverage(
        self,
    ) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(resolver_raises=True),
            provider_runtime_artifact_paths=("embedding_runtime.py",),
            declared_provider_id="ai.branespace.fixture.embedding_provider.other",
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertEqual(runtime.model_embedding_runtime_artifact_facets, ())
            self.assertIn("exactly cover", embedding_plugin_result(runtime).detail)

    def test_publication_rejects_embedding_provider_when_facet_is_missing(self) -> None:
        with (
            patch.object(
                plugin_runtime_materialization,
                "materialize_model_embedding_provider_runtime_artifact_facets",
                return_value=(),
            ),
            activated_embedding_runtime(
                runtime_source=embedding_runtime_source(resolver_raises=True)
            ) as runtime,
        ):
            assert_embedding_contribution_rejected(self, runtime)
            self.assertEqual(runtime.model_embedding_runtime_artifact_facets, ())
            self.assertIn(
                "exactly one runtime artifact facet", embedding_plugin_result(runtime).detail
            )

    def test_loading_rejects_provider_without_authority(self) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(declare_authority=False)
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertIn("authority", embedding_plugin_result(runtime).detail)

    def test_loading_rejects_provider_without_options_resolver(self) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(declare_options=False)
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertIn("options resolver", embedding_plugin_result(runtime).detail)

    def test_loading_rejects_provider_without_exact_contract_sidecar(self) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(declare_sidecar=False)
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertIn("contract", embedding_plugin_result(runtime).detail)

    def test_loading_rejects_embedding_contribution_without_artifact_revision(self) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(),
            declare_runtime_artifacts=False,
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertIn("runtime artifact", embedding_plugin_result(runtime).detail)

    def test_loading_rejects_non_context_aware_embedding_handler(self) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(context_aware_handler=False)
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertIn("validation", embedding_plugin_result(runtime).detail)

    def test_loading_rejects_composite_or_delegated_embedding_provider(self) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(
                provider_class="composite_model",
                data_egress_class="delegated",
                connection_type_id=None,
            )
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertIn("validation", embedding_plugin_result(runtime).detail)

    def test_loading_rejects_resolver_outside_verified_runtime_artifacts(self) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(external_resolver=True)
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertIn("resolver", embedding_plugin_result(runtime).detail)

    def test_loading_rejects_malformed_staged_authority_or_resolver_atomically(self) -> None:
        cases = (
            (
                "    context._model_embedding_authorities.append(object())",
                "model embedding",
            ),
            (
                "    context._model_provider_option_resolvers.append(object())",
                "model provider options",
            ),
        )
        for mutation, expected_detail in cases:
            with (
                self.subTest(mutation=mutation),
                activated_embedding_runtime(
                    runtime_source=embedding_runtime_source(staged_mutation=mutation)
                ) as runtime,
            ):
                assert_embedding_contribution_rejected(self, runtime)
                self.assertIn(expected_detail, embedding_plugin_result(runtime).detail)


def embedding_context() -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
        handler=context_aware_handler,
    )
    return context


def embedding_runtime_source(
    *,
    declare_authority: bool = True,
    declare_options: bool = True,
    declare_sidecar: bool = True,
    context_aware_handler: bool = True,
    resolver_raises: bool = False,
    external_resolver: bool = False,
    staged_mutation: str | None = None,
    provider_class: str = "local_runtime",
    data_egress_class: str = "local_process",
    connection_type_id: str | None = CONNECTION_TYPE_ID,
    artifact_handler_module: str | None = None,
    artifact_resolver_module: str | None = None,
) -> str:
    handler_parameters = "request, context" if context_aware_handler else "request"
    if artifact_handler_module is None:
        lines = [
            f"def handle({handler_parameters}):",
            "    raise AssertionError('embedding provider must not run during loading')",
            "",
        ]
    else:
        lines = [f"from {artifact_handler_module} import handle", ""]
    if external_resolver:
        lines.extend(
            [
                (
                    "from tests.integration.extensions.runtime_models."
                    "test_plugin_runtime_model_embedding_authorities import ("
                ),
                "    options_resolver as resolve_options,",
                ")",
                "",
            ]
        )
    elif artifact_resolver_module is not None:
        lines.extend([f"from {artifact_resolver_module} import resolve_options", ""])
    else:
        lines.extend(
            [
                "def resolve_options(query, context):",
                (
                    "    raise AssertionError('options resolver must not run during loading')"
                    if resolver_raises
                    else "    return {"
                ),
            ]
        )
        if not resolver_raises:
            lines.extend(
                [
                    "        'schema_id': 'model.provider_options.v1',",
                    f"        'provider_id': {PROVIDER_ID!r},",
                    f"        'capability_name': {MODEL_EMBED_CAPABILITY_NAME!r},",
                    "        'options': [{",
                    "            'model_id': 'fixture-embedding-1',",
                    "            'availability': 'available',",
                    "            'resolved_target': {",
                    "                'revision_kind': 'immutable',",
                    "                'revision_id': 'sha256:" + "3" * 64 + "',",
                    "                'dimensions': 4,",
                    "                'query_preprocessing_id': 'fixture.query.v1',",
                    "                'document_preprocessing_id': 'fixture.document.v1',",
                    "                'normalization': 'unit_l2',",
                    "            },",
                    "        }],",
                    "    }",
                ]
            )
        lines.append("")

    lines.extend(
        [
            "def register(context):",
            "    context.provide_capability(",
            f"        provider_id={PROVIDER_ID!r},",
            f"        capability_name={MODEL_EMBED_CAPABILITY_NAME!r},",
            "        risk_class='high',",
            "        handler=handle,",
            "    )",
        ]
    )
    if declare_sidecar:
        lines.extend(
            [
                "    context.declare_provider_contract(",
                f"        provider_id={PROVIDER_ID!r},",
                "        steward_plugin_id='ai.branespace.core.models',",
                "        contract_id='model.embed.v1',",
                f"        contract_digest={MODEL_EMBED_CONTRACT_DIGEST!r},",
                "    )",
            ]
        )
    if declare_authority:
        lines.extend(
            [
                "    context.declare_model_embedding_authority(",
                f"        provider_id={PROVIDER_ID!r},",
                f"        provider_class={provider_class!r},",
                f"        data_egress_class={data_egress_class!r},",
                f"        connection_type_id={connection_type_id!r},",
                "    )",
            ]
        )
    if declare_options:
        lines.extend(
            [
                "    context.declare_model_provider_options(",
                f"        provider_id={PROVIDER_ID!r},",
                "        resolver=resolve_options,",
                "    )",
            ]
        )
    if staged_mutation is not None:
        lines.append(staged_mutation)
    lines.append("")
    return "\n".join(lines)


@contextmanager
def activated_embedding_runtime(
    *,
    runtime_source: str,
    declare_runtime_artifacts: bool = True,
    additional_runtime_sources: dict[str, str] | None = None,
    provider_runtime_artifact_paths: tuple[str, ...] | None = None,
    declared_provider_id: str = PROVIDER_ID,
) -> Iterator[PluginRuntimeLoadingResult]:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = ensure_home(root / ".branespace")
        initialize_selected_core(app_home)
        source_root = root / "plugins"
        shutil.copytree(CORE_MODELS_SOURCE, source_root / "core.models")
        provider_dir = source_root / "provider.fixture"
        provider_dir.mkdir(parents=True)
        (provider_dir / "embedding_runtime.py").write_text(
            runtime_source,
            encoding="utf-8",
        )
        for relative_path, source in (additional_runtime_sources or {}).items():
            artifact_path = provider_dir / relative_path
            artifact_path.parent.mkdir(parents=True, exist_ok=True)
            artifact_path.write_text(source, encoding="utf-8")
        manifest = embedding_manifest(
            declare_runtime_artifacts=declare_runtime_artifacts,
            additional_runtime_paths=tuple((additional_runtime_sources or {}).keys()),
            provider_runtime_artifact_paths=provider_runtime_artifact_paths,
            declared_provider_id=declared_provider_id,
        )
        (provider_dir / "plugin.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        install_plugin(
            home=app_home,
            plugin_id=PLUGIN_ID,
            plugin_source_roots=(source_root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        enable_plugin(
            home=app_home,
            plugin_id=PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        activation = activate_plugin(
            home=app_home,
            plugin_id=PLUGIN_ID,
            plugin_source_roots=(source_root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        if not activation.activated:
            raise AssertionError(f"fixture activation failed: {activation.failure_detail}")

        with load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=(source_root,),
        ) as runtime:
            yield runtime


def embedding_manifest(
    *,
    declare_runtime_artifacts: bool,
    additional_runtime_paths: tuple[str, ...] = (),
    provider_runtime_artifact_paths: tuple[str, ...] | None = None,
    declared_provider_id: str = PROVIDER_ID,
) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "id": PLUGIN_ID,
        "name": "Embedding fixture provider",
        "version": "0.1.0",
        "type": "model_provider",
        "entrypoints": {"python": "embedding_runtime:register"},
        "capabilities": {
            "provides": [
                {
                    "name": MODEL_EMBED_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": "ai.branespace.core.models",
                            "contract_id": "model.embed.v1",
                            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
                        }
                    ],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if declare_runtime_artifacts:
        manifest["runtime_artifacts"] = ["embedding_runtime.py", *additional_runtime_paths]
    if provider_runtime_artifact_paths is not None:
        manifest["provider_runtime_artifacts"] = [
            {
                "provider_id": declared_provider_id,
                "capability_name": MODEL_EMBED_CAPABILITY_NAME,
                "artifact_paths": list(provider_runtime_artifact_paths),
            }
        ]
    return manifest


def runtime_artifact_file(path: str, source: str) -> RuntimeArtifactFile:
    content = source.encode("utf-8")
    return RuntimeArtifactFile(
        path=path,
        executable=False,
        size_bytes=len(content),
        content_digest="sha256:" + hashlib.sha256(content).hexdigest(),
    )


def forged_options_resolver(
    **updates: object,
) -> ModelProviderOptionsResolverReference:
    values: dict[str, object] = {
        "provider_id": PROVIDER_ID,
        "provider_plugin_id": PLUGIN_ID,
        "capability_name": MODEL_EMBED_CAPABILITY_NAME,
        "resolver": options_resolver,
    }
    values.update(updates)
    reference = object.__new__(ModelProviderOptionsResolverReference)
    for field_name, field_value in values.items():
        object.__setattr__(reference, field_name, field_value)
    return reference


def assert_embedding_contribution_rejected(
    test_case: unittest.TestCase,
    runtime: PluginRuntimeLoadingResult,
) -> None:
    test_case.assertEqual(
        embedding_plugin_result(runtime).state,
        PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
    )
    test_case.assertEqual(
        runtime.active_capabilities.descriptors_for(MODEL_EMBED_CAPABILITY_NAME),
        (),
    )
    test_case.assertEqual(runtime.provider_handlers, ())
    test_case.assertEqual(runtime.model_embedding_authorities, ())
    test_case.assertEqual(runtime.model_provider_option_resolvers, ())
    test_case.assertEqual(runtime.provider_contract_sidecars, ())
    test_case.assertEqual(runtime.model_embedding_runtime_artifact_facets, ())


def embedding_plugin_result(runtime: PluginRuntimeLoadingResult):
    return next(result for result in runtime.plugin_results if result.plugin_id == PLUGIN_ID)


if __name__ == "__main__":
    unittest.main()
