from __future__ import annotations

import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    handler_ready_active_capabilities,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
)
from branespace.app.services.models.embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.models.inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
)
from tests.support.memory.operations.operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
    _activation,
    _build_fixture,
    _Fixture,
    _profiles,
    _provider_id,
)
from tests.support.memory.operations.selected_recall import (
    configure_recall_corpus,
    seed_recall_corpus,
)
from tests.support.memory.providers.plugin import model_selector_schema
from tests.support.models.embedding_provider import (
    FIXTURE_MODEL_ID as MODEL_ID,
)
from tests.support.models.embedding_provider import (
    FIXTURE_PROVIDER_ID as MODEL_EMBED_PROVIDER_ID,
)
from tests.support.models.embedding_provider import (
    FIXTURE_PROVIDER_PLUGIN_ID as MODEL_EMBED_PROVIDER_PLUGIN_ID,
)
from tests.support.models.embedding_provider import (
    _copy_contract_steward,
    _write_provider_plugin,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider

MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.memory_dependency_models"
MODEL_INFER_PROVIDER_ID = f"{MODEL_PROVIDER_PLUGIN_ID}.infer"
RETENTION_MODEL_ID = "fixture.memory.retention.v1"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)


def _build_dependency_fixture(
    root: Path,
    *,
    memory_recall_items: tuple[str, ...] = (),
    memory_scope_id: str = "fixture.memory.scope.personal.v1",
    model_behavior: str = "fixed",
    model_output_text: str | None = None,
    model_output_texts: tuple[str, ...] | None = None,
    model_contextual: bool = False,
    model_request_rejected: bool = False,
    with_memory_provider_database: bool = False,
    synchronous_memory_handlers: bool = False,
    with_retention_settings: bool = False,
    memory_observe_calls_retention: bool = False,
) -> tuple[_Fixture, Path]:
    if model_behavior not in {"fixed", "echo_last_input"}:
        raise ValueError("fixture model behavior is invalid")
    if type(model_contextual) is not bool:
        raise TypeError("fixture contextual-model flag is invalid")
    if type(model_request_rejected) is not bool:
        raise TypeError("fixture model-rejection flag is invalid")
    if model_output_text is not None and (
        type(model_output_text) is not str or not model_output_text
    ):
        raise ValueError("fixture model output text is invalid")
    if model_output_texts is not None and (
        type(model_output_texts) is not tuple
        or not model_output_texts
        or any(type(value) is not str or not value for value in model_output_texts)
    ):
        raise ValueError("fixture model output sequence is invalid")
    if model_output_text is not None and model_output_texts is not None:
        raise ValueError("fixture fixed model behavior is ambiguous")
    if model_behavior == "echo_last_input" and (
        model_output_text is not None or model_output_texts is not None
    ):
        raise ValueError("fixture model behavior is ambiguous")
    if type(with_memory_provider_database) is not bool:
        raise TypeError("fixture Memory-provider database flag is invalid")
    if type(synchronous_memory_handlers) is not bool:
        raise TypeError("fixture synchronous Memory-handler flag is invalid")
    if type(with_retention_settings) is not bool:
        raise TypeError("fixture retention-settings flag is invalid")
    if type(memory_observe_calls_retention) is not bool:
        raise TypeError("fixture Observe-retention flag is invalid")
    if memory_observe_calls_retention and not with_retention_settings:
        raise ValueError("fixture Observe retention requires exact settings")
    provider_database_enabled = with_memory_provider_database or bool(memory_recall_items)

    model_call_log = root / "memory-dependency-model-calls.log"

    def configure_fixture(app_home: Path, source_root: Path) -> None:
        _copy_contract_steward(source_root)
        _write_provider_plugin(
            source_root,
            provider_call_log_path=(
                root / "memory-query-embedding-calls.log" if memory_recall_items else model_call_log
            ),
            behavior="valid",
        )
        _write_model_provider(
            source_root,
            model_call_log=model_call_log,
            behavior=model_behavior,
            fixed_output_text=model_output_text,
            fixed_output_texts=model_output_texts,
            contextual=model_contextual,
            request_rejected=model_request_rejected,
        )
        _add_model_requirements_to_memory_provider(
            source_root,
            with_retention_settings=with_retention_settings,
        )
        if memory_observe_calls_retention:
            _make_memory_observe_call_retention(source_root)
        if memory_recall_items:
            configure_recall_corpus(source_root)
        for plugin_id in (MODEL_EMBED_PROVIDER_PLUGIN_ID, MODEL_PROVIDER_PLUGIN_ID):
            install_enable_activate_plugin(app_home, plugin_id, source_root)

    fixture = _build_fixture(
        root,
        with_provider_databases=provider_database_enabled,
        recall_items=memory_recall_items,
        synchronous_handlers=synchronous_memory_handlers,
        observe_commits=provider_database_enabled,
        configure_fixture_before_activation=configure_fixture,
    )

    with runtime_result_handoff(fixture.runtime, owned=True):
        if with_retention_settings:
            replace_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                plugin_id=PROVIDER_ONE_PLUGIN_ID,
                settings={
                    "retention_target": {
                        "provider_id": MODEL_INFER_PROVIDER_ID,
                        "model_id": RETENTION_MODEL_ID,
                    },
                    "embedding_target": {
                        "provider_id": MODEL_EMBED_PROVIDER_ID,
                        "model_id": MODEL_ID,
                    },
                },
                expected_revision=None,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=fixture.runtime,
            )
        if memory_recall_items:
            seed_recall_corpus(fixture, memory_scope_id, memory_recall_items)
        return fixture, model_call_log


@contextmanager
def _dependency_fixture():
    with tempfile.TemporaryDirectory() as tmpdir:
        fixture, call_log = _build_dependency_fixture(Path(tmpdir))
        with fixture.runtime:
            yield fixture, call_log


def _dependent_selections(
    fixture: _Fixture,
) -> tuple[MemoryObserveParticipantSelection, MemoryRecallParticipantSelection]:
    owner = _activation(fixture, PROVIDER_ONE_PLUGIN_ID)
    embedding_binding = resolve_model_embedding_operation_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        caller_plugin_id=owner.plugin_id,
        provider_id=MODEL_EMBED_PROVIDER_ID,
        model_id=MODEL_ID,
    )
    retention = _retention_dependency(fixture)
    observe_dependency = MemoryDependencyProfile.for_observe(
        "fixture.memory.dependencies.current_observe_children.v1",
        owner,
        retention_inference=retention,
        document_embedding=MemoryDocumentEmbeddingDependency(embedding_binding),
    )
    recall_dependency = MemoryDependencyProfile.for_recall(
        "fixture.memory.dependencies.current_recall_child.v1",
        owner,
        query_embedding=MemoryQueryEmbeddingDependency(embedding_binding),
    )
    return (
        MemoryObserveParticipantSelection(
            provider_id=_provider_id(1, "observe"),
            participant_ordinal=0,
            participant_required=True,
            **_profiles(observe_dependency),
        ),
        MemoryRecallParticipantSelection(
            provider_id=_provider_id(1, "recall"),
            participant_ordinal=0,
            participant_required=True,
            **_profiles(recall_dependency),
        ),
    )


def _retention_dependency(fixture: _Fixture) -> MemoryRetentionInferenceDependency:
    return _retention_dependency_from_runtime(fixture.runtime)


def _retention_dependency_from_runtime(
    runtime: PluginRuntimeLoadingResult,
) -> MemoryRetentionInferenceDependency:
    owner = next(
        item
        for item in runtime.activated_manifest_digests
        if item.plugin_id == PROVIDER_ONE_PLUGIN_ID
    )
    provider = next(
        item
        for item in runtime.active_capabilities.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
        if item.provider_id == MODEL_INFER_PROVIDER_ID
    )
    provider_activation = next(
        item
        for item in runtime.activated_manifest_digests
        if item.plugin_id == MODEL_PROVIDER_PLUGIN_ID
    )
    provider_contract = next(
        item
        for item in runtime.provider_contract_sidecars
        if item.provider_id == MODEL_INFER_PROVIDER_ID
    )
    authority = next(
        item
        for item in runtime.model_inference_authorities
        if item.provider_id == MODEL_INFER_PROVIDER_ID
    )
    plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            runtime,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=MODEL_INFER_PROVIDER_ID,
        downstream_provider_id=None,
        downstream_requirements=runtime.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(plan)
    if binding_context is None:
        raise AssertionError("retention-inference child binding did not resolve")
    authority_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=RETENTION_MODEL_ID,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    return MemoryRetentionInferenceDependency(
        caller_activation=owner,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        authority_scope=authority_scope,
        binding_context=binding_context,
    )


def _add_model_requirements_to_memory_provider(
    source_root: Path,
    *,
    with_retention_settings: bool,
) -> None:
    manifest_path = source_root / "memory_plan_provider_1" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    capabilities = manifest["capabilities"]
    capabilities["requires"] = [MODEL_INFER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME]
    capabilities["contract_requirements"] = [
        {
            "name": MODEL_INFER_CAPABILITY_NAME,
            "accepts": [_model_infer_contract_reference()],
        },
        {
            "name": MODEL_EMBED_CAPABILITY_NAME,
            "accepts": [_model_embed_contract_reference()],
        },
    ]
    if with_retention_settings:
        manifest["settings_schema"] = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "retention_target": model_selector_schema(MODEL_INFER_CAPABILITY_NAME),
                "embedding_target": model_selector_schema(MODEL_EMBED_CAPABILITY_NAME),
            },
            "required": ["retention_target", "embedding_target"],
        }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _make_memory_observe_call_retention(source_root: Path) -> None:
    runtime_path = source_root / "memory_plan_provider_1" / "runtime.py"
    source = runtime_path.read_text(encoding="utf-8")
    marker = '    return {"schema_version": 1, "disposition": "declined"}'
    if source.count(marker) != 1:
        raise AssertionError("Memory Observe fixture return changed")
    source = source.replace(
        marker,
        "    context.infer_retention(text_inputs=request.text_inputs)\n" + marker,
        1,
    )
    runtime_path.write_text(source, encoding="utf-8")


def _write_model_provider(
    source_root: Path,
    *,
    model_call_log: Path,
    behavior: str = "fixed",
    fixed_output_text: str | None = None,
    fixed_output_texts: tuple[str, ...] | None = None,
    contextual: bool = False,
    request_rejected: bool = False,
) -> None:
    plugin_dir = source_root / "memory_dependency_models"
    plugin_dir.mkdir(parents=True)
    manifest = {
        "id": MODEL_PROVIDER_PLUGIN_ID,
        "name": MODEL_PROVIDER_PLUGIN_ID,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "capabilities": {
            "provides": [
                {
                    "name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [
                        _model_infer_contract_reference(),
                        *([_model_infer_contextual_contract_reference()] if contextual else []),
                    ],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "runtime_artifacts": ["runtime.py"],
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    runtime_options = {
        "behavior": behavior,
        "fixed_output_text": fixed_output_text,
        "fixed_output_texts": fixed_output_texts,
    }
    if contextual or request_rejected:
        runtime_options.update(
            contextual=contextual,
            request_rejected=request_rejected,
        )
    runtime_source = _model_runtime_source(model_call_log, **runtime_options)
    (plugin_dir / "runtime.py").write_text(runtime_source, encoding="utf-8")


def _model_runtime_source(
    model_call_log: Path,
    *,
    behavior: str = "fixed",
    fixed_output_text: str | None = None,
    fixed_output_texts: tuple[str, ...] | None = None,
    contextual: bool = False,
    request_rejected: bool = False,
) -> str:
    output_text = "retain" if fixed_output_text is None else fixed_output_text
    output_literal = json.dumps(output_text, ensure_ascii=True)
    output_sequence_literal = repr(fixed_output_texts)
    provider_failure_import = (
        "from branespace.plugin_api.runtime.provider_failure_v1 import (\n"
        "    CapabilityProviderFailure,\n"
        "    CapabilityProviderFailureCode,\n"
        ")\n"
        if request_rejected
        else ""
    )
    provider_return = (
        "    return CapabilityProviderFailure(\n"
        "        CapabilityProviderFailureCode.REQUEST_REJECTED\n"
        "    )"
        if request_rejected
        else '    return {"schema_version": 1, "output": [{"type": "text", "text": output_text}]}'
    )
    contextual_declaration = (
        f"""    context.declare_provider_contract(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        steward_plugin_id={MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_INFER_CONTEXTUAL_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST!r},
    )
"""
        if contextual
        else ""
    )
    return f"""from __future__ import annotations

{provider_failure_import}
CALL_LOG = {str(model_call_log)!r}
BEHAVIOR = {behavior!r}
OUTPUT_TEXTS = {output_sequence_literal}


def handle_model_infer(request):
    with open(CALL_LOG, "a+", encoding="utf-8") as stream:
        stream.seek(0)
        call_ordinal = len(stream.readlines())
        stream.write("model.infer called\\n")
    output_text = {output_literal}
    if OUTPUT_TEXTS is not None:
        if call_ordinal >= len(OUTPUT_TEXTS):
            raise RuntimeError("fixture model output sequence exhausted")
        output_text = OUTPUT_TEXTS[call_ordinal]
    if BEHAVIOR == "echo_last_input":
        output_text = request.payload["input"][-1]["text"]
{provider_return}


def register(context):
    context.provide_capability(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        capability_name="model.infer",
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_provider_contract(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        steward_plugin_id={MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_INFER_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_CONTRACT_DIGEST!r},
    )
{contextual_declaration}    context.declare_model_inference_authority(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
"""


def _model_infer_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_INFER_CONTRACT_ID,
        "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
    }


def _model_infer_contextual_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        "contract_digest": MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    }


def _model_embed_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_EMBED_CONTRACT_ID,
        "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
    }


def _model_call_count(path: Path) -> int:
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())
