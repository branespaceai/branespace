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


if __name__ == "__main__":
    unittest.main()
