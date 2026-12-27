from __future__ import annotations

import asyncio
import copy
import pickle
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from typing import Any
from unittest.mock import patch

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.construction.preparation import (
    preflight as preflight_module,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    SequentialResponseConstructionPreflightUnavailable,
    _resolve_sequential_response_construction_preflight,
    _revalidate_sequential_response_construction_preflight,
    _selected_sequential_response_construction_activations,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as contract,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestError,
    SourcePluginRecord,
)
from tests.support.plugins.catalog import (
    CONFORMANCE_PLUGIN_SOURCE_ROOT,
    PLUGIN_SOURCE_ROOTS,
)
from tests.support.substrate.home import initialized_home

PLUGIN_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT
PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
PROVIDER_ID = "ai.branespace.provider.public_text_link_filter.default"
STEWARD_ID = contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
_OTHER_DIGEST = "sha256:" + ("b" * 64)
_PRIVATE_CANARY = "private_canary_must_not_escape"


def _selection(*provider_ids: str) -> contract.AgentRunSequentialResponseConstructionSelection:
    return contract.AgentRunSequentialResponseConstructionSelection(
        {
            "schema_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
            "schema_version": 1,
            "operator_provider_ids": list(provider_ids),
        }
    )


class _BombCallable:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, request: object) -> object:
        del request
        self.calls += 1
        raise AssertionError("unselected bomb provider was invoked")


def _callable_handler(request: object) -> object:
    return request


async def _async_handler(request: object) -> object:
    return request


def _generator_handler(request: object):
    yield request


def _wrong_shape_handler(request: object, optional: object = None) -> object:
    del optional
    return request


class SequentialResponseConstructionPreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app_home = initialized_home(cls.enterClassContext(tempfile.TemporaryDirectory()))
        selected = cls.enterClassContext(select_core_storage(cls.app_home))
        config = selected.plugin_configuration_storage()
        runtime = selected.conversation_storage()
        command = dict(
            home=cls.app_home,
            plugin_id=PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        install_plugin(**command, plugin_source_roots=PLUGIN_SOURCE_ROOTS, storage_provider=config)
        enable_plugin(**command, storage_provider=config)
        activation = activate_plugin(
            **command, plugin_source_roots=PLUGIN_SOURCE_ROOTS, storage_provider=runtime
        )
        if not activation.activated:
            raise AssertionError("response-construction provider activation failed")
        cls.runtime = load_plugin_runtime_providers(
            home=cls.app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=runtime,
            native_stats_repository=selected.native_statistics_repository(),
            memory_native_vector_layouts=selected.memory_native_vector_layouts(),
        )
        discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        if discovery.errors or discovery.conflicts:
            raise AssertionError("response-construction source discovery failed")
        cls.records = discovery.records
        cls._mounted: list[MountedPluginRuntime] = []

    @classmethod
    def tearDownClass(cls) -> None:
        for mounted in cls._mounted:
            asyncio.run(mounted.stop())

    def test_resolves_caller_order_repeated_ordinals_and_origin_bound_sink(self) -> None:
        cli = self._resolve(_selection(PROVIDER_ID, PROVIDER_ID))
        http = self._resolve(_selection(), origin=LOCAL_HTTP_COMMAND_ORIGIN)

        self.assertEqual(
            tuple(stage.ordinal for stage in cli.operator_runtime_identities),
            (1, 2),
        )
        self.assertEqual(
            tuple(stage.provider_id for stage in cli.operator_runtime_identities),
            (PROVIDER_ID, PROVIDER_ID),
        )
        self.assertEqual(
            tuple(stage.payload["risk_class"] for stage in cli.operator_runtime_identities),
            ("high", "high"),
        )
        self.assertEqual(
            cli.display.payload["sink_adapter_id"],
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
        )
        self.assertEqual(cli.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(
            http.display.payload["sink_adapter_id"],
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
        )
        self.assertEqual(http.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(http.display.stages, ())
        self.assertEqual(http.operator_runtime_identities, ())
        self.assertEqual(
            cli.display_digest,
            contract.agent_run_sequential_response_construction_display_digest(cli.display),
        )
        self.assertNotIn(PROVIDER_ID, repr(cli))
        self.assertNotIn(str(self.app_home), repr(cli))
        self.assertFalse(hasattr(cli, "candidate"))
        self.assertFalse(hasattr(cli, "subject"))
        self.assertFalse(hasattr(cli, "configuration"))
        with self.assertRaises(ValueError):
            replace(cli, command_origin=LOCAL_HTTP_COMMAND_ORIGIN)

    def test_unselected_incomplete_callable_bomb_provider_is_inert(self) -> None:
        bomb = _BombCallable()
        bomb_plugin_id = "com.example.unselected_bomb"
        bomb_provider_id = "com.example.unselected_bomb.default"
        bomb_descriptor = ActiveCapabilityProviderDescriptor(
            provider_id=bomb_provider_id,
            provider_plugin_id=bomb_plugin_id,
            capability_name=contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
        )
        registry = _registry_with(self.runtime, bomb_descriptor)
        bomb_reference = ProviderHandlerReference(
            provider_id=bomb_provider_id,
            provider_plugin_id=bomb_plugin_id,
            capability_name=contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
            handler=bomb,
        )
        runtime = replace(
            self.runtime,
            active_capabilities=registry,
            provider_handlers=(*self.runtime.provider_handlers, bomb_reference),
        )

        evidence = self._resolve(_selection(PROVIDER_ID), runtime=runtime)

        self.assertEqual(evidence.display.stages[0].provider_id, PROVIDER_ID)
        self.assertEqual(bomb.calls, 0)

    def test_unrelated_source_runtime_and_plugin_failures_are_not_a_global_veto(self) -> None:
        baseline = self._resolve(_selection(PROVIDER_ID))
        unrelated_failure = PluginRuntimeLoadResult(
            plugin_id="com.example.unrelated_failed",
            state=PluginRuntimeLoadState.FAILED_IMPORT,
            detail=_PRIVATE_CANARY,
        )
        noisy_runtime = replace(
            self.runtime,
            plugin_results=(*self.runtime.plugin_results, unrelated_failure),
            source_error_count=1,
            source_conflict_count=1,
            lifecycle_error=_PRIVATE_CANARY,
            activation_error=_PRIVATE_CANARY,
        )

        resolved = self._resolve(_selection(PROVIDER_ID), runtime=noisy_runtime)

        self.assertEqual(resolved.display.payload, baseline.display.payload)
        self.assertEqual(resolved.display_digest, baseline.display_digest)
        self.assertNotIn(_PRIVATE_CANARY, repr(resolved))

    def test_preflight_and_operator_evidence_are_noncopyable_and_nonserializable(self) -> None:
        evidence = self._resolve(_selection(PROVIDER_ID))

        for value in (evidence, evidence.operators[0]):
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with (
                    self.subTest(value=type(value).__name__, operation=operation.__name__),
                    self.assertRaisesRegex(
                        SequentialResponseConstructionPreflightUnavailable,
                        "^sequential_response_construction_preflight_unavailable$",
                    ),
                ):
                    operation(value)

    def test_revalidation_is_current_and_extracts_exact_ordinal_activations(self) -> None:
        repeated = self._resolve(_selection(PROVIDER_ID, PROVIDER_ID))
        zero_stage = self._resolve(_selection())

        self.assertIs(
            _revalidate_sequential_response_construction_preflight(repeated),
            ConstructionAdmissionReason.CURRENT,
        )
        activations = _selected_sequential_response_construction_activations(repeated)
        self.assertEqual(len(activations), 2)
        self.assertIs(activations[0], repeated.operators[0]._activation)
        self.assertIs(activations[0], activations[1])
        self.assertIs(
            _revalidate_sequential_response_construction_preflight(zero_stage),
            ConstructionAdmissionReason.CURRENT,
        )
        self.assertEqual(
            _selected_sequential_response_construction_activations(zero_stage),
            (),
        )

    def test_revalidation_classifies_closed_display_package_and_source_drift(self) -> None:
        evidence = self._resolve(_selection(PROVIDER_ID))
        object.__setattr__(evidence, "display_digest", _OTHER_DIGEST)
        self.assertIs(
            _revalidate_sequential_response_construction_preflight(evidence),
            ConstructionAdmissionReason.IDENTITY_DRIFT,
        )

        zero_stage = self._resolve(_selection())
        object.__setattr__(
            zero_stage,
            "_package",
            replace(zero_stage._package, contract_digest=_OTHER_DIGEST),
        )
        self.assertIs(
            _revalidate_sequential_response_construction_preflight(zero_stage),
            ConstructionAdmissionReason.IDENTITY_DRIFT,
        )

        evidence = self._resolve(_selection(PROVIDER_ID))
        discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        missing = replace(
            discovery,
            records=tuple(
                record for record in discovery.records if record.manifest.id != PLUGIN_ID
            ),
        )
        with patch.object(preflight_module, "discover_source_plugins", return_value=missing):
            self.assertIs(
                _revalidate_sequential_response_construction_preflight(evidence),
                ConstructionAdmissionReason.IDENTITY_DRIFT,
            )

    def test_revalidation_classifies_selected_route_mutations_as_drift(self) -> None:
        for field_name in (
            "active_capabilities",
            "activated_manifest_digests",
            "provider_contract_sidecars",
            "plugin_results",
            "provider_handlers",
        ):
            with self.subTest(field_name=field_name):
                runtime = replace(self.runtime)
                evidence = self._resolve(_selection(PROVIDER_ID), runtime=runtime)
                if field_name == "active_capabilities":
                    provider = self._provider()
                    replacement = _registry_replacing(
                        runtime,
                        provider,
                        replace(provider, risk_class=RiskClass.LOW),
                    )
                elif field_name == "activated_manifest_digests":
                    activation = self._activation()
                    replacement = tuple(
                        replace(value, manifest_digest=_OTHER_DIGEST)
                        if value is activation
                        else value
                        for value in runtime.activated_manifest_digests
                    )
                elif field_name == "provider_contract_sidecars":
                    sidecar = self._sidecar()
                    replacement = tuple(
                        replace(value, contract_digest=_OTHER_DIGEST) if value is sidecar else value
                        for value in runtime.provider_contract_sidecars
                    )
                elif field_name == "plugin_results":
                    selected = self._load_result()
                    replacement = tuple(
                        replace(value, state=PluginRuntimeLoadState.FAILED_IMPORT)
                        if value is selected
                        else value
                        for value in runtime.plugin_results
                    )
                else:
                    replacement = (*runtime.provider_handlers, self._handler())
                object.__setattr__(runtime, field_name, replacement)
                self.assertIs(
                    _revalidate_sequential_response_construction_preflight(evidence),
                    ConstructionAdmissionReason.IDENTITY_DRIFT,
                )

    def test_revalidation_preserves_unavailable_and_ignores_unrelated_source_noise(self) -> None:
        evidence = self._resolve(_selection(PROVIDER_ID))
        with patch.object(
            preflight_module,
            "discover_source_plugins",
            side_effect=RuntimeError(_PRIVATE_CANARY),
        ):
            reason = _revalidate_sequential_response_construction_preflight(evidence)
            self.assertIs(
                reason,
                ConstructionAdmissionReason.UNAVAILABLE,
            )
            self.assertNotIn(_PRIVATE_CANARY, repr(reason))

        discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        selected_error = SourceManifestError(
            source_root=evidence._steward_record.source_root,
            manifest_path=evidence._steward_record.manifest_path,
            message=_PRIVATE_CANARY,
        )
        with patch.object(
            preflight_module,
            "discover_source_plugins",
            return_value=replace(discovery, errors=(selected_error,)),
        ):
            self.assertIs(
                _revalidate_sequential_response_construction_preflight(evidence),
                ConstructionAdmissionReason.UNAVAILABLE,
            )

        unrelated_error = replace(
            selected_error,
            manifest_path=str(PLUGIN_ROOT / "unrelated" / "plugin.json"),
        )
        with patch.object(
            preflight_module,
            "discover_source_plugins",
            return_value=replace(discovery, errors=(unrelated_error,)),
        ):
            self.assertIs(
                _revalidate_sequential_response_construction_preflight(evidence),
                ConstructionAdmissionReason.CURRENT,
            )

    def test_revalidation_linearizes_runtime_stop_and_scope_admission(self) -> None:
        stopped = self._resolve(_selection(PROVIDER_ID))
        asyncio.run(stopped._runtime_fence.mounted_runtime.stop())
        reason = _revalidate_sequential_response_construction_preflight(stopped)
        self.assertIs(reason, ConstructionAdmissionReason.IDENTITY_DRIFT)
        admitted = self._resolve(_selection(PROVIDER_ID))
        entered, release, stop_started = Event(), Event(), Event()
        discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)

        def blocked_discovery(_roots):
            entered.set()
            self.assertTrue(release.wait(2))
            return discovery

        def stop_runtime() -> None:
            stop_started.set()
            asyncio.run(admitted._runtime_fence.mounted_runtime.stop())

        with (
            patch.object(
                preflight_module,
                "discover_source_plugins",
                side_effect=blocked_discovery,
            ),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            inspection = executor.submit(
                _revalidate_sequential_response_construction_preflight, admitted
            )
            self.assertTrue(entered.wait(2))
            stopping = executor.submit(stop_runtime)
            self.assertTrue(stop_started.wait(2))
            self.assertFalse(stopping.done())
            release.set()
            self.assertIs(inspection.result(), ConstructionAdmissionReason.CURRENT)
            stopping.result()

    def test_selected_activation_extraction_rejects_malformed_evidence(self) -> None:
        evidence = self._resolve(_selection(PROVIDER_ID))
        object.__setattr__(evidence.operators[0], "_activation", object())
        with self.assertRaisesRegex(
            SequentialResponseConstructionPreflightUnavailable,
            "^sequential_response_construction_preflight_unavailable$",
        ):
            _selected_sequential_response_construction_activations(evidence)

    def test_missing_ambiguous_inactive_and_wrong_runtime_routes_fail_closed(self) -> None:
        provider = self._provider()
        handler = self._handler()
        load_result = self._load_result()
        cases: dict[str, tuple[PluginRuntimeLoadingResult, Any]] = {
            "missing provider": (self.runtime, _selection("com.example.missing")),
            "ambiguous handler": (
                replace(
                    self.runtime,
                    provider_handlers=(*self.runtime.provider_handlers, handler),
                ),
                _selection(PROVIDER_ID),
            ),
            "inactive provider": (
                _replace_load_result(
                    self.runtime,
                    replace(load_result, state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION),
                ),
                _selection(PROVIDER_ID),
            ),
            "wrong capability": (
                replace(
                    self.runtime,
                    active_capabilities=_registry_replacing(
                        self.runtime,
                        provider,
                        replace(provider, capability_name="com.example.wrong"),
                    ),
                ),
                _selection(PROVIDER_ID),
            ),
            "wrong plugin": (
                replace(
                    self.runtime,
                    active_capabilities=_registry_replacing(
                        self.runtime,
                        provider,
                        replace(provider, provider_plugin_id="com.example.wrong_plugin"),
                    ),
                ),
                _selection(PROVIDER_ID),
            ),
            "wrong risk": (
                replace(
                    self.runtime,
                    active_capabilities=_registry_replacing(
                        self.runtime,
                        provider,
                        replace(provider, risk_class=RiskClass.LOW),
                    ),
                ),
                _selection(PROVIDER_ID),
            ),
        }
        for label, (runtime, selection) in cases.items():
            with self.subTest(label=label):
                self._assert_unavailable(selection, runtime=runtime)

    def test_wrong_package_reference_sidecar_activation_and_artifact_fail_closed(self) -> None:
        wrong_package_records = _records_with_wrong_package(self.records)
        wrong_reference_records = _records_with_wrong_reference(self.records)
        sidecar = self._sidecar()
        activation = self._activation()
        cases: dict[str, tuple[PluginRuntimeLoadingResult, tuple[SourcePluginRecord, ...]]] = {
            "package": (self.runtime, wrong_package_records),
            "reference": (self.runtime, wrong_reference_records),
            "sidecar": (
                replace(
                    self.runtime,
                    provider_contract_sidecars=(
                        *tuple(
                            value
                            for value in self.runtime.provider_contract_sidecars
                            if value is not sidecar
                        ),
                        replace(sidecar, contract_digest=_OTHER_DIGEST),
                    ),
                ),
                self.records,
            ),
            "activation": (
                _replace_activation(
                    self.runtime,
                    replace(activation, manifest_digest=_OTHER_DIGEST),
                ),
                self.records,
            ),
            "artifact": (
                _replace_activation(
                    self.runtime,
                    replace(activation, runtime_artifact_revision=_OTHER_DIGEST),
                ),
                self.records,
            ),
        }
        for label, (runtime, records) in cases.items():
            with self.subTest(label=label):
                self._assert_unavailable(
                    _selection(PROVIDER_ID),
                    runtime=runtime,
                    records=records,
                )

    def test_context_async_generator_callable_and_nonexact_handler_shapes_fail_closed(self) -> None:
        cases: dict[str, object] = {
            "context": lambda request, context: (request, context),
            "async": _async_handler,
            "generator": _generator_handler,
            "callable object": _BombCallable(),
            "extra optional argument": _wrong_shape_handler,
        }
        for label, handler in cases.items():
            with self.subTest(label=label):
                reference = ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PLUGIN_ID,
                    capability_name=(
                        contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
                    ),
                    handler=handler,  # type: ignore[arg-type]
                )
                runtime = _replace_handler(self.runtime, reference)
                self._assert_unavailable(_selection(PROVIDER_ID), runtime=runtime)

    def test_invalid_origin_and_input_shapes_use_one_content_free_failure(self) -> None:
        cases: tuple[dict[str, Any], ...] = (
            {"origin": "local.other"},
            {"origin": _StringSubclass(LOCAL_CLI_COMMAND_ORIGIN)},
            {"records": list(self.records)},
        )
        for values in cases:
            with self.subTest(values=tuple(values)):
                with self.assertRaises(
                    SequentialResponseConstructionPreflightUnavailable
                ) as raised:
                    self._resolve(_selection(PROVIDER_ID), **values)
                self.assertEqual(
                    str(raised.exception),
                    "sequential_response_construction_preflight_unavailable",
                )
                self.assertNotIn(_PRIVATE_CANARY, repr(raised.exception))
                self.assertNotIn(PROVIDER_ID, repr(raised.exception))

    def _resolve(
        self,
        selection: contract.AgentRunSequentialResponseConstructionSelection,
        *,
        origin: str = LOCAL_CLI_COMMAND_ORIGIN,
        runtime: PluginRuntimeLoadingResult | None = None,
        records: tuple[SourcePluginRecord, ...] | list[SourcePluginRecord] | None = None,
    ):
        snapshot = self.runtime if runtime is None else runtime
        mounted = mount_plugin_runtime(
            home=self.app_home,
            loading_result=snapshot,
            source_roots=PLUGIN_SOURCE_ROOTS,
        )
        self._mounted.append(mounted)
        return _resolve_sequential_response_construction_preflight(
            selection=selection,
            command_origin=origin,
            source_records=self.records if records is None else records,  # type: ignore[arg-type]
            mounted_runtime=mounted,
            runtime_snapshot=snapshot,
            app_home=self.app_home,
            source_roots=PLUGIN_SOURCE_ROOTS,
        )

    def _assert_unavailable(
        self,
        selection: contract.AgentRunSequentialResponseConstructionSelection,
        *,
        runtime: PluginRuntimeLoadingResult | None = None,
        records: tuple[SourcePluginRecord, ...] | None = None,
    ) -> None:
        with self.assertRaisesRegex(
            SequentialResponseConstructionPreflightUnavailable,
            "^sequential_response_construction_preflight_unavailable$",
        ):
            self._resolve(selection, runtime=runtime, records=records)

    def _provider(self) -> ActiveCapabilityProviderDescriptor:
        return next(
            value
            for value in self.runtime.active_capabilities.descriptors()
            if value.provider_id == PROVIDER_ID
        )

    def _handler(self) -> ProviderHandlerReference:
        return next(
            value for value in self.runtime.provider_handlers if value.provider_id == PROVIDER_ID
        )

    def _sidecar(self) -> ProviderContractSidecarResult:
        return next(
            value
            for value in self.runtime.provider_contract_sidecars
            if value.provider_id == PROVIDER_ID
        )

    def _activation(self) -> ActivatedPluginManifestDigest:
        return next(
            value
            for value in self.runtime.activated_manifest_digests
            if value.plugin_id == PLUGIN_ID
        )

    def _load_result(self):
        return next(value for value in self.runtime.plugin_results if value.plugin_id == PLUGIN_ID)


class _StringSubclass(str):
    pass


def _registry_with(
    runtime: PluginRuntimeLoadingResult,
    added: ActiveCapabilityProviderDescriptor,
) -> ActiveCapabilityRegistry:
    providers = (*runtime.active_capabilities.descriptors(), added)
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(
            ActivePluginDescriptor(plugin_id)
            for plugin_id in sorted({value.provider_plugin_id for value in providers})
        ),
        providers=providers,
    )
    registry.seal()
    return registry


def _registry_replacing(
    runtime: PluginRuntimeLoadingResult,
    old: ActiveCapabilityProviderDescriptor,
    new: ActiveCapabilityProviderDescriptor,
) -> ActiveCapabilityRegistry:
    providers = tuple(
        new if value is old else value for value in runtime.active_capabilities.descriptors()
    )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(
            ActivePluginDescriptor(plugin_id)
            for plugin_id in sorted({value.provider_plugin_id for value in providers})
        ),
        providers=providers,
    )
    registry.seal()
    return registry


def _replace_load_result(runtime: PluginRuntimeLoadingResult, replacement):
    return replace(
        runtime,
        plugin_results=tuple(
            replacement if value.plugin_id == replacement.plugin_id else value
            for value in runtime.plugin_results
        ),
    )


def _replace_handler(
    runtime: PluginRuntimeLoadingResult,
    replacement: ProviderHandlerReference,
) -> PluginRuntimeLoadingResult:
    return replace(
        runtime,
        provider_handlers=tuple(
            replacement if value.provider_id == PROVIDER_ID else value
            for value in runtime.provider_handlers
        ),
    )


def _replace_activation(
    runtime: PluginRuntimeLoadingResult,
    replacement: ActivatedPluginManifestDigest,
) -> PluginRuntimeLoadingResult:
    return replace(
        runtime,
        activated_manifest_digests=tuple(
            replacement if value.plugin_id == PLUGIN_ID else value
            for value in runtime.activated_manifest_digests
        ),
    )


def _records_with_wrong_package(
    records: tuple[SourcePluginRecord, ...],
) -> tuple[SourcePluginRecord, ...]:
    steward = next(record for record in records if record.manifest.id == STEWARD_ID)
    package = next(
        value
        for value in steward.manifest.capabilities.contracts
        if value.contract_id == contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
    )
    wrong_package = replace(
        package,
        semantic_profile=replace(
            package.semantic_profile,
            document=package.semantic_profile.document + "\nwrong",
        ),
    )
    wrong_capabilities = replace(
        steward.manifest.capabilities,
        contracts=tuple(
            wrong_package if value is package else value
            for value in steward.manifest.capabilities.contracts
        ),
    )
    wrong_steward = replace(
        steward,
        manifest=replace(steward.manifest, capabilities=wrong_capabilities),
    )
    return tuple(wrong_steward if value is steward else value for value in records)


def _records_with_wrong_reference(
    records: tuple[SourcePluginRecord, ...],
) -> tuple[SourcePluginRecord, ...]:
    provider_record = next(record for record in records if record.manifest.id == PLUGIN_ID)
    provided = next(
        value
        for value in provider_record.manifest.capabilities.provides
        if value.name == contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
    )
    reference = next(
        value
        for value in provided.contract_references
        if value.contract_id == contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
    )
    wrong_reference = replace(reference, contract_digest=_OTHER_DIGEST)
    wrong_provided = replace(
        provided,
        contract_references=tuple(
            wrong_reference if value is reference else value
            for value in provided.contract_references
        ),
    )
    wrong_capabilities = replace(
        provider_record.manifest.capabilities,
        provides=tuple(
            wrong_provided if value is provided else value
            for value in provider_record.manifest.capabilities.provides
        ),
    )
    wrong_provider = replace(
        provider_record,
        manifest=replace(provider_record.manifest, capabilities=wrong_capabilities),
    )
    return tuple(wrong_provider if value is provider_record else value for value in records)


if __name__ == "__main__":
    unittest.main()
