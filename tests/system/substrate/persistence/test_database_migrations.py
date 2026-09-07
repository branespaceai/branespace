from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.agent_run_challenges.records import (
    CHALLENGE_COLUMNS,
)
from branespace.data_layer.sqlite.database.manager import (
    MIGRATION_TABLE,
    Migration,
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)


class DatabaseMigrationTests(unittest.TestCase):
    def test_migration_0008_home_upgrades_to_current_with_representative_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "upgrade.sqlite3"
            migrations = load_migrations()
            self.assertEqual(
                tuple(migration.version for migration in migrations),
                tuple(f"{version:04d}" for version in range(1, 52)),
            )

            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations[:7]), 7)
                self._insert_representative_0007_data(connection)
                self.assertEqual(run_migrations(connection, migrations[:8]), 1)
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT peer_target_type, peer_target_id FROM relation_adjacency "
                            "WHERE anchor_target_type = 'brane' "
                            "AND anchor_target_id = 'brane-floor'"
                        ).fetchone()
                    ),
                    ("job", "job-floor"),
                )

            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations), 43)
                self.assertEqual(
                    tuple(migration.version for migration in applied_migrations(connection)),
                    tuple(f"{version:04d}" for version in range(1, 52)),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT event_type, payload_json FROM events WHERE id = 'event-floor'"
                        ).fetchone()
                    ),
                    ("release.upgrade.floor", '{"preserved":true}'),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT brane_type, source_event_id FROM branes "
                            "WHERE id = 'brane-floor'"
                        ).fetchone()
                    ),
                    ("release.fixture", "event-floor"),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT state, payload_json FROM jobs WHERE id = 'job-floor'"
                        ).fetchone()
                    ),
                    ("running", '{"preserved":true}'),
                )
                self.assertEqual(
                    connection.execute("SELECT state FROM runs WHERE id = 'run-floor'").fetchone()[
                        0
                    ],
                    "running",
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT move_type, state FROM moves WHERE id = 'move-floor'"
                        ).fetchone()
                    ),
                    ("release.fixture", "completed"),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT profile_namespace, state FROM command_idempotency "
                            "WHERE idempotency_key = 'upgrade-floor-key'"
                        ).fetchone()
                    ),
                    ("", "in_progress"),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT peer_target_type, peer_target_id FROM relation_adjacency "
                            "WHERE anchor_target_type = 'brane' "
                            "AND anchor_target_id = 'brane-floor'"
                        ).fetchone()
                    ),
                    ("job", "job-floor"),
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

                with self.assertRaisesRegex(MigrationError, "unexpected migration 0009"):
                    run_migrations(connection, migrations[:8])

    def test_migration_0023_backfills_and_seals_turn_execution_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "conversation-profile-upgrade.sqlite3"
            migrations = load_migrations()
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations[:22]), 22)
                self._insert_pre_0023_conversation_turns(connection)

                self.assertEqual(run_migrations(connection, migrations[:23]), 1)
                rows = connection.execute(
                    "SELECT turn_id, execution_profile "
                    "FROM conversation_agent_turns ORDER BY accepted_event_sequence"
                ).fetchall()
                self.assertEqual(
                    [(row["turn_id"], row["execution_profile"]) for row in rows],
                    [
                        (
                            "00000000-0000-0000-0000-000000000011",
                            "agent.run.single_move.model_only.v1",
                        ),
                        (
                            "00000000-0000-0000-0000-000000000012",
                            "agent.run.single_move.contextual.v1",
                        ),
                    ],
                )
                with self.assertRaisesRegex(
                    sqlite3.IntegrityError,
                    "execution profile is immutable",
                ):
                    connection.execute(
                        "UPDATE conversation_agent_turns SET execution_profile = ? "
                        "WHERE turn_id = ?",
                        (
                            "agent.run.single_move.conversation_history.model_only.v1",
                            "00000000-0000-0000-0000-000000000011",
                        ),
                    )

    def test_migration_0030_preserves_delegations_and_accepts_contextual_profile(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "contextual-delegation-upgrade.sqlite3"
            migrations = load_migrations()
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations[:29]), 29)
                self._insert_sequential_delegation_fixture(
                    connection,
                    identity_base=200,
                    execution_profile="agent.run.sequential.trusted_host.v1",
                )
                preserved = tuple(
                    connection.execute("SELECT * FROM agent_run_sequential_delegations").fetchone()
                )
                preserved_prefix = tuple(
                    connection.execute(
                        "SELECT * FROM agent_run_sequential_move_prefixes"
                    ).fetchone()
                )

                self.assertEqual(run_migrations(connection, migrations[:30]), 1)

                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT * FROM agent_run_sequential_delegations "
                            "WHERE delegation_id = ?",
                            (self._migration_fixture_id(200),),
                        ).fetchone()
                    ),
                    preserved,
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT * FROM agent_run_sequential_move_prefixes "
                            "WHERE delegation_id = ?",
                            (self._migration_fixture_id(200),),
                        ).fetchone()
                    ),
                    preserved_prefix,
                )
                self._insert_sequential_delegation_fixture(
                    connection,
                    identity_base=300,
                    execution_profile=("agent.run.sequential.contextual_trusted_host.v1"),
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT json_extract(delegation_scope_json, '$.execution_profile') "
                        "FROM agent_run_sequential_delegations "
                        "WHERE delegation_id = ?",
                        (self._migration_fixture_id(300),),
                    ).fetchone()[0],
                    "agent.run.sequential.contextual_trusted_host.v1",
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
                with self.assertRaisesRegex(sqlite3.IntegrityError, "durable"):
                    connection.execute(
                        "DELETE FROM agent_run_sequential_delegations WHERE delegation_id = ?",
                        (self._migration_fixture_id(300),),
                    )

    def test_migration_0031_preserves_and_seals_web_presenter_bindings(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "conversation-web-presenter-upgrade.sqlite3"
            migrations = load_migrations()
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations[:22]), 22)
                self._insert_pre_0023_conversation_turns(connection)
                self.assertEqual(run_migrations(connection, migrations[:30]), 8)

                legacy_turn_ids = tuple(
                    row["turn_id"]
                    for row in connection.execute(
                        "SELECT turn_id FROM conversation_agent_turns "
                        "ORDER BY accepted_event_sequence"
                    )
                )
                self.assertEqual(run_migrations(connection, migrations[:31]), 1)
                self.assertEqual(
                    tuple(
                        (row["turn_id"], row["web_presenter_session_id"])
                        for row in connection.execute(
                            "SELECT turn_id, web_presenter_session_id "
                            "FROM conversation_agent_turns "
                            "ORDER BY accepted_event_sequence"
                        )
                    ),
                    tuple((turn_id, None) for turn_id in legacy_turn_ids),
                )

                presenter_id = self._migration_fixture_id(499)
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=400,
                    command_origin="local.http",
                    execution_profile="agent.run.sequential.trusted_host.v1",
                    web_presenter_session_id=presenter_id,
                )
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=410,
                    command_origin="local.http",
                    execution_profile="agent.run.single_move.model_only.v1",
                    web_presenter_session_id=None,
                )
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=420,
                    command_origin="local.cli",
                    execution_profile="agent.run.sequential.trusted_host.v1",
                    web_presenter_session_id=None,
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT web_presenter_session_id FROM conversation_agent_turns "
                        "WHERE turn_id = ?",
                        (self._migration_fixture_id(402),),
                    ).fetchone()[0],
                    presenter_id,
                )

                rejected_cross_products = (
                    (
                        430,
                        "local.http",
                        "agent.run.sequential.trusted_host.v1",
                        None,
                    ),
                    (
                        440,
                        "local.http",
                        "agent.run.sequential.contextual_trusted_host.v1",
                        None,
                    ),
                    (
                        450,
                        "local.http",
                        "agent.run.single_move.model_only.v1",
                        self._migration_fixture_id(459),
                    ),
                    (
                        460,
                        "local.cli",
                        "agent.run.sequential.trusted_host.v1",
                        self._migration_fixture_id(469),
                    ),
                )
                for (
                    identity_base,
                    command_origin,
                    execution_profile,
                    rejected_presenter_id,
                ) in rejected_cross_products:
                    with (
                        self.subTest(
                            command_origin=command_origin,
                            execution_profile=execution_profile,
                            has_presenter=rejected_presenter_id is not None,
                        ),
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
                            web_presenter_session_id=rejected_presenter_id,
                        )

                with self.assertRaisesRegex(sqlite3.IntegrityError, "CHECK constraint failed"):
                    self._insert_conversation_turn_fixture(
                        connection,
                        identity_base=470,
                        command_origin="local.http",
                        execution_profile="agent.run.sequential.trusted_host.v1",
                        web_presenter_session_id=("00000000-0000-4000-8000-000000000ABC"),
                    )
                with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                    connection.execute(
                        "UPDATE conversation_agent_turns SET web_presenter_session_id = ? "
                        "WHERE turn_id = ?",
                        (self._migration_fixture_id(498), self._migration_fixture_id(402)),
                    )
                with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                    connection.execute(
                        "UPDATE conversation_agent_turns SET web_presenter_session_id = ? "
                        "WHERE turn_id = ?",
                        (presenter_id, legacy_turn_ids[0]),
                    )

                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_migration_0032_preserves_generic_rows_and_admits_conversation_profiles(
        self,
    ) -> None:
        generic_profile = "agent.run.sequential.trusted_host.v1"
        generic_contextual_profile = "agent.run.sequential.contextual_trusted_host.v1"
        conversation_profile = "agent.run.sequential.conversation_trusted_host.v1"
        conversation_contextual_profile = (
            "agent.run.sequential.conversation_contextual_trusted_host.v1"
        )
        generic_schema = "agent.run.request.v1"
        legacy_contextual_schema = "agent.run.contextual.request.v1"
        contextual_schema = "agent.run.request.sequential_contextual.v1"
        conversation_schema = "agent.run.request.sequential_conversation.v1"
        conversation_contextual_schema = "agent.run.request.sequential_conversation_contextual.v1"

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "conversation-sequential-contract-upgrade.sqlite3"
            migrations = load_migrations()
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations[:22]), 22)
                self._insert_pre_0023_conversation_turns(connection)
                self.assertEqual(run_migrations(connection, migrations[:31]), 9)

                generic_challenge_ids = (
                    self._insert_sequential_challenge_fixture(
                        connection,
                        identity_base=1000,
                        execution_profile=generic_profile,
                        request_schema_id=generic_schema,
                    ),
                    self._insert_sequential_challenge_fixture(
                        connection,
                        identity_base=1010,
                        execution_profile=generic_contextual_profile,
                        request_schema_id=legacy_contextual_schema,
                    ),
                )
                generic_delegation_ids = (
                    self._migration_fixture_id(1100),
                    self._migration_fixture_id(1110),
                )
                self._insert_sequential_delegation_fixture(
                    connection,
                    identity_base=1100,
                    execution_profile=generic_profile,
                )
                self._insert_sequential_delegation_fixture(
                    connection,
                    identity_base=1110,
                    execution_profile=generic_contextual_profile,
                )
                presenter_id = self._migration_fixture_id(1209)
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=1200,
                    command_origin="local.http",
                    execution_profile=generic_profile,
                    web_presenter_session_id=presenter_id,
                )
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=1210,
                    command_origin="local.http",
                    execution_profile="agent.run.single_move.model_only.v1",
                    web_presenter_session_id=None,
                )

                challenge_columns_sql = ", ".join(CHALLENGE_COLUMNS)
                preserved_challenges = {
                    challenge_id: tuple(
                        connection.execute(
                            f"SELECT {challenge_columns_sql} "
                            "FROM agent_run_sequential_supervised_challenges "
                            "WHERE challenge_id = ?",
                            (challenge_id,),
                        ).fetchone()
                    )
                    for challenge_id in generic_challenge_ids
                }
                preserved_delegations = {
                    delegation_id: tuple(
                        connection.execute(
                            "SELECT * FROM agent_run_sequential_delegations "
                            "WHERE delegation_id = ?",
                            (delegation_id,),
                        ).fetchone()
                    )
                    for delegation_id in generic_delegation_ids
                }
                preserved_prefixes = {
                    delegation_id: tuple(
                        connection.execute(
                            "SELECT * FROM agent_run_sequential_move_prefixes "
                            "WHERE delegation_id = ?",
                            (delegation_id,),
                        ).fetchone()
                    )
                    for delegation_id in generic_delegation_ids
                }
                preserved_turns = {
                    turn_id: tuple(
                        connection.execute(
                            "SELECT * FROM conversation_agent_turns WHERE turn_id = ?",
                            (turn_id,),
                        ).fetchone()
                    )
                    for turn_id in (
                        self._migration_fixture_id(1202),
                        self._migration_fixture_id(1212),
                    )
                }
                preserved_attachments = tuple(
                    tuple(row)
                    for row in connection.execute(
                        "SELECT * FROM conversation_agent_turn_attachments "
                        "ORDER BY turn_id, position"
                    )
                )

                self.assertEqual(run_migrations(connection, migrations[:32]), 1)

                for challenge_id, expected in preserved_challenges.items():
                    with self.subTest(preserved_challenge_id=challenge_id):
                        self.assertEqual(
                            tuple(
                                connection.execute(
                                    f"SELECT {challenge_columns_sql} "
                                    "FROM agent_run_sequential_supervised_challenges "
                                    "WHERE challenge_id = ?",
                                    (challenge_id,),
                                ).fetchone()
                            ),
                            expected,
                        )
                for delegation_id, expected in preserved_delegations.items():
                    with self.subTest(preserved_delegation_id=delegation_id):
                        self.assertEqual(
                            tuple(
                                connection.execute(
                                    "SELECT * FROM agent_run_sequential_delegations "
                                    "WHERE delegation_id = ?",
                                    (delegation_id,),
                                ).fetchone()
                            ),
                            expected,
                        )
                        self.assertEqual(
                            tuple(
                                connection.execute(
                                    "SELECT * FROM agent_run_sequential_move_prefixes "
                                    "WHERE delegation_id = ?",
                                    (delegation_id,),
                                ).fetchone()
                            ),
                            preserved_prefixes[delegation_id],
                        )
                for turn_id, expected in preserved_turns.items():
                    with self.subTest(preserved_turn_id=turn_id):
                        self.assertEqual(
                            tuple(
                                connection.execute(
                                    "SELECT * FROM conversation_agent_turns WHERE turn_id = ?",
                                    (turn_id,),
                                ).fetchone()
                            ),
                            expected,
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

                admitted_challenge_pairs = (
                    (1300, generic_profile, generic_schema),
                    (1310, generic_contextual_profile, contextual_schema),
                    (1320, conversation_profile, conversation_schema),
                    (
                        1330,
                        conversation_contextual_profile,
                        conversation_contextual_schema,
                    ),
                )
                for identity_base, execution_profile, request_schema_id in admitted_challenge_pairs:
                    with self.subTest(
                        admitted_profile=execution_profile,
                        request_schema_id=request_schema_id,
                    ):
                        challenge_id = self._insert_sequential_challenge_fixture(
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
                                    (challenge_id,),
                                ).fetchone()
                            ),
                            (execution_profile, request_schema_id),
                        )

                rejected_challenge_pairs = (
                    (1400, generic_contextual_profile, legacy_contextual_schema),
                    (1410, generic_profile, contextual_schema),
                    (1420, generic_contextual_profile, generic_schema),
                    (1430, conversation_profile, conversation_contextual_schema),
                    (1440, conversation_contextual_profile, conversation_schema),
                    (1450, conversation_profile, generic_schema),
                    (1460, conversation_contextual_profile, contextual_schema),
                )
                for identity_base, execution_profile, request_schema_id in rejected_challenge_pairs:
                    with (
                        self.subTest(
                            rejected_profile=execution_profile,
                            request_schema_id=request_schema_id,
                        ),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        self._insert_sequential_challenge_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                            request_schema_id=request_schema_id,
                        )

                for identity_base, execution_profile in (
                    (1500, conversation_profile),
                    (1510, conversation_contextual_profile),
                ):
                    with self.subTest(delegation_profile=execution_profile):
                        self._insert_sequential_delegation_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                        )
                        self.assertEqual(
                            connection.execute(
                                "SELECT json_extract("
                                "delegation_scope_json, '$.execution_profile') "
                                "FROM agent_run_sequential_delegations "
                                "WHERE delegation_id = ?",
                                (self._migration_fixture_id(identity_base),),
                            ).fetchone()[0],
                            execution_profile,
                        )

                new_presenter_id = self._migration_fixture_id(1609)
                for identity_base, execution_profile in (
                    (1600, conversation_profile),
                    (1610, conversation_contextual_profile),
                ):
                    with self.subTest(presenter_profile=execution_profile):
                        self._insert_conversation_turn_fixture(
                            connection,
                            identity_base=identity_base,
                            command_origin="local.http",
                            execution_profile=execution_profile,
                            web_presenter_session_id=new_presenter_id,
                        )
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=1620,
                    command_origin="local.cli",
                    execution_profile=conversation_profile,
                    web_presenter_session_id=None,
                )
                self._insert_conversation_turn_fixture(
                    connection,
                    identity_base=1630,
                    command_origin="local.http",
                    execution_profile="agent.run.single_move.contextual.v1",
                    web_presenter_session_id=None,
                )

                rejected_presenter_cross_products = (
                    (1640, "local.http", conversation_profile, None),
                    (
                        1650,
                        "local.http",
                        conversation_contextual_profile,
                        None,
                    ),
                    (
                        1660,
                        "local.cli",
                        conversation_profile,
                        self._migration_fixture_id(1669),
                    ),
                    (
                        1670,
                        "local.http",
                        "agent.run.single_move.model_only.v1",
                        self._migration_fixture_id(1679),
                    ),
                )
                for (
                    identity_base,
                    command_origin,
                    execution_profile,
                    rejected_presenter_id,
                ) in rejected_presenter_cross_products:
                    with (
                        self.subTest(
                            presenter_command_origin=command_origin,
                            presenter_execution_profile=execution_profile,
                            has_presenter=rejected_presenter_id is not None,
                        ),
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
                            web_presenter_session_id=rejected_presenter_id,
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

                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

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

    @staticmethod
    def _migration_fixture_id(value: int) -> str:
        return f"00000000-0000-0000-0000-{value:012d}"

    @classmethod
    def _insert_sequential_challenge_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
        execution_profile: str,
        request_schema_id: str,
    ) -> str:
        challenge_id = cls._migration_fixture_id(identity_base)
        plan_digest = f"{identity_base + 1:064x}"
        values = {
            "schema_id": "agent.run.supervised_challenge.sequential_trusted_host.v1",
            "schema_version": 1,
            "challenge_id": challenge_id,
            "invocation_id": cls._migration_fixture_id(identity_base + 1),
            "execution_profile": execution_profile,
            "state": "prepared",
            "actor_id": "local.node.operator",
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.cli",
            "authority_scope": f"app_home:/tmp/brane-{identity_base}",
            "presenter_id": "agent.run.presenter.local_cli_controlling_tty.v1",
            "approval_method": "agent.run.approval.controlling_tty_exact_phrase.v1",
            "warning_id": "agent.run.warning.trusted_host_delegation.v1",
            "presenter_nonce": f"{identity_base:043d}",
            "presenter_session_id": None,
            "host_generation_id": cls._migration_fixture_id(identity_base + 2),
            "agent_provider_id": "agent.fixture",
            "agent_provider_plugin_id": "plugin.agent.fixture",
            "agent_runtime_artifact_revision": "sha256:" + f"{identity_base + 2:064x}",
            "model_provider_id": "model.fixture",
            "model_provider_plugin_id": "plugin.model.fixture",
            "model_id": "fixture-model",
            "model_provider_class": "cloud_api",
            "model_data_egress_class": "external_provider",
            "memory_mode": "disabled",
            "memory_plugin_id": None,
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": cls._migration_fixture_id(identity_base + 3),
            "resource_descriptor_digest": "sha256:" + f"{identity_base + 3:064x}",
            "principal_class": "current_user",
            "agent_binding_digest": "sha256:" + f"{identity_base + 4:064x}",
            "computer_binding_digest": "sha256:" + f"{identity_base + 5:064x}",
            "physical_resource_lock_id": "sha256:" + f"{identity_base + 6:064x}",
            "policy_digest": "sha256:" + f"{identity_base + 7:064x}",
            "limits_digest": "sha256:" + f"{identity_base + 8:064x}",
            "predicate_count": 1,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "concurrency": 1,
            "plan_commitment": "hmac-sha256:" + plan_digest,
            "fingerprint": plan_digest[:16],
            "request_schema_id": request_schema_id,
            "computer_allowance": 1,
            "delegation_lifetime_seconds": 600,
            "issued_at": "2026-08-27T12:00:00Z",
            "expires_at": "2026-08-27T12:05:00Z",
            "state_changed_at": "2026-08-27T12:00:00Z",
            "approved_at": None,
            "consumed_at": None,
            "job_id": None,
            "run_id": None,
            "delegation_id": None,
            "invalidation_code": None,
            "response_construction_json": None,
            "response_construction_display_digest": None,
        }
        connection.execute(
            f"INSERT INTO agent_run_sequential_supervised_challenges "
            f"({', '.join(CHALLENGE_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in CHALLENGE_COLUMNS)})",
            tuple(values[column] for column in CHALLENGE_COLUMNS),
        )
        return challenge_id

    @classmethod
    def _insert_conversation_turn_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
        command_origin: str,
        execution_profile: str,
        web_presenter_session_id: str | None,
    ) -> None:
        event_id = cls._migration_fixture_id(identity_base)
        conversation_id = cls._migration_fixture_id(identity_base + 1)
        turn_id = cls._migration_fixture_id(identity_base + 2)
        submitted_message_id = cls._migration_fixture_id(identity_base + 3)
        timestamp = "2026-08-28T12:00:00.000Z"
        connection.execute(
            "INSERT INTO events "
            "(sequence, id, event_type, actor_id, source, payload_json, created_at) "
            "VALUES (?, ?, 'test.fixture', NULL, 'test', '{}', ?)",
            (identity_base, event_id, timestamp),
        )
        for brane_id, brane_type in (
            (conversation_id, "core.conversation"),
            (turn_id, "core.conversation.turn"),
            (submitted_message_id, "core.message"),
        ):
            connection.execute(
                "INSERT INTO branes (id, brane_type, source_event_id, created_at) "
                "VALUES (?, ?, ?, ?)",
                (brane_id, brane_type, event_id, timestamp),
            )
        connection.execute(
            "INSERT INTO conversation_agent_turns "
            "(turn_id, conversation_id, submitted_message_id, submitted_content_object_id, "
            "preset_id, preset_revision, preset_display_name, agent_provider_id, "
            "agent_provider_plugin_id, model_provider_id, model_provider_plugin_id, model_id, "
            "execution_profile, state, revision, command_origin, accepted_event_id, "
            "accepted_event_sequence, latest_event_id, latest_event_sequence, reason_code, "
            "reason, created_at, updated_at, conversation_authority_agent_provider_id, "
            "conversation_authority_agent_provider_plugin_id, web_presenter_session_id) "
            "VALUES (?, ?, ?, ?, 'preset_11111111111111111111111111111111', "
            "'rev_11111111111111111111111111111111', 'Migration fixture', "
            "'agent.fixture', 'plugin.fixture', 'model.fixture', 'plugin.model', "
            "'fixture-model', ?, 'queued', 1, ?, ?, ?, ?, ?, 'queued', 'Queued', ?, ?, "
            "'agent.fixture', 'plugin.fixture', ?)",
            (
                turn_id,
                conversation_id,
                submitted_message_id,
                f"{identity_base:x}"[-1] * 64,
                execution_profile,
                command_origin,
                event_id,
                identity_base,
                event_id,
                identity_base,
                timestamp,
                timestamp,
                web_presenter_session_id,
            ),
        )

    @classmethod
    def _insert_sequential_approval_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
    ) -> str:
        operation_request_commitment = "hmac-sha256:" + f"{identity_base + 13:064x}"
        approval_plan_value = f"{identity_base + 14:064x}"
        approval_plan_commitment = "hmac-sha256:" + approval_plan_value
        approval_id = cls._migration_fixture_id(identity_base + 10)
        connection.execute(
            """
            INSERT INTO agent_run_sequential_computer_operation_approvals (
                schema_id, schema_version, approval_id, invocation_id, job_id,
                run_id, delegation_id, worker_generation_id, callback_ordinal,
                predicate_ordinal, expected_delegation_revision, operation_id,
                prospective_allowance_ordinal, operation_request_commitment,
                approval_plan_commitment, fingerprint, presenter_session_id,
                presenter_nonce, presenter_id, approval_method, state, issued_at,
                expires_at, state_changed_at, approved_at, consumed_at,
                invalidation_code
            ) VALUES (
                'agent.run.computer_operation_approval.v1', 1, ?, ?, ?, ?, ?, ?,
                1, 1, 1, ?, 1, ?, ?, ?, NULL, ?,
                'agent.run.presenter.local_cli_controlling_tty.v1',
                'agent.run.approval.controlling_tty_exact_phrase.v1',
                'prepared', '2026-08-27T12:00:03Z', '2026-08-27T12:04:03Z',
                '2026-08-27T12:00:03Z', NULL, NULL, NULL
            )
            """,
            (
                approval_id,
                cls._migration_fixture_id(identity_base + 2),
                cls._migration_fixture_id(identity_base + 3),
                cls._migration_fixture_id(identity_base + 4),
                cls._migration_fixture_id(identity_base),
                cls._migration_fixture_id(identity_base + 11),
                cls._migration_fixture_id(identity_base + 12),
                operation_request_commitment,
                approval_plan_commitment,
                approval_plan_value[:16],
                f"{identity_base:043d}",
            ),
        )
        return approval_id

    @classmethod
    def _insert_sequential_operation_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
        physical_resource_digit: str,
    ) -> str:
        delegation_id = cls._migration_fixture_id(identity_base)
        invocation_id = cls._migration_fixture_id(identity_base + 2)
        job_id = cls._migration_fixture_id(identity_base + 3)
        run_id = cls._migration_fixture_id(identity_base + 4)
        operation_id = cls._migration_fixture_id(identity_base + 10)
        move_id = cls._migration_fixture_id(identity_base + 11)
        event_id = cls._migration_fixture_id(identity_base + 12)
        delegation_scope_digest = "sha256:" + f"{identity_base:x}"[-1] * 64
        plan_commitment = "hmac-sha256:" + f"{identity_base + 1:x}"[-1] * 64
        operation_request_commitment = "hmac-sha256:" + f"{identity_base + 13:064x}"
        physical_resource_lock_id = "sha256:" + physical_resource_digit * 64
        recorded_at = "2026-08-27T12:00:04Z"

        connection.execute(
            "INSERT INTO moves "
            "(id, run_id, sequence, move_type, state, payload_json, created_at, updated_at) "
            "VALUES (?, ?, 1, 'agent.run.computer_execution.v1', 'pending', '{}', ?, ?)",
            (move_id, run_id, recorded_at, recorded_at),
        )
        connection.execute(
            "UPDATE moves SET state = 'running', updated_at = ? WHERE id = ?",
            (recorded_at, move_id),
        )
        connection.execute(
            """
            UPDATE agent_run_sequential_delegations
            SET state = 'exhausted', revision = 2, allowance_reserved = 1,
                next_allowance_ordinal = 2, active_operation_id = ?,
                state_changed_at = ?
            WHERE delegation_id = ?
            """,
            (operation_id, recorded_at, delegation_id),
        )
        event_payload = {
            "schema_id": "computer.execute.intent.run_delegated.v1",
            "schema_version": 1,
            "operation_id": operation_id,
            "invocation_id": invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "move_sequence": 1,
            "delegation_id": delegation_id,
            "delegation_scope_digest": delegation_scope_digest,
            "allowance_ordinal": 1,
            "physical_resource_lock_id": physical_resource_lock_id,
            "plan_commitment": plan_commitment,
            "operation_request_commitment": operation_request_commitment,
            "recorded_at": recorded_at,
        }
        connection.execute(
            "INSERT INTO events "
            "(sequence, id, event_type, actor_id, source, payload_json, created_at) "
            "VALUES (?, ?, 'kernel.computer.execution.run_delegated.intent_recorded', "
            "NULL, 'kernel.computer.execution', ?, ?)",
            (
                identity_base + 10000,
                event_id,
                json.dumps(event_payload, separators=(",", ":"), sort_keys=True),
                recorded_at,
            ),
        )
        connection.execute(
            """
            INSERT INTO agent_run_sequential_computer_operations (
                schema_id, schema_version, operation_id, invocation_id, job_id,
                run_id, move_id, move_sequence, delegation_id,
                delegation_scope_digest, allowance_ordinal, physical_resource_lock_id,
                binding_digest, policy_digest, limits_digest, plan_commitment,
                operation_request_commitment, state, intent_event_id,
                terminal_event_id, provider_outcome, created_at, updated_at
            ) VALUES (
                'computer.execute.operation_record.run_delegated.v1', 1, ?, ?, ?, ?, ?,
                1, ?, ?, 1, ?, ?, ?, ?, ?, ?, 'intent_recorded', ?, NULL, NULL, ?, ?
            )
            """,
            (
                operation_id,
                invocation_id,
                job_id,
                run_id,
                move_id,
                delegation_id,
                delegation_scope_digest,
                physical_resource_lock_id,
                "sha256:" + "2" * 64,
                "sha256:" + "5" * 64,
                "sha256:" + "6" * 64,
                plan_commitment,
                operation_request_commitment,
                event_id,
                recorded_at,
                recorded_at,
            ),
        )
        return operation_id

    @classmethod
    def _insert_sequential_delegation_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
        execution_profile: str,
        physical_resource_digit: str = "3",
    ) -> None:
        delegation_id = cls._migration_fixture_id(identity_base)
        challenge_id = cls._migration_fixture_id(identity_base + 1)
        invocation_id = cls._migration_fixture_id(identity_base + 2)
        job_id = cls._migration_fixture_id(identity_base + 3)
        run_id = cls._migration_fixture_id(identity_base + 4)
        delegation_scope_digest = "sha256:" + f"{identity_base:x}"[-1] * 64
        plan_commitment = "hmac-sha256:" + f"{identity_base + 1:x}"[-1] * 64
        timestamp = "2026-08-27T12:00:02Z"
        scope = {
            "schema_id": "computer.execute.run_delegation_scope.v1",
            "schema_version": 1,
            "delegation_id": delegation_id,
            "actor_id": "local.node.operator",
            "command_origin": "local.http",
            "authority_scope": "app_home:/tmp/brane",
            "challenge_id": challenge_id,
            "invocation_id": invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "execution_profile": execution_profile,
            "agent_binding_digest": "sha256:" + "1" * 64,
            "computer_binding_digest": "sha256:" + "2" * 64,
            "physical_resource_lock_id": "sha256:" + physical_resource_digit * 64,
            "principal_digest": "sha256:" + "4" * 64,
            "policy_digest": "sha256:" + "5" * 64,
            "limits_digest": "sha256:" + "6" * 64,
            "predicate_count": 1,
            "plan_commitment": plan_commitment,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "allowance_total": 1,
            "concurrency": 1,
            "issued_at": "2026-08-27T12:00:00Z",
            "approved_at": "2026-08-27T12:00:01Z",
            "consumed_at": timestamp,
            "expires_at": "2026-08-27T12:05:02Z",
        }
        job_payload = {
            "schema_id": "agent.run.sequential.job_metadata.v1",
            "invocation_id": invocation_id,
            "delegation_id": delegation_id,
            "delegation_scope_digest": delegation_scope_digest,
            "plan_commitment": plan_commitment,
        }
        connection.execute(
            "INSERT INTO jobs (id, job_type, state, payload_json) "
            "VALUES (?, 'agent.run.v1', 'running', ?)",
            (job_id, json.dumps(job_payload, separators=(",", ":"), sort_keys=True)),
        )
        connection.execute(
            "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
            (run_id, job_id),
        )
        connection.execute(
            "INSERT INTO agent_run_sequential_delegations "
            "(schema_id, schema_version, delegation_id, challenge_id, invocation_id, "
            "job_id, run_id, delegation_scope_json, delegation_scope_digest, state, "
            "revision, allowance_reserved, next_allowance_ordinal, active_operation_id, "
            "state_changed_at, terminal_at, terminal_reason) "
            "VALUES ('computer.execute.run_delegation.v1', 1, ?, ?, ?, ?, ?, ?, ?, "
            "'active', 1, 0, 1, NULL, ?, NULL, NULL)",
            (
                delegation_id,
                challenge_id,
                invocation_id,
                job_id,
                run_id,
                json.dumps(scope, separators=(",", ":"), sort_keys=True),
                delegation_scope_digest,
                timestamp,
            ),
        )

    @staticmethod
    def _insert_pre_0023_conversation_turns(connection: sqlite3.Connection) -> None:
        created_at = "2026-08-24T12:00:00.000Z"
        conversation_ids = (
            "00000000-0000-0000-0000-000000000001",
            "00000000-0000-0000-0000-000000000002",
        )
        artifact_id = "00000000-0000-0000-0000-000000000021"
        artifact_version_id = "00000000-0000-0000-0000-000000000022"
        event_ids = tuple(f"00000000-0000-0000-0000-{value:012d}" for value in range(101, 104))
        for sequence, event_id in enumerate(event_ids, start=1):
            connection.execute(
                "INSERT INTO events "
                "(sequence, id, event_type, actor_id, source, payload_json, created_at) "
                "VALUES (?, ?, 'test.fixture', NULL, 'test', '{}', ?)",
                (sequence, event_id, created_at),
            )
        for brane_id, brane_type, source_event_id in (
            (conversation_ids[0], "core.conversation", event_ids[0]),
            (conversation_ids[1], "core.conversation", event_ids[0]),
            (
                "00000000-0000-0000-0000-000000000011",
                "core.conversation.turn",
                event_ids[1],
            ),
            (
                "00000000-0000-0000-0000-000000000012",
                "core.conversation.turn",
                event_ids[2],
            ),
            (
                "00000000-0000-0000-0000-000000000031",
                "core.message",
                event_ids[1],
            ),
            (
                "00000000-0000-0000-0000-000000000032",
                "core.message",
                event_ids[2],
            ),
            (artifact_id, "core.artifact", event_ids[2]),
            (artifact_version_id, "core.artifact.version", event_ids[2]),
        ):
            connection.execute(
                "INSERT INTO branes (id, brane_type, source_event_id, created_at) "
                "VALUES (?, ?, ?, ?)",
                (brane_id, brane_type, source_event_id, created_at),
            )

        turn_insert = """
            INSERT INTO conversation_agent_turns (
                turn_id,
                conversation_id,
                submitted_message_id,
                submitted_content_object_id,
                preset_id,
                preset_revision,
                preset_display_name,
                agent_provider_id,
                agent_provider_plugin_id,
                model_provider_id,
                model_provider_plugin_id,
                model_id,
                state,
                revision,
                command_origin,
                accepted_event_id,
                accepted_event_sequence,
                latest_event_id,
                latest_event_sequence,
                reason_code,
                reason,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 1,
                      'local.http', ?, ?, ?, ?, 'queued', 'queued', ?, ?)
        """
        for position in (1, 2):
            suffix = 10 + position
            accepted_event_id = event_ids[position]
            connection.execute(
                turn_insert,
                (
                    f"00000000-0000-0000-0000-{suffix:012d}",
                    conversation_ids[position - 1],
                    f"00000000-0000-0000-0000-{30 + position:012d}",
                    str(position) * 64,
                    "preset_" + str(position) * 32,
                    "rev_" + str(position) * 32,
                    f"Profile {position}",
                    "agent.provider",
                    "agent.plugin",
                    "model.provider",
                    "model.plugin",
                    "model-id",
                    accepted_event_id,
                    position + 1,
                    accepted_event_id,
                    position + 1,
                    created_at,
                    created_at,
                ),
            )

        relation_id = "00000000-0000-0000-0000-000000000041"
        connection.execute(
            "INSERT INTO relations "
            "(id, relation_type, source_event_id, created_at, weight, schema_version) "
            "VALUES (?, 'core.conversation.turn.input_artifact_version', ?, ?, 1.0, 1)",
            (relation_id, event_ids[2], created_at),
        )
        connection.execute(
            "INSERT INTO conversation_agent_turn_attachments "
            "(turn_id, position, relation_id, artifact_id, artifact_version_id, "
            "content_object_id, display_name, media_type, size_bytes, egress_confirmed) "
            "VALUES (?, 1, ?, ?, ?, ?, 'fixture.txt', 'text/plain', 1, 1)",
            (
                "00000000-0000-0000-0000-000000000012",
                relation_id,
                artifact_id,
                artifact_version_id,
                "a" * 64,
            ),
        )

    def test_old_pre_squash_migration_history_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            retired_migration = Migration(
                version="9000",
                name="events",
                sql="SELECT 1;",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [retired_migration])
                with self.assertRaisesRegex(MigrationError, "unexpected migration 9000"):
                    run_migrations(connection, load_migrations())

                migrations = applied_migrations(connection)

            self.assertEqual([migration.version for migration in migrations], ["9000"])

    def test_migration_checksum_mismatch_fails_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )
            changed = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY, value TEXT);",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [first])
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [changed])

    def test_migration_name_mismatch_fails_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )
            renamed = Migration(
                version="9999",
                name="renamed",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [first])
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [renamed])

    def test_migration_versions_must_be_zero_padded_digits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            migration = Migration(
                version="1",
                name="unpadded",
                sql="CREATE TABLE unpadded_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [migration])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_migrations_are_applied_in_version_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="0001",
                name="first",
                sql="CREATE TABLE order_log (value TEXT NOT NULL);",
            )
            second = Migration(
                version="0002",
                name="second",
                sql="INSERT INTO order_log (value) VALUES ('second');",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [second, first])
                versions = [migration.version for migration in applied_migrations(connection)]
                values = [row[0] for row in connection.execute("SELECT value FROM order_log")]

            self.assertEqual(versions, ["0001", "0002"])
            self.assertEqual(values, ["second"])

    def test_migration_versions_sort_numerically_after_four_digits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            before_rollover = Migration(
                version="9999",
                name="before_rollover",
                sql="CREATE TABLE high_version_order_log (value TEXT NOT NULL);",
            )
            after_rollover = Migration(
                version="10000",
                name="after_rollover",
                sql="INSERT INTO high_version_order_log (value) VALUES ('after');",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [after_rollover, before_rollover])
                versions = [migration.version for migration in applied_migrations(connection)]
                values = [
                    row[0] for row in connection.execute("SELECT value FROM high_version_order_log")
                ]

            self.assertEqual(versions, ["9999", "10000"])
            self.assertEqual(values, ["after"])

    def test_duplicate_migration_versions_fail_before_applying_anything(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="0001",
                name="first",
                sql="CREATE TABLE first_table (id INTEGER PRIMARY KEY);",
            )
            duplicate = Migration(
                version="0001",
                name="duplicate",
                sql="CREATE TABLE duplicate_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [first, duplicate])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_failed_migration_rolls_back_schema_and_ledger_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            failing = Migration(
                version="0001",
                name="failing",
                sql="""
                CREATE TABLE should_not_survive (id INTEGER PRIMARY KEY);
                SELECT * FROM missing_table;
                """,
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [failing])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_failed_later_migration_preserves_prefix_and_can_retry_exact_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "retry.sqlite3"
            first = Migration(
                version="0001",
                name="durable_prefix",
                sql=(
                    "CREATE TABLE durable_prefix (value TEXT NOT NULL); "
                    "INSERT INTO durable_prefix (value) VALUES ('preserved');"
                ),
            )
            failing_second = Migration(
                version="0002",
                name="retryable",
                sql=(
                    "CREATE TABLE retryable (value TEXT NOT NULL); "
                    "INSERT INTO missing_table (value) VALUES ('fail');"
                ),
            )
            corrected_second = Migration(
                version="0002",
                name="retryable",
                sql=(
                    "CREATE TABLE retryable (value TEXT NOT NULL); "
                    "INSERT INTO retryable (value) VALUES ('recovered');"
                ),
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, (first, failing_second))

                self.assertEqual(
                    tuple(migration.version for migration in applied_migrations(connection)),
                    ("0001",),
                )
                self.assertEqual(
                    connection.execute("SELECT value FROM durable_prefix").fetchone()[0],
                    "preserved",
                )
                self.assertIsNone(
                    connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'retryable'"
                    ).fetchone()
                )

                self.assertEqual(
                    run_migrations(connection, (first, corrected_second)),
                    1,
                )
                self.assertEqual(
                    tuple(migration.version for migration in applied_migrations(connection)),
                    ("0001", "0002"),
                )
                self.assertEqual(
                    connection.execute("SELECT value FROM retryable").fetchone()[0],
                    "recovered",
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")

    def test_migration_sql_must_not_manage_transactions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            migration = Migration(
                version="0001",
                name="transaction_control",
                sql="BEGIN; CREATE TABLE unsafe_table (id INTEGER PRIMARY KEY); COMMIT;",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [migration])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

            self.assertEqual(tables, {MIGRATION_TABLE})

    @staticmethod
    def _insert_representative_0007_data(connection: sqlite3.Connection) -> None:
        timestamp = "2026-08-06T10:00:00.000Z"
        digest = "sha256:" + ("a" * 64)
        connection.execute(
            """
            INSERT INTO events (
                sequence, id, event_type, actor_id, source, payload_json, created_at
            ) VALUES (1, 'event-floor', 'release.upgrade.floor', 'operator',
                      'release-test', '{"preserved":true}', ?)
            """,
            (timestamp,),
        )
        connection.execute(
            "INSERT INTO settings (scope_type, scope_id, key, value_json) "
            "VALUES ('node', 'local', 'release.floor', ?)",
            ('{"preserved":true}',),
        )
        connection.execute(
            "INSERT INTO jobs (id, job_type, state, payload_json) "
            "VALUES ('job-floor', 'release.fixture', 'running', ?)",
            ('{"preserved":true}',),
        )
        connection.execute(
            "INSERT INTO runs (id, job_id, state) VALUES ('run-floor', 'job-floor', 'running')"
        )
        connection.execute(
            "INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json) "
            "VALUES ('move-floor', 'run-floor', 1, 'release.fixture', 'completed', '{}')"
        )
        connection.execute(
            "INSERT INTO branes (id, brane_type, source_event_id) "
            "VALUES ('brane-floor', 'release.fixture', 'event-floor')"
        )
        connection.execute(
            "INSERT INTO relations (id, relation_type, source_event_id) "
            "VALUES ('relation-floor', 'release.links', 'event-floor')"
        )
        connection.execute(
            "INSERT INTO relation_participants "
            "(relation_id, position, role, target_type, target_id) "
            "VALUES ('relation-floor', 1, 'subject', 'brane', 'brane-floor')"
        )
        connection.execute(
            "INSERT INTO relation_participants "
            "(relation_id, position, role, target_type, target_id) "
            "VALUES ('relation-floor', 2, 'job', 'job', 'job-floor')"
        )
        connection.execute(
            """
            INSERT INTO plugin_lifecycle (
                plugin_id, name, version, state, source_root, manifest_path,
                installed_at, updated_at
            ) VALUES (
                'ai.branespace.release.fixture', 'Release fixture', '0.0.8',
                'enabled', '/tmp/release-fixture', '/tmp/release-fixture/plugin.json', ?, ?
            )
            """,
            (timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO permission_grants (
                caller_plugin_id, capability_name, risk_class, granted_by,
                granted_at, status
            ) VALUES (
                'ai.branespace.release.fixture', 'release.probe', 'low',
                'operator', ?, 'active'
            )
            """,
            (timestamp,),
        )
        connection.execute(
            """
            INSERT INTO command_idempotency (
                command_name, command_origin, authority_scope, idempotency_key,
                request_digest, state, created_at, updated_at, expires_at
            ) VALUES (
                'release.upgrade', 'local.cli', 'release-floor',
                'upgrade-floor-key', ?, 'in_progress', ?, ?,
                '2026-08-07T10:00:00.000Z'
            )
            """,
            (digest, timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO connections (
                connection_id, display_name, connection_type_id,
                declaring_plugin_id, connection_type_digest, status,
                settings_json, secret_refs_json, created_at, updated_at
            ) VALUES (
                'conn_00000000000000000000000000000001', 'Release fixture',
                'release.fixture', 'ai.branespace.release.fixture', ?, 'active',
                '{"preserved":true}', '{}', ?, ?
            )
            """,
            (digest, timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO connection_defaults (connection_type_id, connection_id, set_at)
            VALUES (
                'release.fixture', 'conn_00000000000000000000000000000001', ?
            )
            """,
            (timestamp,),
        )
        connection.execute(
            """
            INSERT INTO scoped_permission_grants (
                caller_plugin_id, capability_name, risk_class,
                authority_scope_schema_id, authority_scope_json,
                authority_scope_digest, granted_by, granted_at, status
            ) VALUES (
                'ai.branespace.release.fixture', 'release.probe', 'low',
                'release.scope.v1', '{}', ?, 'operator', ?, 'active'
            )
            """,
            (digest, timestamp),
        )


if __name__ == "__main__":
    unittest.main()
