from __future__ import annotations

import json
import shutil
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from branespace.app.services.agents.runs.memory_aware.bindings import (
    _AgentRunMemoryAwareOuterPrebinding,
    _prepare_agent_run_memory_aware_outer_prebinding,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_CAPABILITY_NAME
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)
from tests.support.extensions.runtime_loading import mount_handoff, mounted_fixture
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MODELS_MANIFEST = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"
AGENT_PLUGIN_ID = "ai.branespace.fixture.memory_aware_outer_agent"
AGENT_PROVIDER_ID = f"{AGENT_PLUGIN_ID}.run"
MODEL_PLUGIN_ID = "ai.branespace.fixture.memory_aware_outer_model"
MODEL_PROVIDER_ID = f"{MODEL_PLUGIN_ID}.infer"
MODEL_ID = "fixture:memory-aware-terminal-v1"


@dataclass(frozen=True, slots=True)
class _Fixture:
    app_home: Path
    source_root: Path
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    call_log: Path


def _build_fixture(
    root: Path,
    *,
    include_unrelated_contract_conflict: bool = False,
    model_provider_id: str = MODEL_PROVIDER_ID,
    compaction_contract: bool | None = None,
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
    if compaction_contract is not None:
        from branespace.kernel.domain.model_context.contracts import (
            CONTEXT_COMPACT_CAPABILITY,
            CONTEXT_COMPACT_CONTRACT,
            CONTEXT_COMPACT_DIGEST,
            CONTEXT_COMPACT_STEWARD,
        )
        from tests.integration.models.context.test_basic_runtime import COMPACTOR, write_fixture

        staged = root / "compaction-fixture"
        write_fixture(staged, call_log)
        for name in ("core.context_assembly", "context_fixture"):
            shutil.copytree(staged / name, source_root / name)
        install_enable_activate_plugin(app_home, COMPACTOR, source_root, require_activated=True)
        path = source_root / "memory_aware_outer_agent" / "plugin.json"
        manifest = json.loads(path.read_text())
        capabilities = manifest["capabilities"]
        capabilities["requires"].append(CONTEXT_COMPACT_CAPABILITY)
        if compaction_contract:
            capabilities["contract_requirements"].append(
                {
                    "name": CONTEXT_COMPACT_CAPABILITY,
                    "accepts": [
                        {
                            "steward_plugin_id": CONTEXT_COMPACT_STEWARD,
                            "contract_id": CONTEXT_COMPACT_CONTRACT,
                            "contract_digest": CONTEXT_COMPACT_DIGEST,
                        }
                    ],
                }
            )
        _write_json(path, manifest)
    install_enable_activate_plugin(
        app_home, AGENT_PLUGIN_ID, source_root, require_activated=compaction_contract is not None
    )
    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    with runtime_result_handoff(runtime, owned=True):
        mounted_runtime = mount_plugin_runtime(
            home=app_home,
            loading_result=runtime,
            source_roots=(source_root,),
        )
    with mount_handoff(mounted_runtime):
        return _Fixture(
            app_home=app_home,
            source_root=source_root,
            runtime=runtime,
            mounted_runtime=mounted_runtime,
            call_log=call_log,
        )


_outer_fixture = partial(mounted_fixture, _build_fixture)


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


def _zero_lane_authority_scope(
    fixture: _Fixture,
    binding,
) -> AgentRunMemoryAwareAuthorityScope:
    model_authority = next(
        item
        for item in fixture.runtime.model_inference_authorities
        if item.provider_id == MODEL_PROVIDER_ID
    )
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=MODEL_PROVIDER_ID,
        provider_plugin_id=MODEL_PLUGIN_ID,
        provider_class=model_authority.provider_class,
        model_id=MODEL_ID,
        data_egress_class=model_authority.data_egress_class,
        connection_type_id=model_authority.connection_type_id,
    )
    return AgentRunMemoryAwareAuthorityScope.from_parts(
        agent_provider_id=AGENT_PROVIDER_ID,
        agent_provider_plugin_id=AGENT_PLUGIN_ID,
        model_authority_scope=model_scope,
        binding=binding,
    )


def _grant_scope(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    scope: AgentRunMemoryAwareAuthorityScope | ModelInferenceAuthorityScope,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id=None,
        )


def _revoke_scope(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    scope: AgentRunMemoryAwareAuthorityScope | ModelInferenceAuthorityScope,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).revoke(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
            actor_id=None,
        )
