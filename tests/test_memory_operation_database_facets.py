from __future__ import annotations

import inspect
import json
import shutil
import tempfile
import unittest
from dataclasses import fields, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugin_runtime_artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.memory_operations import database_facets
from branespace.app.services.memory_operations.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
    revoke_memory_observe_authority,
)
from branespace.app.services.memory_operations.database_facets import (
    _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _classify_memory_observe_database_snapshot,
    _classify_memory_recall_database_snapshot,
    _MemoryObserveDatabaseEvidenceState,
    _MemoryOperationDatabaseFacetUnavailable,
    _MemoryRecallDatabaseEvidenceState,
    _open_memory_operation_database_facet,
    _prepare_memory_observe_database_facet,
    _prepare_memory_recall_database_facet,
    _PreparedMemoryOperationDatabaseFacet,
)
from branespace.app.services.memory_operations.plans import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory_provider_databases.commands import (
    MemoryProviderDatabaseContext,
    MemoryProviderDatabaseOperation,
)
from branespace.app.services.memory_provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
from branespace.app.services.plugin_runtime import (
    ProviderHandlerReference,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.plugins.commands import disable_plugin
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MemoryProviderDatabaseMode,
    seal_memory_provider_database_binding,
)
from tests import test_memory_operation_plans as plan_fixtures
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)


class MemoryOperationDatabaseFacetBridgeTests(unittest.TestCase):
    def test_observe_snapshot_classifier_accepts_only_exact_known_commits(self) -> None:
        for count in (1, 2):
            with self.subTest(count=count):
                snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions=tuple(
                        MemoryProviderDatabaseSessionSnapshot(
                            ordinal=ordinal,
                            mode=MemoryProviderDatabaseSessionMode.WRITE,
                            outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                        )
                        for ordinal in range(1, count + 1)
                    ),
                    revoked=True,
                    outcome_unknown=False,
                )

                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(evidence.state, _MemoryObserveDatabaseEvidenceState.READY)
                self.assertEqual(evidence.committed_session_count, count)
                self.assertNotIn("known_committed", repr(evidence))

    def test_observe_snapshot_classifier_preserves_unknown_and_partial_commits(
        self,
    ) -> None:
        outcome_sets = (
            (MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,),
            (
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
            ),
        )
        for outcomes in outcome_sets:
            with self.subTest(outcomes=outcomes):
                snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions=tuple(
                        MemoryProviderDatabaseSessionSnapshot(
                            ordinal=ordinal,
                            mode=MemoryProviderDatabaseSessionMode.WRITE,
                            outcome=outcome,
                        )
                        for ordinal, outcome in enumerate(outcomes, start=1)
                    ),
                    revoked=True,
                    outcome_unknown=(
                        MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN in outcomes
                    ),
                )

                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_observe_snapshot_classifier_preserves_effects_under_wrong_mode(
        self,
    ) -> None:
        snapshots = (
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.READ,
                        outcome=MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                    ),
                ),
                revoked=True,
                outcome_unknown=True,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.MAINTENANCE,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
        )

        for snapshot in snapshots:
            with self.subTest(snapshot=repr(snapshot)):
                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_observe_snapshot_classifier_treats_malformed_evidence_as_unknown(
        self,
    ) -> None:
        for snapshot in (None, object()):
            with self.subTest(snapshot=repr(snapshot)):
                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_observe_snapshot_classifier_is_unavailable_for_exact_no_commit_evidence(
        self,
    ) -> None:
        snapshots: list[object] = [
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(),
                revoked=True,
                outcome_unknown=False,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.WRITE,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.READ,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.MAINTENANCE,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
        ]

        for snapshot in snapshots:
            with self.subTest(snapshot=repr(snapshot)):
                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.UNAVAILABLE,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_recall_snapshot_classifier_accepts_only_exact_known_reads(self) -> None:
        for count in (0, 2):
            with self.subTest(count=count):
                snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions=tuple(
                        MemoryProviderDatabaseSessionSnapshot(
                            ordinal=ordinal,
                            mode=MemoryProviderDatabaseSessionMode.READ,
                            outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                        )
                        for ordinal in range(1, count + 1)
                    ),
                    revoked=True,
                    outcome_unknown=False,
                )

                evidence = _classify_memory_recall_database_snapshot(snapshot)

                self.assertIs(evidence.state, _MemoryRecallDatabaseEvidenceState.READY)
                self.assertEqual(evidence.session_count, count)
                self.assertNotIn("known_read", repr(evidence))

    def test_recall_snapshot_classifier_preserves_any_exact_unknown_outcome(self) -> None:
        for mode in (
            MemoryProviderDatabaseSessionMode.READ,
            MemoryProviderDatabaseSessionMode.WRITE,
        ):
            with self.subTest(mode=mode):
                snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions=(
                        MemoryProviderDatabaseSessionSnapshot(
                            ordinal=1,
                            mode=mode,
                            outcome=MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                        ),
                    ),
                    revoked=True,
                    outcome_unknown=True,
                )

                evidence = _classify_memory_recall_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryRecallDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.session_count)

    def test_recall_snapshot_classifier_fails_closed_for_all_other_inputs(self) -> None:
        snapshots: list[object] = [
            None,
            object(),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.READ,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.WRITE,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
        ]
        malformed = MemoryProviderDatabaseOperationSnapshot(
            sessions=(
                MemoryProviderDatabaseSessionSnapshot(
                    ordinal=1,
                    mode=MemoryProviderDatabaseSessionMode.READ,
                    outcome=MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                ),
            ),
            revoked=True,
            outcome_unknown=True,
        )
        object.__setattr__(malformed, "outcome_unknown", False)
        snapshots.append(malformed)

        for snapshot in snapshots:
            with self.subTest(snapshot=repr(snapshot)):
                evidence = _classify_memory_recall_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryRecallDatabaseEvidenceState.UNAVAILABLE,
                )
                self.assertIsNone(evidence.session_count)

    def test_current_memory_binding_is_revalidated_before_exact_task_7_derivation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            observe_participant = _observe_participant(fixture)
            recall_participant = _recall_participant(fixture)
            events: list[object] = []
            original_observe_revalidation = (
                database_facets.revalidate_prepared_memory_observe_participant
            )
            original_recall_revalidation = (
                database_facets.revalidate_prepared_memory_recall_participant
            )
            original_task_7_prepare = database_facets._prepare_memory_provider_database
            original_task_7_revalidation = (
                database_facets._revalidate_prepared_memory_provider_database
            )

            def revalidate_observe(**kwargs):
                events.append("memory.observe.current")
                return original_observe_revalidation(**kwargs)

            def revalidate_recall(**kwargs):
                events.append("memory.recall.current")
                return original_recall_revalidation(**kwargs)

            def prepare_task_7(**kwargs):
                events.append(
                    (
                        "task7.prepare",
                        kwargs["provider_id"],
                        kwargs["capability_name"],
                        kwargs["operation_binding_digest"],
                    )
                )
                return original_task_7_prepare(**kwargs)

            def revalidate_task_7(prepared):
                events.append("task7.current")
                return original_task_7_revalidation(prepared)

            with (
                patch.object(
                    database_facets,
                    "revalidate_prepared_memory_observe_participant",
                    side_effect=revalidate_observe,
                ),
                patch.object(
                    database_facets,
                    "revalidate_prepared_memory_recall_participant",
                    side_effect=revalidate_recall,
                ),
                patch.object(
                    database_facets,
                    "_prepare_memory_provider_database",
                    side_effect=prepare_task_7,
                ),
                patch.object(
                    database_facets,
                    "_revalidate_prepared_memory_provider_database",
                    side_effect=revalidate_task_7,
                ),
            ):
                observe = _prepare_observe_facet(fixture, mounted, observe_participant)
                recall = _prepare_recall_facet(fixture, mounted, recall_participant)

            self.assertEqual(
                events,
                [
                    "memory.observe.current",
                    (
                        "task7.prepare",
                        observe_participant.binding.provider_id,
                        observe_participant.binding.capability_name,
                        observe_participant.binding.digest,
                    ),
                    "task7.current",
                    "memory.recall.current",
                    (
                        "task7.prepare",
                        recall_participant.binding.provider_id,
                        recall_participant.binding.capability_name,
                        recall_participant.binding.digest,
                    ),
                    "task7.current",
                ],
            )
            _assert_exact_link(self, observe, MemoryProviderDatabaseMode.WRITE)
            _assert_exact_link(self, recall, MemoryProviderDatabaseMode.READ)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_bridge_uses_the_current_participant_handler_not_a_supplied_replacement(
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

            prepared = _prepare_observe_facet(fixture, mounted, supplied)

            self.assertIsNot(prepared._participant.handler.handler, replacement_handler)
            self.assertIs(prepared._participant.handler.handler, current.handler.handler)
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
            fixture = _build_database_fixture(Path(tmpdir))
            prepared = _prepare_observe_facet(
                fixture,
                _mount(fixture),
                _observe_participant(fixture),
            )
            events: list[str] = []
            original_authority = database_facets._require_current_memory_observe_authority
            original_open = database_facets._open_memory_provider_database
            original_enter = MemoryProviderDatabaseOperation.__enter__

            def require_authority(**kwargs):
                self.assertEqual(kwargs["app_home"], prepared._app_home)
                events.append("authority")
                return original_authority(**kwargs)

            def open_task_7(task_7_prepared):
                events.append("task7.open")
                return original_open(task_7_prepared)

            def enter_task_7(task_7_operation):
                events.append("task7.enter")
                return original_enter(task_7_operation)

            with (
                patch.object(
                    database_facets,
                    "_require_current_memory_observe_authority",
                    side_effect=require_authority,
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
                _open_memory_operation_database_facet(prepared) as operation,
            ):
                context = operation.provider_context
                context.with_transaction(lambda _database: None)
                context.with_transaction(lambda _database: None)

            self.assertEqual(
                events,
                [
                    "authority",
                    "task7.open",
                    "task7.enter",
                    "authority",
                    "authority",
                    "authority",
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

    def test_caller_drift_before_transaction_revokes_without_running_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_memory_operation_database_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            callback_called = False

            with operation:
                context = operation.provider_context
                self.assertEqual(
                    operation.participant.binding.digest,
                    operation._prepared._participant.binding.digest,
                )
                _caller_manifest_path(fixture).write_text("{}\n", encoding="utf-8")

                def work(_database) -> None:
                    nonlocal callback_called
                    callback_called = True

                _assert_bridge_unavailable(
                    self,
                    lambda: context.with_transaction(work),
                )
                self.assertIsNotNone(operation.snapshot)

            self.assertFalse(callback_called)
            _assert_bridge_unavailable(
                self,
                lambda: context.with_transaction(lambda _database: None),
            )
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_transaction_revalidation_base_exception_revokes_and_reraises(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_memory_operation_database_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            callback_called = False
            operation.__enter__()
            context = operation.provider_context

            def work(_database) -> None:
                nonlocal callback_called
                callback_called = True

            with (
                patch.object(
                    database_facets,
                    "revalidate_prepared_memory_observe_participant",
                    side_effect=SystemExit(17),
                ),
                self.assertRaises(SystemExit) as raised,
            ):
                context.with_transaction(work)

            self.assertEqual(raised.exception.code, 17)
            self.assertFalse(callback_called)
            self.assertIsNotNone(operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_task_7_transaction_exception_is_translated_to_fixed_bridge_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_memory_operation_database_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            operation.__enter__()
            context = operation.provider_context
            private_detail = f"PRIVATE {tmpdir} SELECT secret"

            with (
                patch.object(
                    MemoryProviderDatabaseContext,
                    "with_transaction",
                    side_effect=RuntimeError(private_detail),
                ),
                self.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised,
            ):
                context.with_transaction(lambda _database: None)

            self.assertEqual(
                str(raised.exception),
                _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
            )
            self.assertNotIn(private_detail, str(raised.exception))
            self.assertNotIn(tmpdir, repr(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(raised.exception.__suppress_context__)
            self.assertIsNotNone(operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_task_7_transaction_base_exception_revokes_and_reraises(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_memory_operation_database_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            operation.__enter__()
            context = operation.provider_context

            with (
                patch.object(
                    MemoryProviderDatabaseContext,
                    "with_transaction",
                    side_effect=SystemExit(23),
                ),
                self.assertRaises(SystemExit) as raised,
            ):
                context.with_transaction(lambda _database: None)

            self.assertEqual(raised.exception.code, 23)
            self.assertIsNotNone(operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_revalidation_failure_is_fixed_sanitized_and_has_no_exposed_cause(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            prepared = _prepare_observe_facet(
                fixture,
                _mount(fixture),
                _observe_participant(fixture),
            )
            private_detail = f"PRIVATE {tmpdir} SELECT secret"
            operation = _open_memory_operation_database_facet(prepared)

            with (
                patch.object(
                    database_facets,
                    "revalidate_prepared_memory_observe_participant",
                    side_effect=RuntimeError(private_detail),
                ),
                self.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised,
            ):
                operation.__enter__()

            self.assertEqual(
                str(raised.exception),
                _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
            )
            self.assertNotIn(private_detail, str(raised.exception))
            self.assertNotIn(tmpdir, repr(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(raised.exception.__suppress_context__)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_interrupt_and_freeze_preserve_snapshot_and_revoke_the_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_memory_operation_database_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            operation.__enter__()
            context = operation.provider_context
            participant = operation.participant

            snapshot = operation.interrupt_and_revoke()

            self.assertIs(type(snapshot), MemoryProviderDatabaseOperationSnapshot)
            self.assertIs(operation.snapshot, snapshot)
            self.assertIs(operation.freeze_and_revoke(), snapshot)
            self.assertIs(operation.interrupt_and_revoke(), snapshot)
            self.assertIsNotNone(participant)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            _assert_bridge_unavailable(
                self,
                lambda: context.with_transaction(lambda _database: None),
            )
            _assert_bridge_unavailable(self, operation.__enter__)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_wrapper_rejects_a_non_exact_task_7_operation_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            operation = _open_memory_operation_database_facet(
                _prepare_observe_facet(
                    fixture,
                    _mount(fixture),
                    _observe_participant(fixture),
                )
            )
            operation.__enter__()
            context = operation.provider_context

            with patch.object(
                MemoryProviderDatabaseOperation,
                "freeze_and_revoke",
                return_value=object(),
            ):
                _assert_bridge_unavailable(self, operation.freeze_and_revoke)

            _assert_bridge_unavailable(self, lambda: operation.snapshot)
            _assert_bridge_unavailable(self, lambda: operation.provider_context)
            _assert_bridge_unavailable(self, lambda: operation.participant)
            _assert_bridge_unavailable(
                self,
                lambda: context.with_transaction(lambda _database: None),
            )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_wrapper_rejects_none_from_each_entered_task_7_close_path(self) -> None:
        for close_method_name in ("freeze_and_revoke", "interrupt_and_revoke"):
            with (
                self.subTest(close_method=close_method_name),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_database_fixture(Path(tmpdir))
                operation = _open_memory_operation_database_facet(
                    _prepare_observe_facet(
                        fixture,
                        _mount(fixture),
                        _observe_participant(fixture),
                    )
                )
                operation.__enter__()
                context = operation.provider_context

                with patch.object(
                    MemoryProviderDatabaseOperation,
                    close_method_name,
                    return_value=None,
                ):
                    _assert_bridge_unavailable(
                        self,
                        getattr(operation, close_method_name),
                    )

                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.snapshot,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.provider_context,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.participant,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda context=context: context.with_transaction(lambda _database: None),
                )
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_each_task_7_close_exception_is_fixed_sanitized_and_has_no_cause(
        self,
    ) -> None:
        for close_method_name in ("freeze_and_revoke", "interrupt_and_revoke"):
            with (
                self.subTest(close_method=close_method_name),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_database_fixture(Path(tmpdir))
                operation = _open_memory_operation_database_facet(
                    _prepare_observe_facet(
                        fixture,
                        _mount(fixture),
                        _observe_participant(fixture),
                    )
                )
                operation.__enter__()
                context = operation.provider_context
                private_detail = f"PRIVATE CLOSE {tmpdir} SELECT secret"

                with (
                    patch.object(
                        MemoryProviderDatabaseOperation,
                        close_method_name,
                        side_effect=RuntimeError(private_detail),
                    ),
                    self.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised,
                ):
                    getattr(operation, close_method_name)()

                self.assertEqual(
                    str(raised.exception),
                    _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
                )
                self.assertNotIn(private_detail, str(raised.exception))
                self.assertNotIn(tmpdir, repr(raised.exception))
                self.assertIsNone(raised.exception.__cause__)
                self.assertTrue(raised.exception.__suppress_context__)
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.snapshot,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.provider_context,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.participant,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda context=context: context.with_transaction(lambda _database: None),
                )
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_each_task_7_close_base_exception_revokes_and_reraises(self) -> None:
        for close_method_name in ("freeze_and_revoke", "interrupt_and_revoke"):
            with (
                self.subTest(close_method=close_method_name),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_database_fixture(Path(tmpdir))
                operation = _open_memory_operation_database_facet(
                    _prepare_observe_facet(
                        fixture,
                        _mount(fixture),
                        _observe_participant(fixture),
                    )
                )
                operation.__enter__()
                context = operation.provider_context

                with (
                    patch.object(
                        MemoryProviderDatabaseOperation,
                        close_method_name,
                        side_effect=SystemExit(41),
                    ),
                    self.assertRaises(SystemExit) as raised,
                ):
                    getattr(operation, close_method_name)()

                self.assertEqual(raised.exception.code, 41)
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.snapshot,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.provider_context,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda operation=operation: operation.participant,
                )
                _assert_bridge_unavailable(
                    self,
                    lambda context=context: context.with_transaction(lambda _database: None),
                )
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_task_7_rejects_lifecycle_artifact_and_migration_drift_at_open(self) -> None:
        for drift_name in ("lifecycle", "artifact", "migration"):
            with self.subTest(drift=drift_name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_database_fixture(Path(tmpdir))
                mounted = _mount(fixture)
                prepared = _prepare_observe_facet(
                    fixture,
                    mounted,
                    _observe_participant(fixture),
                )
                if drift_name == "lifecycle":
                    disable_plugin(
                        home=fixture.app_home,
                        plugin_id=prepared._participant.provider.provider_plugin_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                elif drift_name == "artifact":
                    staged = verify_plugin_runtime_artifact_stage(
                        app_home=fixture.app_home,
                        plugin_id=prepared._participant.provider.provider_plugin_id,
                        runtime_artifact_revision=(
                            prepared._participant.provider_activation.runtime_artifact_revision
                        ),
                    )
                    staged.root_path.chmod(0o700)
                    staged_runtime = staged.root_path / "runtime.py"
                    staged_runtime.chmod(0o600)
                    staged_runtime.write_text("DRIFTED = True\n", encoding="utf-8")
                else:
                    _migration_path(fixture, provider_number=1).write_text(
                        _MIGRATION_SQL
                        + "\nCREATE INDEX drift_probe ON bridge_probe(probe_value);\n",
                        encoding="utf-8",
                    )

                operation = _open_memory_operation_database_facet(prepared)
                _assert_bridge_unavailable(self, operation.__enter__)
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_database_identity_is_a_one_way_child_of_the_memory_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            selection = plan_fixtures._observe_selection(
                fixture,
                provider_number=1,
                ordinal=3,
            )
            first_participant = plan_fixtures._prepare_observe_participant(
                fixture,
                selection,
            )
            first = _prepare_observe_facet(fixture, mounted, first_participant)
            changed_participant = plan_fixtures._prepare_observe_participant(
                fixture,
                replace(selection, participant_ordinal=4),
            )
            changed = _prepare_observe_facet(fixture, mounted, changed_participant)

            self.assertNotEqual(
                first_participant.binding.digest, changed_participant.binding.digest
            )
            self.assertEqual(
                first._provider_database.binding.operation_binding_digest,
                first_participant.binding.digest,
            )
            self.assertEqual(
                changed._provider_database.binding.operation_binding_digest,
                changed_participant.binding.digest,
            )
            self.assertNotEqual(
                first._provider_database.binding.seal_digest,
                changed._provider_database.binding.seal_digest,
            )

            _migration_path(fixture, provider_number=1).write_text(
                _MIGRATION_SQL + "\nCREATE INDEX one_way_probe ON bridge_probe(probe_value);\n",
                encoding="utf-8",
            )
            migration_changed = _prepare_observe_facet(
                fixture,
                mounted,
                first_participant,
            )

            self.assertEqual(migration_changed._participant.binding, first_participant.binding)
            self.assertEqual(
                migration_changed._participant.authority_scope,
                first_participant.authority_scope,
            )
            self.assertEqual(
                migration_changed._provider_database.binding.operation_binding_digest,
                first_participant.binding.digest,
            )
            self.assertNotEqual(
                migration_changed._provider_database.binding.seal_digest,
                first._provider_database.binding.seal_digest,
            )
            memory_evidence = repr(first_participant.binding.payload) + repr(
                first_participant.authority_scope.payload
            )
            self.assertNotIn(first._provider_database.binding.seal_digest, memory_evidence)
            self.assertNotIn(
                migration_changed._provider_database.binding.seal_digest,
                memory_evidence,
            )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_bridge_surface_is_private_and_has_no_raw_database_or_routing_overrides(
        self,
    ) -> None:
        self.assertEqual(database_facets.__all__, ())
        expected_parameters = (
            "home",
            "plugin_source_roots",
            "mounted_runtime",
            "participant",
        )
        for function in (
            _prepare_memory_observe_database_facet,
            _prepare_memory_recall_database_facet,
        ):
            self.assertEqual(tuple(inspect.signature(function).parameters), expected_parameters)
        self.assertEqual(
            tuple(item.name for item in fields(_PreparedMemoryOperationDatabaseFacet)),
            (
                "_participant",
                "_provider_database",
                "_app_home",
                "_plugin_source_roots",
                "_mounted_runtime",
            ),
        )
        public_fields = {
            item.name
            for item in fields(_PreparedMemoryOperationDatabaseFacet)
            if not item.name.startswith("_")
        }
        self.assertEqual(public_fields, set())
        forbidden = {
            "binding_digest",
            "capability_name",
            "connection",
            "context",
            "database_path",
            "facet_id",
            "handler",
            "mode",
            "mount",
            "path",
            "provider_id",
            "raw_connection",
            "scope",
        }
        for function in (
            _prepare_memory_observe_database_facet,
            _prepare_memory_recall_database_facet,
        ):
            self.assertEqual(set(inspect.signature(function).parameters) & forbidden, set())

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            prepared = _prepare_observe_facet(
                fixture,
                _mount(fixture),
                _observe_participant(fixture),
            )
            representation = repr(prepared)
            self.assertEqual(representation, "<prepared Memory operation database facet>")
            self.assertNotIn(tmpdir, representation)
            self.assertNotIn(prepared._participant.provider.provider_id, representation)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)


_MIGRATION_SQL = """
CREATE TABLE bridge_probe (
    probe_key TEXT PRIMARY KEY NOT NULL,
    probe_value INTEGER NOT NULL
);
""".strip()


def _build_database_fixture(root: Path) -> plan_fixtures._Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    steward_dir = source_root / "core.memory"
    steward_dir.mkdir(parents=True)
    shutil.copy2(plan_fixtures.CORE_MEMORY_MANIFEST, steward_dir / "plugin.json")
    steward_manifest_path = steward_dir / "plugin.json"
    steward_manifest = json.loads(steward_manifest_path.read_text(encoding="utf-8"))
    steward_manifest["entrypoints"] = {"python": "runtime:register"}
    steward_manifest["runtime_artifacts"] = ["runtime.py"]
    plan_fixtures._write_json(steward_manifest_path, steward_manifest)
    (steward_dir / "runtime.py").write_text(
        "def register(_context):\n    pass\n",
        encoding="utf-8",
    )
    plan_fixtures._write_caller(source_root)
    logs = (
        plan_fixtures._write_provider(source_root, provider_number=1),
        plan_fixtures._write_provider(source_root, provider_number=2),
    )
    for provider_number in (1, 2):
        plugin_dir = source_root / f"memory_plan_provider_{provider_number}"
        manifest_path = plugin_dir / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["migrations"] = ["migrations/001_memory.sql"]
        plan_fixtures._write_json(manifest_path, manifest)
        migration_path = _migration_path_from_source_root(
            source_root,
            provider_number=provider_number,
        )
        migration_path.parent.mkdir(parents=True)
        migration_path.write_text(_MIGRATION_SQL + "\n", encoding="utf-8")
    _install_fixture_plugins(app_home, source_root)
    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    return plan_fixtures._Fixture(
        app_home=app_home,
        source_root=source_root,
        runtime=runtime,
        call_logs=logs,
    )


def _install_fixture_plugins(app_home: Path, source_root: Path) -> None:
    for plugin_id in (
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        plan_fixtures.PROVIDER_ONE_PLUGIN_ID,
        plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
        plan_fixtures.CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)


def _mount(fixture: plan_fixtures._Fixture):
    return mount_plugin_runtime(
        home=fixture.app_home,
        loading_result=fixture.runtime,
        source_roots=(fixture.source_root,),
    )


def _observe_participant(fixture: plan_fixtures._Fixture):
    return plan_fixtures._prepare_observe_participant(
        fixture,
        plan_fixtures._observe_selection(
            fixture,
            provider_number=1,
            ordinal=3,
        ),
    )


def _recall_participant(fixture: plan_fixtures._Fixture):
    return plan_fixtures._prepare_recall_participant(
        fixture,
        plan_fixtures._recall_selection(
            fixture,
            provider_number=1,
            ordinal=5,
        ),
    )


def _prepare_observe_facet(fixture, mounted, participant):
    _grant_exact_authority(fixture, participant)
    return _prepare_memory_observe_database_facet(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=mounted,
        participant=participant,
    )


def _prepare_recall_facet(fixture, mounted, participant):
    _grant_exact_authority(fixture, participant)
    return _prepare_memory_recall_database_facet(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=mounted,
        participant=participant,
    )


def _grant_exact_authority(fixture, participant) -> None:
    arguments = {
        "home": fixture.app_home,
        "caller_plugin_id": participant.binding.caller_plugin_id,
        "selection": participant.selection,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (fixture.source_root,),
    }
    if type(participant) is PreparedMemoryObserveParticipant:
        grant_memory_observe_authority(**arguments)
    elif type(participant) is PreparedMemoryRecallParticipant:
        grant_memory_recall_authority(**arguments)
    else:
        raise TypeError("unsupported Memory participant fixture")


def _revoke_exact_observe_authority(fixture, participant) -> None:
    revoke_memory_observe_authority(
        home=fixture.app_home,
        caller_plugin_id=participant.binding.caller_plugin_id,
        selection=participant.selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )


def _migration_path(fixture, *, provider_number: int) -> Path:
    return _migration_path_from_source_root(
        fixture.source_root,
        provider_number=provider_number,
    )


def _caller_manifest_path(fixture: plan_fixtures._Fixture) -> Path:
    return fixture.source_root / "memory_plan_caller" / "plugin.json"


def _migration_path_from_source_root(source_root: Path, *, provider_number: int) -> Path:
    return source_root / f"memory_plan_provider_{provider_number}" / "migrations" / "001_memory.sql"


def _assert_exact_link(
    test_case: unittest.TestCase,
    prepared: _PreparedMemoryOperationDatabaseFacet,
    mode: MemoryProviderDatabaseMode,
) -> None:
    participant = prepared._participant
    database_binding = prepared._provider_database.binding
    test_case.assertEqual(database_binding.facet_id, MEMORY_PROVIDER_DATABASE_FACET_ID)
    test_case.assertEqual(database_binding.provider_id, participant.binding.provider_id)
    test_case.assertEqual(
        database_binding.provider_plugin_id,
        participant.binding.provider_plugin_id,
    )
    test_case.assertEqual(database_binding.capability_name, participant.binding.capability_name)
    test_case.assertEqual(
        database_binding.contract_steward_plugin_id,
        participant.provider_contract.steward_plugin_id,
    )
    test_case.assertEqual(
        database_binding.contract_id,
        participant.provider_contract.contract_id,
    )
    test_case.assertEqual(
        database_binding.contract_digest,
        participant.provider_contract.contract_digest,
    )
    test_case.assertEqual(
        database_binding.activated_manifest_digest,
        participant.provider_activation.manifest_digest,
    )
    test_case.assertEqual(
        database_binding.runtime_artifact_revision,
        participant.provider_activation.runtime_artifact_revision,
    )
    test_case.assertEqual(
        database_binding.operation_binding_digest,
        participant.binding.digest,
    )
    test_case.assertIs(database_binding.mode, mode)


def _assert_bridge_unavailable(test_case: unittest.TestCase, callback) -> None:
    with test_case.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised:
        callback()
    test_case.assertEqual(
        str(raised.exception),
        _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    )


if __name__ == "__main__":
    unittest.main()
