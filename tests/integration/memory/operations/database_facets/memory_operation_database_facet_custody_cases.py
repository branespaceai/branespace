from __future__ import annotations

import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.memory.operation_databases.database_facets as database_facets
from branespace.app.services.extensions.runtime import (
    ProviderHandlerReference,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_databases.database_facets import (
    _MemoryOperationDatabaseFacetUnavailable,
    _open_memory_operation_database_facet,
    _prepare_memory_observe_database_facet,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseOperation,
    _MemoryProviderSessionAuthority,
)
from branespace.app.services.memory.provider_databases.corpus_binding import observe_corpus_binding
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    seal_memory_provider_database_binding,
)
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_database import (
    _build_database_fixture,
    _grant_exact_authority,
    _install_fixture_plugins,
    _observe_participant,
    _recall_participant,
)
from tests.support.substrate.home import initialized_home

from .memory_operation_database_facet_support import (
    _assert_bridge_unavailable,
    _caller_manifest_path,
    _mount,
    _prepare_observe_facet,
    _prepare_recall_facet,
    _revoke_exact_observe_authority,
)


class _MemoryOperationDatabaseFacetCustodyCases:
    def test_bridge_rejects_a_supplied_handler_replacement(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            current = _observe_participant(fixture)
            replacement_called = False

            async def replacement_handler(_request, _context):
                nonlocal replacement_called
                replacement_called = True
                return {"schema_version": 1, "disposition": "declined"}

            supplied = replace(
                current,
                handler=ProviderHandlerReference(
                    provider_id=current.handler.provider_id,
                    provider_plugin_id=current.handler.provider_plugin_id,
                    capability_name=current.handler.capability_name,
                    handler=replacement_handler,
                ),
            )
            self.assertIs(supplied.handler.handler, replacement_handler)

            with self.assertRaises(_MemoryOperationDatabaseFacetUnavailable):
                _prepare_observe_facet(fixture, mounted, supplied)
            self.assertFalse(replacement_called)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_last_moment_open_seam_preserves_write_and_read_modes_and_revokes_context(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            observe = _prepare_observe_facet(
                fixture,
                mounted,
                _observe_participant(fixture),
            )
            recall = _prepare_recall_facet(
                fixture,
                mounted,
                _recall_participant(fixture),
            )

            observe_operation = _open_memory_operation_database_facet(observe)
            _assert_bridge_unavailable(self, lambda: observe_operation.provider_context)
            with observe_operation:
                observe_context = observe_operation.provider_context
                self.assertEqual(
                    observe_context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO bridge_probe(probe_key, probe_value) VALUES (?, ?)",
                            ("counter", 1),
                        )
                    ),
                    1,
                )
            _assert_bridge_unavailable(
                self,
                lambda: observe_context.with_transaction(lambda _database: None),
            )

            with _open_memory_operation_database_facet(recall) as recall_operation:
                row = recall_operation.provider_context.with_transaction(
                    lambda database: database.fetch_one(
                        "SELECT probe_value FROM bridge_probe WHERE probe_key = ?",
                        ("counter",),
                    )
                )
            self.assertEqual(row, (1,))
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_authority_is_checked_before_task_7_open_after_enter_and_each_transaction(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = plan_fixtures._build_fixture(Path(tmpdir), with_provider_databases=True)
            participant = _observe_participant(fixture)
            grant_memory_observe_authority(
                storage_provider=fixture.runtime._publication_metadata.storage_provider,
                home=fixture.app_home,
                caller_plugin_id=participant.binding.caller_plugin_id,
                selection=participant.selection,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(fixture.source_root,),
            )
            prepared = _prepare_memory_observe_database_facet(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=_mount(fixture),
                participant=participant,
            )
            envelope = _seal_memory_observe_envelope(
                text_inputs=("Synthetic observation",), causal_exclusion_id=str(uuid4())
            )
            binding = observe_corpus_binding(participant, envelope, None)
            events: list[str] = []
            original_authority = database_facets._MemoryAuthorityRead.inspect
            original_open = database_facets._open_memory_provider_database
            original_enter = MemoryProviderDatabaseOperation.__enter__
            original_selection = _MemoryProviderSessionAuthority.require_selected_provider
            original_session_check = _MemoryProviderSessionAuthority.__call__
            entering = False

            def check_selected_provider(owner, selected):
                result = original_selection(owner, selected)
                if entering:
                    self.assertIs(selected, fixture.runtime._publication_metadata.storage_provider)
                    events.append("selected_provider")
                return result

            def check_in_session(owner, session, scope=None):
                result = original_session_check(owner, session, scope)
                if session is not None:
                    self.assertIs(owner._prepared, prepared._provider_database)
                    events.append("session_authority")
                return result

            def require_authority(owner, current):
                self.assertEqual(current.binding, participant.binding)
                self.assertIs(owner._publication, fixture.runtime._publication_metadata)
                state = original_authority(owner, current)
                self.assertIs(state, database_facets._MemoryOperationAuthorityInspectionState.READY)
                events.append("authority")
                return state

            def open_task_7(task_7_prepared, *, corpus_binding):
                self.assertIs(task_7_prepared, prepared._provider_database)
                self.assertIs(corpus_binding, binding)
                events.append("task7.open")
                return original_open(task_7_prepared, corpus_binding=corpus_binding)

            def enter_task_7(task_7_operation):
                nonlocal entering
                events.append("task7.enter")
                entering = True
                try:
                    return original_enter(task_7_operation)
                finally:
                    entering = False

            with (
                patch.object(
                    _MemoryProviderSessionAuthority,
                    "require_selected_provider",
                    check_selected_provider,
                ),
                patch.object(_MemoryProviderSessionAuthority, "__call__", check_in_session),
                patch.object(
                    database_facets._MemoryAuthorityRead,
                    "inspect",
                    new=require_authority,
                ),
                patch.object(
                    database_facets,
                    "_open_memory_provider_database",
                    side_effect=open_task_7,
                ),
                patch.object(
                    MemoryProviderDatabaseOperation,
                    "__enter__",
                    new=enter_task_7,
                ),
                _open_memory_operation_database_facet(
                    prepared, corpus_binding=binding
                ) as operation,
            ):
                context = operation.provider_context
                context.with_transaction(lambda _database: events.append("first_callback"))
                context.with_transaction(lambda _database: events.append("second_callback"))

            self.assertEqual(
                events,
                [
                    "authority",
                    "task7.open",
                    "task7.enter",
                    "selected_provider",
                    "authority",
                    "session_authority",
                    "first_callback",
                    "authority",
                    "session_authority",
                    "second_callback",
                ],
            )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_revoked_authority_fails_before_task_7_open_and_blocks_next_transaction(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            participant = _observe_participant(fixture)
            prepared = _prepare_observe_facet(fixture, _mount(fixture), participant)
            _revoke_exact_observe_authority(fixture, participant)

            with patch.object(
                database_facets,
                "_open_memory_provider_database",
                wraps=database_facets._open_memory_provider_database,
            ) as open_task_7:
                _assert_bridge_unavailable(
                    self,
                    _open_memory_operation_database_facet(prepared).__enter__,
                )
            open_task_7.assert_not_called()

            _grant_exact_authority(fixture, participant)
            operation = _open_memory_operation_database_facet(prepared)
            operation.__enter__()
            context = operation.provider_context
            _revoke_exact_observe_authority(fixture, participant)
            work_called = False

            def work(_database) -> None:
                nonlocal work_called
                work_called = True

            _assert_bridge_unavailable(
                self,
                lambda: context.with_transaction(work),
            )
            self.assertFalse(work_called)
            self.assertIsNotNone(operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_each_memory_participant_reaches_only_its_own_private_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            observed = tuple(
                _prepare_observe_facet(
                    fixture,
                    mounted,
                    plan_fixtures._prepare_observe_participant(
                        fixture,
                        plan_fixtures._observe_selection(
                            fixture,
                            provider_number=provider_number,
                            ordinal=provider_number,
                        ),
                    ),
                )
                for provider_number in (1, 2)
            )
            recalled = tuple(
                _prepare_recall_facet(
                    fixture,
                    mounted,
                    plan_fixtures._prepare_recall_participant(
                        fixture,
                        plan_fixtures._recall_selection(
                            fixture,
                            provider_number=provider_number,
                            ordinal=provider_number,
                        ),
                    ),
                )
                for provider_number in (1, 2)
            )

            for provider_number, prepared in enumerate(observed, start=1):
                with _open_memory_operation_database_facet(prepared) as operation:
                    operation.provider_context.with_transaction(
                        lambda database, value=provider_number: database.execute(
                            "INSERT INTO bridge_probe(probe_key, probe_value) VALUES (?, ?)",
                            ("shared-key", value),
                        )
                    )

            values = []
            for prepared in recalled:
                with _open_memory_operation_database_facet(prepared) as operation:
                    values.append(
                        operation.provider_context.with_transaction(
                            lambda database: database.fetch_one(
                                "SELECT probe_value FROM bridge_probe WHERE probe_key = ?",
                                ("shared-key",),
                            )
                        )
                    )

            self.assertEqual(values, [(1,), (2,)])
            self.assertNotEqual(
                observed[0]._provider_database.binding.provider_plugin_id,
                observed[1]._provider_database.binding.provider_plugin_id,
            )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_forged_task_7_operation_binding_digest_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            participant = _observe_participant(fixture)
            correct = _prepare_observe_facet(fixture, mounted, participant)
            binding = correct._provider_database.binding
            forged_binding = seal_memory_provider_database_binding(
                provider_id=binding.provider_id,
                provider_plugin_id=binding.provider_plugin_id,
                capability_name=binding.capability_name,
                contract_steward_plugin_id=binding.contract_steward_plugin_id,
                contract_id=binding.contract_id,
                contract_digest=binding.contract_digest,
                plugin_version=binding.plugin_version,
                activated_manifest_digest=binding.activated_manifest_digest,
                runtime_artifact_revision=binding.runtime_artifact_revision,
                activation_event_id=binding.activation_event_id,
                operation_binding_digest="sha256:" + "f" * 64,
                migrations=binding.migrations,
            )
            forged_task_7 = replace(
                correct._provider_database,
                binding=forged_binding,
            )

            with (
                patch.object(
                    database_facets,
                    "_prepare_memory_provider_database",
                    return_value=forged_task_7,
                ),
                patch.object(
                    database_facets,
                    "_revalidate_prepared_memory_provider_database",
                    return_value=None,
                ),
            ):
                _assert_bridge_unavailable(
                    self,
                    lambda: _prepare_observe_facet(fixture, mounted, participant),
                )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_mounted_runtime_rejects_two_home_and_source_root_substitution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_database_fixture(root / "first")
            first_mount = _mount(fixture)
            participant = _observe_participant(fixture)
            other_home = initialized_home(root / "second")
            _install_fixture_plugins(other_home, fixture.source_root)
            other_runtime = load_plugin_runtime_providers(
                home=other_home,
                plugin_source_roots=(fixture.source_root,),
            )
            other_mount = mount_plugin_runtime(
                home=other_home,
                loading_result=other_runtime,
                source_roots=(fixture.source_root,),
            )

            _assert_bridge_unavailable(
                self,
                lambda: _prepare_memory_observe_database_facet(
                    home=other_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=first_mount,
                    participant=participant,
                ),
            )
            _assert_bridge_unavailable(
                self,
                lambda: _prepare_memory_observe_database_facet(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=other_mount,
                    participant=participant,
                ),
            )

            alternate_root = root / "alternate_plugins"
            shutil.copytree(fixture.source_root, alternate_root)
            _assert_bridge_unavailable(
                self,
                lambda: _prepare_memory_observe_database_facet(
                    home=fixture.app_home,
                    plugin_source_roots=(alternate_root,),
                    mounted_runtime=first_mount,
                    participant=participant,
                ),
            )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_bridge_rejects_valid_task_7_custody_from_a_second_home_and_mount(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_database_fixture(root / "first")
            first_mount = _mount(fixture)
            participant = _observe_participant(fixture)
            other_home = initialized_home(root / "second")
            _install_fixture_plugins(other_home, fixture.source_root)
            other_runtime = load_plugin_runtime_providers(
                home=other_home,
                plugin_source_roots=(fixture.source_root,),
            )
            other_mount = mount_plugin_runtime(
                home=other_home,
                loading_result=other_runtime,
                source_roots=(fixture.source_root,),
            )
            foreign_task_7 = database_facets._prepare_memory_provider_database(
                home=other_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=other_mount,
                provider_id=participant.binding.provider_id,
                capability_name=participant.binding.capability_name,
                operation_binding_digest=participant.binding.digest,
            )
            self.assertEqual(
                foreign_task_7.binding.operation_binding_digest,
                participant.binding.digest,
            )
            self.assertIs(foreign_task_7._mounted_runtime, other_mount)

            with patch.object(
                database_facets,
                "_prepare_memory_provider_database",
                return_value=foreign_task_7,
            ):
                _assert_bridge_unavailable(
                    self,
                    lambda: _prepare_observe_facet(
                        fixture,
                        first_mount,
                        participant,
                    ),
                )

            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_caller_drift_before_enter_fails_before_task_7_database_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            prepared = _prepare_observe_facet(
                fixture,
                _mount(fixture),
                _observe_participant(fixture),
            )
            operation = _open_memory_operation_database_facet(prepared)
            _caller_manifest_path(fixture).write_text("{}\n", encoding="utf-8")

            _assert_bridge_unavailable(self, operation.__enter__)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)
