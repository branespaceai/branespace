from __future__ import annotations

import json
import shutil
import unittest
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.memory.operation_contracts.bindings import MemoryDependencyProfile
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MEMORY_OPERATION_PLAN_UNAVAILABLE_REASON,
    MemoryObserveParticipantSelection,
    MemoryOperationPlanError,
    MemoryRecallParticipantSelection,
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    prepare_memory_observe_participant,
    prepare_memory_observe_plan,
    prepare_memory_recall_participant,
    prepare_memory_recall_plan,
    rederive_prepared_memory_observe_participant,
    rederive_prepared_memory_observe_plan,
    rederive_prepared_memory_recall_participant,
    rederive_prepared_memory_recall_plan,
    revalidate_prepared_memory_observe_participant,
    revalidate_prepared_memory_observe_plan,
    revalidate_prepared_memory_recall_participant,
    revalidate_prepared_memory_recall_plan,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
)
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
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

CALLER_PLUGIN_ID = "ai.branespace.fixture.memory_plan_caller"
PROVIDER_ONE_PLUGIN_ID = "ai.branespace.fixture.memory_plan_one"
PROVIDER_TWO_PLUGIN_ID = "ai.branespace.fixture.memory_plan_two"


@dataclass(frozen=True)
class _Fixture:
    app_home: Path
    source_root: Path
    runtime: PluginRuntimeLoadingResult
    call_logs: tuple[Path, Path]


def _build_fixture(
    root: Path,
    *,
    with_provider_databases: bool = False,
    recall_items: tuple[str, ...] = (),
    synchronous_handlers: bool = False,
    observe_commits: bool = False,
    configure_source_before_activation: Callable[[Path], None] | None = None,
) -> _Fixture:
    if type(recall_items) is not tuple or any(
        type(item) is not str or not item for item in recall_items
    ):
        raise ValueError("fixture Recall items must be non-empty text values")
    if type(synchronous_handlers) is not bool:
        raise TypeError("fixture synchronous-handler flag is invalid")
    if type(observe_commits) is not bool:
        raise TypeError("fixture Observe-commit flag is invalid")
    if observe_commits and not with_provider_databases:
        raise ValueError("fixture Observe commits require provider databases")
    if configure_source_before_activation is not None and not callable(
        configure_source_before_activation
    ):
        raise TypeError("fixture source configurator is invalid")
    app_home = initialized_home(root)
    source_root = root / "plugins"
    steward_dir = source_root / "core.memory"
    steward_dir.mkdir(parents=True)
    steward_manifest_path = steward_dir / "plugin.json"
    shutil.copy2(CORE_MEMORY_MANIFEST, steward_manifest_path)
    steward_manifest = json.loads(steward_manifest_path.read_text(encoding="utf-8"))
    if steward_manifest["entrypoints"] != {} or steward_manifest.get("runtime_artifacts", []) != []:
        raise AssertionError("contract steward fixture must remain source-only")
    _write_caller(source_root)
    logs = (
        _write_provider(
            source_root,
            provider_number=1,
            with_private_database=with_provider_databases,
            recall_items=recall_items,
            synchronous_handlers=synchronous_handlers,
            observe_commits=observe_commits,
        ),
        _write_provider(
            source_root,
            provider_number=2,
            with_private_database=with_provider_databases,
            synchronous_handlers=synchronous_handlers,
            observe_commits=observe_commits,
        ),
    )
    if configure_source_before_activation is not None:
        configure_source_before_activation(source_root)
    for plugin_id in (PROVIDER_ONE_PLUGIN_ID, PROVIDER_TWO_PLUGIN_ID, CALLER_PLUGIN_ID):
        install_enable_activate_plugin(app_home, plugin_id, source_root)
    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    if MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID in {
        activation.plugin_id for activation in runtime.activated_manifest_digests
    }:
        raise AssertionError("source-only contract steward acquired lifecycle authority")
    return _Fixture(app_home=app_home, source_root=source_root, runtime=runtime, call_logs=logs)


def _write_caller(source_root: Path) -> None:
    plugin_dir = source_root / "memory_plan_caller"
    plugin_dir.mkdir(parents=True)
    references = (
        _contract_reference("observe"),
        _contract_reference("recall"),
    )
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": [MEMORY_OBSERVE_CAPABILITY_NAME, MEMORY_RECALL_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                        "accepts": [references[0]],
                    },
                    {
                        "name": MEMORY_RECALL_CAPABILITY_NAME,
                        "accepts": [references[1]],
                    },
                ],
            },
        ),
    )


def _write_provider(
    source_root: Path,
    *,
    provider_number: int,
    with_private_database: bool = False,
    recall_items: tuple[str, ...] = (),
    synchronous_handlers: bool = False,
    observe_commits: bool = False,
) -> Path:
    plugin_id = _provider_plugin_id(provider_number)
    plugin_dir = source_root / f"memory_plan_provider_{provider_number}"
    plugin_dir.mkdir(parents=True)
    log_path = plugin_dir / "calls.log"
    manifest = _base_manifest(
        plugin_id=plugin_id,
        plugin_type="provider",
        entrypoints={"python": "runtime:register"},
        capabilities={
            "provides": [
                {
                    "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [_contract_reference("observe")],
                },
                {
                    "name": MEMORY_RECALL_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [_contract_reference("recall")],
                },
            ],
            "requires": [],
        },
        runtime_artifacts=["runtime.py"],
    )
    if with_private_database:
        migration_path = plugin_dir / "migrations" / "001_memory.sql"
        migration_path.parent.mkdir()
        migration_path.write_text(
            "CREATE TABLE memory_items (item_key TEXT PRIMARY KEY NOT NULL);\n"
            + (
                "CREATE TABLE memory_observations (observation_id TEXT PRIMARY KEY NOT NULL);\n"
                if observe_commits
                else ""
            ),
            encoding="utf-8",
        )
        manifest["migrations"] = ["migrations/001_memory.sql"]
    _write_json(plugin_dir / "plugin.json", manifest)
    runtime_source = _runtime_source(
        provider_number=provider_number,
        log_path=log_path,
        recall_items=recall_items,
    )
    if observe_commits:
        observe_return = '    return {"schema_version": 1, "disposition": "declined"}'
        observe_body = """    context.provider_database.with_transaction(
        lambda database: database.execute(
            "INSERT INTO memory_observations(observation_id) VALUES (?)",
            (context.observation_id,),
        )
    )
    return {"schema_version": 1, "disposition": "declined"}"""
        if runtime_source.count(observe_return) != 1:
            raise AssertionError("Memory Observe fixture body changed")
        runtime_source = runtime_source.replace(observe_return, observe_body, 1)
    if synchronous_handlers:
        for operation in ("observe", "recall"):
            marker = f"async def handle_{operation}(request, context):"
            if runtime_source.count(marker) != 1:
                raise AssertionError("Memory provider fixture handler changed")
            runtime_source = runtime_source.replace(marker, marker.removeprefix("async "), 1)
    (plugin_dir / "runtime.py").write_text(runtime_source, encoding="utf-8")
    return log_path


def _runtime_source(
    *,
    provider_number: int,
    log_path: Path,
    recall_items: tuple[str, ...] = (),
) -> str:
    observe_id = _provider_id(provider_number, "observe")
    recall_id = _provider_id(provider_number, "recall")
    recall_body = f"    return {repr({'schema_version': 1, 'items': []})}"
    if recall_items:
        recall_body = """    rows = context.provider_database.with_transaction(
        lambda database: database.fetch_all(
            "SELECT item_key FROM memory_items ORDER BY item_key"
        )
    )
    return {
        "schema_version": 1,
        "items": [{"text": str(row[0])} for row in rows],
    }"""
    return f"""from __future__ import annotations

LOG_PATH = {str(log_path)!r}


async def handle_observe(request, context):
    with open(LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write("observe provider call sentinel\\n")
    return {{"schema_version": 1, "disposition": "declined"}}


async def handle_recall(request, context):
    with open(LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write("recall provider call sentinel\\n")
{recall_body}


def register(context):
    context.provide_capability(
        provider_id={observe_id!r},
        capability_name="memory.observe",
        risk_class="high",
        handler=handle_observe,
    )
    context.declare_provider_contract(
        provider_id={observe_id!r},
        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
    context.provide_capability(
        provider_id={recall_id!r},
        capability_name="memory.recall",
        risk_class="high",
        handler=handle_recall,
    )
    context.declare_provider_contract(
        provider_id={recall_id!r},
        steward_plugin_id={MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_RECALL_CONTRACT_ID!r},
        contract_digest={MEMORY_RECALL_CONTRACT_DIGEST!r},
    )
"""


def _base_manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, object],
    runtime_artifacts: list[str] | None = None,
) -> dict[str, object]:
    manifest: dict[str, object] = {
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
        "migrations": [],
        "settings_schema": {},
    }
    if runtime_artifacts is not None:
        manifest["runtime_artifacts"] = runtime_artifacts
    return manifest


def _contract_reference(operation: str) -> dict[str, str]:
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


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _provider_plugin_id(provider_number: int) -> str:
    return PROVIDER_ONE_PLUGIN_ID if provider_number == 1 else PROVIDER_TWO_PLUGIN_ID


def _provider_id(provider_number: int, operation: str) -> str:
    return f"ai.branespace.fixture.memory_plan_{provider_number}.{operation}"


def _activation(fixture: _Fixture, plugin_id: str) -> ActivatedPluginManifestDigest:
    return next(
        item for item in fixture.runtime.activated_manifest_digests if item.plugin_id == plugin_id
    )


def _profiles(dependency: MemoryDependencyProfile) -> dict[str, object]:
    return {
        "memory_scope": MemoryScopeProfile("fixture.memory.scope.personal.v1"),
        "recipient": MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
        "downstream_flow": MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
        "policy": MemoryPolicyProfile("fixture.memory.policy.local_first.v1"),
        "limits": MemoryLimitsProfile("fixture.memory.limits.default.v1"),
        "dependency": dependency,
    }


def _observe_selection(
    fixture: _Fixture,
    *,
    provider_number: int,
    ordinal: int,
    required: bool = True,
) -> MemoryObserveParticipantSelection:
    owner = _activation(fixture, _provider_plugin_id(provider_number))
    return MemoryObserveParticipantSelection(
        provider_id=_provider_id(provider_number, "observe"),
        participant_ordinal=ordinal,
        participant_required=required,
        **_profiles(
            MemoryDependencyProfile.for_observe(
                f"fixture.memory.dependencies.observe_{provider_number}.v1",
                owner,
            )
        ),
    )


def _recall_selection(
    fixture: _Fixture,
    *,
    provider_number: int,
    ordinal: int,
    required: bool = True,
) -> MemoryRecallParticipantSelection:
    owner = _activation(fixture, _provider_plugin_id(provider_number))
    return MemoryRecallParticipantSelection(
        provider_id=_provider_id(provider_number, "recall"),
        participant_ordinal=ordinal,
        participant_required=required,
        **_profiles(
            MemoryDependencyProfile.for_recall(
                f"fixture.memory.dependencies.recall_{provider_number}.v1",
                owner,
            )
        ),
    )


def _prepare_observe_participant(
    fixture: _Fixture,
    selection: MemoryObserveParticipantSelection,
) -> PreparedMemoryObserveParticipant:
    return prepare_memory_observe_participant(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=selection,
    )


def _prepare_recall_participant(
    fixture: _Fixture,
    selection: MemoryRecallParticipantSelection,
) -> PreparedMemoryRecallParticipant:
    return prepare_memory_recall_participant(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=selection,
    )


def _prepare_observe_plan(
    fixture: _Fixture,
    selections: tuple[MemoryObserveParticipantSelection, ...],
) -> PreparedMemoryObservePlan:
    return prepare_memory_observe_plan(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selections=selections,
    )


def _prepare_recall_plan(
    fixture: _Fixture,
    selections: tuple[MemoryRecallParticipantSelection, ...],
) -> PreparedMemoryRecallPlan:
    return prepare_memory_recall_plan(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selections=selections,
    )


def _rederive_observe(fixture: _Fixture, prepared: PreparedMemoryObserveParticipant):
    return rederive_prepared_memory_observe_participant(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        prepared=prepared,
    )


def _rederive_recall(fixture: _Fixture, prepared: PreparedMemoryRecallParticipant):
    return rederive_prepared_memory_recall_participant(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        prepared=prepared,
    )


def _revalidate_observe(fixture: _Fixture, prepared: PreparedMemoryObserveParticipant):
    return revalidate_prepared_memory_observe_participant(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        prepared=prepared,
    )


def _revalidate_recall(fixture: _Fixture, prepared: PreparedMemoryRecallParticipant):
    return revalidate_prepared_memory_recall_participant(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        prepared=prepared,
    )


def _rederive_observe_plan(fixture: _Fixture, prepared: PreparedMemoryObservePlan):
    return rederive_prepared_memory_observe_plan(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        prepared=prepared,
    )


def _rederive_recall_plan(fixture: _Fixture, prepared: PreparedMemoryRecallPlan):
    return rederive_prepared_memory_recall_plan(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        prepared=prepared,
    )


def _revalidate_observe_plan(fixture: _Fixture, prepared: PreparedMemoryObservePlan):
    return revalidate_prepared_memory_observe_plan(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        prepared=prepared,
    )


def _revalidate_recall_plan(fixture: _Fixture, prepared: PreparedMemoryRecallPlan):
    return revalidate_prepared_memory_recall_plan(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        prepared=prepared,
    )


def _registry_without_provider(fixture: _Fixture, provider_id: str) -> ActiveCapabilityRegistry:
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(
                CALLER_PLUGIN_ID,
                required_capabilities=(
                    MEMORY_OBSERVE_CAPABILITY_NAME,
                    MEMORY_RECALL_CAPABILITY_NAME,
                ),
            ),
            ActivePluginDescriptor(PROVIDER_ONE_PLUGIN_ID),
            ActivePluginDescriptor(PROVIDER_TWO_PLUGIN_ID),
        ),
        providers=tuple(
            descriptor
            for descriptor in fixture.runtime.active_capabilities.descriptors()
            if descriptor.provider_id != provider_id
        ),
    )
    registry.seal()
    return registry


def _stale_embedding_binding(
    owner: ActivatedPluginManifestDigest,
) -> ModelEmbeddingOperationBindingContext:
    provider_id = "ai.branespace.fixture.missing_embedding"
    provider_plugin_id = "ai.branespace.fixture.missing_embedding_provider"
    artifact_revision = "sha256:" + "9" * 64
    model_id = "fixture.missing.embedding.v1"
    vector_space = ModelEmbeddingVectorSpace.from_resolved_target(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_artifact_digest=artifact_revision,
        model_id=model_id,
        resolved_target={
            "revision_kind": "immutable",
            "revision_id": "fixture.missing.embedding.weights.v1",
            "dimensions": 2,
            "query_preprocessing_id": "fixture.embedding.query.v1",
            "document_preprocessing_id": "fixture.embedding.document.v1",
            "normalization": "none",
        },
    )
    return ModelEmbeddingOperationBindingContext(
        caller_plugin_id=owner.plugin_id,
        caller_activated_manifest_digest=owner.manifest_digest,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_activated_manifest_digest="sha256:" + "8" * 64,
        provider_runtime_artifact_revision=artifact_revision,
        provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        data_egress_class=DATA_EGRESS_CLASS_NONE,
        connection_type_id=None,
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS.value,
        contract_steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
        model_id=model_id,
        vector_space=vector_space,
    )


def _total_calls(fixture: _Fixture) -> int:
    return sum(
        len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0
        for path in fixture.call_logs
    )


def _assert_unavailable(test_case: unittest.TestCase, callback) -> None:
    with test_case.assertRaises(MemoryOperationPlanError) as raised:
        callback()
    test_case.assertEqual(str(raised.exception), MEMORY_OPERATION_PLAN_UNAVAILABLE_REASON)
