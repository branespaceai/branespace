from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import fields
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    RuntimeRegistrationContext,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.loading import commands as plugin_runtime_commands
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from tests.support.substrate.home import initialized_home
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
                declare_local_embedding_authority(context)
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


class ModelEmbeddingRuntimeLoadingTests(unittest.TestCase):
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

    def test_loading_rejects_provider_without_authority(self) -> None:
        self.assert_rejected_source(embedding_runtime_source(declare_authority=False), "authority")

    def test_loading_rejects_provider_without_options_resolver(self) -> None:
        self.assert_rejected_source(
            embedding_runtime_source(declare_options=False), "options resolver"
        )

    def test_loading_rejects_provider_without_exact_contract_sidecar(self) -> None:
        self.assert_rejected_source(embedding_runtime_source(declare_sidecar=False), "contract")

    def test_loading_rejects_embedding_contribution_without_artifact_revision(self) -> None:
        with activated_embedding_runtime(
            runtime_source=embedding_runtime_source(),
            declare_runtime_artifacts=False,
        ) as runtime:
            assert_embedding_contribution_rejected(self, runtime)
            self.assertIn("runtime artifact", embedding_plugin_result(runtime).detail)

    def test_loading_rejects_non_context_aware_embedding_handler(self) -> None:
        self.assert_rejected_source(
            embedding_runtime_source(context_aware_handler=False), "validation"
        )

    def test_loading_rejects_composite_or_delegated_embedding_provider(self) -> None:
        self.assert_rejected_source(
            embedding_runtime_source(
                provider_class="composite_model",
                data_egress_class="delegated",
                connection_type_id=None,
            ),
            "validation",
        )

    def test_loading_rejects_resolver_outside_verified_runtime_artifacts(self) -> None:
        self.assert_rejected_source(embedding_runtime_source(external_resolver=True), "resolver")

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
            with self.subTest(mutation=mutation):
                self.assert_rejected_source(
                    embedding_runtime_source(staged_mutation=mutation), expected_detail
                )

    def assert_rejected_source(self, source: str, expected_detail: str) -> None:
        with activated_embedding_runtime(runtime_source=source) as runtime:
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


def declare_local_embedding_authority(context: RuntimeRegistrationContext) -> None:
    context.declare_model_embedding_authority(
        provider_id=PROVIDER_ID,
        provider_class="local_runtime",
        data_egress_class="local_process",
        connection_type_id=CONNECTION_TYPE_ID,
    )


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
        app_home = initialized_home(root)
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
