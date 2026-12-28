from __future__ import annotations

import inspect
import unittest
from contextlib import closing
from dataclasses import fields, replace
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.operation_authority.authority_commands as authority_commands
from branespace.app.services.memory.operation_authority.authority_commands import (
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
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
)
from branespace.kernel.services.permissions.grants import PermissionGrantService
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    _Fixture,
    _observe_selection,
    _plan_fixture,
    _prepare_observe_plan,
    _recall_selection,
    _total_calls,
)


class MemoryOperationAuthorityCommandTests(unittest.TestCase):
    def test_stable_lane_survives_unrelated_sibling_while_lane_drift_needs_new_grant(
        self,
    ) -> None:
        with _plan_fixture() as fixture:
            stable = _observe_selection(fixture, provider_number=1, ordinal=9, required=True)
            sibling = _observe_selection(fixture, provider_number=2, ordinal=3, required=False)
            one = _prepare_observe_plan(fixture, (stable,))
            two = _prepare_observe_plan(fixture, (stable, sibling))
            reordered = _prepare_observe_plan(fixture, (sibling, stable))
            self.assertEqual(one.participants[0].binding, two.participants[0].binding)
            self.assertEqual(one.participants[0].binding, reordered.participants[1].binding)

            with _patch_runtime(fixture):
                original = grant_memory_observe_authority(**_args(fixture, stable))
                unchanged = grant_memory_observe_authority(
                    **_args(fixture, two.participants[0].selection)
                )
                ordinal_drift = grant_memory_observe_authority(
                    **_args(fixture, replace(stable, participant_ordinal=10))
                )
                required_drift = grant_memory_observe_authority(
                    **_args(fixture, replace(stable, participant_required=False))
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

    def test_wrong_selection_type_fails_closed_and_non_cli_origin_short_circuits(self) -> None:
        with _plan_fixture() as fixture:
            recall_selection = _recall_selection(fixture, provider_number=1, ordinal=1)
            with (
                _patch_runtime(fixture),
                self.assertRaises(MemoryOperationAuthorityCommandError) as raised,
            ):
                grant_memory_observe_authority(**_args(fixture, recall_selection))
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


def _patch_runtime(fixture: _Fixture):
    return patch.object(
        authority_commands, "load_plugin_runtime_providers", return_value=fixture.runtime
    )


def _args(
    fixture: _Fixture,
    selection: MemoryObserveParticipantSelection | MemoryRecallParticipantSelection,
) -> dict[str, object]:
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
