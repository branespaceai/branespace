from __future__ import annotations

import tempfile
import unittest
from dataclasses import FrozenInstanceError, fields, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import (
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    ResolvedConnectionType,
)
from branespace.app.services.memory.revectorizations.operator.dtos import (
    _EligibleMemoryRevectorizationEmbeddingTarget,
    _MemoryRevectorizationTargetInspectionUnavailable,
)
from branespace.app.services.memory.revectorizations.operator.queries import (
    _inspect_memory_revectorization_target_eligibility,
)
from tests.support.connections.fixtures import PLUGIN_SOURCE_ROOTS, initialized_home
from tests.support.models.ollama_runtime import (
    OLLAMA_CONNECTION_TYPE_ID,
    OLLAMA_EMBEDDING_MODEL_ID,
    OLLAMA_EMBEDDING_PROVIDER_ID,
    OLLAMA_PLUGIN_ID,
    activate_ollama_plugin,
)

OLLAMA_INFERENCE_PROVIDER_ID = "ai.branespace.provider.ollama.local"

_CONNECTION_DIGEST = "sha256:" + "a" * 64


class MemoryRevectorizationTargetInspectionTests(unittest.TestCase):
    def test_admits_exact_ollama_shaped_target_without_invoking_provider_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, runtime, resolver_calls = _ollama_runtime(Path(tmpdir))

            eligibility = _inspect_memory_revectorization_target_eligibility(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                runtime_snapshot=runtime,
                provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                model_id=OLLAMA_EMBEDDING_MODEL_ID,
            )

        self.assertIs(type(eligibility), _EligibleMemoryRevectorizationEmbeddingTarget)
        self.assertEqual(eligibility.provider_id, OLLAMA_EMBEDDING_PROVIDER_ID)
        self.assertEqual(eligibility.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(eligibility.model_id, OLLAMA_EMBEDDING_MODEL_ID)
        self.assertEqual(eligibility.capability_name, "model.embed")
        self.assertEqual(eligibility.risk_class, "high")
        self.assertEqual(eligibility.provider_class, "local_runtime")
        self.assertEqual(eligibility.data_egress_class, "local_process")
        self.assertEqual(eligibility.connection_type_id, OLLAMA_CONNECTION_TYPE_ID)
        self.assertRegex(eligibility.connection_type_digest, r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(resolver_calls, [])
        self.assertEqual(
            tuple(
                item.name
                for item in fields(eligibility)
                if callable(getattr(eligibility, item.name))
            ),
            (),
        )
        self.assertNotIn(OLLAMA_EMBEDDING_PROVIDER_ID, repr(eligibility))
        self.assertNotIn(OLLAMA_EMBEDDING_MODEL_ID, repr(eligibility))
        with self.assertRaises(FrozenInstanceError):
            eligibility.model_id = "changed"

    def test_cloud_and_saved_credentials_are_eligible_without_options_or_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, runtime, calls = _ollama_runtime(Path(tmpdir))
            authority = replace(
                _embedding_authority(runtime),
                provider_class="cloud_api",
                data_egress_class="external_provider",
            )
            runtime = replace(runtime, model_embedding_authorities=(authority,))
            with patch(
                "branespace.app.services.memory.revectorizations.operator.queries.resolve_activated_connection_type",
                return_value=_resolved_connection(
                    required=frozenset({"token"}), allowed=frozenset({"token"})
                ),
            ):
                result = _inspect_memory_revectorization_target_eligibility(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    runtime_snapshot=runtime,
                    provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                    model_id=OLLAMA_EMBEDDING_MODEL_ID,
                )
            self.assertEqual(result.provider_class, "cloud_api")
            self.assertEqual(calls, [])

    def test_rejects_null_duplicate_malformed_and_non_embedding_runtime_evidence(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, runtime, resolver_calls = _ollama_runtime(Path(tmpdir))
            authority = _embedding_authority(runtime)
            invalid_runtimes_and_provider_ids = (
                (
                    replace(
                        runtime,
                        model_embedding_authorities=(replace(authority, connection_type_id=None),),
                    ),
                    OLLAMA_EMBEDDING_PROVIDER_ID,
                ),
                (
                    replace(
                        runtime,
                        model_embedding_authorities=(authority, authority),
                    ),
                    OLLAMA_EMBEDDING_PROVIDER_ID,
                ),
                (
                    replace(runtime, model_embedding_authorities=(object(),)),
                    OLLAMA_EMBEDDING_PROVIDER_ID,
                ),
                (runtime, OLLAMA_INFERENCE_PROVIDER_ID),
                (runtime, "ai.branespace.provider.missing.embedding"),
                (replace(runtime, source_error_count=1), OLLAMA_EMBEDDING_PROVIDER_ID),
            )

            with patch(
                "branespace.app.services.memory.revectorizations.operator.queries."
                "resolve_activated_connection_type"
            ) as resolve_connection_type:
                for index, (invalid_runtime, provider_id) in enumerate(
                    invalid_runtimes_and_provider_ids
                ):
                    with (
                        self.subTest(case=index),
                        self.assertRaises(_MemoryRevectorizationTargetInspectionUnavailable),
                    ):
                        _inspect_memory_revectorization_target_eligibility(
                            home=app_home,
                            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                            runtime_snapshot=invalid_runtime,
                            provider_id=provider_id,
                            model_id=OLLAMA_EMBEDDING_MODEL_ID,
                        )

        resolve_connection_type.assert_not_called()
        self.assertEqual(resolver_calls, [])

    def test_rejects_foreign_wrong_malformed_and_duplicate_connection_evidence(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, runtime, resolver_calls = _ollama_runtime(Path(tmpdir))
            connection_cases = (
                _resolved_connection(plugin_id="ai.branespace.provider.foreign"),
                _resolved_connection(
                    connection_type_id="ai.branespace.provider.ollama.connection.other"
                ),
                object(),
                ConnectionContractResolutionError(
                    "connection type is declared by multiple activated plugins."
                ),
            )

            for index, connection_case in enumerate(connection_cases):
                with self.subTest(case=index):
                    patch_kwargs = (
                        {"side_effect": connection_case}
                        if isinstance(connection_case, Exception)
                        else {"return_value": connection_case}
                    )
                    with (
                        patch(
                            "branespace.app.services.memory.revectorizations.operator."
                            "queries.resolve_activated_connection_type",
                            **patch_kwargs,
                        ) as resolve_connection_type,
                        self.assertRaises(_MemoryRevectorizationTargetInspectionUnavailable),
                    ):
                        _inspect_memory_revectorization_target_eligibility(
                            home=app_home,
                            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                            runtime_snapshot=runtime,
                            provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                            model_id=OLLAMA_EMBEDDING_MODEL_ID,
                        )
                    resolve_connection_type.assert_called_once_with(
                        app_home,
                        PLUGIN_SOURCE_ROOTS,
                        OLLAMA_CONNECTION_TYPE_ID,
                        storage_provider=runtime_storage_provider(app_home, runtime),
                    )

        self.assertEqual(resolver_calls, [])

    def test_rejects_malformed_selectors_and_roots_before_any_inspection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, runtime, resolver_calls = _ollama_runtime(Path(tmpdir))
            invalid_calls = (
                {
                    "provider_id": " padded ",
                    "model_id": OLLAMA_EMBEDDING_MODEL_ID,
                    "plugin_source_roots": PLUGIN_SOURCE_ROOTS,
                },
                {
                    "provider_id": OLLAMA_EMBEDDING_PROVIDER_ID,
                    "model_id": " padded ",
                    "plugin_source_roots": PLUGIN_SOURCE_ROOTS,
                },
                {
                    "provider_id": OLLAMA_EMBEDDING_PROVIDER_ID,
                    "model_id": OLLAMA_EMBEDDING_MODEL_ID,
                    "plugin_source_roots": PLUGIN_SOURCE_ROOTS[0],
                },
            )
            with patch(
                "branespace.app.services.memory.revectorizations.operator.queries."
                "resolve_activated_connection_type"
            ) as resolve_connection_type:
                for index, invalid in enumerate(invalid_calls):
                    with (
                        self.subTest(case=index),
                        self.assertRaises(_MemoryRevectorizationTargetInspectionUnavailable),
                    ):
                        _inspect_memory_revectorization_target_eligibility(
                            home=app_home,
                            runtime_snapshot=runtime,
                            **invalid,
                        )

        resolve_connection_type.assert_not_called()
        self.assertEqual(resolver_calls, [])


def _ollama_runtime(tmp_path: Path):
    app_home = initialized_home(str(tmp_path))
    activate_ollama_plugin(app_home)
    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
    )
    resolver_calls: list[tuple[object, object]] = []

    def forbidden_resolver(query: object, context: object) -> object:
        resolver_calls.append((query, context))
        raise AssertionError("provider-options resolver must not run during eligibility inspection")

    references = tuple(
        ModelProviderOptionsResolverReference(
            provider_id=reference.provider_id,
            provider_plugin_id=reference.provider_plugin_id,
            capability_name=reference.capability_name,
            resolver=forbidden_resolver,
        )
        if reference.provider_id == OLLAMA_EMBEDDING_PROVIDER_ID
        else reference
        for reference in runtime.model_provider_option_resolvers
    )
    return (
        app_home,
        replace(runtime, model_provider_option_resolvers=references),
        resolver_calls,
    )


def _embedding_authority(runtime) -> ModelEmbeddingProviderAuthorityDescriptor:
    matches = tuple(
        authority
        for authority in runtime.model_embedding_authorities
        if authority.provider_id == OLLAMA_EMBEDDING_PROVIDER_ID
    )
    if len(matches) != 1:
        raise AssertionError("expected one Ollama embedding authority")
    return matches[0]


def _resolved_connection(
    *,
    plugin_id: str = OLLAMA_PLUGIN_ID,
    connection_type_id: str = OLLAMA_CONNECTION_TYPE_ID,
    required: frozenset[str] = frozenset(),
    allowed: frozenset[str] = frozenset(),
) -> ResolvedConnectionType:
    return ResolvedConnectionType(
        plugin_id=plugin_id,
        connection_type_id=connection_type_id,
        digest=_CONNECTION_DIGEST,
        settings_schema={},
        required_secret_names=required,
        allowed_secret_names=allowed,
    )


if __name__ == "__main__":
    unittest.main()
