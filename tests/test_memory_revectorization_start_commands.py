from __future__ import annotations

import asyncio
import inspect
import json
import shutil
import tempfile
import unittest
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory_revectorizations.commands as start_commands
from branespace.app.services.memory_revectorizations.commands import (
    _start_memory_revectorization_from_local_http,
    start_memory_revectorization_from_local_operator,
)
from branespace.app.services.memory_revectorizations.dtos import (
    _EligibleMemoryRevectorizationEmbeddingTarget,
)
from branespace.app.services.model_embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.plugin_settings import replace_plugin_settings
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_MODEL_ID,
    _copy_contract_steward,
    _write_provider_plugin,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_ID as EMBEDDING_PROVIDER_ID,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_PLUGIN_ID as EMBEDDING_PROVIDER_PLUGIN_ID,
)
from tests.plugin_settings_fixture import model_selector_schema
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_memory_active_generation_pin_materialization import (
    MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID,
    _base_manifest,
    _model_embed_contract_reference,
    _write_json,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

MEMORY_PLUGIN_ID = "ai.branespace.fixture.memory_revectorization_start"
MEMORY_PROVIDER_ID = f"{MEMORY_PLUGIN_ID}.provider"
MEMORY_SCOPE_ID = "fixture.memory.revectorization.scope.v1"
OTHER_MEMORY_SCOPE_ID = "fixture.memory.revectorization.scope.other.v1"
GENERATION_PIN = "private-generation-pin-never-persist"
SOURCE_PROVIDER_ID = "fixture.source.embedding.provider"
SOURCE_MODEL_ID = "fixture.source.embedding.model.v1"
SOURCE_VECTOR_DIGEST = "sha256:" + ("a" * 64)
CONNECTION_TYPE_ID = "fixture.local.embedding.connection.v1"
CONNECTION_TYPE_DIGEST = "sha256:" + ("b" * 64)
HTTP_AUTHORITY_SCOPE = "fixture.local.http.verified-authority.v1"
HTTP_IDEMPOTENCY_KEY = "fixture-memory-revectorization-start"


@dataclass(frozen=True, slots=True)
class _Fixture:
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


class MemoryRevectorizationStartCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.fixture = _build_fixture(Path(temporary_directory.name))
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))

    def test_http_empty_generation_creates_no_job_event_or_idempotency_row(self) -> None:
        fixture = self.fixture
        before = _core_counts(fixture)

        with _patched_target(fixture):
            result = _http_start(fixture)

        self.assertEqual(result.result_state, "no_generation")
        self.assertIsNone(result.job_id)
        self.assertEqual(_core_counts(fixture), before)
        self.assertEqual(_pin_read_count(fixture), 1)
        self._assert_provider_handlers_untouched()

    def test_cli_queues_one_durable_job_without_command_idempotency_state(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)

        with _patched_target(fixture):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "queued")
        self.assertEqual(result.job_state, "queued")
        self.assertIsNotNone(result.job_id)
        self.assertIsNone(result.idempotency_state)
        counts = _core_counts(fixture)
        self.assertEqual(counts, (1, 1, 1, 0))
        authorization = _authorization_row(fixture, result.job_id)
        self.assertEqual(authorization["state"], "active")
        self.assertEqual(authorization["acquisition_generation"], 0)
        _assert_core_payloads_exclude(fixture, GENERATION_PIN)
        self._assert_provider_handlers_untouched()

    def test_same_target_completes_in_one_uow_without_provider_or_model_calls(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture, same_as_target=True)

        with _patched_target(fixture):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "completed")
        self.assertEqual(result.job_state, "completed")
        self.assertIsNotNone(result.job_id)
        self.assertEqual(_core_counts(fixture), (1, 3, 1, 0))
        authorization = _authorization_row(fixture, result.job_id)
        self.assertEqual(authorization["state"], "invalidated")
        transitions = _job_event_states(fixture, result.job_id)
        self.assertEqual(transitions, ("queued", "running", "completed"))
        self._assert_provider_handlers_untouched()

    def test_http_replay_rolls_back_its_tentative_job_and_event(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        _insert_active_generation(fixture, scope_id=OTHER_MEMORY_SCOPE_ID)

        with _patched_target(fixture):
            first = _http_start(fixture)
            after_first = _core_counts(fixture)
            replay = _http_start(fixture)
            conflict = _http_start(
                fixture,
                memory_scope_id=OTHER_MEMORY_SCOPE_ID,
            )

        self.assertEqual(first.result_state, "queued")
        self.assertEqual(replay.result_state, "duplicate_completed")
        self.assertEqual(replay.job_id, first.job_id)
        self.assertEqual(conflict.result_state, "idempotency_conflict")
        self.assertIsNone(conflict.job_id)
        self.assertEqual(_core_counts(fixture), after_first)
        self.assertEqual(after_first, (1, 1, 1, 1))
        self.assertEqual(_pin_read_count(fixture), 3)
        self._assert_provider_handlers_untouched()

    def test_http_completion_failure_rolls_back_reservation_job_and_authorization(
        self,
    ) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        before = _core_counts(fixture)

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_complete_http_idempotency_in_current_transaction",
                side_effect=RuntimeError("injected completion failure"),
            ),
        ):
            result = _http_start(fixture)

        self.assertEqual(result.result_state, "unavailable")
        self.assertIsNone(result.job_id)
        self.assertEqual(_core_counts(fixture), before)
        self.assertEqual(_pin_read_count(fixture), 1)
        self._assert_provider_handlers_untouched()

    def test_settings_and_eligibility_gates_precede_provider_option_binding(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        with (
            patch.object(
                start_commands,
                "_inspect_memory_revectorization_target_eligibility",
            ) as eligibility,
            patch.object(
                start_commands,
                "resolve_model_embedding_operation_binding",
            ) as binding,
        ):
            stale = _cli_start(
                fixture,
                expected_settings_revision="00000000-0000-4000-8000-000000000001",
            )
        self.assertEqual(stale.result_state, "revision_conflict")
        eligibility.assert_not_called()
        binding.assert_not_called()

        with (
            patch.object(
                start_commands,
                "_inspect_memory_revectorization_target_eligibility",
                side_effect=RuntimeError("ineligible"),
            ) as eligibility,
            patch.object(
                start_commands,
                "resolve_model_embedding_operation_binding",
            ) as binding,
        ):
            ineligible = _cli_start(fixture)
        self.assertEqual(ineligible.result_state, "unavailable")
        eligibility.assert_called_once()
        binding.assert_not_called()
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self._assert_provider_handlers_untouched()

    def test_one_live_build_conflict_rolls_back_the_competing_job_and_event(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)

        with _patched_target(fixture):
            first = _cli_start(fixture)
            after_first = _core_counts(fixture)
            competing = _cli_start(fixture)

        self.assertEqual(first.result_state, "queued")
        self.assertEqual(competing.result_state, "conflict")
        self.assertIsNone(competing.job_id)
        self.assertEqual(_core_counts(fixture), after_first)
        self.assertEqual(after_first, (1, 1, 1, 0))
        self._assert_provider_handlers_untouched()

    def test_settings_and_child_grant_drift_fail_inside_the_creation_uow(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        original = start_commands._require_active_child_grant

        def drift_settings(**kwargs: Any) -> None:
            original(**kwargs)
            replacement = replace_plugin_settings(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                plugin_id=MEMORY_PLUGIN_ID,
                settings=_settings_document(),
                expected_revision=fixture.settings_revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=fixture.runtime,
            )
            self.assertNotEqual(replacement.revision, fixture.settings_revision)

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_require_active_child_grant",
                side_effect=drift_settings,
            ),
        ):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "revision_conflict")
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self._assert_provider_handlers_untouched()

    def test_child_grant_revocation_drift_rolls_back_creation(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        original = start_commands._require_active_child_grant

        def revoke_after_initial_check(**kwargs: Any) -> None:
            original(**kwargs)
            _revoke_target_grant(fixture)

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_require_active_child_grant",
                side_effect=revoke_after_initial_check,
            ),
        ):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "authority_denied")
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self._assert_provider_handlers_untouched()

    def test_final_resolver_drift_recheck_does_not_repeat_the_pin_read(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        original = start_commands._require_active_child_grant

        def drift_resolver_after_initial_check(**kwargs: Any) -> None:
            original(**kwargs)

            def replacement_resolver(_query: Any, _context: Any) -> Any:
                raise AssertionError("drifted resolver must not run")

            fixture.mounted_runtime._loading_result = replace(
                fixture.mounted_runtime.loading_result,
                memory_active_generation_pin_resolvers=tuple(
                    replace(reference, resolver=replacement_resolver)
                    if reference.provider_id == MEMORY_PROVIDER_ID
                    else reference
                    for reference in fixture.mounted_runtime.loading_result.memory_active_generation_pin_resolvers
                ),
            )

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_require_active_child_grant",
                side_effect=drift_resolver_after_initial_check,
            ),
        ):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "unavailable")
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self.assertEqual(_pin_read_count(fixture), 1)
        self._assert_provider_handlers_untouched()

    def test_final_stopped_runtime_recheck_leaves_no_durable_command_state(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        original = start_commands._require_active_child_grant

        def stop_after_initial_check(**kwargs: Any) -> None:
            original(**kwargs)
            asyncio.run(fixture.mounted_runtime.stop())

        with (
            _patched_target(fixture),
            patch.object(
                start_commands,
                "_require_active_child_grant",
                side_effect=stop_after_initial_check,
            ),
        ):
            result = _cli_start(fixture)

        self.assertEqual(result.result_state, "unavailable")
        self.assertEqual(_core_counts(fixture), (0, 0, 0, 0))
        self.assertEqual(_pin_read_count(fixture), 1)
        self._assert_provider_handlers_untouched()

    def test_public_signature_cannot_select_origin_target_key_or_semantic_content(self) -> None:
        parameters = inspect.signature(start_memory_revectorization_from_local_operator).parameters
        for forbidden in (
            "command_origin",
            "verified_authority_scope",
            "idempotency_key",
            "target_provider_id",
            "target_model_id",
            "prompt",
            "text",
        ):
            self.assertNotIn(forbidden, parameters)
        with self.assertRaises(TypeError):
            start_memory_revectorization_from_local_operator(
                home=self.fixture.app_home,
                mounted_runtime=self.fixture.mounted_runtime,
                memory_provider_id=MEMORY_PROVIDER_ID,
                memory_scope_id=MEMORY_SCOPE_ID,
                expected_settings_revision=self.fixture.settings_revision,
                plugin_source_roots=(self.fixture.source_root,),
                prompt="semantic-content-must-not-enter-start",
            )

    def _assert_provider_handlers_untouched(self) -> None:
        self.assertFalse(self.fixture.memory_handler_log.exists())
        self.assertFalse(self.fixture.model_handler_log.exists())


def _build_fixture(root: Path) -> _Fixture:
    app_home = initialized_home(root)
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
        install_enable_activate_plugin(app_home, plugin_id, source_root)

    runtime = load_plugin_runtime_providers(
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
        home=app_home,
        plugin_source_roots=(source_root,),
        plugin_id=MEMORY_PLUGIN_ID,
        settings=_settings_document(),
        expected_revision=None,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        runtime_snapshot=runtime,
    )
    actual_binding = resolve_model_embedding_operation_binding(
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
    _grant_target(fixture)
    return fixture


def _write_memory_provider(
    source_root: Path,
    *,
    memory_handler_log: Path,
    pin_read_log: Path,
) -> None:
    plugin_dir = source_root / "memory_revectorization_start"
    plugin_dir.mkdir()
    migration_dir = plugin_dir / "migrations"
    migration_dir.mkdir()
    (migration_dir / "001_active_generations.sql").write_text(
        """
        CREATE TABLE active_generations (
            memory_scope_id TEXT PRIMARY KEY NOT NULL,
            generation_pin TEXT NOT NULL,
            embedding_provider_id TEXT NOT NULL,
            embedding_model_id TEXT NOT NULL,
            vector_space_schema_id TEXT NOT NULL,
            vector_space_digest TEXT NOT NULL
        );
        """.strip(),
        encoding="utf-8",
    )
    _write_json(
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
                        "accepts": [_model_embed_contract_reference()],
                    }
                ],
            },
            migrations=["migrations/001_active_generations.sql"],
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
    return f'''from __future__ import annotations

MEMORY_HANDLER_LOG = {str(memory_handler_log)!r}
PIN_READ_LOG = {str(pin_read_log)!r}


def handle_revectorize(_request, _context):
    with open(MEMORY_HANDLER_LOG, "a", encoding="utf-8") as stream:
        stream.write("called\\n")
    raise AssertionError("START admission must not invoke the Memory provider")


def resolve_active_generation(query, context):
    with open(PIN_READ_LOG, "a", encoding="utf-8") as stream:
        stream.write("read\\n")
    row = context.provider_database.fetch_one(
        """
        SELECT generation_pin,
               embedding_provider_id,
               embedding_model_id,
               vector_space_schema_id,
               vector_space_digest
        FROM active_generations
        WHERE memory_scope_id = ?
        """.strip(),
        (query.memory_scope_id,),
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
'''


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
    provider_id = fixture.target_binding.provider_id if same_as_target else SOURCE_PROVIDER_ID
    model_id = fixture.target_binding.model_id if same_as_target else SOURCE_MODEL_ID
    vector_digest = (
        fixture.target_binding.vector_space_digest if same_as_target else SOURCE_VECTOR_DIGEST
    )
    connection = connect_plugin_database(
        plugin_database_path(fixture.app_home, plugin_id=MEMORY_PLUGIN_ID)
    )
    try:
        connection.execute(
            """
            INSERT INTO active_generations (
                memory_scope_id,
                generation_pin,
                embedding_provider_id,
                embedding_model_id,
                vector_space_schema_id,
                vector_space_digest
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                scope_id,
                GENERATION_PIN,
                provider_id,
                model_id,
                MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                vector_digest,
            ),
        )
    finally:
        connection.close()


def _grant_target(fixture: _Fixture) -> None:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        SQLiteScopedPermissionGrantStore(connection).grant(
            caller_plugin_id=MEMORY_PLUGIN_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=fixture.target_scope.schema_id,
            authority_scope=fixture.target_scope.payload,
            authority_scope_digest=fixture.target_scope.digest,
            granted_by="fixture",
        )


def _revoke_target_grant(fixture: _Fixture) -> None:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        SQLiteScopedPermissionGrantStore(connection).revoke(
            caller_plugin_id=MEMORY_PLUGIN_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=fixture.target_scope.schema_id,
            authority_scope_digest=fixture.target_scope.digest,
            revoked_by="fixture",
        )


def _patched_target(fixture: _Fixture):
    return _TargetPatch(fixture)


class _TargetPatch:
    def __init__(self, fixture: _Fixture) -> None:
        self._fixture = fixture
        self._stack: Any = None

    def __enter__(self) -> None:
        from contextlib import ExitStack

        self._stack = ExitStack()
        self._stack.enter_context(
            patch.object(
                start_commands,
                "_inspect_memory_revectorization_target_eligibility",
                return_value=self._fixture.eligibility,
            )
        )
        self._stack.enter_context(
            patch.object(
                start_commands,
                "resolve_model_embedding_operation_binding",
                return_value=self._fixture.target_binding,
            )
        )

    def __exit__(self, *exc_info: object) -> Any:
        assert self._stack is not None
        return self._stack.__exit__(*exc_info)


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


def _http_start(
    fixture: _Fixture,
    *,
    memory_scope_id: str = MEMORY_SCOPE_ID,
):
    return _start_memory_revectorization_from_local_http(
        home=fixture.app_home,
        mounted_runtime=fixture.mounted_runtime,
        memory_provider_id=MEMORY_PROVIDER_ID,
        memory_scope_id=memory_scope_id,
        expected_settings_revision=fixture.settings_revision,
        plugin_source_roots=(fixture.source_root,),
        verified_authority_scope=HTTP_AUTHORITY_SCOPE,
        idempotency_key=HTTP_IDEMPOTENCY_KEY,
        actor_id="fixture.local.http",
    )


def _core_counts(fixture: _Fixture) -> tuple[int, int, int, int]:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        jobs = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_type = 'memory.revectorize.v1'"
        ).fetchone()[0]
        events = connection.execute(
            """
            SELECT COUNT(*) FROM events
            WHERE event_type IN ('kernel.job.created', 'kernel.job.state_changed')
            """
        ).fetchone()[0]
        authorizations = connection.execute(
            "SELECT COUNT(*) FROM memory_revectorization_job_authorizations"
        ).fetchone()[0]
        idempotency = connection.execute(
            """
            SELECT COUNT(*) FROM command_idempotency
            WHERE command_name = 'kernel.memory_revectorizations.start'
            """
        ).fetchone()[0]
    return jobs, events, authorizations, idempotency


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


def _job_event_states(fixture: _Fixture, job_id: str | None) -> tuple[str, ...]:
    assert job_id is not None
    states: list[str] = []
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        rows = connection.execute(
            """
            SELECT event_type, payload_json FROM events
            WHERE event_type IN ('kernel.job.created', 'kernel.job.state_changed')
            ORDER BY sequence
            """
        ).fetchall()
    for row in rows:
        payload = json.loads(row["payload_json"])
        if payload["job_id"] != job_id:
            continue
        states.append(
            payload["state"] if row["event_type"] == "kernel.job.created" else payload["to_state"]
        )
    return tuple(states)


def _assert_core_payloads_exclude(fixture: _Fixture, sentinel: str) -> None:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        payloads = tuple(
            row[0]
            for row in connection.execute(
                """
                SELECT payload_json FROM jobs WHERE job_type = 'memory.revectorize.v1'
                UNION ALL
                SELECT authorization_json
                FROM memory_revectorization_job_authorizations
                UNION ALL
                SELECT payload_json FROM events
                WHERE event_type IN ('kernel.job.created', 'kernel.job.state_changed')
                """
            ).fetchall()
        )
    self_free = "\n".join(payloads)
    if sentinel in self_free:
        raise AssertionError("opaque generation pin entered Core persistence")


def _pin_read_count(fixture: _Fixture) -> int:
    if not fixture.pin_read_log.exists():
        return 0
    return len(fixture.pin_read_log.read_text(encoding="utf-8").splitlines())


if __name__ == "__main__":
    unittest.main()
