from __future__ import annotations

import copy
import json
import pickle
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.runs.memory_aware.bindings import (
    AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON,
    _AgentRunMemoryAwareOuterPrebinding,
    _AgentRunMemoryAwareOuterPrebindingUnavailable,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadState,
    mount_plugin_runtime,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.model_context.contracts import CONTEXT_COMPACT_CAPABILITY
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.support.agents.memory_aware.outer import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    _activation,
    _build_fixture,
    _memory_aware_requirement,
    _prepare,
    _zero_lane_binding,
)
from tests.support.substrate.home import initialized_home

UNAVAILABLE = AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON


class MemoryAwareAgentOuterPrebindingTests(unittest.TestCase):
    def test_real_agent_and_terminal_model_evidence_seals_without_memory_or_provider_calls(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            prebinding = _prepare(fixture)

            self.assertIs(type(prebinding), _AgentRunMemoryAwareOuterPrebinding)
            prebinding._revalidate_currentness()
            binding = _zero_lane_binding(fixture)
            prebinding._revalidate_outer_binding_roles(binding)
            prebinding._revalidate_memory_plan_caller_activation(
                _activation(fixture, AGENT_PLUGIN_ID)
            )

            registry = fixture.runtime.active_capabilities
            self.assertEqual(
                registry.required_by_plugin(AGENT_PLUGIN_ID),
                (MODEL_INFER_CAPABILITY_NAME,),
            )
            self.assertFalse(
                registry.plugin_requires(AGENT_PLUGIN_ID, MEMORY_RECALL_CAPABILITY_NAME)
            )
            self.assertFalse(
                registry.plugin_requires(AGENT_PLUGIN_ID, MEMORY_OBSERVE_CAPABILITY_NAME)
            )
            self.assertEqual(
                tuple(
                    sidecar.capability_name
                    for sidecar in fixture.runtime.provider_contract_sidecars
                ),
                (MODEL_INFER_CAPABILITY_NAME,),
            )
            self.assertFalse(fixture.call_log.exists())

    def test_unrelated_contract_component_conflict_does_not_poison_selected_route(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(
                Path(tmpdir),
                include_unrelated_contract_conflict=True,
            )
            discovery = discover_source_plugins((fixture.source_root,))
            full_catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)

            self.assertEqual(discovery.errors, ())
            self.assertEqual(discovery.conflicts, ())
            self.assertFalse(full_catalog.structurally_valid())
            model_record = next(
                record for record in discovery.records if record.manifest.id == MODEL_PLUGIN_ID
            )
            self.assertEqual(len(model_record.manifest.capabilities.contracts), 2)
            self.assertEqual(fixture.runtime.source_error_count, 0)
            self.assertEqual(fixture.runtime.source_conflict_count, 0)
            self.assertIs(
                next(
                    result.state
                    for result in fixture.runtime.plugin_results
                    if result.plugin_id == MODEL_PLUGIN_ID
                ),
                PluginRuntimeLoadState.LOADED,
            )

            prebinding = _prepare(fixture)
            prebinding._revalidate_currentness()
            self.assertFalse(fixture.call_log.exists())

    def test_host_home_source_and_mounted_loading_generation_must_match_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_fixture(root)
            other_root = root / "other_plugins"
            other_root.mkdir()
            copied_stage_home = initialized_home(root / "copied_stage_home")
            shutil.copytree(
                fixture.app_home / "runtime_artifacts",
                copied_stage_home / "runtime_artifacts",
            )

            cases = (
                {"home": root / "other_home"},
                {"home": copied_stage_home},
                {"plugin_source_roots": (other_root,)},
                {"mounted_runtime": object()},
            )
            for changes in cases:
                with (
                    self.subTest(changes=tuple(changes)),
                    self.assertRaisesRegex(
                        _AgentRunMemoryAwareOuterPrebindingUnavailable,
                        f"^{UNAVAILABLE}$",
                    ),
                ):
                    _prepare(fixture, **changes)

            prebinding = _prepare(fixture)
            original_loading_result = fixture.mounted_runtime._loading_result
            fixture.mounted_runtime._loading_result = replace(fixture.runtime)
            try:
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{UNAVAILABLE}$",
                ):
                    prebinding._revalidate_currentness()
            finally:
                fixture.mounted_runtime._loading_result = original_loading_result

    def test_exact_mounted_runtime_seam_returns_sealed_agent_activation_by_identity(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_fixture(root)
            prebinding = _prepare(fixture)
            roots = (fixture.source_root,)

            activation = prebinding._caller_activation_for_exact_mounted_runtime(
                mounted_runtime=fixture.mounted_runtime,
                app_home=fixture.app_home,
                source_roots=roots,
            )
            self.assertIs(activation, _activation(fixture, AGENT_PLUGIN_ID))
            source_alias = root / "source_alias"
            source_alias.symlink_to(fixture.source_root, target_is_directory=True)
            self.assertIs(
                prebinding._caller_activation_for_exact_mounted_runtime(
                    mounted_runtime=fixture.mounted_runtime,
                    app_home=fixture.app_home,
                    source_roots=(source_alias,),
                ),
                activation,
            )

            equivalent_mount = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=fixture.runtime,
                source_roots=roots,
            )
            cases = (
                {
                    "mounted_runtime": equivalent_mount,
                    "app_home": fixture.app_home,
                    "source_roots": roots,
                },
                {
                    "mounted_runtime": fixture.mounted_runtime,
                    "app_home": root / "other_home",
                    "source_roots": roots,
                },
                {
                    "mounted_runtime": fixture.mounted_runtime,
                    "app_home": fixture.app_home,
                    "source_roots": (root / "other_plugins",),
                },
            )
            for arguments in cases:
                with (
                    self.subTest(arguments=tuple(arguments)),
                    self.assertRaisesRegex(
                        _AgentRunMemoryAwareOuterPrebindingUnavailable,
                        f"^{UNAVAILABLE}$",
                    ),
                ):
                    prebinding._caller_activation_for_exact_mounted_runtime(**arguments)

            original_loading_result = fixture.mounted_runtime._loading_result
            fixture.mounted_runtime._loading_result = replace(fixture.runtime)
            try:
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{UNAVAILABLE}$",
                ):
                    prebinding._caller_activation_for_exact_mounted_runtime(
                        mounted_runtime=fixture.mounted_runtime,
                        app_home=fixture.app_home,
                        source_roots=roots,
                    )
            finally:
                fixture.mounted_runtime._loading_result = original_loading_result

    def test_exact_mounted_generation_accepts_more_than_sixty_four_source_roots(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_fixture(root)
            extra_roots = tuple(root / f"empty_plugins_{index}" for index in range(64))
            for extra_root in extra_roots:
                extra_root.mkdir()
            source_roots = (fixture.source_root, *extra_roots)
            mounted = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=fixture.runtime,
                source_roots=source_roots,
            )

            prebinding = _prepare(
                fixture,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted,
            )
            prebinding._revalidate_currentness()

    def test_hostile_source_root_inputs_are_masked_to_fixed_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            for source_roots in (
                _HostileSourceRootIterable(),
                (_HostileSourceRootPath(),),
            ):
                with (
                    self.subTest(source_roots=type(source_roots).__name__),
                    self.assertRaisesRegex(
                        _AgentRunMemoryAwareOuterPrebindingUnavailable,
                        f"^{UNAVAILABLE}$",
                    ),
                ):
                    _prepare(fixture, plugin_source_roots=source_roots)

    def test_selected_model_provider_id_uses_profile_identifier_invariant(self) -> None:
        valid_255_byte_id = "p." + "a" * 253
        cases = (
            ("fixture:invalid-model-provider", False),
            (valid_255_byte_id, True),
            ("p." + "a" * 254, False),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            for index, (provider_id, accepted) in enumerate(cases):
                with self.subTest(provider_id_bytes=len(provider_id.encode()), accepted=accepted):
                    fixture = _build_fixture(
                        root / f"case_{index}",
                        model_provider_id=provider_id,
                    )
                    if accepted:
                        prebinding = _prepare(fixture, model_provider_id=provider_id)
                        prebinding._revalidate_currentness()
                    else:
                        with self.assertRaisesRegex(
                            _AgentRunMemoryAwareOuterPrebindingUnavailable,
                            f"^{UNAVAILABLE}$",
                        ):
                            _prepare(fixture, model_provider_id=provider_id)

    def test_model_connection_type_uses_profile_identifier_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            authority = next(
                item
                for item in fixture.runtime.model_inference_authorities
                if item.provider_id == MODEL_PROVIDER_ID
            )
            valid_255_byte_id = "c." + "a" * 253
            cases = (
                ("fixture:invalid-connection", False),
                (valid_255_byte_id, True),
                ("c." + "a" * 254, False),
            )
            for connection_type_id, accepted in cases:
                with self.subTest(
                    connection_type_id_bytes=len(connection_type_id.encode()),
                    accepted=accepted,
                ):
                    runtime = replace(
                        fixture.runtime,
                        model_inference_authorities=(
                            replace(authority, connection_type_id=connection_type_id),
                        ),
                    )
                    mounted = mount_plugin_runtime(
                        home=fixture.app_home,
                        loading_result=runtime,
                        source_roots=(fixture.source_root,),
                    )
                    if accepted:
                        prebinding = _prepare(fixture, mounted_runtime=mounted)
                        prebinding._revalidate_currentness()
                    else:
                        with self.assertRaisesRegex(
                            _AgentRunMemoryAwareOuterPrebindingUnavailable,
                            f"^{UNAVAILABLE}$",
                        ):
                            _prepare(fixture, mounted_runtime=mounted)

    def test_agent_requires_only_global_model_infer_and_one_memory_aware_requirement(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            requirement = _memory_aware_requirement(fixture)
            model_only = AgentRunModelRequirementDescriptor(
                provider_id=AGENT_PROVIDER_ID,
                provider_plugin_id=AGENT_PLUGIN_ID,
            )
            missing_requirement = replace(
                fixture.runtime,
                agent_run_memory_aware_requirements=(),
            )
            dual_requirement = replace(
                fixture.runtime,
                agent_run_model_requirements=(model_only,),
            )
            widened_registry = _registry_with_agent_requirements(
                fixture.runtime,
                (
                    MODEL_INFER_CAPABILITY_NAME,
                    MEMORY_RECALL_CAPABILITY_NAME,
                ),
            )
            widened_requirement = replace(
                fixture.runtime,
                active_capabilities=widened_registry,
                agent_run_memory_aware_requirements=(requirement,),
            )

            for runtime in (missing_requirement, dual_requirement, widened_requirement):
                mounted = mount_plugin_runtime(
                    home=fixture.app_home,
                    loading_result=runtime,
                    source_roots=(fixture.source_root,),
                )
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{UNAVAILABLE}$",
                ):
                    _prepare(fixture, mounted_runtime=mounted)

    def test_separate_compaction_dependency_requires_its_exact_contract(self) -> None:
        for declared in (True, False):
            with self.subTest(declared=declared), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(Path(tmpdir), compaction_contract=declared)
                if declared:
                    prebinding = _prepare(fixture)
                    prebinding._revalidate_currentness()
                    prebinding._revalidate_outer_binding_roles(_zero_lane_binding(fixture))
                    expected = (CONTEXT_COMPACT_CAPABILITY, MODEL_INFER_CAPABILITY_NAME)
                    for requirements in (
                        (CONTEXT_COMPACT_CAPABILITY,),
                        (MODEL_INFER_CAPABILITY_NAME,),
                        (*expected, MEMORY_RECALL_CAPABILITY_NAME),
                        (*expected, MEMORY_OBSERVE_CAPABILITY_NAME),
                        (*expected, "fixture.unrelated"),
                    ):
                        with self.subTest(requirements=requirements):
                            runtime = replace(
                                fixture.runtime,
                                active_capabilities=_registry_with_agent_requirements(
                                    fixture.runtime, requirements
                                ),
                            )
                            mounted = mount_plugin_runtime(
                                home=fixture.app_home,
                                loading_result=runtime,
                                source_roots=(fixture.source_root,),
                            )
                            with self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable):
                                _prepare(fixture, mounted_runtime=mounted)
                else:
                    with self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable):
                        _prepare(fixture)
                self.assertFalse(fixture.call_log.exists())

    def test_terminal_model_requires_exact_real_sidecar_and_noncomposite_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            model_sidecar = next(
                sidecar
                for sidecar in fixture.runtime.provider_contract_sidecars
                if sidecar.provider_id == MODEL_PROVIDER_ID
            )
            missing_sidecar = replace(
                fixture.runtime,
                provider_contract_sidecars=(),
            )
            authority = next(
                item
                for item in fixture.runtime.model_inference_authorities
                if item.provider_id == MODEL_PROVIDER_ID
            )
            composite = replace(
                fixture.runtime,
                model_inference_authorities=(
                    replace(
                        authority,
                        provider_class=PROVIDER_CLASS_COMPOSITE_MODEL,
                        data_egress_class=DATA_EGRESS_CLASS_DELEGATED,
                    ),
                ),
            )
            self.assertEqual(model_sidecar.contract_id, MODEL_INFER_CONTRACT_ID)
            self.assertEqual(model_sidecar.contract_digest, MODEL_INFER_CONTRACT_DIGEST)

            for runtime in (missing_sidecar, composite):
                mounted = mount_plugin_runtime(
                    home=fixture.app_home,
                    loading_result=runtime,
                    source_roots=(fixture.source_root,),
                )
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{UNAVAILABLE}$",
                ):
                    _prepare(fixture, mounted_runtime=mounted)

    def test_revalidation_detects_handler_and_loaded_result_identity_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            prebinding = _prepare(fixture)
            agent_handler = next(
                handler
                for handler in fixture.runtime.provider_handlers
                if handler.provider_id == AGENT_PROVIDER_ID
            )
            original_handler = agent_handler.handler

            def replacement_handler(_request: object, _context: object) -> object:
                raise AssertionError("replacement handler must not be invoked")

            object.__setattr__(agent_handler, "handler", replacement_handler)
            try:
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{UNAVAILABLE}$",
                ):
                    prebinding._revalidate_currentness()
            finally:
                object.__setattr__(agent_handler, "handler", original_handler)

            prebinding._revalidate_currentness()
            agent_load_result = next(
                result
                for result in fixture.runtime.plugin_results
                if result.plugin_id == AGENT_PLUGIN_ID
            )
            original_detail = agent_load_result.detail
            object.__setattr__(agent_load_result, "detail", "drifted")
            try:
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{UNAVAILABLE}$",
                ):
                    prebinding._revalidate_currentness()
            finally:
                object.__setattr__(agent_load_result, "detail", original_detail)

    def test_plan_activation_and_outer_binding_must_use_exact_sealed_roles(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            prebinding = _prepare(fixture)
            activation = _activation(fixture, AGENT_PLUGIN_ID)
            equivalent_activation = replace(activation)
            with self.assertRaisesRegex(
                _AgentRunMemoryAwareOuterPrebindingUnavailable,
                f"^{UNAVAILABLE}$",
            ):
                prebinding._revalidate_memory_plan_caller_activation(equivalent_activation)

            wrong_model_binding = _zero_lane_binding(
                fixture,
                model_id="fixture:another-terminal-v1",
            )
            with self.assertRaisesRegex(
                _AgentRunMemoryAwareOuterPrebindingUnavailable,
                f"^{UNAVAILABLE}$",
            ):
                prebinding._revalidate_outer_binding_roles(wrong_model_binding)

    def test_prebinding_is_opaque_noncopyable_nonserializable_and_revocable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            prebinding = _prepare(fixture)

            rendered = repr(prebinding)
            self.assertNotIn(AGENT_PROVIDER_ID, rendered)
            self.assertNotIn(MODEL_PROVIDER_ID, rendered)
            self.assertNotIn("sha256:", rendered)
            self.assertNotIn("0x", rendered)
            self.assertFalse(hasattr(prebinding, "__dict__"))
            with self.assertRaises(TypeError):
                copy.copy(prebinding)
            with self.assertRaises(TypeError):
                copy.deepcopy(prebinding)
            with self.assertRaises(TypeError):
                pickle.dumps(prebinding)
            with self.assertRaises(TypeError):
                json.dumps(prebinding)

            prebinding._revoke()
            with self.assertRaisesRegex(
                _AgentRunMemoryAwareOuterPrebindingUnavailable,
                f"^{UNAVAILABLE}$",
            ):
                prebinding._revalidate_currentness()


def _registry_with_agent_requirements(
    runtime: PluginRuntimeLoadingResult,
    required_capabilities: tuple[str, ...],
) -> ActiveCapabilityRegistry:
    plugin_ids = tuple(
        sorted(
            {
                descriptor.provider_plugin_id
                for descriptor in runtime.active_capabilities.descriptors()
            }
        )
    )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(
            ActivePluginDescriptor(
                plugin_id=plugin_id,
                required_capabilities=(
                    required_capabilities
                    if plugin_id == AGENT_PLUGIN_ID
                    else runtime.active_capabilities.required_by_plugin(plugin_id)
                ),
            )
            for plugin_id in plugin_ids
        ),
        providers=runtime.active_capabilities.descriptors(),
    )
    registry.seal()
    return registry


class _HostileSourceRootIterable:
    def __iter__(self):
        raise KeyError("sensitive source-root iterable marker")


class _HostileSourceRootPath:
    def __fspath__(self):
        raise LookupError("sensitive source-root path marker")


if __name__ == "__main__":
    unittest.main()
