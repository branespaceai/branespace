from __future__ import annotations

import copy
import inspect
import pickle
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.computer.recipe import (
    ComputerSupervisorLaunchRecipe,
    validate_computer_execution_handler,
    validate_computer_resource_resolver,
)
from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.app.services.extensions.runtime.facets.computer_facets import (
    ComputerProviderRuntimeFacet,
    ComputerProviderRuntimeFacetValidationError,
    ComputerResourceResolverReference,
    materialize_computer_provider_runtime_facets,
)
from branespace.app.services.extensions.runtime.loading import (
    commands,
    contribution_materialization,
    contribution_publication,
    facet_normalization,
    queries,
    registration,
    runtime_loading,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import RuntimeArtifactFile
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

PLUGIN_ID = "ai.branespace.fixture.computer_provider"
PROVIDER_ID = "ai.branespace.fixture.computer_provider.local"
MANIFEST_DIGEST = "sha256:" + "a" * 64
OTHER_MANIFEST_DIGEST = "sha256:" + "b" * 64
ARTIFACT_REVISION = "sha256:" + "c" * 64
UNRELATED_CONTRACT_DIGEST = "sha256:" + "d" * 64


def resource_resolver() -> object:
    raise AssertionError("computer resource resolver must not run during registration")


def execution_handler(request: object, context: object) -> object:
    raise AssertionError("computer execution handler must not run in the parent process")


class ComputerRuntimeSignatureTests(unittest.TestCase):
    def test_resource_resolver_requires_exact_synchronous_zero_argument_shape(self) -> None:
        def with_argument(value: object) -> object:
            return value

        def with_default(value: object = None) -> object:
            return value

        def variadic(*values: object) -> tuple[object, ...]:
            return values

        async def coroutine() -> object:
            return object()

        def generator():
            yield object()

        async def async_generator():
            yield object()

        def forged(value: object) -> object:
            return value

        forged.__signature__ = inspect.Signature()  # type: ignore[attr-defined]

        validate_computer_resource_resolver(resource_resolver)
        for invalid in (
            object(),
            with_argument,
            with_default,
            variadic,
            coroutine,
            generator,
            async_generator,
            forged,
        ):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                validate_computer_resource_resolver(invalid)  # type: ignore[arg-type]

    def test_execution_handler_requires_exact_synchronous_two_argument_shape(self) -> None:
        def one(request: object) -> object:
            return request

        def optional(request: object, context: object = None) -> object:
            return request, context

        def extra(request: object, context: object, extra_value: object) -> object:
            return request, context, extra_value

        def variadic(*values: object) -> tuple[object, ...]:
            return values

        async def coroutine(request: object, context: object) -> object:
            return request, context

        def generator(request: object, context: object):
            yield request, context

        async def async_generator(request: object, context: object):
            yield request, context

        def forged(request: object) -> object:
            return request

        forged.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
            parameters=(
                inspect.Parameter("request", inspect.Parameter.POSITIONAL_OR_KEYWORD),
                inspect.Parameter("context", inspect.Parameter.POSITIONAL_OR_KEYWORD),
            )
        )

        validate_computer_execution_handler(execution_handler)
        for invalid in (
            object(),
            one,
            optional,
            extra,
            variadic,
            coroutine,
            generator,
            async_generator,
            forged,
        ):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                validate_computer_execution_handler(invalid)  # type: ignore[arg-type]

    def test_registration_accepts_resolver_only_and_revalidates_mutation(self) -> None:
        context = registration.RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        context.provide_capability(
            provider_id=PROVIDER_ID,
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            risk_class=RiskClass.CRITICAL,
        )
        context.declare_computer_resource_resolver(
            provider_id=PROVIDER_ID,
            resolver=resource_resolver,
        )

        resolvers, error = facet_normalization.typed_computer_resource_resolvers_from_context(
            context,
            providers=context.provider_descriptors,
        )

        self.assertIsNone(error)
        self.assertEqual(len(resolvers), 1)
        self.assertEqual(context.provider_handlers, ())
        with self.assertRaisesRegex(Exception, "already declared"):
            context.declare_computer_resource_resolver(
                provider_id=PROVIDER_ID,
                resolver=resource_resolver,
            )

        context._computer_resource_resolvers.append(object())  # type: ignore[arg-type]
        malformed, malformed_error = (
            facet_normalization.typed_computer_resource_resolvers_from_context(
                context,
                providers=context.provider_descriptors,
            )
        )
        self.assertEqual(malformed, ())
        self.assertIn("malformed computer resource resolver", malformed_error)


class ComputerRuntimeFacetTests(unittest.TestCase):
    def test_resolver_only_and_identity_only_handler_facets_are_distinct(self) -> None:
        activated = activated_computer_plugin()
        provider = computer_provider()
        resolver = computer_resolver_reference()
        sidecar = computer_sidecar()

        resolver_only = materialize_computer_provider_runtime_facets(
            activated,
            providers=(provider,),
            handlers=(),
            resolvers=(resolver,),
            sidecars=(sidecar,),
        )
        with_handler = materialize_computer_provider_runtime_facets(
            activated,
            providers=(provider,),
            handlers=(computer_handler_reference(),),
            resolvers=(resolver,),
            sidecars=(sidecar,),
            runtime_artifact_snapshot=computer_artifact_snapshot(),
            runtime_entrypoint="runtime:register",
        )

        self.assertEqual(len(resolver_only), 1)
        self.assertFalse(resolver_only[0].handler_registered)
        self.assertTrue(with_handler[0].handler_registered)
        registration = with_handler[0].handler_registration
        self.assertIsNotNone(registration)
        assert registration is not None
        recipe = with_handler[0].supervisor_launch_recipe
        self.assertIsNotNone(recipe)
        assert recipe is not None
        self.assertEqual(recipe.provider_id, PROVIDER_ID)
        self.assertEqual(recipe.provider_plugin_id, PLUGIN_ID)
        self.assertEqual(recipe.capability_name, COMPUTER_EXECUTE_CAPABILITY_NAME)
        self.assertEqual(recipe.activated_manifest_digest, MANIFEST_DIGEST)
        self.assertEqual(recipe.runtime_artifact_revision, ARTIFACT_REVISION)
        self.assertEqual(recipe.runtime_artifact_paths, ("runtime.py",))
        self.assertEqual(recipe.runtime_entrypoint, "runtime:register")
        self.assertEqual(
            recipe.contract_sidecar_identity,
            (sidecar.steward_plugin_id, sidecar.contract_id, sidecar.contract_digest),
        )
        self.assertFalse(hasattr(registration, "handler"))
        self.assertFalse(hasattr(recipe, "handler"))
        self.assertNotIn("execution_handler", repr(with_handler[0]))
        self.assertNotIn(PROVIDER_ID, repr(with_handler[0]))

    def test_exact_computer_sidecar_gate_allows_unrelated_same_provider_sidecar(self) -> None:
        activated = activated_computer_plugin()
        accepted = computer_sidecar()
        unrelated = ProviderContractSidecarResult(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            activated_manifest_digest=MANIFEST_DIGEST,
            runtime_artifact_revision=ARTIFACT_REVISION,
            steward_plugin_id="ai.branespace.fixture.other_steward",
            contract_id="computer.execute.fixture.other.v1",
            contract_digest=UNRELATED_CONTRACT_DIGEST,
        )

        facets = materialize_computer_provider_runtime_facets(
            activated,
            providers=(computer_provider(),),
            handlers=(),
            resolvers=(computer_resolver_reference(),),
            sidecars=(accepted, unrelated),
        )

        self.assertEqual(len(facets), 1)
        self.assertEqual(facets[0].contract_sidecar, accepted)

        with self.assertRaisesRegex(
            ComputerProviderRuntimeFacetValidationError,
            "exactly one accepted computer contract sidecar",
        ):
            materialize_computer_provider_runtime_facets(
                activated,
                providers=(computer_provider(),),
                handlers=(),
                resolvers=(computer_resolver_reference(),),
                sidecars=(accepted, computer_sidecar(windows=True)),
            )

    def test_artifact_and_sidecar_must_match_exact_activation(self) -> None:
        with self.assertRaisesRegex(
            ComputerProviderRuntimeFacetValidationError,
            "activated runtime artifact",
        ):
            materialize_computer_provider_runtime_facets(
                activated_computer_plugin(),
                providers=(computer_provider(),),
                handlers=(),
                resolvers=(computer_resolver_reference(),),
                sidecars=(computer_sidecar(manifest_digest=OTHER_MANIFEST_DIGEST),),
            )

        for runtime_artifacts, artifact_revision in (
            ((), ARTIFACT_REVISION),
            (("runtime.py",), None),
        ):
            with (
                self.subTest(
                    runtime_artifacts=runtime_artifacts,
                    artifact_revision=artifact_revision,
                ),
                self.assertRaises(ComputerProviderRuntimeFacetValidationError),
            ):
                materialize_computer_provider_runtime_facets(
                    activated_computer_plugin(
                        runtime_artifacts=runtime_artifacts,
                        artifact_revision=artifact_revision,
                    ),
                    providers=(computer_provider(),),
                    handlers=(),
                    resolvers=(computer_resolver_reference(),),
                    sidecars=(computer_sidecar(),),
                )

    def test_handler_launch_recipe_requires_exact_snapshot_and_entrypoint(self) -> None:
        activated = activated_computer_plugin()
        common = {
            "providers": (computer_provider(),),
            "handlers": (computer_handler_reference(),),
            "resolvers": (computer_resolver_reference(),),
            "sidecars": (computer_sidecar(),),
        }

        with self.assertRaisesRegex(
            ComputerProviderRuntimeFacetValidationError,
            "exact verified runtime artifact snapshot",
        ):
            materialize_computer_provider_runtime_facets(activated, **common)

        with self.assertRaisesRegex(
            ComputerProviderRuntimeFacetValidationError,
            "entrypoint does not match",
        ):
            materialize_computer_provider_runtime_facets(
                activated,
                **common,
                runtime_artifact_snapshot=computer_artifact_snapshot(),
                runtime_entrypoint="runtime:replacement",
            )

        mismatched_snapshot = computer_artifact_snapshot()
        object.__setattr__(mismatched_snapshot, "plugin_id", "ai.branespace.fixture.other")
        with self.assertRaisesRegex(
            ComputerProviderRuntimeFacetValidationError,
            "snapshot does not match activation",
        ):
            materialize_computer_provider_runtime_facets(
                activated,
                **common,
                runtime_artifact_snapshot=mismatched_snapshot,
                runtime_entrypoint="runtime:register",
            )

    def test_handler_callable_never_enters_generic_publication_or_inspection(self) -> None:
        facet = computer_facet(with_handler=True)
        contribution = computer_contribution((facet,))
        published = contribution_publication.publish_runtime_contributions(
            plugin_results=[contribution.plugin_result],
            active_plugins=(contribution.active_plugin,),
            contributions=[contribution],
        )

        self.assertEqual(published[2], ())
        self.assertEqual(published[13], (facet,))
        runtime = queries.PluginRuntimeLoadingResult(
            plugin_results=tuple(published[0]),
            active_capabilities=published[1],
            provider_handlers=published[2],
            provider_contract_sidecars=published[8],
            computer_provider_runtime_facets=published[13],
        )
        ready = queries.handler_ready_active_capabilities(
            runtime,
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        )
        inspection = queries.runtime_inspection_from_loading_result(
            runtime,
            source_roots=(),
        )

        self.assertEqual(ready.descriptors(), ())
        self.assertEqual(runtime.provider_handlers, ())
        self.assertEqual(runtime.provider_handler_count, 1)
        self.assertTrue(inspection.active_providers[0].handler_registered)
        self.assertTrue(inspection.active_providers[0].handler_accepts_context)
        self.assertNotIn("execution_handler", repr(runtime))

    def test_loader_replaces_verified_computer_handler_with_identity_evidence(self) -> None:
        activated = activated_computer_plugin()
        snapshot = computer_artifact_snapshot()

        def register_from_snapshot(
            entrypoint: str,
            *,
            manifest_path: str,
            context: registration.RuntimeRegistrationContext,
            runtime_artifact_snapshot: object | None = None,
        ) -> RuntimeArtifactImportProvenance:
            del entrypoint, manifest_path, runtime_artifact_snapshot
            context.provide_capability(
                provider_id=PROVIDER_ID,
                capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
                risk_class=RiskClass.CRITICAL,
                handler=execution_handler,
            )
            context.declare_computer_resource_resolver(
                provider_id=PROVIDER_ID,
                resolver=resource_resolver,
            )
            context.declare_provider_contract(
                provider_id=PROVIDER_ID,
                steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
            )
            return RuntimeArtifactImportProvenance(
                code_objects=(execution_handler.__code__, resource_resolver.__code__),
            )

        with (
            patch.object(
                runtime_loading,
                "snapshot_plugin_runtime_artifact_stage",
                return_value=snapshot,
            ),
            patch.object(
                runtime_loading,
                "verify_plugin_runtime_artifact_stage",
                return_value=snapshot,
            ),
            patch.object(runtime_loading, "run_runtime_entrypoint", register_from_snapshot),
            patch.object(
                contribution_materialization,
                "provider_contract_sidecars_for",
                return_value=((computer_sidecar(),), None),
            ),
        ):
            loaded = runtime_loading.load_runtime_contribution(
                activated,
                app_home=Path("/fixture/home"),
            )

        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(loaded[3], ())
        self.assertEqual(loaded[0].provider_handler_ids, (PROVIDER_ID,))
        self.assertEqual(len(loaded[13]), 1)
        self.assertTrue(loaded[13][0].handler_registered)
        self.assertFalse(hasattr(loaded[13][0].handler_registration, "handler"))
        self.assertEqual(
            loaded[13][0].supervisor_launch_recipe.runtime_artifact_snapshot_identity,
            (PLUGIN_ID, ARTIFACT_REVISION, ("runtime.py",)),
        )

    def test_resolver_and_facet_are_process_local_and_nonserializable(self) -> None:
        facet = computer_facet(with_handler=True)
        resolver = facet.resource_resolver
        recipe = facet.supervisor_launch_recipe
        self.assertIsNotNone(recipe)
        assert recipe is not None

        for value in (resolver, recipe, facet):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(TypeError):
                    pickle.dumps(value)
                with self.assertRaises(TypeError):
                    copy.copy(value)
                with self.assertRaises(TypeError):
                    copy.deepcopy(value)
                with self.assertRaises(TypeError):
                    asdict(value)  # type: ignore[arg-type]
        self.assertNotIn("resource_resolver", repr(facet))
        self.assertNotIn("resolver", repr(resolver).lower().replace("resolver reference", ""))
        with self.assertRaises(AttributeError):
            resolver._resolver = lambda: object()  # type: ignore[method-assign]
        with self.assertRaises(AttributeError):
            facet._provider = computer_provider(  # type: ignore[method-assign]
                "ai.branespace.fixture.computer_provider.replacement"
            )
        with self.assertRaises(AttributeError):
            recipe._runtime_entrypoint = "replacement:register"  # type: ignore[misc]

    def test_handler_and_resolver_must_originate_from_verified_artifact_code(self) -> None:
        resolver = computer_resolver_reference()
        handler = computer_handler_reference()
        matching = RuntimeArtifactImportProvenance(
            code_objects=(resource_resolver.__code__, execution_handler.__code__),
        )
        resolver_only = RuntimeArtifactImportProvenance(
            code_objects=(resource_resolver.__code__,),
        )

        self.assertIsNone(
            commands.runtime_handler_origin_error(
                provider_handlers=(handler,),
                lifecycle_handlers=(),
                computer_resource_resolvers=(resolver,),
                provenance=matching,
            )
        )
        self.assertIn(
            "provider handler must originate",
            commands.runtime_handler_origin_error(
                provider_handlers=(handler,),
                lifecycle_handlers=(),
                computer_resource_resolvers=(resolver,),
                provenance=resolver_only,
            ),
        )

    def test_host_wide_ceiling_rejects_all_257_without_resolver_calls(self) -> None:
        callback_count = 0

        def must_not_run() -> object:
            nonlocal callback_count
            callback_count += 1
            return object()

        facets = tuple(
            computer_facet(
                provider_id=f"ai.branespace.fixture.computer_provider.resource_{index}",
                resolver=must_not_run,
            )
            for index in range(COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS + 1)
        )
        accepted_contribution = computer_contribution(
            facets[:COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS]
        )
        accepted = contribution_publication.publish_runtime_contributions(
            plugin_results=[accepted_contribution.plugin_result],
            active_plugins=(accepted_contribution.active_plugin,),
            contributions=[accepted_contribution],
        )
        contribution = computer_contribution(facets)

        published = contribution_publication.publish_runtime_contributions(
            plugin_results=[contribution.plugin_result],
            active_plugins=(contribution.active_plugin,),
            contributions=[contribution],
        )

        self.assertIs(accepted[0][0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            len(accepted[13]),
            COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
        )
        self.assertIs(published[0][0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION)
        self.assertIn("mounted descriptor ceiling", published[0][0].detail)
        self.assertEqual(published[1].descriptors(), ())
        self.assertEqual(published[13], ())
        self.assertEqual(callback_count, 0)


def computer_provider(
    provider_id: str = PROVIDER_ID,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class=RiskClass.CRITICAL,
    )


def computer_resolver_reference(
    provider_id: str = PROVIDER_ID,
    *,
    resolver=resource_resolver,
) -> ComputerResourceResolverReference:
    return ComputerResourceResolverReference(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        resolver=resolver,
    )


def computer_handler_reference(provider_id: str = PROVIDER_ID) -> ProviderHandlerReference:
    return ProviderHandlerReference(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        handler=execution_handler,
    )


def computer_sidecar(
    provider_id: str = PROVIDER_ID,
    *,
    manifest_digest: str = MANIFEST_DIGEST,
    windows: bool = False,
) -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        activated_manifest_digest=manifest_digest,
        runtime_artifact_revision=ARTIFACT_REVISION,
        steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
            if windows
            else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        ),
        contract_digest=(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
            if windows
            else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
        ),
    )


def computer_artifact_snapshot() -> PluginRuntimeArtifactSnapshot:
    content = b"def register(context):\n    pass\n"
    return PluginRuntimeArtifactSnapshot(
        plugin_id=PLUGIN_ID,
        runtime_artifact_revision=ARTIFACT_REVISION,
        root_path=Path("/fixture/runtime-artifact"),
        artifacts=(
            RuntimeArtifactFile(
                path="runtime.py",
                executable=False,
                size_bytes=len(content),
                content_digest=(
                    "sha256:30fd59ddbcf0c8a71b4fc1f899efbbeac4b8b245c8924316f78c52c20a514133"
                ),
            ),
        ),
        contents=(("runtime.py", content),),
    )


def computer_launch_recipe(provider_id: str = PROVIDER_ID) -> ComputerSupervisorLaunchRecipe:
    return ComputerSupervisorLaunchRecipe(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        runtime_artifact_paths=("runtime.py",),
        runtime_entrypoint="runtime:register",
        steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    )


def computer_facet(
    provider_id: str = PROVIDER_ID,
    *,
    with_handler: bool = False,
    resolver=resource_resolver,
) -> ComputerProviderRuntimeFacet:
    return ComputerProviderRuntimeFacet(
        provider=computer_provider(provider_id),
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        contract_sidecar=computer_sidecar(provider_id),
        resource_resolver=computer_resolver_reference(provider_id, resolver=resolver),
        supervisor_launch_recipe=computer_launch_recipe(provider_id) if with_handler else None,
    )


def computer_contribution(
    facets: tuple[ComputerProviderRuntimeFacet, ...],
) -> contribution_publication.RuntimeContribution:
    providers = tuple(facet.provider for facet in facets)
    sidecars = tuple(facet.contract_sidecar for facet in facets)
    provider_ids = tuple(facet.provider_id for facet in facets)
    plugin_result = PluginRuntimeLoadResult(
        plugin_id=PLUGIN_ID,
        state=PluginRuntimeLoadState.LOADED,
        detail="runtime loaded",
        provider_ids=provider_ids,
        provider_handler_ids=tuple(
            facet.provider_id for facet in facets if facet.handler_registered
        ),
        provider_contract_sidecars=sidecars,
    )
    return contribution_publication.RuntimeContribution(
        plugin_result=plugin_result,
        active_plugin=ActivePluginDescriptor(PLUGIN_ID),
        provider_descriptors=providers,
        provider_handlers=(),
        model_inference_authorities=(),
        model_inference_downstream_requirements=(),
        app_lifecycle_hook_descriptors=(),
        app_lifecycle_hook_handlers=(),
        provider_contract_sidecars=sidecars,
        computer_provider_runtime_facets=facets,
    )


def activated_computer_plugin(
    *,
    runtime_artifacts: tuple[str, ...] = ("runtime.py",),
    artifact_revision: str | None = ARTIFACT_REVISION,
) -> ActivatedPluginManifest:
    manifest = PluginManifest.from_mapping(
        {
            "id": PLUGIN_ID,
            "name": "Computer provider fixture",
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "runtime:register"},
            "runtime_artifacts": list(runtime_artifacts),
            "capabilities": {
                "provides": [
                    {
                        "name": COMPUTER_EXECUTE_CAPABILITY_NAME,
                        "risk_class": "critical",
                        "contract_references": [
                            {
                                "steward_plugin_id": (COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
                                "contract_id": (
                                    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
                                ),
                                "contract_digest": (
                                    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
                                ),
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
            "settings_schema": {},
            "migrations": [],
        }
    )
    return ActivatedPluginManifest(
        plugin_id=PLUGIN_ID,
        name=manifest.name,
        version=manifest.version,
        manifest_path="/fixture/plugin.json",
        manifest_digest=MANIFEST_DIGEST,
        manifest=manifest,
        runtime_artifact_revision=artifact_revision,
    )


if __name__ == "__main__":
    unittest.main()
