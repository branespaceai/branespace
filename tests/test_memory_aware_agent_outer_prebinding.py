from __future__ import annotations

import copy
import json
import pickle
import shutil
import tempfile
import unittest
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.agent_runs.memory_aware_bindings import (
    AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON,
    _AgentRunMemoryAwareOuterPrebinding,
    _AgentRunMemoryAwareOuterPrebindingUnavailable,
    _prepare_agent_run_memory_aware_outer_prebinding,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.capability_contracts import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
)
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MODELS_MANIFEST = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"

AGENT_PLUGIN_ID = "ai.branespace.fixture.memory_aware_outer_agent"
AGENT_PROVIDER_ID = f"{AGENT_PLUGIN_ID}.run"
MODEL_PLUGIN_ID = "ai.branespace.fixture.memory_aware_outer_model"
MODEL_PROVIDER_ID = f"{MODEL_PLUGIN_ID}.infer"
MODEL_ID = "fixture:memory-aware-terminal-v1"
UNAVAILABLE = AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON


@dataclass(frozen=True, slots=True)
class _Fixture:
    app_home: Path
    source_root: Path
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    call_log: Path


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


def _build_fixture(
    root: Path,
    *,
    include_unrelated_contract_conflict: bool = False,
    model_provider_id: str = MODEL_PROVIDER_ID,
) -> _Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    steward_dir = source_root / "core.models"
    steward_dir.mkdir(parents=True)
    shutil.copy2(CORE_MODELS_MANIFEST, steward_dir / "plugin.json")
    call_log = root / "provider_calls.log"
    _write_model_provider(
        source_root,
        call_log=call_log,
        provider_id=model_provider_id,
        include_unrelated_contract_conflict=include_unrelated_contract_conflict,
    )
    _write_agent_provider(source_root, call_log=call_log)
    install_enable_activate_plugin(app_home, MODEL_PLUGIN_ID, source_root)
    install_enable_activate_plugin(app_home, AGENT_PLUGIN_ID, source_root)
    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=runtime,
        source_roots=(source_root,),
    )
    return _Fixture(
        app_home=app_home,
        source_root=source_root,
        runtime=runtime,
        mounted_runtime=mounted_runtime,
        call_log=call_log,
    )


def _write_agent_provider(source_root: Path, *, call_log: Path) -> None:
    plugin_dir = source_root / "memory_aware_outer_agent"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _manifest(
            plugin_id=AGENT_PLUGIN_ID,
            plugin_type="feature",
            provides=[{"name": AGENT_RUN_CAPABILITY_NAME, "risk_class": "high"}],
            requires=[MODEL_INFER_CAPABILITY_NAME],
            contract_requirements=[
                {
                    "name": MODEL_INFER_CAPABILITY_NAME,
                    "accepts": [_model_contract_reference()],
                }
            ],
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        f"""from __future__ import annotations

CALL_LOG = {str(call_log)!r}


def handle_agent(_request, _context):
    with open(CALL_LOG, "a", encoding="utf-8") as stream:
        stream.write("agent called\\n")
    raise AssertionError("agent must not be invoked during prebinding")


def register(context):
    context.provide_capability(
        provider_id={AGENT_PROVIDER_ID!r},
        capability_name="agent.run",
        risk_class="high",
        handler=handle_agent,
    )
    context.declare_agent_run_memory_aware_requirement(
        provider_id={AGENT_PROVIDER_ID!r},
    )
""",
        encoding="utf-8",
    )


def _write_model_provider(
    source_root: Path,
    *,
    call_log: Path,
    provider_id: str,
    include_unrelated_contract_conflict: bool,
) -> None:
    plugin_dir = source_root / "memory_aware_outer_model"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _manifest(
            plugin_id=MODEL_PLUGIN_ID,
            plugin_type="provider",
            provides=[
                {
                    "name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [_model_contract_reference()],
                }
            ],
            requires=[],
            contract_requirements=[],
            contracts=(
                [
                    _unrelated_contract_package(contract_id="fixture.unrelated.run.v1"),
                    _unrelated_contract_package(
                        contract_id="fixture.unrelated.run.variant.v1",
                        request_schema={
                            "type": "object",
                            "properties": {"changed": {"type": "boolean"}},
                            "required": ["changed"],
                            "additionalProperties": False,
                        },
                    ),
                ]
                if include_unrelated_contract_conflict
                else None
            ),
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        f"""from __future__ import annotations

CALL_LOG = {str(call_log)!r}


def handle_model(_request):
    with open(CALL_LOG, "a", encoding="utf-8") as stream:
        stream.write("model called\\n")
    raise AssertionError("model must not be invoked during prebinding")


def register(context):
    context.provide_capability(
        provider_id={provider_id!r},
        capability_name="model.infer",
        risk_class="high",
        handler=handle_model,
    )
    context.declare_provider_contract(
        provider_id={provider_id!r},
        steward_plugin_id={MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_INFER_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_CONTRACT_DIGEST!r},
    )
    context.declare_model_inference_authority(
        provider_id={provider_id!r},
        provider_class={PROVIDER_CLASS_DETERMINISTIC_TEST!r},
        data_egress_class={DATA_EGRESS_CLASS_NONE!r},
        connection_type_id=None,
    )
""",
        encoding="utf-8",
    )


def _unrelated_contract_package(
    *,
    contract_id: str,
    request_schema: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "contract_id": contract_id,
        "capability_name": "fixture.unrelated.run",
        "semantic_profile": {
            "profile_id": "fixture.unrelated.run.semantics.v1",
            "media_type": "text/markdown;charset=utf-8",
            "document": "Perform one unrelated fixture operation.",
        },
        "request_schema": {
            "schema_id": "fixture.unrelated.run.request.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": request_schema
            or {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
        "response_schema": {
            "schema_id": "fixture.unrelated.run.response.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    }


def _manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    provides: list[dict[str, object]],
    requires: list[str],
    contract_requirements: list[dict[str, object]],
    contracts: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    capabilities: dict[str, object] = {
        "provides": provides,
        "requires": requires,
        "contract_requirements": contract_requirements,
    }
    if contracts is not None:
        capabilities["contracts"] = contracts
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py"],
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }


def _model_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_INFER_CONTRACT_ID,
        "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
    }


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _prepare(fixture: _Fixture, **changes: object) -> _AgentRunMemoryAwareOuterPrebinding:
    arguments: dict[str, object] = {
        "home": fixture.app_home,
        "plugin_source_roots": (fixture.source_root,),
        "mounted_runtime": fixture.mounted_runtime,
        "agent_provider_id": AGENT_PROVIDER_ID,
        "model_provider_id": MODEL_PROVIDER_ID,
        "model_id": MODEL_ID,
    }
    arguments.update(changes)
    return _prepare_agent_run_memory_aware_outer_prebinding(**arguments)  # type: ignore[arg-type]


def _activation(fixture: _Fixture, plugin_id: str):
    return next(
        activation
        for activation in fixture.runtime.activated_manifest_digests
        if activation.plugin_id == plugin_id
    )


def _memory_aware_requirement(fixture: _Fixture):
    return next(
        requirement
        for requirement in fixture.runtime.agent_run_memory_aware_requirements
        if requirement.provider_id == AGENT_PROVIDER_ID
    )


def _zero_lane_binding(
    fixture: _Fixture,
    *,
    model_id: str = MODEL_ID,
) -> AgentRunMemoryAwareBinding:
    agent_activation = _activation(fixture, AGENT_PLUGIN_ID)
    model_activation = _activation(fixture, MODEL_PLUGIN_ID)
    model_authority = next(
        item
        for item in fixture.runtime.model_inference_authorities
        if item.provider_id == MODEL_PROVIDER_ID
    )
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=MODEL_PROVIDER_ID,
        provider_plugin_id=MODEL_PLUGIN_ID,
        provider_class=model_authority.provider_class,
        model_id=model_id,
        data_egress_class=model_authority.data_egress_class,
        connection_type_id=model_authority.connection_type_id,
    )
    return AgentRunMemoryAwareBinding.from_parts(
        agent_provider_id=AGENT_PROVIDER_ID,
        agent_provider_plugin_id=AGENT_PLUGIN_ID,
        agent_activated_manifest_digest=agent_activation.manifest_digest,
        agent_runtime_artifact_revision=agent_activation.runtime_artifact_revision,
        model_provider_id=MODEL_PROVIDER_ID,
        model_provider_plugin_id=MODEL_PLUGIN_ID,
        model_activated_manifest_digest=model_activation.manifest_digest,
        model_runtime_artifact_revision=model_activation.runtime_artifact_revision,
        model_provider_class=model_authority.provider_class,
        model_data_egress_class=model_authority.data_egress_class,
        model_connection_type_id=model_authority.connection_type_id,
        selected_model_id=model_id,
        model_authority_scope_digest=model_scope.digest,
        memory_recall_bindings=(),
        memory_observe_bindings=(),
        runtime_requirement_digest=_memory_aware_requirement(fixture).digest,
    )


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
