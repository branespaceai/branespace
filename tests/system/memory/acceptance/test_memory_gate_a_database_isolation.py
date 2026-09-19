from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import suppress
from pathlib import Path
from typing import Any
from unittest import mock

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.system.memory.acceptance.memory_gate_a_database_proof import (
    invoke_memory_gate_a_provider,
)
from tests.system.memory.acceptance.memory_gate_a_database_validation import (
    MEMORY_GATE_A_FAULT_BEFORE_COMMIT,
    MEMORY_GATE_A_READ_MODE,
    MemoryGateADatabaseUnavailable,
)
from tests.system.memory.acceptance.memory_gate_a_lifecycle_proof import (
    create_migration_only_provider_source,
)
from tests.system.memory.acceptance.memory_gate_a_proof import (
    MemoryGateAProofKnownFailure,
    seal_memory_gate_a_provider_artifact,
)
from tests.system.memory.acceptance.memory_gate_a_test_environment import (
    _INVENTORY_SQL,
    _MemoryGateAEnvironment,
    _provider_migration_sql,
)
from tests.system.memory.acceptance_fixtures.memory_gate_a_projection_provider_fixture import (
    FIXTURE_GENERATION,
    FIXTURE_STORE_ID,
)


class MemoryGateAOwnDatabaseMembraneTests(unittest.TestCase):
    def test_retained_repeated_reentrant_and_cross_thread_facades_are_denied(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            retained: dict[str, Any] = {}

            def retain(_request: Any, context: Any) -> dict[str, Any]:
                retained["context"] = context

                def work(database: Any) -> dict[str, Any]:
                    retained["database"] = database
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return {
                        "generation": FIXTURE_GENERATION,
                        "state": "ready",
                        "store_id": FIXTURE_STORE_ID,
                    }

                return context.with_own_database(work)

            retained_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=retain,
                request={},
            )
            self.assertEqual(retained_result.invocation_state, "completed")
            with self.assertRaises(MemoryGateADatabaseUnavailable):
                retained["context"].with_own_database(lambda _database: {})
            with self.assertRaises(MemoryGateADatabaseUnavailable):
                retained["database"].fetch_one(_INVENTORY_SQL, ())

            def repeated(_request: Any, context: Any) -> dict[str, Any]:
                def work(database: Any) -> dict[str, Any]:
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return {
                        "generation": FIXTURE_GENERATION,
                        "state": "ready",
                        "store_id": FIXTURE_STORE_ID,
                    }

                result = context.with_own_database(work)
                with suppress(MemoryGateADatabaseUnavailable):
                    context.with_own_database(work)
                return result

            repeated_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=repeated,
                request={},
            )
            self.assertEqual(repeated_result.invocation_state, "failed")
            self.assertTrue(repeated_result.database.poisoned)

            def reentrant(_request: Any, context: Any) -> dict[str, Any]:
                def outer(database: Any) -> dict[str, Any]:
                    with suppress(MemoryGateADatabaseUnavailable):
                        context.with_own_database(lambda _nested: {})
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return {
                        "generation": FIXTURE_GENERATION,
                        "state": "ready",
                        "store_id": FIXTURE_STORE_ID,
                    }

                try:
                    return context.with_own_database(outer)
                except MemoryGateADatabaseUnavailable:
                    return {
                        "generation": FIXTURE_GENERATION,
                        "state": "ready",
                        "store_id": FIXTURE_STORE_ID,
                    }

            reentrant_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=reentrant,
                request={},
            )
            self.assertEqual(reentrant_result.invocation_state, "failed")

            thread_errors: list[BaseException] = []

            def cross_thread(_request: Any, context: Any) -> dict[str, Any]:
                def use() -> None:
                    try:
                        context.with_own_database(lambda _database: {})
                    except BaseException as exc:
                        thread_errors.append(exc)

                worker = threading.Thread(target=use)
                worker.start()
                worker.join()
                return {
                    "generation": FIXTURE_GENERATION,
                    "state": "ready",
                    "store_id": FIXTURE_STORE_ID,
                }

            cross_thread_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=cross_thread,
                request={},
            )
            self.assertEqual(cross_thread_result.invocation_state, "failed")
            self.assertEqual(len(thread_errors), 1)
            self.assertIs(type(thread_errors[0]), MemoryGateADatabaseUnavailable)

    def test_hostile_container_subclasses_are_rejected_without_protocol_calls(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            touched: list[str] = []

            class HostileDict(dict[Any, Any]):
                def __iter__(self) -> Any:
                    touched.append("dict-iter")
                    raise AssertionError("hostile dict protocol invoked")

                def items(self) -> Any:
                    touched.append("dict-items")
                    raise AssertionError("hostile dict protocol invoked")

            class HostileList(list[Any]):
                def __iter__(self) -> Any:
                    touched.append("list-iter")
                    raise AssertionError("hostile list protocol invoked")

            def valid_read(context: Any) -> dict[str, Any]:
                return context.with_own_database(
                    lambda database: (
                        database.fetch_one(
                            _INVENTORY_SQL,
                            (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                        ),
                        {
                            "generation": FIXTURE_GENERATION,
                            "state": "ready",
                            "store_id": FIXTURE_STORE_ID,
                        },
                    )[1]
                )

            def hostile_dict(_request: Any, context: Any) -> Any:
                valid = valid_read(context)
                return HostileDict(valid)

            dict_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=hostile_dict,
                request={},
            )

            def hostile_list(_request: Any, context: Any) -> Any:
                valid_read(context)
                return {
                    "generation": FIXTURE_GENERATION,
                    "state": HostileList(["ready"]),
                    "store_id": FIXTURE_STORE_ID,
                }

            list_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=hostile_list,
                request={},
            )

            self.assertEqual(dict_result.invocation_state, "failed")
            self.assertEqual(list_result.invocation_state, "failed")
            self.assertEqual(touched, [])

    def test_missing_symlinked_or_inode_replaced_database_fails_closed(self) -> None:
        for mutation in ("missing", "symlink", "replaced"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                database_file = environment.selection.provider_database.database_path
                content = database_file.read_bytes()
                if mutation == "missing":
                    database_file.unlink()
                elif mutation == "symlink":
                    backup = database_file.with_name("provider-backup.sqlite3")
                    database_file.rename(backup)
                    database_file.symlink_to(backup)
                else:
                    database_file.unlink()
                    database_file.write_bytes(content)

                handler_calls = 0

                def counted_handler(
                    request: Any,
                    context: Any,
                    provider: Any = environment.provider,
                ) -> Any:
                    nonlocal handler_calls
                    handler_calls += 1
                    return provider(request, context)

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=counted_handler,
                    request={
                        "generation": FIXTURE_GENERATION,
                        "operation": "readiness",
                        "protocol_version": 1,
                        "store_id": FIXTURE_STORE_ID,
                    },
                )

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(handler_calls, 0)
                self.assertEqual(result.database.mode, MEMORY_GATE_A_READ_MODE)
                self.assertEqual(result.database.state, "failed")
                self.assertTrue(result.database.poisoned)
                self.assertIsNone(result.database.evidence)
                if mutation == "missing":
                    self.assertFalse(database_file.exists())

    def test_provider_artifact_drift_before_private_commit_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            artifact_drifted = False

            def drift_at_commit(stage: str) -> None:
                nonlocal artifact_drifted
                if stage == MEMORY_GATE_A_FAULT_BEFORE_COMMIT:
                    artifact_drifted = True

            def reseal_provider(**kwargs: Any) -> Any:
                if artifact_drifted:
                    raise MemoryGateAProofKnownFailure("selected provider artifact changed.")
                return seal_memory_gate_a_provider_artifact(**kwargs)

            with (
                mock.patch(
                    "tests.system.memory.acceptance.memory_gate_a_proof.seal_memory_gate_a_provider_artifact",
                    side_effect=reseal_provider,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume(database_fault=drift_at_commit)

            self.assertTrue(artifact_drifted)
            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())

    def test_drifted_selected_provider_manifest_fails_before_handler_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            provider_plugin_id = environment.selection.provider_database.provider.provider_plugin_id
            manifest_path = environment.root / "plugin-sources" / provider_plugin_id / "plugin.json"
            manifest_path.write_text("{}\n", encoding="utf-8")
            handler_calls = 0

            def counted_handler(request: Any, context: Any) -> Any:
                nonlocal handler_calls
                handler_calls += 1
                return environment.provider(request, context)

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=counted_handler,
                request={
                    "generation": FIXTURE_GENERATION,
                    "operation": "readiness",
                    "protocol_version": 1,
                    "store_id": FIXTURE_STORE_ID,
                },
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(handler_calls, 0)
            self.assertEqual(result.database.state, "failed")
            self.assertTrue(result.database.poisoned)
            self.assertIsNone(result.database.evidence)

    def test_same_release_from_another_manifest_path_cannot_resume_old_binding(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            provider_plugin_id = environment.selection.provider_database.provider.provider_plugin_id
            alternate_root = environment.root / "alternate-release"
            alternate_root.mkdir()
            alternate_source = create_migration_only_provider_source(
                temporary_root=alternate_root,
                plugin_id=provider_plugin_id,
                name="Memory Gate-A Projection Provider",
                version=environment.selection.provider_database.plugin_version,
                migration_sql=_provider_migration_sql(),
            )
            replaced = install_plugin(
                home=environment.app_home,
                plugin_id=provider_plugin_id,
                plugin_source_roots=(alternate_source.source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            self.assertTrue(replaced.release_replaced)
            enable_plugin(
                home=environment.app_home,
                plugin_id=provider_plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            activated = activate_plugin(
                home=environment.app_home,
                plugin_id=provider_plugin_id,
                plugin_source_roots=(alternate_source.source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            self.assertTrue(activated.activated)
            self.assertEqual(
                activated.manifest_digest, environment.selection.provider_database.manifest_digest
            )
            self.assertNotEqual(
                activated.manifest_path,
                str(environment.selection.provider_database.manifest_path),
            )
            handler_calls = 0

            def counted_handler(request: Any, context: Any) -> Any:
                nonlocal handler_calls
                handler_calls += 1
                return environment.provider(request, context)

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=counted_handler,
                request={
                    "generation": FIXTURE_GENERATION,
                    "operation": "readiness",
                    "protocol_version": 1,
                    "store_id": FIXTURE_STORE_ID,
                },
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(handler_calls, 0)

    def test_disabled_selected_provider_fails_before_handler_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            disable_plugin(
                home=environment.app_home,
                plugin_id=environment.selection.provider_database.provider.provider_plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            handler_calls = 0

            def counted_handler(request: Any, context: Any) -> Any:
                nonlocal handler_calls
                handler_calls += 1
                return environment.provider(request, context)

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=counted_handler,
                request={
                    "generation": FIXTURE_GENERATION,
                    "operation": "readiness",
                    "protocol_version": 1,
                    "store_id": FIXTURE_STORE_ID,
                },
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(handler_calls, 0)
            self.assertEqual(result.database.state, "failed")
            self.assertTrue(result.database.poisoned)
            self.assertIsNone(result.database.evidence)

    def test_programmer_argument_errors_are_not_swallowed_by_an_unavailable_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.selection.provider_database.database_path.unlink()
            binding = environment.selection.provider_database

            with self.assertRaises(TypeError):
                invoke_memory_gate_a_provider(
                    binding=None,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                )
            with self.assertRaises(ValueError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode="invalid",
                    handler=environment.provider,
                    request={},
                )
            with self.assertRaises(ValueError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                    delivery_key="unexpected",
                )
            with self.assertRaises(TypeError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                    fault_hook=object(),
                )
            with self.assertRaises(TypeError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                    revalidate=object(),
                )
            with self.assertRaises(TypeError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                    cancelled=object(),
                )
