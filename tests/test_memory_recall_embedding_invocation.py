from __future__ import annotations

import asyncio
import builtins
import json
import shutil
import tempfile
import unittest
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.memory_operations import database_facets, recall_invocations
from branespace.app.services.memory_operations.authority_commands import (
    grant_memory_recall_authority,
    revoke_memory_recall_authority,
)
from branespace.app.services.memory_operations.bindings import (
    MemoryDependencyProfile,
    MemoryQueryEmbeddingDependency,
)
from branespace.app.services.memory_operations.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory_operations.plans import (
    MemoryRecallParticipantSelection,
    PreparedMemoryRecallParticipant,
    prepare_memory_recall_participant,
)
from branespace.app.services.memory_operations.recall_invocations import (
    _MemoryRecallContextUnavailable,
    _run_memory_recall_participant,
)
from branespace.app.services.memory_provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.app.services.model_embedding.authority_commands import (
    grant_model_embedding_authority,
    revoke_model_embedding_authority,
)
from branespace.app.services.model_embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operation_invocations import (
    MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
    MEMORY_RECALL_SUCCEEDED_REASON,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryRecallResponse,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_DIMENSIONS,
    FIXTURE_DOCUMENT_PREPROCESSING_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_NORMALIZATION,
    FIXTURE_QUERY_PREPROCESSING_ID,
    FIXTURE_REVISION_ID,
    FIXTURE_REVISION_KIND,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_ID as EMBEDDING_PROVIDER_ID,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_PLUGIN_ID as EMBEDDING_PROVIDER_PLUGIN_ID,
)
from tests.model_embedding_provider_fixture import (
    _copy_contract_steward as _copy_models_contract_steward,
)
from tests.model_embedding_provider_fixture import (
    _write_provider_plugin as _write_embedding_provider_plugin,
)
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

CALLER_PLUGIN_ID = "ai.branespace.fixture.memory_recall_embedding_caller"
MEMORY_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.memory_recall_embedding_provider"
MEMORY_PROVIDER_ID = f"{MEMORY_PROVIDER_PLUGIN_ID}.default"

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"

_PROMPT = "sealed query input sentinel 5f78c"
_SEEDED_PRIVATE_TEXT = "seeded private memory sentinel 5f78c"


@dataclass(frozen=True, slots=True)
class _Fixture:
    app_home: Path
    source_root: Path
    mounted_runtime: MountedPluginRuntime
    participant: PreparedMemoryRecallParticipant
    mode_path: Path
    memory_call_log_path: Path
    embedding_call_log_path: Path
    retained_callbacks_key: str


class MemoryRecallEmbeddingInvocationTests(unittest.TestCase):
    def test_sealed_query_embedding_then_known_read_releases_one_seeded_item_in_order(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            snapshots: list[MemoryProviderDatabaseOperationSnapshot] = []
            original_classifier = recall_invocations._classify_memory_recall_database_snapshot

            def capture_snapshot(snapshot):
                snapshots.append(snapshot)
                return original_classifier(snapshot)

            with patch.object(
                recall_invocations,
                "_classify_memory_recall_database_snapshot",
                side_effect=capture_snapshot,
            ):
                result = _invoke(fixture, mode="success")

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertIs(type(result.response), MemoryRecallResponse)
            assert result.response is not None
            self.assertEqual(result.response.text_items, (_SEEDED_PRIVATE_TEXT,))
            self.assertEqual(_memory_call_count(fixture), 1)

            embedding_calls = _embedding_calls(fixture)
            self.assertEqual(len(embedding_calls), 1)
            self.assertEqual(
                embedding_calls[0],
                {
                    "input": [{"text": _PROMPT, "type": "text"}],
                    "purpose": "retrieval_query",
                    "requested_model_id": FIXTURE_MODEL_ID,
                },
            )

            relevant_events = tuple(
                event
                for event in _all_events(fixture)
                if event.event_type
                in {
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                }
            )
            self.assertEqual(
                tuple(event.event_type for event in relevant_events),
                (
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                tuple(event.sequence for event in relevant_events),
                tuple(sorted(event.sequence for event in relevant_events)),
            )
            started = relevant_events[1]
            self.assertEqual(started.payload["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
            self.assertEqual(started.payload["caller_plugin_id"], MEMORY_PROVIDER_PLUGIN_ID)
            self.assertEqual(started.payload["selected_provider_id"], EMBEDDING_PROVIDER_ID)
            self.assertEqual(started.payload["selected_model_id"], FIXTURE_MODEL_ID)

            self.assertEqual(len(snapshots), 1)
            snapshot = snapshots[0]
            self.assertIs(type(snapshot), MemoryProviderDatabaseOperationSnapshot)
            self.assertTrue(snapshot.revoked)
            self.assertFalse(snapshot.outcome_unknown)
            self.assertEqual(len(snapshot.sessions), 1)
            self.assertIs(snapshot.sessions[0].mode, MemoryProviderDatabaseSessionMode.READ)
            self.assertIs(
                snapshot.sessions[0].outcome,
                MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
            )
            outcome = _memory_outcome(fixture)
            self.assertEqual(outcome.payload["outcome_reason"], MEMORY_RECALL_SUCCEEDED_REASON)
            self.assertEqual(outcome.payload["recall_item_count"], 1)

    def test_nonempty_response_without_a_confirmed_read_is_not_released(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            snapshots: list[MemoryProviderDatabaseOperationSnapshot] = []
            original_classifier = recall_invocations._classify_memory_recall_database_snapshot

            def capture_snapshot(snapshot):
                snapshots.append(snapshot)
                return original_classifier(snapshot)

            with patch.object(
                recall_invocations,
                "_classify_memory_recall_database_snapshot",
                side_effect=capture_snapshot,
            ):
                result = _invoke(fixture, mode="nonempty_without_read")

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertIsNone(result.response)
            self.assertNotIn(_SEEDED_PRIVATE_TEXT, repr(result))
            self.assertEqual(len(_embedding_calls(fixture)), 1)
            self.assertEqual(len(snapshots), 1)
            self.assertEqual(snapshots[0].sessions, ())
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_RESPONSE_INVALID_REASON,
            )

    def test_second_embedding_attempt_caught_by_plugin_poison_fails_without_release(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="double_embed_caught")

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertIsNone(result.response)
            self.assertNotIn(_SEEDED_PRIVATE_TEXT, repr(result))
            self.assertEqual(len(_embedding_calls(fixture)), 1)
            self.assertEqual(
                _embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
            )

    def test_embedding_inside_database_transaction_is_blocked_and_read_rolls_back(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            snapshots: list[MemoryProviderDatabaseOperationSnapshot] = []
            original_classifier = recall_invocations._classify_memory_recall_database_snapshot

            def capture_snapshot(snapshot):
                snapshots.append(snapshot)
                return original_classifier(snapshot)

            with patch.object(
                recall_invocations,
                "_classify_memory_recall_database_snapshot",
                side_effect=capture_snapshot,
            ):
                result = _invoke(fixture, mode="embed_inside_database_caught")

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertIsNone(result.response)
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(_embedding_event_types(fixture), ())
            self.assertEqual(len(snapshots), 1)
            self.assertEqual(len(snapshots[0].sessions), 1)
            self.assertIs(
                snapshots[0].sessions[0].mode,
                MemoryProviderDatabaseSessionMode.READ,
            )
            self.assertIs(
                snapshots[0].sessions[0].outcome,
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
            )
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
            )

    def test_child_authority_denial_caught_by_plugin_remains_memory_authority_denied(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            revoked = False

            def revoke_after_started() -> None:
                nonlocal revoked
                if not revoked and _embedding_event_types(fixture) == (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                ):
                    _revoke_embedding_authority(fixture)
                    revoked = True

            result = _invoke(
                fixture,
                mode="child_authority_denied_caught",
                revalidate_outer_flow=revoke_after_started,
            )

            self.assertTrue(revoked)
            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertIsNone(result.response)
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(
                _embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
            )

    def test_retained_embedding_and_database_callbacks_are_revoked_after_success(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            try:
                result = _invoke(fixture, mode="retain_callbacks")
                embed_query, with_transaction = getattr(
                    builtins,
                    fixture.retained_callbacks_key,
                )
                work_called = False

                def work(_database) -> None:
                    nonlocal work_called
                    work_called = True

                with self.assertRaises(RuntimeError):
                    embed_query()
                with self.assertRaises(RuntimeError):
                    with_transaction(work)

                self.assertEqual(result.invocation_state, "succeeded")
                self.assertIsNotNone(result.response)
                self.assertFalse(work_called)
                self.assertEqual(len(_embedding_calls(fixture)), 1)
            finally:
                if hasattr(builtins, fixture.retained_callbacks_key):
                    delattr(builtins, fixture.retained_callbacks_key)

    def test_runtime_stop_after_child_completion_withholds_embedding_and_recall_response(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            original_child_invocation = recall_invocations._invoke_presealed_model_embedding

            def stop_runtime_after_child(**kwargs):
                child_result = original_child_invocation(**kwargs)
                asyncio.run(fixture.mounted_runtime.stop())
                return child_result

            with patch.object(
                recall_invocations,
                "_invoke_presealed_model_embedding",
                side_effect=stop_runtime_after_child,
            ):
                result = _invoke(
                    fixture,
                    mode="runtime_stop_after_embedding_caught",
                )

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            self.assertNotIn(_SEEDED_PRIVATE_TEXT, repr(result))
            self.assertEqual(_memory_call_count(fixture), 1)
            self.assertEqual(len(_embedding_calls(fixture)), 1)
            self.assertEqual(
                _embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
            )

    def test_cross_thread_poison_during_child_revalidation_prevents_provider_egress(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            revalidation_count = 0
            thread_errors: list[BaseException] = []

            def revalidate() -> None:
                nonlocal revalidation_count
                revalidation_count += 1
                if revalidation_count != 3:
                    return
                context = getattr(builtins, fixture.retained_callbacks_key)

                def misuse_context() -> None:
                    try:
                        context.provider_database.with_transaction(lambda _database: None)
                    except BaseException as exc:
                        thread_errors.append(exc)

                thread = Thread(target=misuse_context)
                thread.start()
                thread.join()

            try:
                result = _invoke(
                    fixture,
                    mode="cross_thread_during_embedding_revalidation",
                    revalidate_outer_flow=revalidate,
                )

                self.assertEqual(result.invocation_state, "unavailable")
                self.assertIsNone(result.response)
                self.assertEqual(revalidation_count, 3)
                self.assertEqual(len(thread_errors), 1)
                self.assertIs(type(thread_errors[0]), _MemoryRecallContextUnavailable)
                self.assertEqual(_embedding_calls(fixture), ())
                self.assertEqual(
                    _embedding_event_types(fixture),
                    (
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                    ),
                )
                self.assertEqual(
                    _memory_outcome(fixture).payload["outcome_reason"],
                    MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
                )
            finally:
                if hasattr(builtins, fixture.retained_callbacks_key):
                    delattr(builtins, fixture.retained_callbacks_key)

    def test_memory_grant_revoked_immediately_before_read_admission_stays_denied(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            original_transaction = database_facets._MemoryOperationDatabaseContext.with_transaction
            transaction_attempt_count = 0

            def revoke_before_transaction(context, work):
                nonlocal transaction_attempt_count
                transaction_attempt_count += 1
                revoke_memory_recall_authority(
                    home=fixture.app_home,
                    caller_plugin_id=fixture.participant.binding.caller_plugin_id,
                    selection=fixture.participant.selection,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(fixture.source_root,),
                )
                return original_transaction(context, work)

            with patch.object(
                database_facets._MemoryOperationDatabaseContext,
                "with_transaction",
                new=revoke_before_transaction,
            ):
                result = _invoke(
                    fixture,
                    mode="transaction_authority_denied_caught",
                )

            self.assertEqual(transaction_attempt_count, 1)
            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertIsNone(result.response)
            self.assertNotIn(_SEEDED_PRIVATE_TEXT, repr(result))
            self.assertEqual(_memory_call_count(fixture), 1)
            self.assertEqual(len(_embedding_calls(fixture)), 1)
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
            )


def _build_fixture(root: Path) -> _Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    mode_path = root / "memory-provider-mode.txt"
    memory_call_log_path = root / "memory-provider-calls.log"
    embedding_call_log_path = root / "embedding-provider-calls.log"
    retained_callbacks_key = f"_branespace_memory_callbacks_{uuid4().hex}"
    mode_path.write_text("success\n", encoding="utf-8")

    _write_memory_contract_steward(source_root)
    _copy_models_contract_steward(source_root)
    _write_caller(source_root)
    _write_memory_provider(
        source_root,
        mode_path=mode_path,
        call_log_path=memory_call_log_path,
        retained_callbacks_key=retained_callbacks_key,
    )
    embedding_manifest_path = _write_embedding_provider_plugin(
        source_root,
        provider_call_log_path=embedding_call_log_path,
        behavior="valid",
    )
    (embedding_manifest_path.parent / "runtime.py").write_text(
        _embedding_runtime_source(embedding_call_log_path),
        encoding="utf-8",
    )

    for plugin_id in (
        EMBEDDING_PROVIDER_PLUGIN_ID,
        MEMORY_PROVIDER_PLUGIN_ID,
        CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)

    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    if {
        MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    } & {activation.plugin_id for activation in runtime.activated_manifest_digests}:
        raise AssertionError("source-only contract steward acquired lifecycle authority")
    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=runtime,
        source_roots=(source_root,),
    )
    owner = _activation(runtime.activated_manifest_digests, MEMORY_PROVIDER_PLUGIN_ID)
    embedding_binding = resolve_model_embedding_operation_binding(
        home=app_home,
        plugin_source_roots=(source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=MEMORY_PROVIDER_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
    )
    dependency = MemoryDependencyProfile.for_recall(
        "fixture.memory.dependencies.sealed_query_embedding.v1",
        owner,
        query_embedding=MemoryQueryEmbeddingDependency(embedding_binding),
    )
    selection = MemoryRecallParticipantSelection(
        provider_id=MEMORY_PROVIDER_ID,
        participant_ordinal=0,
        participant_required=True,
        memory_scope=MemoryScopeProfile("fixture.memory.scope.personal.v1"),
        recipient=MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
        downstream_flow=MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
        policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
        limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        dependency=dependency,
    )
    participant = prepare_memory_recall_participant(
        home=app_home,
        plugin_source_roots=(source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=selection,
    )
    grant_memory_recall_authority(
        home=app_home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(source_root,),
    )
    grant_model_embedding_authority(
        home=app_home,
        caller_plugin_id=MEMORY_PROVIDER_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(source_root,),
        actor_id="test-user",
    )
    return _Fixture(
        app_home=app_home,
        source_root=source_root,
        mounted_runtime=mounted_runtime,
        participant=participant,
        mode_path=mode_path,
        memory_call_log_path=memory_call_log_path,
        embedding_call_log_path=embedding_call_log_path,
        retained_callbacks_key=retained_callbacks_key,
    )


def _invoke(
    fixture: _Fixture,
    *,
    mode: str,
    revalidate_outer_flow=lambda: None,
):
    fixture.mode_path.write_text(mode + "\n", encoding="utf-8")
    return _run_memory_recall_participant(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        participant=fixture.participant,
        active_generation_pin=None,
        empty_materialized=False,
        text_inputs=(_PROMPT,),
        operation_id=str(uuid4()),
        parent_operation_id=str(uuid4()),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=revalidate_outer_flow,
    )


def _revoke_embedding_authority(fixture: _Fixture) -> None:
    revoke_model_embedding_authority(
        home=fixture.app_home,
        caller_plugin_id=MEMORY_PROVIDER_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
        actor_id="test-user",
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
    plugin_dir = source_root / "memory_recall_embedding_caller"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": [MEMORY_RECALL_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MEMORY_RECALL_CAPABILITY_NAME,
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
    plugin_dir = source_root / "memory_recall_embedding_provider"
    plugin_dir.mkdir(parents=True)
    migration_path = plugin_dir / "migrations" / "001_memory.sql"
    migration_path.parent.mkdir(parents=True)
    migration_path.write_text(
        f"""
CREATE TABLE memory_items (
    item_key TEXT PRIMARY KEY NOT NULL,
    item_text TEXT NOT NULL
);
INSERT INTO memory_items(item_key, item_text)
VALUES ('seeded', {_sql_string(_SEEDED_PRIVATE_TEXT)});
""".strip()
        + "\n",
        encoding="utf-8",
    )
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=MEMORY_PROVIDER_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MEMORY_RECALL_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [_memory_contract_reference()],
                    }
                ],
                "requires": [MODEL_EMBED_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MODEL_EMBED_CAPABILITY_NAME,
                        "accepts": [_embedding_contract_reference()],
                    }
                ],
            },
            runtime_artifacts=["runtime.py"],
            migrations=["migrations/001_memory.sql"],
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

MODE_PATH = {str(mode_path)!r}
CALL_LOG_PATH = {str(call_log_path)!r}
RETAINED_CALLBACKS_KEY = {retained_callbacks_key!r}


def _read_seeded(database):
    return database.fetch_one(
        "SELECT item_text FROM memory_items WHERE item_key = ?",
        ("seeded",),
    )


def handle_recall(request, context):
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(mode + "\\n")

    if mode == "nonempty_without_read":
        context.embed_query()
        return {{"schema_version": 1, "items": [{{"text": {_SEEDED_PRIVATE_TEXT!r}}}]}}

    if mode == "double_embed_caught":
        context.embed_query()
        try:
            context.embed_query()
        except Exception:
            pass
        return {{"schema_version": 1, "items": [{{"text": {_SEEDED_PRIVATE_TEXT!r}}}]}}

    if mode == "embed_inside_database_caught":
        def work(database):
            row = _read_seeded(database)
            try:
                context.embed_query()
            except Exception:
                pass
            return row

        try:
            context.provider_database.with_transaction(work)
        except Exception:
            pass
        return {{"schema_version": 1, "items": [{{"text": {_SEEDED_PRIVATE_TEXT!r}}}]}}

    if mode == "child_authority_denied_caught":
        try:
            context.embed_query()
        except Exception:
            pass
        return {{"schema_version": 1, "items": []}}

    if mode == "runtime_stop_after_embedding_caught":
        try:
            context.embed_query()
        except Exception:
            pass
        return {{"schema_version": 1, "items": [{{"text": {_SEEDED_PRIVATE_TEXT!r}}}]}}

    if mode == "cross_thread_during_embedding_revalidation":
        setattr(builtins, RETAINED_CALLBACKS_KEY, context)
        try:
            context.embed_query()
        except Exception:
            pass
        return {{"schema_version": 1, "items": []}}

    if mode == "transaction_authority_denied_caught":
        context.embed_query()
        try:
            context.provider_database.with_transaction(_read_seeded)
        except Exception:
            pass
        return {{"schema_version": 1, "items": [{{"text": {_SEEDED_PRIVATE_TEXT!r}}}]}}

    embedding = context.embed_query()
    if len(embedding.float_vectors) != 1:
        raise RuntimeError("unexpected embedding count")
    row = context.provider_database.with_transaction(_read_seeded)
    if mode == "retain_callbacks":
        setattr(
            builtins,
            RETAINED_CALLBACKS_KEY,
            (context.embed_query, context.provider_database.with_transaction),
        )
    return {{"schema_version": 1, "items": [{{"text": row[0]}}]}}


def register(context):
    context.provide_capability(
        provider_id={MEMORY_PROVIDER_ID!r},
        capability_name={MEMORY_RECALL_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_recall,
    )
    context.declare_provider_contract(
        provider_id={MEMORY_PROVIDER_ID!r},
        steward_plugin_id={MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_RECALL_CONTRACT_ID!r},
        contract_digest={MEMORY_RECALL_CONTRACT_DIGEST!r},
    )
"""


def _embedding_runtime_source(call_log_path: Path) -> str:
    return f"""from __future__ import annotations

import base64
import json
import struct

CALL_LOG_PATH = {str(call_log_path)!r}
PROVIDER_ID = {EMBEDDING_PROVIDER_ID!r}
MODEL_ID = {FIXTURE_MODEL_ID!r}


def resolve_model_provider_options(query, context):
    requested_model_id = query.requested_model_id
    options = []
    if requested_model_id is None or requested_model_id == MODEL_ID:
        options.append({{
            "model_id": MODEL_ID,
            "availability": "available",
            "resolved_target": {{
                "revision_kind": {FIXTURE_REVISION_KIND!r},
                "revision_id": {FIXTURE_REVISION_ID!r},
                "dimensions": {FIXTURE_DIMENSIONS},
                "query_preprocessing_id": {FIXTURE_QUERY_PREPROCESSING_ID!r},
                "document_preprocessing_id": {FIXTURE_DOCUMENT_PREPROCESSING_ID!r},
                "normalization": {FIXTURE_NORMALIZATION!r},
            }},
        }})
    return {{
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": "model.embed",
        "options": options,
    }}


def handle_model_embed(request, context):
    payload = request.payload
    call = {{
        "input": [dict(block) for block in payload["input"]],
        "purpose": payload["purpose"],
        "requested_model_id": payload["model"]["requested_model_id"],
    }}
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(call, sort_keys=True) + "\\n")
    purpose_value = 1.0 if payload["purpose"] == "retrieval_query" else 2.0
    vectors = []
    for index, block in enumerate(payload["input"]):
        values = (float(index + 1), float(len(block["text"])), purpose_value, 1.0)
        encoded = base64.b64encode(struct.pack("<ffff", *values)).decode("ascii")
        vectors.append({{"data": encoded}})
    return {{
        "schema_version": 1,
        "vectors": vectors,
        "vector_space": dict(context.operation_binding_context.vector_space.payload),
    }}


def register(context):
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name="model.embed",
        risk_class="high",
        handler=handle_model_embed,
    )
    context.declare_provider_contract(
        provider_id=PROVIDER_ID,
        steward_plugin_id={MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_EMBED_CONTRACT_ID!r},
        contract_digest={MODEL_EMBED_CONTRACT_DIGEST!r},
    )
    context.declare_model_embedding_authority(
        provider_id=PROVIDER_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
    context.declare_model_provider_options(
        provider_id=PROVIDER_ID,
        resolver=resolve_model_provider_options,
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
        "steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MEMORY_RECALL_CONTRACT_ID,
        "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
    }


def _embedding_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_EMBED_CONTRACT_ID,
        "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
    }


def _activation(
    activations: tuple[ActivatedPluginManifestDigest, ...],
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    return next(item for item in activations if item.plugin_id == plugin_id)


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _all_events(fixture: _Fixture):
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def _embedding_event_types(fixture: _Fixture) -> tuple[str, ...]:
    embedding_types = {
        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    }
    return tuple(
        event.event_type for event in _all_events(fixture) if event.event_type in embedding_types
    )


def _memory_outcome(fixture: _Fixture):
    outcomes = tuple(
        event
        for event in _all_events(fixture)
        if event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
    )
    if len(outcomes) != 1:
        raise AssertionError(f"expected one Memory outcome, got {len(outcomes)}")
    return outcomes[0]


def _memory_call_count(fixture: _Fixture) -> int:
    if not fixture.memory_call_log_path.exists():
        return 0
    return len(fixture.memory_call_log_path.read_text(encoding="utf-8").splitlines())


def _embedding_calls(fixture: _Fixture) -> tuple[dict[str, object], ...]:
    if not fixture.embedding_call_log_path.exists():
        return ()
    return tuple(
        json.loads(line)
        for line in fixture.embedding_call_log_path.read_text(encoding="utf-8").splitlines()
    )


if __name__ == "__main__":
    unittest.main()
