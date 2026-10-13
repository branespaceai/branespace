from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
    get_private_conversation_in_transaction,
    list_private_conversations_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.identity import (
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicyDenied


def _clock() -> datetime:
    return datetime(2026, 10, 5, 12, tzinfo=UTC)


class PrivateConversationStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = ensure_home(Path(self.directory.name) / "managed")
        initialize_database(self.home)
        self.provider = SQLiteConversationStorageProvider(database_path(self.home))
        self.first = self._provision()
        self.second = self._provision()

    def _provision(self) -> PrincipalScope:
        # Synthetic admitted principals for the storage contract test. OIDC
        # verification and administrator membership provisioning are separate.
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            principal = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=PRINCIPAL_BRANE_TYPE,
                actor_id=None,
            )
            space = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=PRIVATE_SPACE_BRANE_TYPE,
                actor_id=None,
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                participants=(
                    RelationParticipant("owner", RelationTargetType.BRANE, principal.id, 1),
                    RelationParticipant("space", RelationTargetType.BRANE, space.id, 2),
                ),
                actor_id=None,
            )
            return PrincipalScope(principal.id, space.id)

    def _create(self, principal_scope: PrincipalScope, key: str = "same-browser-key"):
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            return create_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=principal_scope,
                clock=_clock,
                authority_scope="managed-service",
                idempotency_key=key,
            )

    def _get(self, principal_scope: PrincipalScope, resource_id: str):
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            return get_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=principal_scope,
                conversation_id=resource_id,
            )

    def _list(self, principal_scope: PrincipalScope):
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            return list_private_conversations_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=principal_scope,
                limit=10,
            )

    def test_create_direct_read_list_and_receipts_are_separate_for_each_principal(self) -> None:
        first, duplicate = self._create(self.first)
        second, _ = self._create(self.second)
        self.assertFalse(duplicate)
        self.assertNotEqual(first.conversation_id, second.conversation_id)
        self.assertEqual(self._create(self.first), (first, True))
        self.assertEqual(self._create(self.second), (second, True))
        self.assertEqual(self._get(self.first, first.conversation_id), first)
        self.assertIsNone(self._get(self.first, second.conversation_id))
        self.assertIsNone(self._get(self.second, first.conversation_id))
        self.assertEqual(self._list(self.first), (first,))
        self.assertEqual(self._list(self.second), (second,))
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM resource_ownerships").fetchone()[0], 2
            )
            self.assertEqual(
                connection.execute("SELECT count(*) FROM command_idempotency").fetchone()[0], 2
            )

    def test_mixed_principal_and_space_cannot_read_or_create(self) -> None:
        first, _ = self._create(self.first)
        mixed = PrincipalScope(self.first.principal_id, self.second.private_space_id)
        for operation in (
            lambda: self._create(mixed),
            lambda: self._get(mixed, first.conversation_id),
            lambda: self._list(mixed),
        ):
            with self.assertRaises(ResourceAuthorityError):
                operation()

    def test_unowned_legacy_record_has_no_managed_fallback(self) -> None:
        legacy, _ = create_conversation(
            provider=self.provider,
            clock=_clock,
            authority_scope="personal-home",
            idempotency_key="legacy",
            actor_id="local.node.operator",
            origin="local.http",
        )
        self.assertIsNone(self._get(self.first, legacy.conversation_id))
        self.assertEqual(self._list(self.first), ())

    def test_projection_failure_rolls_back_receipt_graph_and_metadata(self) -> None:
        with closing(connect_database(database_path(self.home))) as connection:
            before = self._counts(connection)
            connection.execute("""
                CREATE TRIGGER test_resource_failure BEFORE INSERT ON resource_ownerships
                BEGIN SELECT RAISE(ABORT, 'disposable ownership failure'); END
            """)
        with self.assertRaises(ConversationStorageError):
            self._create(self.first)
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(self._counts(connection), before)
            connection.execute("DROP TRIGGER test_resource_failure")
        _, duplicate = self._create(self.first)
        self.assertFalse(duplicate)

    def test_projection_owner_swap_does_not_disclose_another_principals_record(self) -> None:
        first, _ = self._create(self.first)
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE resource_ownerships SET principal_id = ?, private_space_id = ? "
                "WHERE resource_id = ?",
                (self.second.principal_id, self.second.private_space_id, first.conversation_id),
            )
        for operation in (
            lambda: self._get(self.second, first.conversation_id),
            lambda: self._list(self.second),
        ):
            with self.assertRaises(ResourceAuthorityError):
                operation()

    def test_receipt_repointed_to_another_principals_resource_fails_closed(self) -> None:
        first, _ = self._create(self.first)
        second, _ = self._create(self.second)
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE command_idempotency SET invocation_id = ? WHERE invocation_id = ?",
                (second.conversation_id, first.conversation_id),
            )
        with self.assertRaises(AgentSessionUnavailable):
            self._create(self.first)

    def test_receipt_repointed_to_another_owned_resource_fails_closed(self) -> None:
        first, _ = self._create(self.first)
        second, _ = self._create(self.first, "another-conversation")
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE command_idempotency SET invocation_id = ? WHERE invocation_id = ?",
                (second.conversation_id, first.conversation_id),
            )
        with self.assertRaises(AgentSessionUnavailable):
            self._create(self.first)

    def test_conflicting_resource_ownership_facts_deny_projection_selected_owner(self) -> None:
        first, _ = self._create(self.first)
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            registry.create_relation_in_current_transaction(
                scope=transaction,
                relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        "resource", RelationTargetType.BRANE, first.conversation_id, 1
                    ),
                    RelationParticipant(
                        "owner", RelationTargetType.BRANE, self.second.principal_id, 2
                    ),
                    RelationParticipant(
                        "space", RelationTargetType.BRANE, self.second.private_space_id, 3
                    ),
                ),
                actor_id=self.second.principal_id,
            )
        for operation in (
            lambda: self._get(self.first, first.conversation_id),
            lambda: self._list(self.first),
            lambda: self._create(self.first),
        ):
            with self.assertRaises(ResourceAuthorityError):
                operation()

    def test_private_space_provenance_is_validated_before_any_record_read(self) -> None:
        first, _ = self._create(self.first)
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE branes SET source_event_id = (SELECT source_event_id FROM branes WHERE id = ?) "
                "WHERE id = ?",
                (first.conversation_id, self.first.principal_id),
            )
        for operation in (
            lambda: self._get(self.first, first.conversation_id),
            lambda: self._list(self.first),
            lambda: self._create(self.first),
        ):
            with self.assertRaises(ResourceAuthorityError):
                operation()

    def test_later_matching_creation_fact_cannot_rewrite_ownership_history(self) -> None:
        first, _ = self._create(self.first)
        for brane_id in (
            self.first.principal_id,
            self.first.private_space_id,
            first.conversation_id,
        ):
            with self.subTest(brane_id=brane_id):
                with closing(connect_database(database_path(self.home))) as connection:
                    original_id = connection.execute(
                        "SELECT source_event_id FROM branes WHERE id = ?", (brane_id,)
                    ).fetchone()[0]
                    events = SQLiteEventStore(connection)
                    original = events.get_event(original_id)
                    later = events.append(
                        event_type=original.event_type,
                        actor_id=original.actor_id,
                        source=original.source,
                        payload=original.payload,
                    )
                    connection.execute(
                        "UPDATE branes SET source_event_id = ? WHERE id = ?",
                        (later.id, brane_id),
                    )
                try:
                    for operation in (
                        lambda: self._get(self.first, first.conversation_id),
                        lambda: self._list(self.first),
                        lambda: self._create(self.first),
                    ):
                        with self.assertRaises(ResourceAuthorityError):
                            operation()
                finally:
                    with closing(connect_database(database_path(self.home))) as connection:
                        connection.execute(
                            "UPDATE branes SET source_event_id = ? WHERE id = ?",
                            (original_id, brane_id),
                        )

    def test_local_http_does_not_enter_managed_creation_command(self) -> None:
        with (
            self.provider.session() as session,
            session.transactions.transaction() as transaction,
            self.assertRaises(CommandPolicyDenied),
        ):
            create_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=self.first,
                clock=_clock,
                authority_scope="managed-service",
                idempotency_key="unadmitted",
                origin="local.http",
            )

    def test_conflicting_private_space_owners_fail_closed_for_both_principals(self) -> None:
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            registry.create_relation_in_current_transaction(
                scope=transaction,
                relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        "owner", RelationTargetType.BRANE, self.second.principal_id, 1
                    ),
                    RelationParticipant(
                        "space", RelationTargetType.BRANE, self.first.private_space_id, 2
                    ),
                ),
                actor_id=None,
            )
        for principal_scope in (
            self.first,
            PrincipalScope(self.second.principal_id, self.first.private_space_id),
        ):
            with self.assertRaises(ResourceAuthorityError):
                self._list(principal_scope)

    @staticmethod
    def _counts(connection) -> tuple[int, ...]:
        return tuple(
            connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in (
                "branes",
                "relations",
                "events",
                "resource_ownerships",
                "command_idempotency",
                "conversation_agent_sessions",
            )
        )
