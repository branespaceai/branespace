from __future__ import annotations

import json
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusOwner,
    MemoryObservationIdentity,
    MemoryRetainedItem,
)
from tests.support.extensions.runtime_loading import mount_handoff
from tests.support.models import embedding_provider as embedding_fixtures
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home, sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

MEMORY_SETTINGS_PLUGIN_ID = "ai.branespace.fixture.memory_settings"
MEMORY_SETTINGS_PLUGIN_VERSION = "0.1.0"

CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

CALLER_PLUGIN_ID = "ai.branespace.fixture.memory_pin_materialization_caller"
MEMORY_PLUGIN_ID = "ai.branespace.fixture.memory_pin_materialization"
OBSERVE_PROVIDER_ID = f"{MEMORY_PLUGIN_ID}.observe"
RECALL_PROVIDER_ID = f"{MEMORY_PLUGIN_ID}.recall"

ACTIVE_SCOPE_ID = "fixture.memory.scope.active.v1"
EMPTY_SCOPE_ID = "fixture.memory.scope.empty.v1"
MALFORMED_SCOPE_ID = "fixture.memory.scope.malformed.v1"
UNAVAILABLE_SCOPE_ID = "fixture.memory.scope.unavailable.v1"
GENERATION_PIN = "fixture-private-generation-7"
EMBEDDING_PROVIDER_PLUGIN_ID = embedding_fixtures.FIXTURE_PROVIDER_PLUGIN_ID
EMBEDDING_PROVIDER_ID = embedding_fixtures.FIXTURE_PROVIDER_ID
EMBEDDING_MODEL_ID = embedding_fixtures.FIXTURE_MODEL_ID


@dataclass(frozen=True, slots=True)
class _Fixture:
    app_home: Path
    source_root: Path
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    embedding_binding: ModelEmbeddingOperationBindingContext
    settings_revision: str
    memory_handler_log: Path
    model_handler_log: Path


def memory_settings_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "retention_target": model_selector_schema("model.infer"),
            "embedding_target": model_selector_schema("model.embed"),
            "label": {"type": "string"},
        },
        "required": ["retention_target", "embedding_target"],
    }


def model_selector_schema(capability_name: str) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "provider_id": {"type": "string"},
            "model_id": {"type": "string"},
        },
        "required": ["provider_id", "model_id"],
        "x-branespace-options": {
            "kind": "capability-model-selector",
            "capability": capability_name,
            "cardinality": "one",
        },
    }


def write_memory_settings_fixture(
    source_root: Path,
    *,
    schema: dict[str, Any] | None = None,
) -> Path:
    plugin_dir = source_root / "memory_settings"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": MEMORY_SETTINGS_PLUGIN_ID,
        "name": "Memory Settings Fixture",
        "version": MEMORY_SETTINGS_PLUGIN_VERSION,
        "type": "feature",
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py"],
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": memory_settings_schema() if schema is None else schema,
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    (plugin_dir / "runtime.py").write_text(
        "from __future__ import annotations\n\n\ndef register(context):\n    return None\n",
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def install_enable_activate(
    app_home: Path,
    *,
    plugin_id: str,
    source_roots: tuple[Path, ...],
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    result = activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    if not result.activated:
        raise AssertionError(f"fixture activation failed: {result.failure_detail}")


def _build_fixture(root: Path) -> _Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    source_root.mkdir(parents=True, exist_ok=True)
    memory_steward_dir = source_root / "core.memory"
    memory_steward_dir.mkdir()
    shutil.copy2(CORE_MEMORY_MANIFEST, memory_steward_dir / "plugin.json")
    embedding_fixtures._copy_contract_steward(source_root)
    for steward_dir in (memory_steward_dir, source_root / "core.models"):
        steward_manifest = json.loads((steward_dir / "plugin.json").read_text(encoding="utf-8"))
        if (
            steward_manifest["entrypoints"] != {}
            or steward_manifest.get(
                "runtime_artifacts",
                [],
            )
            != []
        ):
            raise AssertionError("contract steward fixture must remain source-only")

    memory_handler_log = root / "memory-handlers.log"
    model_handler_log = root / "model-handler.log"
    _write_memory_provider(source_root, handler_log=memory_handler_log)
    _write_caller(source_root)
    embedding_fixtures._write_provider_plugin(
        source_root,
        provider_call_log_path=model_handler_log,
        behavior="valid",
    )

    for plugin_id in (
        EMBEDDING_PROVIDER_PLUGIN_ID,
        MEMORY_PLUGIN_ID,
        CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)

    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    with runtime_result_handoff(runtime, owned=True):
        activated_plugin_ids = {
            activation.plugin_id for activation in runtime.activated_manifest_digests
        }
        if activated_plugin_ids & {
            MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
            MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        }:
            raise AssertionError("source-only contract steward acquired lifecycle authority")
        if (
            not {EMBEDDING_PROVIDER_PLUGIN_ID, MEMORY_PLUGIN_ID, CALLER_PLUGIN_ID}
            <= activated_plugin_ids
        ):
            raise AssertionError("Memory pin fixture did not activate its exact providers")
        if (app_home / "data" / "plugins").exists():
            raise AssertionError("Memory pin fixture created private storage")
        settings_snapshot = replace_plugin_settings(
            storage_provider=sqlite_storage_provider(app_home),
            home=app_home,
            plugin_source_roots=(source_root,),
            plugin_id=MEMORY_PLUGIN_ID,
            settings={
                "embedding_target": {
                    "provider_id": EMBEDDING_PROVIDER_ID,
                    "model_id": EMBEDDING_MODEL_ID,
                }
            },
            expected_revision=None,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            runtime_snapshot=runtime,
        )
        mounted_runtime = mount_plugin_runtime(
            home=app_home,
            loading_result=runtime,
            source_roots=(source_root,),
        )
    with mount_handoff(mounted_runtime):
        embedding_binding = resolve_model_embedding_operation_binding(
            home=app_home,
            plugin_source_roots=(source_root,),
            runtime_snapshot=runtime,
            caller_plugin_id=MEMORY_PLUGIN_ID,
            provider_id=EMBEDDING_PROVIDER_ID,
            model_id=EMBEDDING_MODEL_ID,
        )
        return _Fixture(
            app_home=app_home,
            source_root=source_root,
            runtime=runtime,
            mounted_runtime=mounted_runtime,
            embedding_binding=embedding_binding,
            settings_revision=settings_snapshot.revision,
            memory_handler_log=memory_handler_log,
            model_handler_log=model_handler_log,
        )


def _write_memory_provider(source_root: Path, *, handler_log: Path) -> None:
    plugin_dir = source_root / "memory_pin_materialization"
    plugin_dir.mkdir()
    embedding_fixtures._write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=MEMORY_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    _memory_provision(MEMORY_OBSERVE_CAPABILITY_NAME),
                    _memory_provision(MEMORY_RECALL_CAPABILITY_NAME),
                ],
                "requires": [MODEL_EMBED_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MODEL_EMBED_CAPABILITY_NAME,
                        "accepts": [embedding_fixtures._contract_reference()],
                    }
                ],
            },
            runtime_artifacts=["runtime.py"],
            settings_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "embedding_target": model_selector_schema(MODEL_EMBED_CAPABILITY_NAME)
                },
                "required": ["embedding_target"],
            },
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        _memory_runtime_source(handler_log),
        encoding="utf-8",
    )


def _write_caller(source_root: Path) -> None:
    plugin_dir = source_root / "memory_pin_materialization_caller"
    plugin_dir.mkdir()
    embedding_fixtures._write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": [
                    MEMORY_OBSERVE_CAPABILITY_NAME,
                    MEMORY_RECALL_CAPABILITY_NAME,
                ],
                "contract_requirements": [
                    {
                        "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                        "accepts": [_memory_contract_reference("observe")],
                    },
                    {
                        "name": MEMORY_RECALL_CAPABILITY_NAME,
                        "accepts": [_memory_contract_reference("recall")],
                    },
                ],
            },
        ),
    )


def _memory_runtime_source(handler_log: Path) -> str:
    return f"""from __future__ import annotations

HANDLER_LOG = {str(handler_log)!r}
RETAINED_CONTEXT = None
RETAINED_DATABASE = None


def handle_observe(_request, _context):
    with open(HANDLER_LOG, "a", encoding="utf-8") as stream:
        stream.write("observe handler called\\n")
    raise AssertionError("semantic Memory handler must not run during materialization")


def handle_recall(_request, _context):
    with open(HANDLER_LOG, "a", encoding="utf-8") as stream:
        stream.write("recall handler called\\n")
    raise AssertionError("semantic Memory handler must not run during materialization")


def _resolve_pin(query, context):
    global RETAINED_CONTEXT, RETAINED_DATABASE
    database = context.provider_database
    RETAINED_CONTEXT = context
    RETAINED_DATABASE = database
    stored = database.snapshot().generation
    row = None if stored is None else (
        stored.generation_pin,
        stored.vector_space.payload["provider_id"],
        stored.vector_space.model_id,
        stored.vector_space.payload["schema_id"],
        stored.vector_space.digest,
    )
    if query.memory_scope_id == {MALFORMED_SCOPE_ID!r}:
        return {{"schema_id": {MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r}, "state": "empty"}}
    if query.memory_scope_id == {UNAVAILABLE_SCOPE_ID!r}:
        raise RuntimeError("private resolver failure")
    if row is None:
        return {{
            "schema_id": {MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r},
            "state": "empty",
            "generation_pin": None,
            "embedding_provider_id": None,
            "embedding_model_id": None,
            "vector_space_schema_id": None,
            "vector_space_digest": None,
        }}
    return {{
        "schema_id": {MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r},
        "state": "active",
        "generation_pin": row[0],
        "embedding_provider_id": row[1],
        "embedding_model_id": row[2],
        "vector_space_schema_id": row[3],
        "vector_space_digest": row[4],
    }}


def resolve_observe_pin(query, context):
    return _resolve_pin(query, context)


def resolve_recall_pin(query, context):
    return _resolve_pin(query, context)


def register(context):
    context.provide_capability(
        provider_id={OBSERVE_PROVIDER_ID!r},
        capability_name={MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_observe,
    )
    context.declare_provider_contract(
        provider_id={OBSERVE_PROVIDER_ID!r},
        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={OBSERVE_PROVIDER_ID!r},
        resolver=resolve_observe_pin,
    )
    context.provide_capability(
        provider_id={RECALL_PROVIDER_ID!r},
        capability_name={MEMORY_RECALL_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_recall,
    )
    context.declare_provider_contract(
        provider_id={RECALL_PROVIDER_ID!r},
        steward_plugin_id={MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_RECALL_CONTRACT_ID!r},
        contract_digest={MEMORY_RECALL_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={RECALL_PROVIDER_ID!r},
        resolver=resolve_recall_pin,
    )
"""


def _insert_active_generation(
    fixture: _Fixture, *, vector_space: ModelEmbeddingVectorSpace | None = None
) -> None:
    owner = MemoryCorpusOwner(MEMORY_PLUGIN_ID, ACTIVE_SCOPE_ID)
    observation = MemoryObservationIdentity(str(uuid4()), "sha256:" + "a" * 64, str(uuid4()))
    vector_space = vector_space or fixture.embedding_binding.vector_space
    generation = MemoryCorpusGeneration(GENERATION_PIN, vector_space, fixture.settings_revision)
    dimensions = vector_space.payload["dimensions"]
    item = MemoryRetainedItem(
        str(uuid4()),
        1,
        "Synthetic Memory generation seed.",
        struct.pack("<" + "f" * dimensions, 1.0, *([0.0] * (dimensions - 1))),
    )
    with (
        conversation_storage_scope(fixture.app_home) as provider,
        provider.session() as session,
        session.transaction() as scope,
    ):
        store = session.memory_corpus
        inputs = dict(owner=owner, observation=observation, expected_generation_pin=None)
        store.reserve(**inputs, scope=scope)
        store.retain(**inputs, generation=generation, items=(item,), scope=scope)


def _generation_row(fixture: _Fixture, memory_scope_id: str) -> tuple[Any, ...] | None:
    with conversation_storage_scope(fixture.app_home) as provider:
        with provider.session(readonly=True) as session, session.read_snapshot():
            generation = session.memory_corpus.snapshot(
                owner=MemoryCorpusOwner(MEMORY_PLUGIN_ID, memory_scope_id)
            ).generation
        if generation is None:
            return None
        space = generation.vector_space
        return (
            generation.generation_pin,
            space.payload["provider_id"],
            space.model_id,
            space.payload["schema_id"],
            space.digest,
        )


def _replace_embedding_provider_release(
    fixture: _Fixture,
    *,
    change_included_artifact: bool,
) -> None:
    provider_dir = fixture.source_root / "model_embedding_provider"
    manifest_path = provider_dir / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = "0.1.1"
    manifest["runtime_artifacts"] = ["runtime.py", "unrelated.py"]
    manifest["provider_runtime_artifacts"] = [
        {
            "provider_id": EMBEDDING_PROVIDER_ID,
            "capability_name": MODEL_EMBED_CAPABILITY_NAME,
            "artifact_paths": ["runtime.py"],
        }
    ]
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (provider_dir / "unrelated.py").write_text(
        "WEB_TOOL_RELEASE = 'unrelated-change'\n",
        encoding="utf-8",
    )
    if change_included_artifact:
        runtime_path = provider_dir / "runtime.py"
        runtime_path.write_text(
            runtime_path.read_text(encoding="utf-8") + "\nEMBEDDING_RELEASE = 'included-change'\n",
            encoding="utf-8",
        )
    install_enable_activate_plugin(
        fixture.app_home,
        EMBEDDING_PROVIDER_PLUGIN_ID,
        fixture.source_root,
    )


def _recall_selection(scope_id: str) -> _MemoryRecallPrebindingSelection:
    profiles = _profiles(scope_id)
    return _MemoryRecallPrebindingSelection(
        provider_id=RECALL_PROVIDER_ID,
        participant_ordinal=0,
        participant_required=True,
        memory_scope=profiles[0],
        recipient=profiles[1],
        downstream_flow=profiles[2],
        policy=profiles[3],
        limits=profiles[4],
        dependency_id="fixture.memory.dependencies.pin_recall.v1",
    )


def _observe_selection(scope_id: str) -> _MemoryObservePrebindingSelection:
    profiles = _profiles(scope_id)
    return _MemoryObservePrebindingSelection(
        provider_id=OBSERVE_PROVIDER_ID,
        participant_ordinal=1,
        participant_required=False,
        memory_scope=profiles[0],
        recipient=profiles[1],
        downstream_flow=profiles[2],
        policy=profiles[3],
        limits=profiles[4],
        dependency_id="fixture.memory.dependencies.pin_observe.v1",
    )


def _profiles(
    scope_id: str,
) -> tuple[
    MemoryScopeProfile,
    MemoryRecipientProfile,
    MemoryDownstreamFlowProfile,
    MemoryPolicyProfile,
    MemoryLimitsProfile,
]:
    return (
        MemoryScopeProfile(scope_id),
        MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
        MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
        MemoryPolicyProfile("fixture.memory.policy.local_first.v1"),
        MemoryLimitsProfile("fixture.memory.limits.default.v1"),
    )


def _memory_provision(capability_name: str) -> dict[str, Any]:
    operation = "observe" if capability_name == MEMORY_OBSERVE_CAPABILITY_NAME else "recall"
    return {
        "name": capability_name,
        "risk_class": "high",
        "contract_references": [_memory_contract_reference(operation)],
    }


def _memory_contract_reference(operation: str) -> dict[str, str]:
    if operation == "observe":
        return {
            "steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        }
    return {
        "steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MEMORY_RECALL_CONTRACT_ID,
        "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
    }


def _base_manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, Any],
    migrations: list[str] | None = None,
    runtime_artifacts: list[str] | None = None,
    settings_schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": entrypoints,
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [] if migrations is None else migrations,
        "settings_schema": {} if settings_schema is None else settings_schema,
    }
    if runtime_artifacts is not None:
        payload["runtime_artifacts"] = runtime_artifacts
    return payload
