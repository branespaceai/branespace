from __future__ import annotations

import inspect
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import fields, replace
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.operation_authority.authority_commands as authority_commands
from branespace.app.services.memory.operation_authority.authority_commands import (
    AUTHORITY_GRANT_FAILED_REASON,
    AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON,
    AUTHORITY_REVOKE_FAILED_REASON,
    AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON,
    MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
    MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
    MemoryOperationAuthorityCommandError,
    grant_memory_observe_authority,
    grant_memory_recall_authority,
    revoke_memory_observe_authority,
    revoke_memory_recall_authority,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.grants import PermissionGrantService
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    _build_fixture,
    _observe_selection,
    _prepare_observe_plan,
    _recall_selection,
    _total_calls,
)


class MemoryOperationAuthorityCommandTests(unittest.TestCase):
    def test_grants_only_exact_observe_and_recall_scopes_without_invoking_providers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            observe_selection = _observe_selection(
                fixture,
                provider_number=1,
                ordinal=7,
                required=True,
            )
            recall_selection = _recall_selection(
                fixture,
                provider_number=1,
                ordinal=11,
                required=False,
            )
            prepared_observe = _prepare_observe_plan(
                fixture,
                (observe_selection,),
            ).participants[0]
            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                return_value=fixture.runtime,
            ) as load_runtime:
                observe = grant_memory_observe_authority(
                    **_observe_arguments(fixture, observe_selection)
                )
                recall = grant_memory_recall_authority(
                    **_recall_arguments(fixture, recall_selection)
                )

            self.assertEqual(load_runtime.call_count, 2)
            self.assertEqual(observe.operation, "grant")
            self.assertEqual(observe.caller_plugin_id, CALLER_PLUGIN_ID)
            self.assertEqual(observe.capability_name, MEMORY_OBSERVE_CAPABILITY_NAME)
            self.assertEqual(observe.risk_class, RiskClass.HIGH.value)
            self.assertEqual(observe.participant_ordinal, 7)
            self.assertTrue(observe.participant_required)
            self.assertEqual(recall.capability_name, MEMORY_RECALL_CAPABILITY_NAME)
            self.assertEqual(recall.participant_ordinal, 11)
            self.assertFalse(recall.participant_required)
            self.assertNotEqual(observe.binding_digest, recall.binding_digest)
            self.assertNotEqual(observe.authority_scope_digest, recall.authority_scope_digest)
            self.assertEqual(_total_calls(fixture), 0)

            records = _scoped_grants(fixture.app_home)
            self.assertEqual(len(records), 2)
            by_capability = {record.capability_name: record for record in records}
            self.assertEqual(
                set(by_capability),
                {MEMORY_OBSERVE_CAPABILITY_NAME, MEMORY_RECALL_CAPABILITY_NAME},
            )
            for result in (observe, recall):
                record = by_capability[result.capability_name]
                self.assertEqual(record.caller_plugin_id, CALLER_PLUGIN_ID)
                self.assertIs(record.risk_class, RiskClass.HIGH)
                self.assertEqual(
                    record.authority_scope_schema_id,
                    result.authority_scope_schema_id,
                )
                self.assertEqual(
                    record.authority_scope_digest,
                    result.authority_scope_digest,
                )
                self.assertIs(record.status, ScopedPermissionGrantStatus.ACTIVE)
            self.assertEqual(
                by_capability[MEMORY_OBSERVE_CAPABILITY_NAME].authority_scope,
                prepared_observe.authority_scope.payload,
            )

    def test_grant_revoke_are_idempotent_and_cross_operation_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            observe_selection = _observe_selection(fixture, provider_number=1, ordinal=1)
            recall_selection = _recall_selection(fixture, provider_number=1, ordinal=2)
            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                return_value=fixture.runtime,
            ):
                first = grant_memory_observe_authority(
                    **_observe_arguments(fixture, observe_selection)
                )
                duplicate = grant_memory_observe_authority(
                    **_observe_arguments(fixture, observe_selection)
                )
                recall = grant_memory_recall_authority(
                    **_recall_arguments(fixture, recall_selection)
                )
                revoked = revoke_memory_observe_authority(
                    **_observe_arguments(fixture, observe_selection)
                )
                revoked_again = revoke_memory_observe_authority(
                    **_observe_arguments(fixture, observe_selection)
                )
                reactivated = grant_memory_observe_authority(
                    **_observe_arguments(fixture, observe_selection)
                )

            self.assertFalse(first.already_granted)
            self.assertTrue(duplicate.already_granted)
            self.assertTrue(revoked.grant_found)
            self.assertFalse(revoked.already_revoked)
            self.assertTrue(revoked_again.grant_found)
            self.assertTrue(revoked_again.already_revoked)
            self.assertFalse(reactivated.already_granted)
            self.assertTrue(reactivated.reactivated)
            records = _scoped_grants(fixture.app_home)
            self.assertEqual(len(records), 2)
            by_digest = {record.authority_scope_digest: record for record in records}
            self.assertIs(
                by_digest[reactivated.authority_scope_digest].status,
                ScopedPermissionGrantStatus.ACTIVE,
            )
            self.assertIs(
                by_digest[recall.authority_scope_digest].status,
                ScopedPermissionGrantStatus.ACTIVE,
            )
            self.assertEqual(_total_calls(fixture), 0)

    def test_stable_lane_survives_unrelated_sibling_while_lane_drift_needs_new_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            stable = _observe_selection(
                fixture,
                provider_number=1,
                ordinal=9,
                required=True,
            )
            sibling = _observe_selection(
                fixture,
                provider_number=2,
                ordinal=3,
                required=False,
            )
            one = _prepare_observe_plan(fixture, (stable,))
            two = _prepare_observe_plan(fixture, (stable, sibling))
            reordered = _prepare_observe_plan(fixture, (sibling, stable))
            self.assertEqual(one.participants[0].binding, two.participants[0].binding)
            self.assertEqual(one.participants[0].binding, reordered.participants[1].binding)

            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                return_value=fixture.runtime,
            ):
                original = grant_memory_observe_authority(**_observe_arguments(fixture, stable))
                unchanged = grant_memory_observe_authority(
                    **_observe_arguments(fixture, two.participants[0].selection)
                )
                ordinal_drift = grant_memory_observe_authority(
                    **_observe_arguments(
                        fixture,
                        replace(stable, participant_ordinal=10),
                    )
                )
                required_drift = grant_memory_observe_authority(
                    **_observe_arguments(
                        fixture,
                        replace(stable, participant_required=False),
                    )
                )

            self.assertTrue(unchanged.already_granted)
            self.assertEqual(unchanged.binding_digest, original.binding_digest)
            self.assertEqual(
                unchanged.authority_scope_digest,
                original.authority_scope_digest,
            )
            self.assertNotEqual(ordinal_drift.binding_digest, original.binding_digest)
            self.assertNotEqual(required_drift.binding_digest, original.binding_digest)
            self.assertEqual(len(_scoped_grants(fixture.app_home)), 3)
            self.assertEqual(_total_calls(fixture), 0)

    def test_generic_high_risk_grant_is_not_exact_memory_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selection = _observe_selection(fixture, provider_number=1, ordinal=1)
            _grant_generic_memory_observe(fixture.app_home)

            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                return_value=fixture.runtime,
            ):
                revoked = revoke_memory_observe_authority(**_observe_arguments(fixture, selection))

            self.assertFalse(revoked.grant_found)
            self.assertTrue(revoked.already_revoked)
            self.assertEqual(_scoped_grants(fixture.app_home), ())
            with closing(connect_database(database_path(fixture.app_home))) as connection:
                generic = SQLitePermissionGrantStore(connection).get(
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                    risk_class=RiskClass.HIGH,
                )
            self.assertIsNotNone(generic)
            assert generic is not None
            self.assertEqual(generic.status.value, "active")

    def test_wrong_selection_type_fails_closed_and_non_cli_origin_short_circuits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            recall_selection = _recall_selection(fixture, provider_number=1, ordinal=1)
            with (
                patch.object(
                    authority_commands,
                    "load_plugin_runtime_providers",
                    return_value=fixture.runtime,
                ),
                self.assertRaises(MemoryOperationAuthorityCommandError) as raised,
            ):
                grant_memory_observe_authority(
                    **_observe_arguments(
                        fixture,
                        recall_selection,  # type: ignore[arg-type]
                    )
                )
            self.assertEqual(str(raised.exception), "Memory operation plan unavailable.")

        def roots_that_must_not_be_read():
            raise AssertionError("plugin roots must not be read")
            yield Path("unreachable")

        for command, selection_type in (
            (grant_memory_observe_authority, MemoryObserveParticipantSelection),
            (revoke_memory_observe_authority, MemoryObserveParticipantSelection),
            (grant_memory_recall_authority, MemoryRecallParticipantSelection),
            (revoke_memory_recall_authority, MemoryRecallParticipantSelection),
        ):
            with (
                self.subTest(command=command.__name__),
                patch.object(authority_commands, "resolve_home") as resolve,
                patch.object(authority_commands, "load_plugin_runtime_providers") as load,
                self.assertRaisesRegex(
                    MemoryOperationAuthorityCommandError,
                    "not allowed from origin local.http",
                ),
            ):
                command(
                    storage_provider=object(),
                    home=None,
                    caller_plugin_id="",
                    selection=object(),  # type: ignore[arg-type]
                    command_origin="local.http",
                    plugin_source_roots=roots_that_must_not_be_read(),
                )
            resolve.assert_not_called()
            load.assert_not_called()
            self.assertIn("ParticipantSelection", selection_type.__name__)

    def test_only_exact_authority_command_names_are_allowed(self) -> None:
        authority_commands._require_command_allowed(
            MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
            LOCAL_CLI_COMMAND_ORIGIN,
            None,
        )
        authority_commands._require_command_allowed(
            MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
            LOCAL_CLI_COMMAND_ORIGIN,
            None,
        )
        with self.assertRaisesRegex(MemoryOperationAuthorityCommandError, "unknown command"):
            authority_commands._require_command_allowed(
                "kernel.memory_operations.authority.generic",
                LOCAL_CLI_COMMAND_ORIGIN,
                None,
            )

    def test_public_wrappers_accept_no_raw_authority_or_database_overrides(self) -> None:
        expected = (
            "storage_provider",
            "home",
            "caller_plugin_id",
            "selection",
            "command_origin",
            "plugin_source_roots",
            "actor_id",
        )
        forbidden_tokens = {
            "artifact",
            "binding",
            "capability",
            "contract",
            "database",
            "digest",
            "facet",
            "operation",
            "provider_plugin",
            "risk",
            "scope",
        }
        for command in (
            grant_memory_observe_authority,
            revoke_memory_observe_authority,
            grant_memory_recall_authority,
            revoke_memory_recall_authority,
        ):
            with self.subTest(command=command.__name__):
                parameters = tuple(inspect.signature(command).parameters)
                self.assertEqual(parameters, expected)
                self.assertFalse(
                    any(
                        token in parameter for parameter in parameters for token in forbidden_tokens
                    )
                )

    def test_transaction_and_database_failures_are_fixed_and_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selection = _observe_selection(fixture, provider_number=1, ordinal=1)
            for command, method_name, expected_reason in (
                (
                    grant_memory_observe_authority,
                    "grant_with_prior_status_in_current_transaction",
                    AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON,
                ),
                (
                    revoke_memory_observe_authority,
                    "revoke_in_current_transaction",
                    AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON,
                ),
            ):
                with (
                    self.subTest(command=command.__name__),
                    patch.object(
                        authority_commands,
                        "load_plugin_runtime_providers",
                        return_value=fixture.runtime,
                    ),
                    patch.object(
                        ScopedPermissionGrantService,
                        method_name,
                        side_effect=TransactionCommitOutcomeUnknownError(
                            "PRIVATE_TRANSACTION_DETAIL"
                        ),
                    ),
                    self.assertRaises(MemoryOperationAuthorityCommandError) as raised,
                ):
                    command(**_observe_arguments(fixture, selection))
                self.assertEqual(str(raised.exception), expected_reason)
                self.assertNotIn("PRIVATE_TRANSACTION_DETAIL", str(raised.exception))

            for command, expected_reason in (
                (grant_memory_observe_authority, AUTHORITY_GRANT_FAILED_REASON),
                (revoke_memory_observe_authority, AUTHORITY_REVOKE_FAILED_REASON),
            ):
                with (
                    self.subTest(command=command.__name__, failure="database"),
                    patch.object(
                        authority_commands,
                        "load_plugin_runtime_providers",
                        return_value=fixture.runtime,
                    ),
                    patch.object(
                        type(fixture.runtime._publication_metadata.storage_provider),
                        "session",
                        side_effect=sqlite3.OperationalError("PRIVATE_DATABASE_DETAIL"),
                    ),
                    self.assertRaises(MemoryOperationAuthorityCommandError) as raised,
                ):
                    command(**_observe_arguments(fixture, selection))
                self.assertEqual(str(raised.exception), expected_reason)
                self.assertNotIn("PRIVATE_DATABASE_DETAIL", str(raised.exception))
            self.assertEqual(_total_calls(fixture), 0)

    def test_malformed_stored_scope_json_is_an_operation_specific_fixed_failure(
        self,
    ) -> None:
        for command, expected_reason in (
            (grant_memory_observe_authority, AUTHORITY_GRANT_FAILED_REASON),
            (revoke_memory_observe_authority, AUTHORITY_REVOKE_FAILED_REASON),
        ):
            with self.subTest(command=command.__name__), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(Path(tmpdir))
                selection = _observe_selection(fixture, provider_number=1, ordinal=1)
                with patch.object(
                    authority_commands,
                    "load_plugin_runtime_providers",
                    return_value=fixture.runtime,
                ):
                    granted = grant_memory_observe_authority(
                        **_observe_arguments(fixture, selection)
                    )
                    _corrupt_scope_json(
                        fixture.app_home,
                        authority_scope_digest=granted.authority_scope_digest,
                    )
                    with self.assertRaises(MemoryOperationAuthorityCommandError) as raised:
                        command(**_observe_arguments(fixture, selection))

                self.assertEqual(str(raised.exception), expected_reason)
                self.assertNotIn("valid JSON", str(raised.exception))
                self.assertNotIn("duplicate", str(raised.exception))

    def test_derivation_failures_are_fixed_after_origin_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selection = _observe_selection(fixture, provider_number=1, ordinal=1)

            def exploding_roots():
                raise RuntimeError("PRIVATE_ROOT_DETAIL")
                yield Path("unreachable")

            with self.assertRaises(MemoryOperationAuthorityCommandError) as grant_raised:
                grant_memory_observe_authority(
                    storage_provider=fixture.runtime._publication_metadata.storage_provider,
                    home=fixture.app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    selection=selection,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=exploding_roots(),
                )
            self.assertEqual(str(grant_raised.exception), AUTHORITY_GRANT_FAILED_REASON)
            self.assertNotIn("PRIVATE_ROOT_DETAIL", str(grant_raised.exception))

            with (
                patch.object(
                    authority_commands,
                    "load_plugin_runtime_providers",
                    side_effect=RuntimeError("PRIVATE_RUNTIME_DETAIL"),
                ),
                self.assertRaises(MemoryOperationAuthorityCommandError) as revoke_raised,
            ):
                revoke_memory_observe_authority(**_observe_arguments(fixture, selection))
            self.assertEqual(str(revoke_raised.exception), AUTHORITY_REVOKE_FAILED_REASON)
            self.assertNotIn("PRIVATE_RUNTIME_DETAIL", str(revoke_raised.exception))

    def test_authority_result_is_exact_content_free_metadata(self) -> None:
        from branespace.app.services.memory.operation_contracts.dtos import (
            MemoryOperationAuthorityCommandResult,
        )

        self.assertEqual(
            tuple(item.name for item in fields(MemoryOperationAuthorityCommandResult)),
            (
                "app_home",
                "operation",
                "caller_plugin_id",
                "capability_name",
                "risk_class",
                "provider_id",
                "provider_plugin_id",
                "participant_ordinal",
                "participant_required",
                "binding_schema_id",
                "binding_digest",
                "authority_scope_schema_id",
                "authority_scope_digest",
                "status",
                "already_granted",
                "reactivated",
                "grant_found",
                "already_revoked",
            ),
        )


def _observe_arguments(fixture, selection) -> dict[str, object]:
    return {
        "home": fixture.app_home,
        "storage_provider": fixture.runtime._publication_metadata.storage_provider,
        "caller_plugin_id": CALLER_PLUGIN_ID,
        "selection": selection,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (fixture.source_root,),
        "actor_id": "local-user",
    }


def _recall_arguments(fixture, selection) -> dict[str, object]:
    return {
        "home": fixture.app_home,
        "storage_provider": fixture.runtime._publication_metadata.storage_provider,
        "caller_plugin_id": CALLER_PLUGIN_ID,
        "selection": selection,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (fixture.source_root,),
        "actor_id": "local-user",
    }


def _scoped_grants(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteScopedPermissionGrantStore(connection).list_grants()


def _grant_generic_memory_observe(app_home: Path) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            actor_id="test-user",
        )


def _corrupt_scope_json(app_home: Path, *, authority_scope_digest: str) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        connection.execute(
            """
            UPDATE scoped_permission_grants
            SET authority_scope_json = ?
            WHERE authority_scope_digest = ?
            """,
            ('{"duplicate":1,"duplicate":2}', authority_scope_digest),
        )
        connection.commit()


if __name__ == "__main__":
    unittest.main()
