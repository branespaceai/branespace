from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_recall_authority,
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
    MemoryRecallParticipantSelection,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    prepare_memory_recall_participant,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

CALLER_PLUGIN_ID = "ai.branespace.fixture.memory_recall_caller"
PROVIDER_PLUGIN_ID = "ai.branespace.fixture.memory_recall_provider"
PROVIDER_ID = "ai.branespace.fixture.memory_recall_provider.default"

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"

_RECALLED_SENTINEL = "private recalled text sentinel 4e399"
_PROVIDER_ERROR_SENTINEL = "private recall provider failure 4e399"
_PROVIDER_INTERRUPT_SENTINEL = "private recall provider interrupt 4e399"
_AWAITABLE_CLOSE_INTERRUPT_SENTINEL = "private awaitable close interrupt 4e399"


@dataclass(frozen=True, slots=True)
class _Fixture:
    app_home: Path
    source_root: Path
    mounted_runtime: MountedPluginRuntime
    participant: PreparedMemoryRecallParticipant
    mode_path: Path
    call_log_path: Path
    retained_context_key: str


def _build_fixture(
    root: Path, app_home: Path, storage_provider: ConversationStorageProvider
) -> _Fixture:
    source_root = root / "plugins"
    mode_path = root / "provider-mode.txt"
    call_log_path = root / "provider-calls.log"
    retained_context_key = f"_branespace_recall_context_{uuid4().hex}"
    mode_path.write_text("empty_success\n", encoding="utf-8")

    write_memory_contract_steward(source_root)
    _write_caller(source_root)
    _write_provider(
        source_root,
        mode_path=mode_path,
        call_log_path=call_log_path,
        retained_context_key=retained_context_key,
    )
    for plugin_id in (
        PROVIDER_PLUGIN_ID,
        CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)

    runtime = load_plugin_runtime_providers(
        home=app_home,
        storage_provider=storage_provider,
        plugin_source_roots=(source_root,),
    )
    if MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID in {
        activation.plugin_id for activation in runtime.activated_manifest_digests
    }:
        raise AssertionError("source-only contract steward acquired lifecycle authority")
    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=runtime,
        source_roots=(source_root,),
    )
    owner = _activation(runtime.activated_manifest_digests, PROVIDER_PLUGIN_ID)
    selection = MemoryRecallParticipantSelection(
        provider_id=PROVIDER_ID,
        participant_ordinal=0,
        participant_required=True,
        memory_scope=MemoryScopeProfile("fixture.memory.scope.personal.v1"),
        recipient=MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
        downstream_flow=MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
        policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
        limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        dependency=MemoryDependencyProfile.for_recall(
            "fixture.memory.dependencies.model_free_recall.v1",
            owner,
        ),
    )
    participant = prepare_memory_recall_participant(
        home=app_home,
        plugin_source_roots=(source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=selection,
    )
    grant_memory_recall_authority(
        storage_provider=storage_provider,
        home=app_home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(source_root,),
    )
    return _Fixture(
        app_home=app_home,
        source_root=source_root,
        mounted_runtime=mounted_runtime,
        participant=participant,
        mode_path=mode_path,
        call_log_path=call_log_path,
        retained_context_key=retained_context_key,
    )


@contextmanager
def recall_fixture(build=_build_fixture):
    """Keep the selected store open through provider teardown and terminal event recording."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        home = initialized_home(root)
        with closing(select_core_storage(home)) as selected:
            fixture = build(root, home, selected.conversation_storage())
            try:
                yield fixture
            finally:
                asyncio.run(fixture.mounted_runtime.stop())


def write_memory_contract_steward(source_root: Path) -> None:
    plugin_dir = source_root / "core.memory"
    plugin_dir.mkdir(parents=True)
    shutil.copy2(CORE_MEMORY_MANIFEST, plugin_dir / "plugin.json")
    manifest_path = plugin_dir / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["entrypoints"] != {} or manifest.get("runtime_artifacts", []) != []:
        raise AssertionError("contract steward fixture must remain source-only")


def _write_caller(source_root: Path) -> None:
    plugin_dir = source_root / "memory_recall_caller"
    plugin_dir.mkdir(parents=True)
    reference = _contract_reference()
    _write_json(
        plugin_dir / "plugin.json",
        memory_fixture_manifest(
            plugin_id=CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": [MEMORY_RECALL_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MEMORY_RECALL_CAPABILITY_NAME,
                        "accepts": [reference],
                    }
                ],
            },
        ),
    )


def _write_provider(
    source_root: Path,
    *,
    mode_path: Path,
    call_log_path: Path,
    retained_context_key: str,
) -> None:
    plugin_dir = source_root / "memory_recall_provider"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        memory_fixture_manifest(
            plugin_id=PROVIDER_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MEMORY_RECALL_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [_contract_reference()],
                    }
                ],
                "requires": [],
            },
            runtime_artifacts=["runtime.py"],
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        _provider_runtime_source(
            mode_path=mode_path,
            call_log_path=call_log_path,
            retained_context_key=retained_context_key,
        ),
        encoding="utf-8",
    )


def _provider_runtime_source(
    *,
    mode_path: Path,
    call_log_path: Path,
    retained_context_key: str,
) -> str:
    return f"""from __future__ import annotations

import builtins

MODE_PATH = {str(mode_path)!r}
CALL_LOG_PATH = {str(call_log_path)!r}
RETAINED_CONTEXT_KEY = {retained_context_key!r}


class FixtureProviderInterrupt(BaseException):
    pass


class FixtureAwaitableCloseInterrupt(BaseException):
    pass


def append_log(value):
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(value + "\\n")


class FixtureAwaitable:
    def __init__(self, context, *, close_raises=False, mode="awaitable_result"):
        self.context = context
        self.close_raises = close_raises
        self.mode = mode

    def __await__(self):
        if False:
            yield None
        return {{"schema_version": 1, "items": []}}

    def close(self):
        work_called = False

        def work(_database):
            nonlocal work_called
            work_called = True

        try:
            self.context.provider_database.with_transaction(work)
        except Exception:
            status = "closed_after_revocation" if not work_called else "work_ran"
        else:
            status = "context_still_live"
        append_log(self.mode + ":" + status)
        if self.close_raises:
            error = FixtureAwaitableCloseInterrupt(
                {_AWAITABLE_CLOSE_INTERRUPT_SENTINEL!r}
            )
            setattr(builtins, RETAINED_CONTEXT_KEY + "_close_error", error)
            raise error


def handle_recall(request, context):
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    append_log(f"{{mode}}:{{type(request).__name__}}")
    if mode == "ordinary_exception":
        raise RuntimeError({_PROVIDER_ERROR_SENTINEL!r})
    if mode == "base_exception":
        raise FixtureProviderInterrupt({_PROVIDER_INTERRUPT_SENTINEL!r})
    if mode == "malformed_response":
        return {{"schema_version": 1, "items": [{{"text": ""}}]}}
    if mode == "nonempty_without_database":
        return {{"schema_version": 1, "items": [{{"text": {_RECALLED_SENTINEL!r}}}]}}
    if mode == "retain_context":
        setattr(builtins, RETAINED_CONTEXT_KEY, context)
    if mode == "embed_query_argument":
        try:
            context.embed_query("provider-supplied argument")
        except Exception:
            append_log("embed_query_argument:caught")
    if mode == "embed_query_without_dependency":
        try:
            context.embed_query()
        except Exception:
            append_log("embed_query_without_dependency:caught")
    if mode == "nested_database_transaction":
        def outer_work(_database):
            try:
                context.provider_database.with_transaction(lambda _inner: None)
            except Exception:
                append_log("nested_database_transaction:inner_caught")

        try:
            context.provider_database.with_transaction(outer_work)
        except Exception:
            append_log("nested_database_transaction:outer_caught")
    if mode == "async_database_callback":
        async def async_work(_database):
            return None

        try:
            context.provider_database.with_transaction(async_work)
        except Exception:
            append_log("async_database_callback:caught")
    if mode == "awaitable_result":
        return FixtureAwaitable(context)
    if mode == "awaitable_close_base_exception":
        setattr(builtins, RETAINED_CONTEXT_KEY, context)
        return FixtureAwaitable(
            context,
            close_raises=True,
            mode="awaitable_close_base_exception",
        )
    return {{"schema_version": 1, "items": []}}


def register(context):
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={MEMORY_RECALL_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_recall,
    )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_RECALL_CONTRACT_ID!r},
        contract_digest={MEMORY_RECALL_CONTRACT_DIGEST!r},
    )
"""


def memory_fixture_manifest(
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


def _contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MEMORY_RECALL_CONTRACT_ID,
        "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
    }


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _activation(
    activations: tuple[ActivatedPluginManifestDigest, ...],
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    return next(item for item in activations if item.plugin_id == plugin_id)


def _provider_calls(fixture: _Fixture) -> tuple[str, ...]:
    if not fixture.call_log_path.exists():
        return ()
    return tuple(fixture.call_log_path.read_text(encoding="utf-8").splitlines())


def _provider_call_count(fixture: _Fixture) -> int:
    return len(_provider_calls(fixture))


def _memory_events(fixture: _Fixture):
    return read_events_by_type(
        database_path(fixture.app_home),
        event_types=(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        ),
    )


def _outcome_payload(fixture: _Fixture):
    outcomes = tuple(
        event
        for event in _memory_events(fixture)
        if event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
    )
    if len(outcomes) != 1:
        raise AssertionError(f"expected one Memory outcome fact, got {len(outcomes)}")
    return outcomes[0].payload
