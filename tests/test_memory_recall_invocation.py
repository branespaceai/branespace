from __future__ import annotations

import builtins
import gc
import json
import shutil
import tempfile
import unittest
import warnings
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from branespace.app.services.memory_operations.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryRecallParticipant,
)
from branespace.app.services.memory_operations.authority_commands import (
    grant_memory_recall_authority,
)
from branespace.app.services.memory_operations.bindings import MemoryDependencyProfile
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
    _invoke_memory_recall_participant,
    _MemoryRecallContextUnavailable,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    MEMORY_RECALL_SUCCEEDED_REASON,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryRecallResponse,
)
from branespace.kernel.domain.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

CALLER_PLUGIN_ID = "ai.branespace.fixture.memory_recall_caller"
PROVIDER_PLUGIN_ID = "ai.branespace.fixture.memory_recall_provider"
PROVIDER_ID = "ai.branespace.fixture.memory_recall_provider.default"

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"

_OPERATION_ID = "9f4602f6-eab2-4886-b416-84cd6aa4aed2"
_PARENT_OPERATION_ID = "218447b1-d832-4ad3-b46e-23b912f44275"
_PROMPT_SENTINEL = "private recall prompt sentinel 4e399"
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


class MemoryRecallInvocationTests(unittest.TestCase):
    def test_empty_model_free_recall_succeeds_without_a_database_or_embedding_call(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="empty_success")

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertIs(type(result.response), MemoryRecallResponse)
            assert result.response is not None
            self.assertEqual(result.response.text_items, ())
            self.assertEqual(_provider_calls(fixture), ("empty_success:MemoryRecallRequest",))
            self.assertIsNone(fixture.participant.selection.dependency.query_embedding)
            self.assertEqual(
                _outcome_payload(fixture)["outcome_reason"],
                MEMORY_RECALL_SUCCEEDED_REASON,
            )
            self.assertEqual(_outcome_payload(fixture)["recall_item_count"], 0)

    def test_synchronous_provider_exception_is_sanitized_and_recorded_as_failed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="ordinary_exception")

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertIsNone(result.response)
            self.assertNotIn(_PROVIDER_ERROR_SENTINEL, result.invocation_reason)
            self.assertNotIn(_PROVIDER_ERROR_SENTINEL, repr(result))
            outcome = _outcome_payload(fixture)
            self.assertEqual(outcome["outcome_state"], "failed")
            self.assertEqual(
                outcome["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
            )
            self.assertEqual(_provider_call_count(fixture), 1)

    def test_malformed_provider_response_is_never_released(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="malformed_response")

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertIsNone(result.response)
            outcome = _outcome_payload(fixture)
            self.assertEqual(outcome["outcome_state"], "failed")
            self.assertEqual(
                outcome["outcome_reason"],
                MEMORY_OPERATION_RESPONSE_INVALID_REASON,
            )
            self.assertIsNone(outcome["recall_item_count"])
            self.assertEqual(_provider_call_count(fixture), 1)

    def test_non_empty_recall_requires_one_proven_private_database_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="nonempty_without_database")

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertIsNone(result.response)
            self.assertNotIn(_RECALLED_SENTINEL, repr(result))
            self.assertNotIn(
                _RECALLED_SENTINEL.encode("utf-8"),
                database_path(fixture.app_home).read_bytes(),
            )
            self.assertEqual(
                _outcome_payload(fixture)["outcome_reason"],
                MEMORY_OPERATION_RESPONSE_INVALID_REASON,
            )

    def test_provider_base_exception_is_reraised_with_an_intent_only_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            with self.assertRaises(BaseException) as raised:
                _invoke(fixture, mode="base_exception")

            self.assertEqual(type(raised.exception).__name__, "FixtureProviderInterrupt")
            self.assertIn(_PROVIDER_INTERRUPT_SENTINEL, str(raised.exception))
            events = _memory_events(fixture)
            self.assertEqual(
                tuple(event.event_type for event in events),
                (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
            )
            self.assertEqual(_provider_call_count(fixture), 1)

    def test_provider_context_retained_past_return_is_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            try:
                result = _invoke(fixture, mode="retain_context")
                retained = getattr(builtins, fixture.retained_context_key)
                work_called = False

                def work(_database) -> None:
                    nonlocal work_called
                    work_called = True

                with self.assertRaises(Exception) as raised:
                    retained.provider_database.with_transaction(work)

                self.assertEqual(result.invocation_state, "succeeded")
                self.assertFalse(work_called)
                self.assertNotIn(_PROMPT_SENTINEL, str(raised.exception))
                self.assertEqual(_provider_call_count(fixture), 1)
            finally:
                if hasattr(builtins, fixture.retained_context_key):
                    delattr(builtins, fixture.retained_context_key)

    def test_memory_facts_are_ordered_closed_and_never_persist_recall_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="empty_success")

            events = _memory_events(fixture)
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                ),
            )
            self.assertLess(events[0].sequence, events[1].sequence)
            self.assertTrue(all(event.source == MEMORY_OPERATION_EVENT_SOURCE for event in events))
            self.assertEqual(
                frozenset(events[0].payload),
                MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
            )
            self.assertEqual(
                frozenset(events[1].payload),
                MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS,
            )
            self.assertEqual(
                parse_memory_operation_intent_payload(events[0].payload),
                events[0].payload,
            )
            self.assertEqual(
                parse_memory_operation_outcome_payload(events[1].payload),
                events[1].payload,
            )
            for event in events:
                self.assertFalse(event.payload["payload_persisted"])
                self.assertFalse(event.payload["response_data_persisted"])
                self.assertNotIn(_PROMPT_SENTINEL, repr(dict(event.payload)))
            self.assertNotIn(
                _PROMPT_SENTINEL.encode("utf-8"),
                database_path(fixture.app_home).read_bytes(),
            )
            self.assertNotIn(_PROMPT_SENTINEL, repr(result))

    def test_embed_query_argument_without_a_dependency_is_a_sticky_provider_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="embed_query_argument")

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "embed_query_argument:MemoryRecallRequest",
                    "embed_query_argument:caught",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())

    def test_embed_query_without_a_dependency_is_a_sticky_provider_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="embed_query_without_dependency")

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "embed_query_without_dependency:MemoryRecallRequest",
                    "embed_query_without_dependency:caught",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())

    def test_caught_nested_database_transaction_remains_a_sticky_provider_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="nested_database_transaction")

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "nested_database_transaction:MemoryRecallRequest",
                    "nested_database_transaction:inner_caught",
                    "nested_database_transaction:outer_caught",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())

    def test_awaitable_result_is_closed_only_after_context_revocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="awaitable_result")

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "awaitable_result:MemoryRecallRequest",
                    "awaitable_result:closed_after_revocation",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())

    def test_awaitable_close_base_exception_is_reraised_with_intent_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            close_error_key = fixture.retained_context_key + "_close_error"
            try:
                with self.assertRaises(BaseException) as raised:
                    _invoke(fixture, mode="awaitable_close_base_exception")

                retained = getattr(builtins, fixture.retained_context_key)
                close_error = getattr(builtins, close_error_key)
                self.assertIs(raised.exception, close_error)
                self.assertEqual(
                    type(raised.exception).__name__,
                    "FixtureAwaitableCloseInterrupt",
                )
                self.assertIn(
                    _AWAITABLE_CLOSE_INTERRUPT_SENTINEL,
                    str(raised.exception),
                )
                self.assertEqual(
                    _provider_calls(fixture),
                    (
                        "awaitable_close_base_exception:MemoryRecallRequest",
                        "awaitable_close_base_exception:closed_after_revocation",
                    ),
                )
                events = _memory_events(fixture)
                self.assertEqual(
                    tuple(event.event_type for event in events),
                    (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
                )

                work_called = False

                def work(_database) -> None:
                    nonlocal work_called
                    work_called = True

                with self.assertRaises(_MemoryRecallContextUnavailable):
                    retained.provider_database.with_transaction(work)
                with self.assertRaises(_MemoryRecallContextUnavailable):
                    retained.embed_query()
                self.assertFalse(work_called)
                self.assertEqual(_embedding_events(fixture), ())
                self.assertNotIn(
                    _AWAITABLE_CLOSE_INTERRUPT_SENTINEL.encode("utf-8"),
                    database_path(fixture.app_home).read_bytes(),
                )
            finally:
                for key in (fixture.retained_context_key, close_error_key):
                    if hasattr(builtins, key):
                        delattr(builtins, key)

    def test_caught_async_database_callback_is_closed_and_sticky_provider_failed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            with warnings.catch_warnings(record=True) as caught_warnings:
                warnings.simplefilter("always", RuntimeWarning)
                result = _invoke(fixture, mode="async_database_callback")
                gc.collect()

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "async_database_callback:MemoryRecallRequest",
                    "async_database_callback:caught",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())
            self.assertEqual(
                tuple(
                    warning
                    for warning in caught_warnings
                    if issubclass(warning.category, RuntimeWarning)
                    and "never awaited" in str(warning.message)
                ),
                (),
            )


def _build_fixture(root: Path) -> _Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    mode_path = root / "provider-mode.txt"
    call_log_path = root / "provider-calls.log"
    retained_context_key = f"_branespace_recall_context_{uuid4().hex}"
    mode_path.write_text("empty_success\n", encoding="utf-8")

    _write_contract_steward(source_root)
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


def _invoke(fixture: _Fixture, *, mode: str):
    fixture.mode_path.write_text(mode + "\n", encoding="utf-8")
    return _invoke_memory_recall_participant(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        participant=_CertifiedUnpinnedMemoryRecallParticipant(
            participant=fixture.participant,
            operation_nonce=_OPERATION_ID,
        ),
        text_inputs=(_PROMPT_SENTINEL,),
        operation_id=_OPERATION_ID,
        parent_operation_id=_PARENT_OPERATION_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=lambda: None,
    )


def _write_contract_steward(source_root: Path) -> None:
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
    migration_path = plugin_dir / "migrations" / "001_memory.sql"
    migration_path.parent.mkdir(parents=True)
    migration_path.write_text(
        "CREATE TABLE recall_fixture (fixture_key TEXT PRIMARY KEY NOT NULL);\n",
        encoding="utf-8",
    )
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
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
            migrations=["migrations/001_memory.sql"],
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


def _embedding_events(fixture: _Fixture):
    return read_events_by_type(
        database_path(fixture.app_home),
        event_types=(
            MODEL_EMBEDDING_STARTED_EVENT_TYPE,
            MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
            MODEL_EMBEDDING_FAILED_EVENT_TYPE,
            MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
        ),
    )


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


def _assert_provider_failed(test: unittest.TestCase, fixture: _Fixture, result) -> None:
    test.assertEqual(result.invocation_state, "provider_failed")
    test.assertIsNone(result.response)
    outcome = _outcome_payload(fixture)
    test.assertEqual(outcome["outcome_state"], "failed")
    test.assertEqual(outcome["outcome_reason"], MEMORY_OPERATION_PROVIDER_FAILED_REASON)
    test.assertIsNone(outcome["recall_item_count"])


if __name__ == "__main__":
    unittest.main()
