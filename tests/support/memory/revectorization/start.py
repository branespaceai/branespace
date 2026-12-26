from __future__ import annotations

import asyncio
import json
import shutil
import struct
import tempfile
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.memory.revectorizations.operator.start as start_commands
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
    ProviderHandlerReference,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID,
)
from branespace.app.services.memory.revectorizations.operator.dtos import (
    _EligibleMemoryRevectorizationEmbeddingTarget,
)
from branespace.app.services.memory.revectorizations.operator.start import (
    start_memory_revectorization_from_local_operator,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusOwner,
    MemoryObservationIdentity,
    MemoryRetainedItem,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.memory.providers.plugin import _base_manifest, model_selector_schema
from tests.support.models import embedding_provider as embedding_fixtures
from tests.support.models.embedding_provider import (
    FIXTURE_MODEL_ID,
    _copy_contract_steward,
    _write_provider_plugin,
)
from tests.support.models.embedding_provider import FIXTURE_PROVIDER_ID as EMBEDDING_PROVIDER_ID
from tests.support.models.embedding_provider import (
    FIXTURE_PROVIDER_PLUGIN_ID as EMBEDDING_PROVIDER_PLUGIN_ID,
)
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

MEMORY_PLUGIN_ID = "ai.branespace.fixture.memory_revectorization_start"
MEMORY_PROVIDER_ID = f"{MEMORY_PLUGIN_ID}.provider"
MEMORY_SCOPE_ID = "fixture.memory.revectorization.scope.v1"


GENERATION_PIN = "private-generation-pin-never-persist"
SOURCE_PROVIDER_ID = "fixture.source.embedding.provider"
SOURCE_MODEL_ID = "fixture.source.embedding.model.v1"
CONNECTION_TYPE_ID = "fixture.local.embedding.connection.v1"
CONNECTION_TYPE_DIGEST = "sha256:" + ("b" * 64)


@dataclass(frozen=True, slots=True)
class _Fixture:
    storage_provider: ConversationStorageProvider
    app_home: Path
    source_root: Path
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    target_binding: ModelEmbeddingOperationBindingContext
    eligibility: _EligibleMemoryRevectorizationEmbeddingTarget
    target_scope: ModelEmbeddingAuthorityScope
    settings_revision: str
    memory_handler_log: Path
    model_handler_log: Path
    pin_read_log: Path


@contextmanager
def _temporary_fixture():
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        home = initialized_home(root)
        with conversation_storage_scope(home) as provider:
            fixture = _build_fixture(root, app_home=home, storage_provider=provider)
            try:
                yield fixture
            finally:
                asyncio.run(fixture.mounted_runtime.stop())


def _build_fixture(
    root: Path, *, app_home: Path, storage_provider: ConversationStorageProvider
) -> _Fixture:
    app_home = ensure_home(app_home)
    source_root = root / "plugins"
    source_root.mkdir(parents=True, exist_ok=True)
    memory_steward_dir = source_root / "core.memory"
    memory_steward_dir.mkdir()
    shutil.copy2(CORE_MEMORY_MANIFEST, memory_steward_dir / "plugin.json")
    _copy_contract_steward(source_root)
    for steward_dir in (memory_steward_dir, source_root / "core.models"):
        steward_manifest = json.loads((steward_dir / "plugin.json").read_text(encoding="utf-8"))
        if (
            steward_manifest["entrypoints"] != {}
            or steward_manifest.get("runtime_artifacts", []) != []
        ):
            raise AssertionError("contract steward fixture must remain source-only")

    memory_handler_log = root / "memory-handler.log"
    model_handler_log = root / "model-handler.log"
    pin_read_log = root / "pin-reads.log"
    _write_memory_provider(
        source_root,
        memory_handler_log=memory_handler_log,
        pin_read_log=pin_read_log,
    )
    _write_provider_plugin(
        source_root,
        provider_call_log_path=model_handler_log,
        behavior="valid",
    )

    for plugin_id in (
        EMBEDDING_PROVIDER_PLUGIN_ID,
        MEMORY_PLUGIN_ID,
    ):
        arguments = dict(
            home=app_home,
            plugin_id=plugin_id,
            storage_provider=storage_provider,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        install_plugin(**arguments, plugin_source_roots=(source_root,))
        enable_plugin(**arguments)
        activated = activate_plugin(**arguments, plugin_source_roots=(source_root,))
        if not activated.activated:
            raise AssertionError("fixture activation failed")

    runtime = load_plugin_runtime_providers(
        storage_provider=storage_provider,
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    activated_plugin_ids = {
        activation.plugin_id for activation in runtime.activated_manifest_digests
    }
    if activated_plugin_ids & {
        MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    }:
        raise AssertionError("source-only contract steward acquired lifecycle authority")
    settings_snapshot = replace_plugin_settings(
        storage_provider=storage_provider,
        home=app_home,
        plugin_source_roots=(source_root,),
        plugin_id=MEMORY_PLUGIN_ID,
        settings=_settings_document(),
        expected_revision=None,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        runtime_snapshot=runtime,
    )
    actual_binding = resolve_model_embedding_operation_binding(
        storage_provider=storage_provider,
        home=app_home,
        plugin_source_roots=(source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=MEMORY_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
    )
    target_binding = replace(
        actual_binding,
        provider_class="local_runtime",
        data_egress_class="local_process",
        connection_type_id=CONNECTION_TYPE_ID,
    )
    eligibility = _EligibleMemoryRevectorizationEmbeddingTarget(
        provider_id=target_binding.provider_id,
        provider_plugin_id=target_binding.provider_plugin_id,
        model_id=target_binding.model_id,
        capability_name=target_binding.capability_name,
        risk_class=target_binding.risk_class,
        provider_class=target_binding.provider_class,
        data_egress_class=target_binding.data_egress_class,
        connection_type_id=CONNECTION_TYPE_ID,
        connection_type_digest=CONNECTION_TYPE_DIGEST,
    )
    target_scope = ModelEmbeddingAuthorityScope.from_parts(
        provider_id=target_binding.provider_id,
        provider_plugin_id=target_binding.provider_plugin_id,
        provider_class=target_binding.provider_class,
        model_id=target_binding.model_id,
        vector_space_digest=target_binding.vector_space_digest,
        data_egress_class=target_binding.data_egress_class,
        connection_type_id=target_binding.connection_type_id,
    )
    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=runtime,
        source_roots=(source_root,),
    )
    fixture = _Fixture(
        storage_provider=storage_provider,
        app_home=app_home,
        source_root=source_root,
        runtime=runtime,
        mounted_runtime=mounted_runtime,
        target_binding=target_binding,
        eligibility=eligibility,
        target_scope=target_scope,
        settings_revision=settings_snapshot.revision,
        memory_handler_log=memory_handler_log,
        model_handler_log=model_handler_log,
        pin_read_log=pin_read_log,
    )
    try:
        _grant_target(fixture)
    except BaseException:
        with suppress(BaseException):
            asyncio.run(mounted_runtime.stop())
        raise
    return fixture


def _write_memory_provider(
    source_root: Path,
    *,
    memory_handler_log: Path,
    pin_read_log: Path,
) -> None:
    plugin_dir = source_root / "memory_revectorization_start"
    plugin_dir.mkdir()
    embedding_fixtures._write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=MEMORY_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MEMORY_REVECTORIZE_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": (
                                    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID
                                ),
                                "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
                                "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
                            }
                        ],
                    }
                ],
                "requires": [MODEL_EMBED_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MODEL_EMBED_CAPABILITY_NAME,
                        "accepts": [embedding_fixtures._contract_reference()],
                    }
                ],
            },
            migrations=[],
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
        _memory_runtime_source(
            memory_handler_log=memory_handler_log,
            pin_read_log=pin_read_log,
        ),
        encoding="utf-8",
    )


def _memory_runtime_source(*, memory_handler_log: Path, pin_read_log: Path) -> str:
    return f"""from __future__ import annotations

MEMORY_HANDLER_LOG = {str(memory_handler_log)!r}
PIN_READ_LOG = {str(pin_read_log)!r}


def handle_revectorize(_request, _context):
    with open(MEMORY_HANDLER_LOG, "a", encoding="utf-8") as stream:
        stream.write("called\\n")
    raise AssertionError("START admission must not invoke the Memory provider")


def resolve_active_generation(query, context):
    with open(PIN_READ_LOG, "a", encoding="utf-8") as stream:
        stream.write("read\\n")
    generation = context.provider_database.snapshot().generation
    row = None if generation is None else (
        generation.generation_pin,
        generation.vector_space.payload['provider_id'],
        generation.vector_space.model_id,
        generation.vector_space.payload['schema_id'],
        generation.vector_space.digest,
    )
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


def register(context):
    context.provide_capability(
        provider_id={MEMORY_PROVIDER_ID!r},
        capability_name={MEMORY_REVECTORIZE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_revectorize,
    )
    context.declare_provider_contract(
        provider_id={MEMORY_PROVIDER_ID!r},
        steward_plugin_id={MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_REVECTORIZE_CONTRACT_ID!r},
        contract_digest={MEMORY_REVECTORIZE_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={MEMORY_PROVIDER_ID!r},
        resolver=resolve_active_generation,
    )
"""


def _settings_document() -> dict[str, Any]:
    return {
        "embedding_target": {
            "provider_id": EMBEDDING_PROVIDER_ID,
            "model_id": FIXTURE_MODEL_ID,
        }
    }


def _insert_active_generation(
    fixture: _Fixture,
    *,
    scope_id: str = MEMORY_SCOPE_ID,
    same_as_target: bool = False,
) -> None:
    vector_space = fixture.target_binding.vector_space
    if not same_as_target:
        vector_space = ModelEmbeddingVectorSpace.from_payload(
            {
                **vector_space.payload,
                "provider_id": SOURCE_PROVIDER_ID,
                "model_id": SOURCE_MODEL_ID,
            }
        )
    generation = MemoryCorpusGeneration(GENERATION_PIN, vector_space, fixture.settings_revision)
    owner = MemoryCorpusOwner(MEMORY_PLUGIN_ID, scope_id)
    observation = MemoryObservationIdentity(str(uuid4()), "sha256:" + "a" * 64, str(uuid4()))
    dimensions = vector_space.payload["dimensions"]
    item = MemoryRetainedItem(
        str(uuid4()),
        1,
        "Synthetic rebuild source item.",
        struct.pack("<" + "f" * dimensions, 1.0, *([0.0] * (dimensions - 1))),
    )
    with fixture.storage_provider.session() as session, session.transaction() as scope:
        session.memory_corpus.reserve(
            owner=owner, observation=observation, expected_generation_pin=None, scope=scope
        )
        session.memory_corpus.retain(
            owner=owner,
            observation=observation,
            expected_generation_pin=None,
            generation=generation,
            items=(item,),
            scope=scope,
        )
    if (fixture.app_home / "data" / "plugins").exists():
        raise AssertionError("Memory rebuild fixture created a private database")


def _stage_ready_rebuild(fixture: _Fixture, job_id: str) -> None:
    owner = MemoryCorpusOwner(MEMORY_PLUGIN_ID, MEMORY_SCOPE_ID)
    target = MemoryCorpusGeneration(
        "target-" + job_id, fixture.target_binding.vector_space, fixture.settings_revision
    )
    with fixture.storage_provider.session() as session, session.transaction() as scope:
        corpus = session.memory_corpus
        source = corpus.snapshot(owner=owner).generation
        if source is None:
            raise AssertionError("Rebuild fixture has no active source generation")
        state = corpus.begin_rebuild(
            owner=owner,
            job_id=job_id,
            source_generation_pin=source.generation_pin,
            target=target,
            scope=scope,
        )
        page = corpus.read_rebuild_page(owner=owner, expected=state, scope=scope)
        if len(page) != 1:
            raise AssertionError("Rebuild fixture requires exactly one retained item")
        dimensions = target.vector_space.payload["dimensions"]
        vector = struct.pack("<" + "f" * dimensions, 0.0, 1.0, *([0.0] * (dimensions - 2)))
        state = corpus.commit_rebuild_page(
            owner=owner, expected=state, page=page, vectors=(vector,), scope=scope
        )
        ready = corpus.ready_rebuild(owner=owner, expected=state, scope=scope)
        if ready.state != "ready":
            raise AssertionError("Rebuild did not reach ready state")


def _confirm_active(context: Any, *, target: bool, pin: str = GENERATION_PIN) -> None:
    vector_space = context.target_vector_space if target else context.source_vector_space
    context.active_generation.confirm_current(
        generation_pin=pin,
        embedding_provider_id=vector_space.provider_id,
        embedding_model_id=vector_space.model_id,
        vector_space_schema_id=vector_space.schema_id,
        vector_space_digest=vector_space.digest,
    )


def _promote_source_to_target(database: Any, context: Any) -> None:
    generation = database.snapshot().generation
    _confirm_active(context, target=False, pin=generation.generation_pin)
    database.promote()


def _run_promotion_phase(context: Any):
    if context.phase == "build":
        context.promote(lambda database: _promote_source_to_target(database, context))
        return {"schema_version": 1, "outcome": "activated"}
    if context.phase == "promotion_reconciliation":

        def confirm(database):
            generation = database.snapshot().generation
            _confirm_active(context, target=True, pin=generation.generation_pin)
            database.confirm_promoted()

        context.confirm_promoted(confirm)
        return {"schema_version": 1, "outcome": "already_active"}
    raise AssertionError("unexpected promotion phase")


def _grant_target(fixture: _Fixture) -> None:
    with fixture.storage_provider.session() as session:
        ScopedPermissionGrantService(
            grants=session.scoped_permissions, events=session.events, transactions=session
        ).grant(
            caller_plugin_id=MEMORY_PLUGIN_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=fixture.target_scope.schema_id,
            authority_scope=fixture.target_scope.payload,
            authority_scope_digest=fixture.target_scope.digest,
            actor_id="fixture",
        )


def _revoke_target_grant(fixture: _Fixture) -> None:
    with fixture.storage_provider.session() as session:
        ScopedPermissionGrantService(
            grants=session.scoped_permissions, events=session.events, transactions=session
        ).revoke(
            caller_plugin_id=MEMORY_PLUGIN_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=fixture.target_scope.schema_id,
            authority_scope_digest=fixture.target_scope.digest,
            actor_id="fixture",
        )


@contextmanager
def _patched_target(
    fixture: _Fixture, *, module=start_commands, eligibility=None, target_binding=None
):
    with (
        patch.object(
            module,
            "_inspect_memory_revectorization_target_eligibility",
            return_value=fixture.eligibility if eligibility is None else eligibility,
        ),
        patch.object(
            module,
            "resolve_model_embedding_operation_binding",
            return_value=fixture.target_binding if target_binding is None else target_binding,
        ),
    ):
        yield


def _cli_start(
    fixture: _Fixture,
    *,
    expected_settings_revision: str | None = None,
):
    return start_memory_revectorization_from_local_operator(
        home=fixture.app_home,
        mounted_runtime=fixture.mounted_runtime,
        memory_provider_id=MEMORY_PROVIDER_ID,
        memory_scope_id=MEMORY_SCOPE_ID,
        expected_settings_revision=(
            fixture.settings_revision
            if expected_settings_revision is None
            else expected_settings_revision
        ),
        plugin_source_roots=(fixture.source_root,),
        actor_id="fixture.local.operator",
    )


def _queue_active_generation(test, fixture: _Fixture) -> str:
    _insert_active_generation(fixture)
    with _patched_target(fixture):
        started = _cli_start(fixture)
    test.assertEqual(started.result_state, "queued")
    assert started.job_id is not None
    return started.job_id


def _authorization_row(fixture: _Fixture, job_id: str | None) -> Any:
    assert job_id is not None
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        row = connection.execute(
            """
            SELECT state, acquisition_generation
            FROM memory_revectorization_job_authorizations
            WHERE job_id = ?
            """,
            (job_id,),
        ).fetchone()
    assert row is not None
    return row


def _install_handler(fixture: _Fixture, handler: Any) -> None:
    runtime = fixture.mounted_runtime.loading_result
    handlers = tuple(
        ProviderHandlerReference(
            provider_id=reference.provider_id,
            provider_plugin_id=reference.provider_plugin_id,
            capability_name=reference.capability_name,
            handler=(handler if reference.provider_id == MEMORY_PROVIDER_ID else reference.handler),
        )
        for reference in runtime.provider_handlers
    )
    fixture.mounted_runtime._loading_result = replace(
        runtime,
        provider_handlers=handlers,
    )


def _job_state(fixture: _Fixture, job_id: str) -> str:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        row = connection.execute(
            "SELECT state FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
    assert row is not None
    return row[0]


def _runtime_child_counts(fixture: _Fixture) -> tuple[int, int]:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        return (
            connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
            connection.execute("SELECT COUNT(*) FROM moves").fetchone()[0],
        )


def _pin_read_count(fixture: _Fixture) -> int:
    if not fixture.pin_read_log.exists():
        return 0
    return len(fixture.pin_read_log.read_text(encoding="utf-8").splitlines())
