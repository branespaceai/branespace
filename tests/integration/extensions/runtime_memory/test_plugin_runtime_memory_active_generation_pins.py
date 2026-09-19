from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import fields
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    MemoryActiveGenerationPinResolverReference,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    RuntimeRegistrationContext,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.loading import commands as plugin_runtime_commands
from branespace.app.services.extensions.runtime.loading import (
    contribution_publication,
    dtos,
    facet_normalization,
    queries,
    runtime_loading,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PLUGIN_ID = "ai.branespace.fixture.memory_pin_provider"
OBSERVE_PROVIDER_ID = "ai.branespace.fixture.memory_pin_provider.observe"
RECALL_PROVIDER_ID = "ai.branespace.fixture.memory_pin_provider.recall"
REVECTORIZE_PROVIDER_ID = "ai.branespace.fixture.memory_pin_provider.revectorize"
MANIFEST_DIGEST = "sha256:" + "a" * 64
ARTIFACT_REVISION = "sha256:" + "b" * 64
CORE_MEMORY_SOURCE = PROJECT_ROOT / "plugins" / "core.memory"


def memory_handler(request: object, context: object) -> object:
    raise AssertionError("Memory provider handler must not run during registration")


def legacy_memory_handler(request: object) -> object:
    raise AssertionError("Memory provider handler must not run during registration")


def pin_resolver(query: object, context: object) -> object:
    raise AssertionError("active-generation resolver must not run during registration")


class MemoryActiveGenerationPinRuntimeRegistrationTests(unittest.TestCase):
    def test_reference_is_separate_repr_hidden_and_uses_two_argument_envelope(self) -> None:
        expected = object()
        reference = MemoryActiveGenerationPinResolverReference(
            provider_id=OBSERVE_PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            resolver=lambda query, context: expected,
        )

        self.assertEqual(
            {field.name for field in fields(reference)},
            {"provider_id", "provider_plugin_id", "capability_name", "resolver"},
        )
        self.assertNotIn("resolver", repr(reference))
        self.assertNotIn("lambda", repr(reference))
        self.assertFalse(hasattr(reference, "__dict__"))
        self.assertIs(reference.resolve(object(), object()), expected)

    def test_registration_collects_one_resolver_for_each_exact_memory_provider(self) -> None:
        context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        for provider_id, capability_name in (
            (OBSERVE_PROVIDER_ID, MEMORY_OBSERVE_CAPABILITY_NAME),
            (RECALL_PROVIDER_ID, MEMORY_RECALL_CAPABILITY_NAME),
            (REVECTORIZE_PROVIDER_ID, MEMORY_REVECTORIZE_CAPABILITY_NAME),
        ):
            context.provide_capability(
                provider_id=provider_id,
                capability_name=capability_name,
                risk_class=RiskClass.HIGH,
                handler=memory_handler,
            )
            context.declare_memory_active_generation_pin_resolver(
                provider_id=provider_id,
                resolver=pin_resolver,
            )

        self.assertEqual(len(context.memory_active_generation_pin_resolvers), 3)
        self.assertEqual(
            tuple(
                (reference.provider_id, reference.capability_name)
                for reference in context.memory_active_generation_pin_resolvers
            ),
            (
                (OBSERVE_PROVIDER_ID, MEMORY_OBSERVE_CAPABILITY_NAME),
                (RECALL_PROVIDER_ID, MEMORY_RECALL_CAPABILITY_NAME),
                (REVECTORIZE_PROVIDER_ID, MEMORY_REVECTORIZE_CAPABILITY_NAME),
            ),
        )

        references, error = (
            facet_normalization.typed_memory_active_generation_pin_resolvers_from_context(
                context,
                providers=context.provider_descriptors,
                handlers=context.provider_handlers,
            )
        )
        self.assertIsNone(error)
        self.assertEqual(
            tuple((reference.provider_id, reference.capability_name) for reference in references),
            (
                (OBSERVE_PROVIDER_ID, MEMORY_OBSERVE_CAPABILITY_NAME),
                (RECALL_PROVIDER_ID, MEMORY_RECALL_CAPABILITY_NAME),
                (REVECTORIZE_PROVIDER_ID, MEMORY_REVECTORIZE_CAPABILITY_NAME),
            ),
        )

    def test_registration_rejects_missing_wrong_low_risk_or_legacy_provider(self) -> None:
        cases = (
            (None, None, memory_handler),
            ("web.search", RiskClass.HIGH, memory_handler),
            ("memory.unknown", RiskClass.HIGH, memory_handler),
            (MEMORY_OBSERVE_CAPABILITY_NAME, RiskClass.LOW, memory_handler),
            (MEMORY_OBSERVE_CAPABILITY_NAME, RiskClass.HIGH, None),
            (MEMORY_OBSERVE_CAPABILITY_NAME, RiskClass.HIGH, legacy_memory_handler),
        )
        for capability_name, risk_class, handler in cases:
            with self.subTest(
                capability_name=capability_name,
                risk_class=risk_class,
                handler=handler,
            ):
                context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
                if capability_name is not None and risk_class is not None:
                    context.provide_capability(
                        provider_id=OBSERVE_PROVIDER_ID,
                        capability_name=capability_name,
                        risk_class=risk_class,
                        handler=handler,
                    )

                with self.assertRaises(ValueError):
                    context.declare_memory_active_generation_pin_resolver(
                        provider_id=OBSERVE_PROVIDER_ID,
                        resolver=pin_resolver,
                    )

                self.assertEqual(context.memory_active_generation_pin_resolvers, ())

    def test_registration_rejects_invalid_signatures_and_duplicate(self) -> None:
        async def async_resolver(query: object, context: object) -> object:
            return None

        class AsyncCallableResolver:
            async def __call__(self, query: object, context: object) -> object:
                return None

        invalid_resolvers = (
            None,
            lambda: None,
            lambda query: None,
            lambda query, context, extra: None,
            lambda *args: None,
            lambda query, *, context: None,
            lambda query, context=None: None,
            async_resolver,
            AsyncCallableResolver(),
        )
        for resolver in invalid_resolvers:
            with self.subTest(resolver=resolver):
                context = _memory_context()
                with self.assertRaises((TypeError, ValueError)):
                    context.declare_memory_active_generation_pin_resolver(
                        provider_id=OBSERVE_PROVIDER_ID,
                        resolver=resolver,
                    )
                self.assertEqual(context.memory_active_generation_pin_resolvers, ())

        context = _memory_context()
        context.declare_memory_active_generation_pin_resolver(
            provider_id=OBSERVE_PROVIDER_ID,
            resolver=pin_resolver,
        )
        with self.assertRaises(ValueError):
            context.declare_memory_active_generation_pin_resolver(
                provider_id=OBSERVE_PROVIDER_ID,
                resolver=pin_resolver,
            )
        self.assertEqual(len(context.memory_active_generation_pin_resolvers), 1)

    def test_rematerialization_rejects_forgery_without_callable_equality(self) -> None:
        class ResolverWithHostileEquality:
            def __call__(self, query: object, context: object) -> object:
                return None

            def __eq__(self, other: object) -> bool:
                raise AssertionError("plugin-owned resolver equality must not execute")

        context = _memory_context()
        resolver = ResolverWithHostileEquality()
        context.declare_memory_active_generation_pin_resolver(
            provider_id=OBSERVE_PROVIDER_ID,
            resolver=resolver,
        )

        references, error = (
            facet_normalization.typed_memory_active_generation_pin_resolvers_from_context(
                context,
                providers=context.provider_descriptors,
                handlers=context.provider_handlers,
            )
        )

        self.assertIsNone(error)
        self.assertEqual(len(references), 1)
        self.assertIs(references[0].resolver, resolver)

        for field_name, value in (
            ("provider_plugin_id", "ai.branespace.fixture.other"),
            ("provider_id", "ai.branespace.fixture.missing"),
            ("capability_name", MEMORY_RECALL_CAPABILITY_NAME),
        ):
            with self.subTest(field_name=field_name):
                forged_context = _memory_context()
                forged = MemoryActiveGenerationPinResolverReference(
                    provider_id=OBSERVE_PROVIDER_ID,
                    provider_plugin_id=PLUGIN_ID,
                    capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                    resolver=pin_resolver,
                )
                object.__setattr__(forged, field_name, value)
                forged_context._memory_active_generation_pin_resolvers.append(forged)

                references, error = (
                    facet_normalization.typed_memory_active_generation_pin_resolvers_from_context(
                        forged_context,
                        providers=forged_context.provider_descriptors,
                        handlers=forged_context.provider_handlers,
                    )
                )

                self.assertEqual(references, ())
                self.assertIsNotNone(error)

    def test_retained_resolver_executes_inside_runtime_import_scope(self) -> None:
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

        def scoped_resolver(query: object, context: object) -> object:
            self.assertTrue(scope_active)
            return query

        with patch.object(plugin_runtime_commands, "runtime_import_scope", new=runtime_scope):
            retained = plugin_runtime_commands.retained_memory_active_generation_pin_resolver_with_runtime_import_scope(
                scoped_resolver,
                module_name="fixture_runtime",
                manifest_path="/fixture/plugin.json",
                runtime_artifact_snapshot=None,
            )
            query = object()
            result = retained(query, object())

        self.assertFalse(scope_active)
        self.assertIs(result, query)


class MemoryActiveGenerationPinRuntimeLoadingTests(unittest.TestCase):
    def test_loading_retains_artifact_owned_resolver_without_executing_it(self) -> None:
        with activated_memory_runtime(
            runtime_source=memory_runtime_source(resolver_raises=True)
        ) as runtime:
            plugin_result = memory_plugin_result(runtime)

            self.assertIs(plugin_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(len(runtime.memory_active_generation_pin_resolvers), 1)
            reference = runtime.memory_active_generation_pin_resolvers[0]
            self.assertEqual(reference.provider_id, OBSERVE_PROVIDER_ID)
            self.assertEqual(reference.provider_plugin_id, PLUGIN_ID)
            self.assertEqual(
                reference.capability_name,
                MEMORY_OBSERVE_CAPABILITY_NAME,
            )
            inspection = queries.runtime_inspection_from_loading_result(
                runtime,
                source_roots=(),
            )
            self.assertNotIn(
                "memory_active_generation_pin_resolvers",
                {field.name for field in fields(inspection)},
            )

    def test_loading_rejects_resolver_outside_verified_runtime_artifacts(self) -> None:
        with activated_memory_runtime(
            runtime_source=memory_runtime_source(external_resolver=True)
        ) as runtime:
            plugin_result = memory_plugin_result(runtime)

            self.assertIs(
                plugin_result.state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertIn("pin resolver", plugin_result.detail)
            self.assertEqual(runtime.memory_active_generation_pin_resolvers, ())

    def test_exact_runtime_contract_requires_artifact_and_memory_sidecar(self) -> None:
        activated = _activated_observe_provider()
        provider = _observe_provider()
        reference = MemoryActiveGenerationPinResolverReference(
            provider_id=OBSERVE_PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            resolver=pin_resolver,
        )
        sidecar = _observe_sidecar()

        self.assertIsNone(
            contribution_publication.validate_memory_active_generation_pin_runtime_contract(
                activated,
                providers=(provider,),
                resolvers=(reference,),
                sidecars=(sidecar,),
            )
        )

        self.assertIsNone(
            contribution_publication.validate_memory_active_generation_pin_runtime_contract(
                activated,
                providers=(provider,),
                resolvers=(),
                sidecars=(sidecar,),
            )
        )

        cases = (
            ((reference,), (), "sidecar"),
            (
                (reference,),
                (
                    ProviderContractSidecarResult(
                        provider_id=OBSERVE_PROVIDER_ID,
                        provider_plugin_id=PLUGIN_ID,
                        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                        activated_manifest_digest=MANIFEST_DIGEST,
                        runtime_artifact_revision=ARTIFACT_REVISION,
                        steward_plugin_id=MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
                        contract_id=MEMORY_OBSERVE_CONTRACT_ID,
                        contract_digest="sha256:" + "c" * 64,
                    ),
                ),
                "sidecar",
            ),
        )
        for resolvers, sidecars, expected in cases:
            with self.subTest(expected=expected):
                error = (
                    contribution_publication.validate_memory_active_generation_pin_runtime_contract(
                        activated,
                        providers=(provider,),
                        resolvers=resolvers,
                        sidecars=sidecars,
                    )
                )
                self.assertIsNotNone(error)
                assert error is not None
                self.assertIn(expected, error)

        missing_artifact = ActivatedPluginManifest(
            plugin_id=activated.plugin_id,
            name=activated.name,
            version=activated.version,
            manifest_path=activated.manifest_path,
            manifest_digest=activated.manifest_digest,
            manifest=activated.manifest,
            runtime_artifact_revision=None,
        )
        error = contribution_publication.validate_memory_active_generation_pin_runtime_contract(
            missing_artifact,
            providers=(provider,),
            resolvers=(reference,),
            sidecars=(sidecar,),
        )
        self.assertIsNotNone(error)
        assert error is not None
        self.assertIn("runtime artifact", error)

    def test_revectorize_resolver_requires_exact_revectorize_sidecar(self) -> None:
        activated = _activated_revectorize_provider()
        provider = _revectorize_provider()
        reference = MemoryActiveGenerationPinResolverReference(
            provider_id=REVECTORIZE_PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
            resolver=pin_resolver,
        )

        self.assertIsNone(
            contribution_publication.validate_memory_active_generation_pin_runtime_contract(
                activated,
                providers=(provider,),
                resolvers=(reference,),
                sidecars=(_revectorize_sidecar(),),
            )
        )

        wrong_sidecar = ProviderContractSidecarResult(
            provider_id=REVECTORIZE_PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
            activated_manifest_digest=MANIFEST_DIGEST,
            runtime_artifact_revision=ARTIFACT_REVISION,
            steward_plugin_id=MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=MEMORY_OBSERVE_CONTRACT_ID,
            contract_digest=MEMORY_OBSERVE_CONTRACT_DIGEST,
        )
        error = contribution_publication.validate_memory_active_generation_pin_runtime_contract(
            activated,
            providers=(provider,),
            resolvers=(reference,),
            sidecars=(wrong_sidecar,),
        )

        self.assertIsNotNone(error)
        assert error is not None
        self.assertIn("sidecar", error)

    def test_publish_retains_resolver_but_diagnostic_result_excludes_it(self) -> None:
        reference = MemoryActiveGenerationPinResolverReference(
            provider_id=OBSERVE_PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            resolver=pin_resolver,
        )
        provider = _observe_provider()
        handler = dtos.ProviderHandlerReference(
            provider_id=OBSERVE_PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            handler=memory_handler,
        )
        plugin_result = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            provider_ids=(OBSERVE_PROVIDER_ID,),
            provider_handler_ids=(OBSERVE_PROVIDER_ID,),
            provider_contract_sidecars=(_observe_sidecar(),),
        )
        contribution = contribution_publication.RuntimeContribution(
            plugin_result=plugin_result,
            active_plugin=ActivePluginDescriptor(PLUGIN_ID),
            provider_descriptors=(provider,),
            provider_handlers=(handler,),
            model_inference_authorities=(),
            model_inference_downstream_requirements=(),
            app_lifecycle_hook_descriptors=(),
            app_lifecycle_hook_handlers=(),
            provider_contract_sidecars=(_observe_sidecar(),),
            memory_active_generation_pin_resolvers=(reference,),
        )

        published = contribution_publication.publish_runtime_contributions(
            plugin_results=[plugin_result],
            active_plugins=(ActivePluginDescriptor(PLUGIN_ID),),
            contributions=[contribution],
        )

        self.assertEqual(published[11], (reference,))
        self.assertNotIn(
            "memory_active_generation_pin_resolvers",
            {field.name for field in fields(PluginRuntimeLoadResult)},
        )
        self.assertIn(
            "memory_active_generation_pin_resolvers",
            {field.name for field in fields(PluginRuntimeLoadingResult)},
        )

    def test_loader_tuple_appends_empty_pin_resolvers_without_shifting_old_indices(
        self,
    ) -> None:
        manifest = PluginManifest.from_mapping(
            {
                "id": PLUGIN_ID,
                "name": "No runtime fixture",
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {"web": "fixture.web:mount"},
                "capabilities": {"provides": [], "requires": []},
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "settings_schema": {},
                "migrations": [],
            }
        )
        activated = ActivatedPluginManifest(
            plugin_id=PLUGIN_ID,
            name=manifest.name,
            version=manifest.version,
            manifest_path="/fixture/plugin.json",
            manifest_digest=MANIFEST_DIGEST,
            manifest=manifest,
            runtime_artifact_revision=None,
        )

        loaded = runtime_loading.load_runtime_contribution(activated)

        self.assertEqual(len(loaded), 16)
        self.assertIs(loaded[0].state, PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT)
        self.assertEqual(loaded[10], ())
        self.assertEqual(loaded[11], ())
        self.assertEqual(loaded[12], ())
        self.assertEqual(loaded[13], ())
        self.assertEqual(loaded[14], ())
        self.assertEqual(loaded[15], ())


def _memory_context() -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
    context.provide_capability(
        provider_id=OBSERVE_PROVIDER_ID,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
        handler=memory_handler,
    )
    return context


def _observe_provider() -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=OBSERVE_PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
    )


def _observe_sidecar() -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=OBSERVE_PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        steward_plugin_id=MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MEMORY_OBSERVE_CONTRACT_ID,
        contract_digest=MEMORY_OBSERVE_CONTRACT_DIGEST,
    )


def _revectorize_provider() -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=REVECTORIZE_PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
    )


def _revectorize_sidecar() -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=REVECTORIZE_PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        steward_plugin_id=MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MEMORY_REVECTORIZE_CONTRACT_ID,
        contract_digest=MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    )


def _activated_observe_provider() -> ActivatedPluginManifest:
    manifest = PluginManifest.from_mapping(memory_manifest_mapping())
    return ActivatedPluginManifest(
        plugin_id=PLUGIN_ID,
        name=manifest.name,
        version=manifest.version,
        manifest_path="/fixture/plugin.json",
        manifest_digest=MANIFEST_DIGEST,
        manifest=manifest,
        runtime_artifact_revision=ARTIFACT_REVISION,
    )


def _activated_revectorize_provider() -> ActivatedPluginManifest:
    manifest = PluginManifest.from_mapping(revectorize_manifest_mapping())
    return ActivatedPluginManifest(
        plugin_id=PLUGIN_ID,
        name=manifest.name,
        version=manifest.version,
        manifest_path="/fixture/plugin.json",
        manifest_digest=MANIFEST_DIGEST,
        manifest=manifest,
        runtime_artifact_revision=ARTIFACT_REVISION,
    )


def memory_manifest_mapping() -> dict[str, object]:
    return {
        "id": PLUGIN_ID,
        "name": "Memory pin fixture",
        "version": "0.1.0",
        "type": "memory_provider",
        "entrypoints": {"python": "memory_runtime:register"},
        "runtime_artifacts": ["memory_runtime.py"],
        "capabilities": {
            "provides": [
                {
                    "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": (MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID),
                            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
                            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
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


def revectorize_manifest_mapping() -> dict[str, object]:
    manifest = memory_manifest_mapping()
    capabilities = manifest["capabilities"]
    assert isinstance(capabilities, dict)
    capabilities["provides"] = [
        {
            "name": MEMORY_REVECTORIZE_CAPABILITY_NAME,
            "risk_class": "high",
            "contract_references": [
                {
                    "steward_plugin_id": MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                    "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
                    "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
                }
            ],
        }
    ]
    return manifest


def memory_runtime_source(
    *,
    resolver_raises: bool = False,
    external_resolver: bool = False,
) -> str:
    lines = [
        "def handle(request, context):",
        "    raise AssertionError('Memory provider must not run during loading')",
        "",
    ]
    if external_resolver:
        lines.extend(
            [
                (
                    "from tests.integration.extensions.runtime_memory."
                    "test_plugin_runtime_memory_active_generation_pins import ("
                ),
                "    pin_resolver as resolve_pin,",
                ")",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "def resolve_pin(query, context):",
                (
                    "    raise AssertionError('pin resolver must not run during loading')"
                    if resolver_raises
                    else "    return {'generation_id': 'fixture-generation'}"
                ),
                "",
            ]
        )
    lines.extend(
        [
            "def register(context):",
            "    context.provide_capability(",
            f"        provider_id={OBSERVE_PROVIDER_ID!r},",
            f"        capability_name={MEMORY_OBSERVE_CAPABILITY_NAME!r},",
            "        risk_class='high',",
            "        handler=handle,",
            "    )",
            "    context.declare_provider_contract(",
            f"        provider_id={OBSERVE_PROVIDER_ID!r},",
            f"        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},",
            f"        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},",
            f"        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},",
            "    )",
            "    context.declare_memory_active_generation_pin_resolver(",
            f"        provider_id={OBSERVE_PROVIDER_ID!r},",
            "        resolver=resolve_pin,",
            "    )",
            "",
        ]
    )
    return "\n".join(lines)


@contextmanager
def activated_memory_runtime(*, runtime_source: str) -> Iterator[PluginRuntimeLoadingResult]:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = ensure_home(root / ".branespace")
        initialize_database(app_home)
        source_root = root / "plugins"
        shutil.copytree(CORE_MEMORY_SOURCE, source_root / "core.memory")
        provider_dir = source_root / "memory.fixture"
        provider_dir.mkdir(parents=True)
        (provider_dir / "memory_runtime.py").write_text(
            runtime_source,
            encoding="utf-8",
        )
        manifest = memory_manifest_mapping()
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

        yield load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=(source_root,),
        )


def memory_plugin_result(runtime: PluginRuntimeLoadingResult) -> PluginRuntimeLoadResult:
    return next(result for result in runtime.plugin_results if result.plugin_id == PLUGIN_ID)


if __name__ == "__main__":
    unittest.main()
