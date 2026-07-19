from __future__ import annotations

import hashlib
import inspect
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.model_embedding import bindings
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
    _copy_contract_steward,
    _write_caller_plugin,
    _write_provider_plugin,
)
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)

_OTHER_DIGEST = "sha256:" + "f" * 64
_UNRELATED_PLUGIN_ID = "ai.branespace.fixture.unrelated_embedding_provider"
_UNRELATED_PROVIDER_ID = _UNRELATED_PLUGIN_ID + ".provider"

_GENERIC_SOURCE_HASHES = {
    "resolve_model_embedding_binding": (
        "dea1ab6cbaeda5def80fe1aeba22723eee720cad897c6a7e82d76da6d7221ef7"
    ),
    "resolve_model_embedding_operation_binding": (
        "717976a8b38de61aba14c55ab31eff957c63122cd455353d18810856e84074b6"
    ),
}


class _HostileUnrelatedEntry:
    def __getattribute__(self, _name: str) -> Any:
        raise AssertionError("unrelated hostile route entry was inspected")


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

    def test_selected_manifest_source_drift_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            _, seal = _resolve_profile(fixture, runtime)
            manifest = json.loads(fixture.provider_manifest_path.read_text(encoding="utf-8"))
            manifest["name"] = "drifted provider source"
            fixture.provider_manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

            _assert_revalidation_denied(self, fixture, runtime, seal)

    def test_unrelated_valid_and_hostile_runtime_entries_do_not_deny(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
            _, seal = _resolve_profile(fixture, runtime)
            noisy_runtime = _with_unrelated_route_noise(runtime)

            bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=noisy_runtime,
                seal=seal,
            )

    def test_wrong_type_runtime_noise_is_only_inspected_statically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = _runtime(fixture)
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

                _, seal = _resolve_profile(fixture, runtime)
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

    def test_generic_binding_functions_remain_source_byte_exact(self) -> None:
        for name, expected_hash in _GENERIC_SOURCE_HASHES.items():
            with self.subTest(name=name):
                source = inspect.getsource(getattr(bindings, name)).encode("utf-8")
                self.assertEqual(hashlib.sha256(source).hexdigest(), expected_hash)


def _runtime(fixture: ModelEmbeddingProviderFixture):
    return load_plugin_runtime_providers(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
    )


def _build_profile_embedding_fixture(root: Path) -> ModelEmbeddingProviderFixture:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    _copy_contract_steward(plugin_source_root)
    provider_call_log_path = root / "model-embedding-provider-calls.log"
    provider_manifest_path = _write_provider_plugin(
        plugin_source_root,
        provider_call_log_path=provider_call_log_path,
        behavior="valid",
    )
    caller_manifest_path = _write_caller_plugin(plugin_source_root)
    caller_manifest = json.loads(caller_manifest_path.read_text(encoding="utf-8"))
    caller_manifest["entrypoints"] = {"python": "runtime:register"}
    caller_manifest["runtime_artifacts"] = ["runtime.py"]
    caller_manifest_path.write_text(
        json.dumps(caller_manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (caller_manifest_path.parent / "runtime.py").write_text(
        "def register(_context):\n    return None\n",
        encoding="utf-8",
    )
    install_enable_activate_plugin(
        app_home,
        FIXTURE_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(
        app_home,
        FIXTURE_CALLER_PLUGIN_ID,
        plugin_source_root,
    )
    return ModelEmbeddingProviderFixture(
        app_home=app_home,
        plugin_source_root=plugin_source_root,
        provider_manifest_path=provider_manifest_path,
        caller_manifest_path=caller_manifest_path,
        provider_call_log_path=provider_call_log_path,
    )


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


def _selected_provider(runtime: Any) -> ActiveCapabilityProviderDescriptor:
    return next(
        item
        for item in runtime.active_capabilities.descriptors_for(MODEL_EMBED_CAPABILITY_NAME)
        if item.provider_id == FIXTURE_PROVIDER_ID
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


def _registry_with_selected(
    selected: ActiveCapabilityProviderDescriptor,
    *,
    unrelated_provider_id: str | None = None,
) -> ActiveCapabilityRegistry:
    providers = [selected]
    if unrelated_provider_id is not None:
        providers.append(
            ActiveCapabilityProviderDescriptor(
                provider_id=unrelated_provider_id,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            )
        )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(
                plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                required_capabilities=(MODEL_EMBED_CAPABILITY_NAME,),
            ),
            ActivePluginDescriptor(plugin_id=FIXTURE_PROVIDER_PLUGIN_ID),
            ActivePluginDescriptor(plugin_id=_UNRELATED_PLUGIN_ID),
        ),
        providers=providers,
    )
    registry.seal()
    return registry


def _with_unrelated_route_noise(runtime: Any):
    selected = _selected_provider(runtime)

    def unrelated_handler(_request: Any, _context: Any) -> None:
        raise AssertionError("unrelated handler must not run")

    def unrelated_options(_query: Any, _context: Any) -> None:
        raise AssertionError("unrelated options resolver must not run")

    unrelated_sidecar = ProviderContractSidecarResult(
        provider_id=_UNRELATED_PROVIDER_ID,
        provider_plugin_id=_UNRELATED_PLUGIN_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        activated_manifest_digest=_OTHER_DIGEST,
        runtime_artifact_revision=_OTHER_DIGEST,
        steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
    )
    hostile = _HostileUnrelatedEntry()
    return replace(
        runtime,
        active_capabilities=_registry_with_selected(
            selected,
            unrelated_provider_id=_UNRELATED_PROVIDER_ID,
        ),
        activated_manifest_digests=(
            *runtime.activated_manifest_digests,
            ActivatedPluginManifestDigest(
                plugin_id=_UNRELATED_PLUGIN_ID,
                manifest_digest=_OTHER_DIGEST,
                runtime_artifact_revision=_OTHER_DIGEST,
            ),
            hostile,
        ),
        provider_handlers=(
            *runtime.provider_handlers,
            ProviderHandlerReference(
                provider_id=_UNRELATED_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                handler=unrelated_handler,
            ),
            hostile,
        ),
        provider_contract_sidecars=(
            *runtime.provider_contract_sidecars,
            unrelated_sidecar,
            hostile,
        ),
        model_embedding_authorities=(
            *runtime.model_embedding_authorities,
            ModelEmbeddingProviderAuthorityDescriptor(
                provider_id=_UNRELATED_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                provider_class="unrelated",
                data_egress_class="none",
            ),
            hostile,
        ),
        model_provider_option_resolvers=(
            *runtime.model_provider_option_resolvers,
            ModelProviderOptionsResolverReference(
                provider_id=_UNRELATED_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                resolver=unrelated_options,
            ),
            hostile,
        ),
        plugin_results=(
            *runtime.plugin_results,
            PluginRuntimeLoadResult(
                plugin_id=_UNRELATED_PLUGIN_ID,
                state=PluginRuntimeLoadState.LOADED,
                detail="unrelated",
                provider_ids=(_UNRELATED_PROVIDER_ID,),
                provider_handler_ids=(_UNRELATED_PROVIDER_ID,),
                provider_contract_sidecars=(unrelated_sidecar,),
            ),
            hostile,
        ),
    )


if __name__ == "__main__":
    unittest.main()
