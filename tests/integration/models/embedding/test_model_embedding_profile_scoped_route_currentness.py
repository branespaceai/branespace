from __future__ import annotations

import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadResult,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    mount_plugin_runtime,
)
from branespace.app.services.models.embedding import bindings
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
)
from tests.support.models.embedding_routes import (
    _UNRELATED_PLUGIN_ID,
    _build_profile_embedding_fixture,
    _registry_with_selected,
    _runtime,
    _selected_provider,
    _with_unrelated_route_noise,
)


class _LoggedPropertyNoise:
    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    def _read(self, field_name: str) -> str:
        self._calls.append(field_name)
        return "ai.branespace.fixture.dynamic_noise"

    @property
    def plugin_id(self) -> str:
        return self._read("plugin_id")

    @property
    def provider_id(self) -> str:
        return self._read("provider_id")

    @property
    def provider_plugin_id(self) -> str:
        return self._read("provider_plugin_id")

    @property
    def capability_name(self) -> str:
        return self._read("capability_name")

    @property
    def steward_plugin_id(self) -> str:
        return self._read("steward_plugin_id")

    @property
    def contract_id(self) -> str:
        return self._read("contract_id")

    @property
    def contract_digest(self) -> str:
        return self._read("contract_digest")


class _LoggedGetattributeNoise:
    def __init__(self, calls: list[str]) -> None:
        object.__setattr__(self, "_calls", calls)

    def __getattribute__(self, field_name: str) -> Any:
        calls = object.__getattribute__(self, "_calls")
        calls.append(field_name)
        return "ai.branespace.fixture.dynamic_noise"


class ProfileScopedModelEmbeddingRouteCurrentnessTests(unittest.TestCase):
    def test_replaced_options_resolver_is_rejected_before_any_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            selected = _selected_options_resolver(runtime)
            original_capture = bindings._capture_profile_scoped_model_embedding_route_currentness
            replacement_calls = 0

            def replacement_resolver(_query: Any, _context: Any) -> Any:
                nonlocal replacement_calls
                replacement_calls += 1
                raise AssertionError("replacement options resolver must not run")

            def capture_then_replace(**kwargs: Any) -> Any:
                route = original_capture(**kwargs)
                replacement = replace(selected, resolver=replacement_resolver)
                object.__setattr__(
                    runtime,
                    "model_provider_option_resolvers",
                    tuple(
                        replacement if candidate is selected else candidate
                        for candidate in runtime.model_provider_option_resolvers
                    ),
                )
                return route

            with (
                patch.object(
                    bindings,
                    "_capture_profile_scoped_model_embedding_route_currentness",
                    side_effect=capture_then_replace,
                ),
                self.assertRaises(bindings.ModelEmbeddingBindingError) as raised,
            ):
                _resolve_profile(fixture, runtime)

            self.assertEqual(
                str(raised.exception),
                bindings.MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
            )
            self.assertEqual(replacement_calls, 0)
            self.assertEqual(fixture.provider_call_count, 0)

    def test_route_is_captured_before_the_single_options_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            original_resolver = _selected_options_resolver(runtime)
            selected_handler = _selected_handler(runtime)
            calls: list[str] = []

            def mutate_route_during_options(query: Any, context: Any) -> Any:
                calls.append("options")
                replacement = replace(selected_handler)
                object.__setattr__(
                    runtime,
                    "provider_handlers",
                    tuple(
                        replacement if item is selected_handler else item
                        for item in runtime.provider_handlers
                    ),
                )
                return original_resolver.resolve(query, context)

            runtime = _with_options_resolver(
                runtime,
                resolver=mutate_route_during_options,
            )

            with self.assertRaises(bindings.ModelEmbeddingBindingError) as raised:
                _resolve_profile(fixture, runtime)

            self.assertEqual(
                str(raised.exception),
                bindings.MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
            )
            self.assertEqual(calls, ["options"])

    def test_success_invokes_options_once_and_revalidation_invokes_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            original_resolver = _selected_options_resolver(runtime)
            calls: list[str] = []

            def counting_resolver(query: Any, context: Any) -> Any:
                calls.append("options")
                return original_resolver.resolve(query, context)

            runtime = _with_options_resolver(runtime, resolver=counting_resolver)
            binding, seal = _resolve_profile(fixture, runtime)

            self.assertEqual(binding.provider_id, FIXTURE_PROVIDER_ID)
            self.assertEqual(calls, ["options"])

            bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                seal=seal,
            )

            self.assertEqual(calls, ["options"])

    def test_selected_handler_and_options_resolver_callable_drift_fails(self) -> None:
        cases = ("handler", "options_resolver")
        for case in cases:
            with (
                self.subTest(case=case),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_embedding_fixture(Path(tmpdir))
                runtime = _runtime(fixture)
                _, seal = _resolve_profile(fixture, runtime)

                if case == "handler":
                    selected = _selected_handler(runtime)

                    def replacement_handler(_request: Any, _context: Any) -> Any:
                        raise AssertionError("replacement handler must not run")

                    object.__setattr__(selected, "handler", replacement_handler)
                else:
                    selected = _selected_options_resolver(runtime)

                    def replacement_resolver(_query: Any, _context: Any) -> Any:
                        raise AssertionError("replacement resolver must not run")

                    object.__setattr__(selected, "resolver", replacement_resolver)

                _assert_revalidation_denied(self, fixture, runtime, seal)

    def test_selected_handler_and_options_equal_reference_replacement_fails(self) -> None:
        cases = ("handler", "options_resolver")
        for case in cases:
            with (
                self.subTest(case=case),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_embedding_fixture(Path(tmpdir))
                runtime = _runtime(fixture)
                _, seal = _resolve_profile(fixture, runtime)

                if case == "handler":
                    selected = _selected_handler(runtime)
                    replacement = replace(selected)
                    runtime = replace(
                        runtime,
                        provider_handlers=tuple(
                            replacement if item is selected else item
                            for item in runtime.provider_handlers
                        ),
                    )
                else:
                    selected = _selected_options_resolver(runtime)
                    replacement = replace(selected)
                    runtime = replace(
                        runtime,
                        model_provider_option_resolvers=tuple(
                            replacement if item is selected else item
                            for item in runtime.model_provider_option_resolvers
                        ),
                    )

                _assert_revalidation_denied(self, fixture, runtime, seal)

    def test_selected_static_runtime_route_replacement_fails(self) -> None:
        cases = (
            "provider",
            "authority",
            "caller_activation",
            "provider_activation",
            "sidecar",
            "load_result",
        )
        for case in cases:
            with (
                self.subTest(case=case),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_embedding_fixture(Path(tmpdir))
                runtime = _runtime(fixture)
                _, seal = _resolve_profile(fixture, runtime)

                if case == "provider":
                    selected = _selected_provider(runtime)
                    runtime = replace(
                        runtime,
                        active_capabilities=_registry_with_selected(
                            replace(selected),
                        ),
                    )
                elif case == "authority":
                    selected = _selected_authority(runtime)
                    runtime = replace(
                        runtime,
                        model_embedding_authorities=tuple(
                            replace(selected) if item is selected else item
                            for item in runtime.model_embedding_authorities
                        ),
                    )
                elif case in {"caller_activation", "provider_activation"}:
                    selected_plugin_id = (
                        FIXTURE_CALLER_PLUGIN_ID
                        if case == "caller_activation"
                        else FIXTURE_PROVIDER_PLUGIN_ID
                    )
                    selected = _selected_activation(runtime, selected_plugin_id)
                    runtime = replace(
                        runtime,
                        activated_manifest_digests=tuple(
                            replace(selected) if item is selected else item
                            for item in runtime.activated_manifest_digests
                        ),
                    )
                elif case == "sidecar":
                    selected = _selected_sidecar(runtime)
                    runtime = replace(
                        runtime,
                        provider_contract_sidecars=tuple(
                            replace(selected) if item is selected else item
                            for item in runtime.provider_contract_sidecars
                        ),
                    )
                else:
                    selected = _selected_load_result(runtime)
                    runtime = replace(
                        runtime,
                        plugin_results=tuple(
                            replace(selected) if item is selected else item
                            for item in runtime.plugin_results
                        ),
                    )

                _assert_revalidation_denied(self, fixture, runtime, seal)

    def test_unpublished_runtime_cannot_resolve_profile_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = replace(_runtime(fixture), _publication_metadata=None)
            calls = []
            runtime = _with_options_resolver(
                runtime, resolver=lambda _query, _context: calls.append("options")
            )
            with self.assertRaises(bindings.ModelEmbeddingBindingError):
                _resolve_profile(fixture, runtime)
            self.assertEqual(calls, [])

    def test_unrelated_valid_and_hostile_runtime_entries_do_not_deny(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            noisy_runtime = _with_unrelated_route_noise(runtime)
            _, seal = _resolve_profile(fixture, noisy_runtime)

            bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=noisy_runtime,
                seal=seal,
            )
            _assert_revalidation_denied(self, fixture, replace(noisy_runtime), seal)

    def test_wrong_type_runtime_noise_is_only_inspected_statically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            mounted = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=runtime,
                source_roots=(fixture.plugin_source_root,),
            )
            self.assertIsNone(mounted._published_currentness)
            calls: list[str] = []
            noise = (_LoggedPropertyNoise(calls), _LoggedGetattributeNoise(calls))
            tuple_fields = (
                "activated_manifest_digests",
                "provider_contract_sidecars",
                "provider_handlers",
                "plugin_results",
                "model_embedding_authorities",
                "model_provider_option_resolvers",
            )
            originals = {
                field_name: object.__getattribute__(runtime, field_name)
                for field_name in tuple_fields
            }
            selected_load_result = next(
                result
                for result in runtime.plugin_results
                if result.plugin_id == FIXTURE_PROVIDER_PLUGIN_ID
            )
            original_nested_sidecars = selected_load_result.provider_contract_sidecars
            try:
                for field_name in tuple_fields:
                    object.__setattr__(
                        runtime,
                        field_name,
                        (*originals[field_name], *noise),
                    )
                object.__setattr__(
                    selected_load_result,
                    "provider_contract_sidecars",
                    (*original_nested_sidecars, *noise),
                )

                _, seal = bindings._resolve_profile_scoped_model_embedding_operation_binding(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime,
                    caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                    provider_id=FIXTURE_PROVIDER_ID,
                    model_id=FIXTURE_MODEL_ID,
                    host_revalidate=lambda: None,
                    mounted_runtime=mounted,
                )
                bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime,
                    seal=seal,
                )
            finally:
                for field_name, original in originals.items():
                    object.__setattr__(runtime, field_name, original)
                object.__setattr__(
                    selected_load_result,
                    "provider_contract_sidecars",
                    original_nested_sidecars,
                )
                asyncio.run(mounted.stop())

            self.assertEqual(calls, [])
            self.assertEqual(fixture.provider_call_count, 0)

    def test_global_source_uncertainty_denies_revalidation(self) -> None:
        for field_name in ("source_error_count", "source_conflict_count"):
            with (
                self.subTest(field_name=field_name),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_embedding_fixture(Path(tmpdir))
                runtime = _runtime(fixture)
                _, seal = _resolve_profile(fixture, runtime)
                uncertain = replace(runtime, **{field_name: 1})

                _assert_revalidation_denied(self, fixture, uncertain, seal)

    def test_duplicate_selected_provider_id_across_plugins_denies_before_callback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            original_resolver = _selected_options_resolver(runtime)
            calls: list[str] = []

            def counting_resolver(query: Any, context: Any) -> Any:
                calls.append("options")
                return original_resolver.resolve(query, context)

            runtime = _with_options_resolver(runtime, resolver=counting_resolver)
            registry = _registry_with_selected(
                _selected_provider(runtime),
                unrelated_provider_id="ai.branespace.fixture.decoy",
            )
            duplicate = ActiveCapabilityProviderDescriptor(
                provider_id=FIXTURE_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            )
            registry._descriptors_by_capability[MODEL_EMBED_CAPABILITY_NAME].add(  # noqa: SLF001
                duplicate
            )
            runtime = replace(runtime, active_capabilities=registry)

            with self.assertRaises(bindings.ModelEmbeddingBindingError):
                _resolve_profile(fixture, runtime)

            self.assertEqual(calls, [])

    def test_generic_bindings_preserve_the_selected_profile_target_without_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            expected, _ = _resolve_profile(fixture, runtime)
            arguments = dict(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
                storage_provider=runtime._publication_metadata.storage_provider,
            )
            resolved = bindings.resolve_model_embedding_binding(**arguments)
            operation = bindings.resolve_model_embedding_operation_binding(**arguments)
            self.assertEqual(resolved.binding.digest, expected.digest)
            self.assertEqual(operation.digest, expected.digest)
            self.assertEqual(fixture.provider_call_count, 0)


def _resolve_profile(fixture: ModelEmbeddingProviderFixture, runtime: Any):
    return bindings._resolve_profile_scoped_model_embedding_operation_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        host_revalidate=lambda: None,
    )


def _assert_revalidation_denied(
    test_case: unittest.TestCase,
    fixture: ModelEmbeddingProviderFixture,
    runtime: Any,
    seal: Any,
) -> None:
    with test_case.assertRaises(bindings.ModelEmbeddingBindingError) as raised:
        bindings._revalidate_profile_scoped_model_embedding_operation_binding(
            plugin_source_roots=(fixture.plugin_source_root,),
            runtime_snapshot=runtime,
            seal=seal,
        )
    test_case.assertEqual(
        str(raised.exception),
        bindings.MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
    )


def _selected_authority(runtime: Any) -> ModelEmbeddingProviderAuthorityDescriptor:
    return next(
        item
        for item in runtime.model_embedding_authorities
        if item.provider_id == FIXTURE_PROVIDER_ID
    )


def _selected_activation(
    runtime: Any,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    return next(item for item in runtime.activated_manifest_digests if item.plugin_id == plugin_id)


def _selected_sidecar(runtime: Any) -> ProviderContractSidecarResult:
    return next(
        item
        for item in runtime.provider_contract_sidecars
        if item.provider_id == FIXTURE_PROVIDER_ID
    )


def _selected_handler(runtime: Any) -> ProviderHandlerReference:
    return next(
        item
        for item in runtime.provider_handlers
        if item.provider_id == FIXTURE_PROVIDER_ID
        and item.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )


def _selected_options_resolver(runtime: Any) -> ModelProviderOptionsResolverReference:
    return next(
        item
        for item in runtime.model_provider_option_resolvers
        if item.provider_id == FIXTURE_PROVIDER_ID
        and item.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )


def _selected_load_result(runtime: Any) -> PluginRuntimeLoadResult:
    return next(
        item for item in runtime.plugin_results if item.plugin_id == FIXTURE_PROVIDER_PLUGIN_ID
    )


def _with_options_resolver(runtime: Any, *, resolver: Any):
    selected = _selected_options_resolver(runtime)
    replacement = ModelProviderOptionsResolverReference(
        provider_id=selected.provider_id,
        provider_plugin_id=selected.provider_plugin_id,
        capability_name=selected.capability_name,
        resolver=resolver,
    )
    return replace(
        runtime,
        model_provider_option_resolvers=tuple(
            replacement if item is selected else item
            for item in runtime.model_provider_option_resolvers
        ),
    )


if __name__ == "__main__":
    unittest.main()
