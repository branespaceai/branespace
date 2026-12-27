from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    PreparedMemoryObserveParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    prepare_memory_observe_participant,
)
from branespace.app.services.memory.operation_invocations.observe_execution import (
    _run_memory_observe_participant,
)
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.app.services.models.embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
)
from tests.support.capabilities.admission import activate_capability_fixtures
from tests.support.extensions.runtime_loading import mount_handoff
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _retention_dependency,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    PROVIDER_ONE_PLUGIN_ID,
)
from tests.support.memory.operations.operation_plans import (
    _Fixture as PlanFixture,
)
from tests.support.models.embedding_provider import (
    FIXTURE_MODEL_ID as EMBEDDING_MODEL_ID,
)
from tests.support.models.embedding_provider import (
    FIXTURE_PROVIDER_ID as EMBEDDING_PROVIDER_ID,
)
from tests.support.models.embedding_provider import (
    FIXTURE_PROVIDER_PLUGIN_ID as EMBEDDING_PROVIDER_PLUGIN_ID,
)
from tests.support.models.embedding_provider import (
    _copy_contract_steward as _copy_models_contract_steward,
)
from tests.support.models.embedding_provider import _embedding_runtime_source
from tests.support.models.embedding_provider import (
    _write_provider_plugin as _write_embedding_provider,
)
from tests.support.models.inference_provider import grant_scoped_model_infer
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

MEMORY_PROVIDER_ID = "ai.branespace.fixture.memory_plan_1.observe"
_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"

_PROMPT_SENTINEL = "private observe prompt sentinel 77d2"
_RETENTION_SYSTEM_SENTINEL = "private retention policy sentinel 77d2"
_RETENTION_CANDIDATE_SENTINEL = "private retention candidate sentinel 77d2"
_DOCUMENT_SENTINEL = "private document chunk sentinel 77d2"
_PROVIDER_ERROR_SENTINEL = "private observe provider failure 77d2"


@dataclass(frozen=True, slots=True)
class _Fixture:
    app_home: Path
    source_root: Path
    mounted_runtime: MountedPluginRuntime
    participant: PreparedMemoryObserveParticipant
    mode_path: Path
    memory_call_log_path: Path
    inference_call_log_path: Path
    embedding_call_log_path: Path
    retained_callbacks_key: str

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        asyncio.run(self.mounted_runtime.stop())


def _build_fixture(
    root: Path,
    *,
    persistence_admitted: bool = True,
    grant_authorities: bool = True,
) -> _Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    mode_path = root / "memory-observe-mode.txt"
    memory_call_log_path = root / "memory-observe-calls.log"
    inference_call_log_path = root / "retention-inference-calls.log"
    embedding_call_log_path = root / "document-embedding-calls.log"
    retained_callbacks_key = f"_branespace_observe_callbacks_{uuid4().hex}"
    mode_path.write_text("retained_commit\n", encoding="utf-8")

    _write_memory_contract_steward(source_root)
    _copy_models_contract_steward(source_root)
    _write_caller(source_root)
    _write_memory_provider(
        source_root,
        mode_path=mode_path,
        call_log_path=memory_call_log_path,
        retained_callbacks_key=retained_callbacks_key,
    )
    _write_model_inference_provider(
        source_root,
        call_log_path=inference_call_log_path,
        retained_callbacks_key=retained_callbacks_key,
    )
    embedding_manifest = _write_embedding_provider(
        source_root,
        provider_call_log_path=embedding_call_log_path,
        behavior="valid",
    )
    (embedding_manifest.parent / "runtime.py").write_text(
        _embedding_runtime_source(embedding_call_log_path),
        encoding="utf-8",
    )

    activate_capability_fixtures(
        app_home,
        source_root,
        (
            EMBEDDING_PROVIDER_PLUGIN_ID,
            MODEL_PROVIDER_PLUGIN_ID,
            PROVIDER_ONE_PLUGIN_ID,
            CALLER_PLUGIN_ID,
        ),
    )

    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    with runtime_result_handoff(runtime, owned=True):
        if {
            MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        } & {activation.plugin_id for activation in runtime.activated_manifest_digests}:
            raise AssertionError("source-only contract steward acquired lifecycle authority")
        mounted_runtime = mount_plugin_runtime(
            home=app_home,
            loading_result=runtime,
            source_roots=(source_root,),
        )
    with mount_handoff(mounted_runtime):
        owner = _activation(runtime.activated_manifest_digests, PROVIDER_ONE_PLUGIN_ID)
        embedding_binding = resolve_model_embedding_operation_binding(
            home=app_home,
            plugin_source_roots=(source_root,),
            runtime_snapshot=runtime,
            caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
            provider_id=EMBEDDING_PROVIDER_ID,
            model_id=EMBEDDING_MODEL_ID,
        )
        plan_fixture = PlanFixture(
            app_home=app_home,
            source_root=source_root,
            runtime=runtime,
            call_logs=(memory_call_log_path, memory_call_log_path),
        )
        dependency = MemoryDependencyProfile.for_observe(
            "fixture.memory.dependencies.observe_execution.v1",
            owner,
            retention_inference=_retention_dependency(plan_fixture),
            document_embedding=MemoryDocumentEmbeddingDependency(embedding_binding),
        )
        selection = MemoryObserveParticipantSelection(
            provider_id=MEMORY_PROVIDER_ID,
            participant_ordinal=0,
            participant_required=True,
            memory_scope=MemoryScopeProfile("fixture.memory.scope.personal.v1"),
            recipient=MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
            downstream_flow=MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
            policy=MemoryPolicyProfile(
                _PERSISTENCE_ADMITTED_POLICY_ID
                if persistence_admitted
                else _NO_PERSISTENCE_POLICY_ID
            ),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            dependency=dependency,
        )
        participant = prepare_memory_observe_participant(
            home=app_home,
            plugin_source_roots=(source_root,),
            runtime_snapshot=runtime,
            caller_plugin_id=CALLER_PLUGIN_ID,
            selection=selection,
        )
        fixture = _Fixture(
            app_home=app_home,
            source_root=source_root,
            mounted_runtime=mounted_runtime,
            participant=participant,
            mode_path=mode_path,
            memory_call_log_path=memory_call_log_path,
            inference_call_log_path=inference_call_log_path,
            embedding_call_log_path=embedding_call_log_path,
            retained_callbacks_key=retained_callbacks_key,
        )
        if grant_authorities:
            _grant_authorities(fixture)
        return fixture


def _grant_authorities(fixture: _Fixture) -> None:
    grant_memory_observe_authority(
        storage_provider=fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
        home=fixture.app_home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=fixture.participant.selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )
    grant_scoped_model_infer(
        fixture.app_home,
        caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        provider_id=MODEL_INFER_PROVIDER_ID,
        provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        model_id=RETENTION_MODEL_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
    grant_model_embedding_authority(
        storage_provider=fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
        home=fixture.app_home,
        caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=EMBEDDING_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
        actor_id="test-user",
    )


def _invoke(
    fixture: _Fixture,
    *,
    mode: str,
    envelope: _SealedMemoryObserveEnvelope | None = None,
    operation_id: str | None = None,
    revalidate_outer_flow=lambda: None,
):
    fixture.mode_path.write_text(mode + "\n", encoding="utf-8")
    if envelope is None:
        envelope = _seal_memory_observe_envelope(
            text_inputs=(_PROMPT_SENTINEL,),
            causal_exclusion_id=str(uuid4()),
        )
    exact_operation_id = str(uuid4()) if operation_id is None else operation_id
    return _run_memory_observe_participant(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        participant=fixture.participant,
        materialized=None,
        envelope=envelope,
        operation_id=exact_operation_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=revalidate_outer_flow,
    )


def _write_memory_contract_steward(source_root: Path) -> None:
    plugin_dir = source_root / "core.memory"
    plugin_dir.mkdir(parents=True)
    shutil.copy2(CORE_MEMORY_MANIFEST, plugin_dir / "plugin.json")
    manifest_path = plugin_dir / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["entrypoints"] != {} or manifest.get("runtime_artifacts", []) != []:
        raise AssertionError("contract steward fixture must remain source-only")


def _write_caller(source_root: Path) -> None:
    plugin_dir = source_root / "memory_plan_caller"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": [MEMORY_OBSERVE_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                        "accepts": [_memory_contract_reference()],
                    }
                ],
            },
        ),
    )


def _write_memory_provider(
    source_root: Path,
    *,
    mode_path: Path,
    call_log_path: Path,
    retained_callbacks_key: str,
) -> None:
    plugin_dir = source_root / "memory_plan_provider_1"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=PROVIDER_ONE_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [_memory_contract_reference()],
                    }
                ],
                "requires": [
                    MODEL_INFER_CONTRACT_ID.removesuffix(".v1"),
                    MODEL_EMBED_CAPABILITY_NAME,
                ],
                "contract_requirements": [
                    {
                        "name": MODEL_INFER_CONTRACT_ID.removesuffix(".v1"),
                        "accepts": [_model_inference_contract_reference()],
                    },
                    {
                        "name": MODEL_EMBED_CAPABILITY_NAME,
                        "accepts": [_model_embedding_contract_reference()],
                    },
                ],
            },
            runtime_artifacts=["runtime.py"],
            migrations=[],
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        _memory_runtime_source(
            mode_path=mode_path,
            call_log_path=call_log_path,
            retained_callbacks_key=retained_callbacks_key,
        ),
        encoding="utf-8",
    )


def _memory_runtime_source(
    *,
    mode_path: Path,
    call_log_path: Path,
    retained_callbacks_key: str,
) -> str:
    return f"""from __future__ import annotations

import builtins
import json
import struct
from threading import Thread

from branespace.plugin_api.memory.corpus_v1 import (
    MemoryCorpusGeneration, MemoryRetainedItem, ModelEmbeddingVectorSpace,
)

MODE_PATH = {str(mode_path)!r}
CALL_LOG_PATH = {str(call_log_path)!r}
RETAINED_CALLBACKS_KEY = {retained_callbacks_key!r}


class FixtureProviderInterrupt(BaseException):
    pass


class FixtureDatabaseInterrupt(BaseException):
    pass


class FixtureCustomAwaitable:
    def __init__(self):
        self.close_called = False
        self.aclose_called = False

    def __await__(self):
        if False:
            yield None
        return {{"schema_version": 1, "disposition": "declined"}}

    def close(self):
        self.close_called = True

    async def aclose(self):
        self.aclose_called = True


def append_log(value):
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, sort_keys=True) + "\\n")


def retain_observation(database, request, embedding=None):
    # Fault modes use a complete synthetic descriptor without calling a model.
    space = embedding.vector_space if embedding is not None else (
        ModelEmbeddingVectorSpace.from_payload({{
            "schema_id": "model.embed.vector_space.v1",
            "provider_id": "fixture.synthetic.observe",
            "provider_plugin_id": {PROVIDER_ONE_PLUGIN_ID!r},
            "provider_artifact_digest": "sha256:" + "a" * 64,
            "model_id": "synthetic.observe.v1",
            "revision_kind": "immutable",
            "revision_id": "synthetic.observe.weights.v1",
            "dimensions": 4,
            "query_preprocessing_id": "identity.v1",
            "document_preprocessing_id": "identity.v1",
            "encoding": "base64-f32le",
            "normalization": "none",
            "distance_metric": "cosine",
        }})
    )
    values = embedding.float_vectors[0] if embedding is not None else (1.0, 0.0, 0.0, 0.0)
    receipt = database.reserve()
    return database.retain(
        generation=MemoryCorpusGeneration("fixture.observe.generation.v1", space, "fixture.v1"),
        items=(MemoryRetainedItem(
            receipt.identity.observation_id, 1, request.text_inputs[0],
            struct.pack("<ffff", *values),
        ),),
    )


def write_observation(context, request, disposition, embedding=None):

    def work(database):
        if disposition == "retained":
            retain_observation(database, request, embedding)
        else:
            database.reserve()
            database.decline()

    context.provider_database.with_transaction(work)


def handle_observe(request, context):
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    append_log({{
        "mode": mode,
        "request_type": type(request).__name__,
        "request_object_id": id(request),
        "memory_scope_id": context.memory_scope_id,
        "causal_exclusion_id": context.causal_exclusion_id,
        "observation_id": context.observation_id,
        "operation_binding_digest": context.operation_binding_digest,
    }})

    if mode == "failure_before_commit":
        raise RuntimeError({_PROVIDER_ERROR_SENTINEL!r})
    if mode == "base_exception":
        raise FixtureProviderInterrupt("private observe provider interrupt 77d2")
    if mode == "failure_after_commit":
        write_observation(context, request, "retained")
        raise RuntimeError({_PROVIDER_ERROR_SENTINEL!r})
    if mode == "malformed_after_commit":
        write_observation(context, request, "retained")
        return {{"schema_version": 1, "disposition": "unsupported"}}
    if mode == "retained_without_commit":
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "declined_without_commit":
        return {{"schema_version": 1, "disposition": "declined"}}
    if mode == "declined_commit":
        write_observation(context, request, "declined")
        return {{"schema_version": 1, "disposition": "declined"}}
    if mode == "retain_callbacks_commit":
        write_observation(context, request, "retained")
        setattr(
            builtins,
            RETAINED_CALLBACKS_KEY,
            (
                context.infer_retention,
                context.embed_documents,
                context.provider_database.with_transaction,
            ),
        )
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "custom_awaitable":
        setattr(
            builtins,
            RETAINED_CALLBACKS_KEY,
            (
                context.infer_retention,
                context.embed_documents,
                context.provider_database.with_transaction,
            ),
        )
        escaped = FixtureCustomAwaitable()
        setattr(builtins, RETAINED_CALLBACKS_KEY + "_awaitable", escaped)
        return escaped
    if mode == "cross_thread_inference_caught":
        outcomes = []

        def invoke_from_other_thread():
            try:
                context.infer_retention(
                    text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
                )
            except Exception:
                outcomes.append("denied")

        worker = Thread(target=invoke_from_other_thread)
        worker.start()
        worker.join()
        if outcomes != ["denied"]:
            raise RuntimeError("cross-thread callback was not denied")
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "database_to_model_overlap_caught":
        def overlap_work(database):
            retain_observation(database, request)
            try:
                context.embed_documents(text_inputs=({_DOCUMENT_SENTINEL!r},))
            except Exception:
                pass

        try:
            context.provider_database.with_transaction(overlap_work)
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "model_to_database_overlap_caught":
        setattr(builtins, RETAINED_CALLBACKS_KEY + "_model_context", context)
        try:
            try:
                context.infer_retention(
                    text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
                )
            except Exception:
                pass
        finally:
            delattr(builtins, RETAINED_CALLBACKS_KEY + "_model_context")
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "database_base_exception_caught":
        def interrupted_work(database):
            retain_observation(database, request)
            raise FixtureDatabaseInterrupt("private database interrupt 77d2")

        try:
            context.provider_database.with_transaction(interrupted_work)
        except BaseException:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "model_base_exception_caught":
        setattr(builtins, RETAINED_CALLBACKS_KEY + "_model_interrupt", True)
        try:
            try:
                context.infer_retention(
                    text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
                )
            except BaseException:
                pass
        finally:
            delattr(builtins, RETAINED_CALLBACKS_KEY + "_model_interrupt")
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "inference_denial_caught":
        try:
            context.infer_retention(
                text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
            )
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "double_inference_caught":
        context.infer_retention(
            text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
        )
        try:
            context.infer_retention(
                text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
            )
        except Exception:
            pass
        try:
            write_observation(context, request, "retained")
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "double_embedding_caught":
        context.embed_documents(text_inputs=({_DOCUMENT_SENTINEL!r},))
        try:
            context.embed_documents(text_inputs=({_DOCUMENT_SENTINEL!r},))
        except Exception:
            pass
        try:
            write_observation(context, request, "retained")
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "commit_then_double_inference_caught":
        write_observation(context, request, "retained")
        context.infer_retention(
            text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
        )
        try:
            context.infer_retention(
                text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
            )
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}

    inference = context.infer_retention(
        text_inputs=(
            {_RETENTION_SYSTEM_SENTINEL!r},
            {_RETENTION_CANDIDATE_SENTINEL!r},
        ),
        max_output_tokens=19,
    )
    embedding = context.embed_documents(text_inputs=({_DOCUMENT_SENTINEL!r},))
    if inference.text_outputs != ("retain",) or len(embedding.float_vectors) != 1:
        raise RuntimeError("unexpected sealed child response")
    write_observation(context, request, "retained", embedding)
    return {{"schema_version": 1, "disposition": "retained"}}


def register(context):
    context.provide_capability(
        provider_id={MEMORY_PROVIDER_ID!r},
        capability_name={MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_observe,
    )
    context.declare_provider_contract(
        provider_id={MEMORY_PROVIDER_ID!r},
        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
"""


def _write_model_inference_provider(
    source_root: Path,
    *,
    call_log_path: Path,
    retained_callbacks_key: str,
) -> None:
    plugin_dir = source_root / "memory_dependency_models"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MODEL_INFER_CONTRACT_ID.removesuffix(".v1"),
                        "risk_class": "high",
                        "contract_references": [_model_inference_contract_reference()],
                    }
                ],
                "requires": [],
            },
            runtime_artifacts=["runtime.py"],
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        _model_inference_runtime_source(
            call_log_path,
            retained_callbacks_key=retained_callbacks_key,
        ),
        encoding="utf-8",
    )


def _model_inference_runtime_source(
    call_log_path: Path,
    *,
    retained_callbacks_key: str,
) -> str:
    return f"""from __future__ import annotations

import builtins
import json

CALL_LOG_PATH = {str(call_log_path)!r}
MODEL_CONTEXT_KEY = {retained_callbacks_key!r} + "_model_context"
MODEL_INTERRUPT_KEY = {retained_callbacks_key!r} + "_model_interrupt"


class FixtureModelInterrupt(BaseException):
    pass


def handle_model_infer(request):
    payload = request.payload
    call = {{
        "input": [dict(block) for block in payload["input"]],
        "requested_model_id": payload["model"]["requested_model_id"],
        "generation": dict(payload["generation"]),
    }}
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(call, sort_keys=True) + "\\n")
    if hasattr(builtins, MODEL_CONTEXT_KEY):
        memory_context = getattr(builtins, MODEL_CONTEXT_KEY)
        try:
            memory_context.provider_database.with_transaction(lambda _database: None)
        except Exception:
            pass
    if hasattr(builtins, MODEL_INTERRUPT_KEY):
        raise FixtureModelInterrupt("private model interrupt 77d2")
    return {{"schema_version": 1, "output": [{{"type": "text", "text": "retain"}}]}}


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
    context.declare_model_inference_authority(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
"""


def _base_manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, object],
    runtime_artifacts: list[str] | None = None,
    migrations: list[str] | None = None,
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
        "migrations": [] if migrations is None else migrations,
        "settings_schema": {},
    }
    if runtime_artifacts is not None:
        manifest["runtime_artifacts"] = runtime_artifacts
    return manifest


def _memory_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
        "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
    }


def _model_inference_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_INFER_CONTRACT_ID,
        "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
    }


def _model_embedding_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_EMBED_CONTRACT_ID,
        "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
    }


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _activation(
    activations: tuple[ActivatedPluginManifestDigest, ...],
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    return next(item for item in activations if item.plugin_id == plugin_id)


def _drifted_memory_runtime(fixture: _Fixture):
    runtime = fixture.mounted_runtime.loading_result
    original_sidecar = fixture.participant.provider_contract
    drifted_sidecar = replace(
        original_sidecar,
        contract_digest="sha256:" + ("7" * 64),
    )
    top_level_matches = tuple(
        sidecar for sidecar in runtime.provider_contract_sidecars if sidecar == original_sidecar
    )
    plugin_matches = tuple(
        sidecar
        for result in runtime.plugin_results
        if result.plugin_id == original_sidecar.provider_plugin_id
        for sidecar in result.provider_contract_sidecars
        if sidecar == original_sidecar
    )
    if len(top_level_matches) != 1 or len(plugin_matches) != 1:
        raise AssertionError("expected one exact Memory provider contract sidecar")
    return original_sidecar, replace(
        runtime,
        provider_contract_sidecars=tuple(
            drifted_sidecar if sidecar == original_sidecar else sidecar
            for sidecar in runtime.provider_contract_sidecars
        ),
        plugin_results=tuple(
            replace(
                result,
                provider_contract_sidecars=tuple(
                    drifted_sidecar if sidecar == original_sidecar else sidecar
                    for sidecar in result.provider_contract_sidecars
                ),
            )
            if result.plugin_id == original_sidecar.provider_plugin_id
            else result
            for result in runtime.plugin_results
        ),
    )
