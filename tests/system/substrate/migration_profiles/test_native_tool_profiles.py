from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.agents.challenges.records import (
    CHALLENGE_COLUMNS,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from tests.system.substrate.migration_profiles.fixtures import (
    _DatabaseMigrationFixtures,
)


class DatabaseMigrationTests(_DatabaseMigrationFixtures, unittest.TestCase):
    def test_migration_0034_preserves_rows_and_admits_only_native_tool_profiles(
        self,
    ) -> None:
        generic_contextual_profile = "agent.run.sequential.contextual_trusted_host.v1"
        conversation_profile = "agent.run.sequential.conversation_trusted_host.v1"
        tools_profile = "agent.run.sequential.conversation_tools_trusted_host.v2"
        contextual_tools_profile = (
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v2"
        )
        legacy_contextual_schema = "agent.run.contextual.request.v1"
        conversation_schema = "agent.run.request.sequential_conversation.v1"
        contextual_schema = "agent.run.request.sequential_conversation_contextual.v1"

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "conversation-native-tool-profile-upgrade.sqlite3"
            migrations = load_migrations()
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations[:22]), 22)
                self._insert_pre_0023_conversation_turns(connection)
                self.assertEqual(run_migrations(connection, migrations[:31]), 9)

                legacy_challenge_id = self._insert_sequential_challenge_fixture(
                    connection,
                    identity_base=1990,
                    execution_profile=generic_contextual_profile,
                    request_schema_id=legacy_contextual_schema,
                )
                connection.execute(
                    "UPDATE agent_run_sequential_supervised_challenges "
                    "SET state = 'expired', state_changed_at = expires_at, "
                    "invalidation_code = 'expired' WHERE challenge_id = ?",
                    (legacy_challenge_id,),
                )
                challenge_columns_sql = ", ".join(CHALLENGE_COLUMNS)
                preserved_legacy_challenge = tuple(
                    connection.execute(
                        f"SELECT {challenge_columns_sql} "
                        "FROM agent_run_sequential_supervised_challenges "
                        "WHERE challenge_id = ?",
                        (legacy_challenge_id,),
                    ).fetchone()
                )

                self.assertEqual(run_migrations(connection, migrations[:33]), 2)

                challenge_id = self._insert_sequential_challenge_fixture(
                    connection,
                    identity_base=2000,
                    execution_profile=conversation_profile,
                    request_schema_id=conversation_schema,
                )
                delegation_id = self._migration_fixture_id(2100)
                self._insert_sequential_delegation_fixture(
                    connection,
                    identity_base=2100,
                    execution_profile=conversation_profile,
                )
                operation_delegation_id = self._migration_fixture_id(2110)
                self._insert_sequential_delegation_fixture(
                    connection,
                    identity_base=2110,
                    execution_profile=conversation_profile,
                    physical_resource_digit="7",
                )
                self._insert_sequential_approval_fixture(
                    connection,
                    identity_base=2100,
                )
                self._insert_sequential_operation_fixture(
                    connection,
                    identity_base=2110,
                    physical_resource_digit="7",
                )
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=2200,
                    command_origin="local.http",
                    execution_profile=conversation_profile,
                    web_presenter_session_id=self._migration_fixture_id(2209),
                )

                preserved_challenge = tuple(
                    connection.execute(
                        f"SELECT {challenge_columns_sql} "
                        "FROM agent_run_sequential_supervised_challenges "
                        "WHERE challenge_id = ?",
                        (challenge_id,),
                    ).fetchone()
                )
                preserved_delegations = tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT * FROM agent_run_sequential_delegations "
                        "WHERE delegation_id IN (?, ?) ORDER BY delegation_id",
                        (delegation_id, operation_delegation_id),
                    )
                )
                preserved_prefixes = tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT * FROM agent_run_sequential_move_prefixes "
                        "WHERE delegation_id IN (?, ?) ORDER BY delegation_id",
                        (delegation_id, operation_delegation_id),
                    )
                )
                preserved_operations = tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT * FROM agent_run_sequential_computer_operations"
                    )
                )
                preserved_approvals = tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT * FROM agent_run_sequential_computer_operation_approvals"
                    )
                )
                preserved_reservations = tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT * FROM computer_execution_physical_resource_reservations"
                    )
                )
                preserved_turns = tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT * FROM conversation_agent_turns ORDER BY accepted_event_sequence"
                    )
                )
                preserved_attachments = tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT * FROM conversation_agent_turn_attachments "
                        "ORDER BY turn_id, position"
                    )
                )

                self.assertEqual(run_migrations(connection, migrations[:34]), 1)

                self.assertEqual(
                    tuple(
                        connection.execute(
                            f"SELECT {challenge_columns_sql} "
                            "FROM agent_run_sequential_supervised_challenges "
                            "WHERE challenge_id = ?",
                            (legacy_challenge_id,),
                        ).fetchone()
                    ),
                    preserved_legacy_challenge,
                )

                self.assertEqual(
                    tuple(
                        connection.execute(
                            f"SELECT {challenge_columns_sql} "
                            "FROM agent_run_sequential_supervised_challenges "
                            "WHERE challenge_id = ?",
                            (challenge_id,),
                        ).fetchone()
                    ),
                    preserved_challenge,
                )
                self.assertEqual(
                    tuple(
                        tuple(row)
                        for row in connection.execute(
                            "SELECT * FROM agent_run_sequential_delegations "
                            "WHERE delegation_id IN (?, ?) ORDER BY delegation_id",
                            (delegation_id, operation_delegation_id),
                        )
                    ),
                    preserved_delegations,
                )
                self.assertEqual(
                    tuple(
                        tuple(row)
                        for row in connection.execute(
                            "SELECT * FROM agent_run_sequential_move_prefixes "
                            "WHERE delegation_id IN (?, ?) ORDER BY delegation_id",
                            (delegation_id, operation_delegation_id),
                        )
                    ),
                    preserved_prefixes,
                )
                self.assertEqual(
                    tuple(
                        tuple(row)
                        for row in connection.execute(
                            "SELECT * FROM agent_run_sequential_computer_operations"
                        )
                    ),
                    preserved_operations,
                )
                self.assertEqual(
                    tuple(
                        tuple(row)
                        for row in connection.execute(
                            "SELECT * FROM agent_run_sequential_computer_operation_approvals"
                        )
                    ),
                    preserved_approvals,
                )
                self.assertEqual(
                    tuple(
                        tuple(row)
                        for row in connection.execute(
                            "SELECT * FROM computer_execution_physical_resource_reservations"
                        )
                    ),
                    preserved_reservations,
                )
                self.assertEqual(
                    tuple(
                        tuple(row)
                        for row in connection.execute(
                            "SELECT * FROM conversation_agent_turns "
                            "ORDER BY accepted_event_sequence"
                        )
                    ),
                    preserved_turns,
                )
                self.assertEqual(
                    tuple(
                        tuple(row)
                        for row in connection.execute(
                            "SELECT * FROM conversation_agent_turn_attachments "
                            "ORDER BY turn_id, position"
                        )
                    ),
                    preserved_attachments,
                )

                for identity_base, execution_profile, request_schema_id in (
                    (2300, tools_profile, conversation_schema),
                    (2310, contextual_tools_profile, contextual_schema),
                ):
                    with self.subTest(admitted_challenge_profile=execution_profile):
                        inserted_id = self._insert_sequential_challenge_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                            request_schema_id=request_schema_id,
                        )
                        self.assertEqual(
                            tuple(
                                connection.execute(
                                    "SELECT execution_profile, request_schema_id "
                                    "FROM agent_run_sequential_supervised_challenges "
                                    "WHERE challenge_id = ?",
                                    (inserted_id,),
                                ).fetchone()
                            ),
                            (execution_profile, request_schema_id),
                        )

                for identity_base, execution_profile, request_schema_id in (
                    (2320, tools_profile, contextual_schema),
                    (2330, contextual_tools_profile, conversation_schema),
                    (2340, tools_profile, "agent.run.request.v1"),
                    (
                        2350,
                        "agent.run.sequential.conversation_tools_trusted_host.v3",
                        conversation_schema,
                    ),
                    (2360, generic_contextual_profile, legacy_contextual_schema),
                ):
                    with (
                        self.subTest(rejected_challenge_profile=execution_profile),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        self._insert_sequential_challenge_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                            request_schema_id=request_schema_id,
                        )

                for identity_base, execution_profile in (
                    (2400, tools_profile),
                    (2410, contextual_tools_profile),
                ):
                    with self.subTest(admitted_delegation_profile=execution_profile):
                        self._insert_sequential_delegation_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                        )
                with self.assertRaises(sqlite3.IntegrityError):
                    self._insert_sequential_delegation_fixture(
                        connection,
                        identity_base=2420,
                        execution_profile="agent.run.sequential.conversation_tools_trusted_host.v3",
                    )

                for identity_base, command_origin, execution_profile, presenter_id in (
                    (2500, "local.http", tools_profile, self._migration_fixture_id(2509)),
                    (
                        2510,
                        "local.http",
                        contextual_tools_profile,
                        self._migration_fixture_id(2519),
                    ),
                    (2520, "local.cli", tools_profile, None),
                ):
                    with self.subTest(admitted_turn_profile=execution_profile):
                        self._insert_conversation_turn_fixture(
                            connection,
                            identity_base=identity_base,
                            command_origin=command_origin,
                            execution_profile=execution_profile,
                            web_presenter_session_id=presenter_id,
                        )

                for identity_base, command_origin, execution_profile, presenter_id in (
                    (2530, "local.http", tools_profile, None),
                    (
                        2540,
                        "local.cli",
                        contextual_tools_profile,
                        self._migration_fixture_id(2549),
                    ),
                    (
                        2550,
                        "local.http",
                        "agent.run.single_move.model_only.v1",
                        self._migration_fixture_id(2559),
                    ),
                ):
                    with (
                        self.subTest(rejected_turn_profile=execution_profile),
                        self.assertRaisesRegex(
                            sqlite3.IntegrityError,
                            "Web presenter binding does not match",
                        ),
                    ):
                        self._insert_conversation_turn_fixture(
                            connection,
                            identity_base=identity_base,
                            command_origin=command_origin,
                            execution_profile=execution_profile,
                            web_presenter_session_id=presenter_id,
                        )

                self.assertEqual(
                    connection.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE name LIKE 'migration_0034_%' OR name LIKE '%_v34'"
                    ).fetchall(),
                    [],
                )
                expected_indexes = {
                    "agent_run_sequential_challenges_active_scope_resource_uq",
                    "agent_run_sequential_challenges_state_expiry_idx",
                    "agent_run_sequential_delegations_state_idx",
                    "conversation_agent_turn_attachments_version_idx",
                    "conversation_agent_turns_conversation_sequence_idx",
                    "conversation_agent_turns_one_active_per_conversation",
                    "conversation_agent_turns_queue_idx",
                }
                expected_triggers = {
                    "agent_run_sequential_challenges_consumed_coherence",
                    "agent_run_sequential_challenges_cross_profile_insert",
                    "agent_run_sequential_challenges_legacy_schema_insert",
                    "agent_run_sequential_challenges_transition_discipline",
                    "agent_run_sequential_challenges_v2_display_insert",
                    "agent_run_sequential_computer_approvals_insert_coherence",
                    "agent_run_sequential_computer_operations_insert_coherence",
                    "agent_run_sequential_delegations_delete_forbidden",
                    "agent_run_sequential_delegations_insert_coherence",
                    "agent_run_sequential_delegations_revision_discipline",
                    "agent_run_sequential_delegations_scope_immutable",
                    "agent_run_sequential_move_prefix_initialize",
                    "computer_execution_run_delegated_reservation_acquire",
                    "computer_supervised_challenges_cross_profile_insert",
                    "conversation_agent_turns_authority_provider_immutable",
                    "conversation_agent_turns_authority_provider_required_insert",
                    "conversation_agent_turns_execution_profile_immutable",
                    "conversation_agent_turns_web_presenter_cross_product_insert",
                    "conversation_agent_turns_web_presenter_immutable",
                }
                actual_indexes = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'index'"
                    )
                }
                actual_triggers = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'trigger'"
                    )
                }
                self.assertLessEqual(expected_indexes, actual_indexes)
                self.assertLessEqual(expected_triggers, actual_triggers)
                self.assertEqual(run_migrations(connection, migrations[:34]), 0)
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_migration_0035_preserves_v2_rows_and_admits_only_v3_profile_pairs(
        self,
    ) -> None:
        tools_v2 = "agent.run.sequential.conversation_tools_trusted_host.v2"
        contextual_tools_v2 = "agent.run.sequential.conversation_contextual_tools_trusted_host.v2"
        tools_v3 = "agent.run.sequential.conversation_tools_trusted_host.v3"
        contextual_tools_v3 = "agent.run.sequential.conversation_contextual_tools_trusted_host.v3"
        conversation_schema = "agent.run.request.sequential_conversation.v1"
        contextual_schema = "agent.run.request.sequential_conversation_contextual.v1"

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "conversation-native-tool-profile-v3.sqlite3"
            migrations = load_migrations()
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations[:34]), 34)

                preserved_challenge_id = self._insert_sequential_challenge_fixture(
                    connection,
                    identity_base=3000,
                    execution_profile=tools_v2,
                    request_schema_id=conversation_schema,
                )
                self._insert_sequential_delegation_fixture(
                    connection,
                    identity_base=3100,
                    execution_profile=contextual_tools_v2,
                )
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=3200,
                    command_origin="local.http",
                    execution_profile=tools_v2,
                    web_presenter_session_id=self._migration_fixture_id(3209),
                )
                preserved_rows = (
                    tuple(
                        connection.execute(
                            "SELECT execution_profile, request_schema_id "
                            "FROM agent_run_sequential_supervised_challenges "
                            "WHERE challenge_id = ?",
                            (preserved_challenge_id,),
                        ).fetchone()
                    ),
                    tuple(
                        connection.execute(
                            "SELECT delegation_id, delegation_scope_json "
                            "FROM agent_run_sequential_delegations "
                            "WHERE delegation_id = ?",
                            (self._migration_fixture_id(3100),),
                        ).fetchone()
                    ),
                    tuple(
                        connection.execute(
                            "SELECT turn_id, execution_profile "
                            "FROM conversation_agent_turns WHERE turn_id = ?",
                            (self._migration_fixture_id(3202),),
                        ).fetchone()
                    ),
                )

                self.assertEqual(run_migrations(connection, migrations[:35]), 1)
                self.assertEqual(
                    (
                        tuple(
                            connection.execute(
                                "SELECT execution_profile, request_schema_id "
                                "FROM agent_run_sequential_supervised_challenges "
                                "WHERE challenge_id = ?",
                                (preserved_challenge_id,),
                            ).fetchone()
                        ),
                        tuple(
                            connection.execute(
                                "SELECT delegation_id, delegation_scope_json "
                                "FROM agent_run_sequential_delegations "
                                "WHERE delegation_id = ?",
                                (self._migration_fixture_id(3100),),
                            ).fetchone()
                        ),
                        tuple(
                            connection.execute(
                                "SELECT turn_id, execution_profile "
                                "FROM conversation_agent_turns WHERE turn_id = ?",
                                (self._migration_fixture_id(3202),),
                            ).fetchone()
                        ),
                    ),
                    preserved_rows,
                )

                for identity_base, execution_profile, request_schema_id in (
                    (3300, tools_v3, conversation_schema),
                    (3310, contextual_tools_v3, contextual_schema),
                ):
                    with self.subTest(admitted_challenge_profile=execution_profile):
                        self._insert_sequential_challenge_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                            request_schema_id=request_schema_id,
                        )

                for identity_base, execution_profile in (
                    (3400, tools_v3),
                    (3410, contextual_tools_v3),
                ):
                    with self.subTest(admitted_delegation_profile=execution_profile):
                        self._insert_sequential_delegation_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                        )

                for identity_base, command_origin, execution_profile, presenter_id in (
                    (3500, "local.http", tools_v3, self._migration_fixture_id(3509)),
                    (3510, "local.cli", contextual_tools_v3, None),
                ):
                    with self.subTest(admitted_turn_profile=execution_profile):
                        self._insert_conversation_turn_fixture(
                            connection,
                            identity_base=identity_base,
                            command_origin=command_origin,
                            execution_profile=execution_profile,
                            web_presenter_session_id=presenter_id,
                        )

                for identity_base, execution_profile, request_schema_id in (
                    (3600, tools_v3, contextual_schema),
                    (3610, contextual_tools_v3, conversation_schema),
                    (
                        3620,
                        "agent.run.sequential.conversation_tools_trusted_host.v4",
                        conversation_schema,
                    ),
                ):
                    with (
                        self.subTest(rejected_challenge_profile=execution_profile),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        self._insert_sequential_challenge_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                            request_schema_id=request_schema_id,
                        )

                with self.assertRaises(sqlite3.IntegrityError):
                    self._insert_sequential_delegation_fixture(
                        connection,
                        identity_base=3700,
                        execution_profile=(
                            "agent.run.sequential.conversation_tools_trusted_host.v4"
                        ),
                    )

                self.assertEqual(
                    connection.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE name LIKE 'migration_0035_%' OR name LIKE '%_v35'"
                    ).fetchall(),
                    [],
                )
                self.assertEqual(run_migrations(connection, migrations), len(migrations) - 35)
                self.assertIsNotNone(
                    connection.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type = 'table' AND name = 'plugin_domain_record_current'"
                    ).fetchone()
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
