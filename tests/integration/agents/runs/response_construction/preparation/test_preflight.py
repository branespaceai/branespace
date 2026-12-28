from __future__ import annotations

import asyncio
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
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
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourcePluginRecord,
)
from tests.support.plugins.catalog import (
    PLUGIN_SOURCE_ROOTS,
)
from tests.support.substrate.home import initialized_home

PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
PROVIDER_ID = "ai.branespace.provider.public_text_link_filter.default"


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


if __name__ == "__main__":
    unittest.main()
