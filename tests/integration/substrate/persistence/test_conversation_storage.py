"""One real conversation command contract on SQLite and disposable PostgreSQL.

PostgreSQL tests require BRANESPACE_TEST_POSTGRES_ENV (a private env-file path)
and BRANESPACE_TEST_POSTGRES_PORT. They create unique namespaces only; no live
home/database is selected and no credential value is emitted.
"""

from __future__ import annotations

import os
import tempfile
import threading
import traceback
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.sessions.contracts.dtos import AgentSessionCreateResult
from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
from branespace.app.services.agents.sessions.projections.queries import _summary
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)


def command_events(store):
    """Exclude only the separately verified immutable namespace foundation."""
    return tuple(
        event
        for event in store.list_events()
        if event.event_type != "kernel.storage.initialized.v1"
        and not (
            event.event_type == "kernel.brane.created"
            and event.payload.get("brane_type") == "kernel.storage.namespace.v1"
        )
    )


def assert_preparation_cursor_row_owned_reuse(case, provider):
    """Raw cursor identity may be shared; distinct suffixes and phases may not."""
    from dataclasses import replace
    from importlib import import_module

    with provider.session(readonly=True) as session, session.read_snapshot():
        cursor = session.preparation_changes.read().cursor
        history = session.history.current()
        reader_type = type(session.preparation_changes)
    with provider.session() as session, session.transaction():
        session.events.append(
            event_type="kernel.plugin_settings.replaced",
            actor_id=None,
            source="kernel.plugin_settings",
            payload={"plugin_id": "ai.fixture.cursor"},
        )
    module = import_module(reader_type.__module__)
    original = module._cursor_head
    with patch.object(module, "_cursor_head", wraps=original) as read:
        for phase_index in range(2):
            with (
                provider.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
            ):
                first = session.preparation_changes.read(cursor=cursor, runtime_only=True)
                second = session.preparation_changes.read(cursor=cursor, runtime_only=False)
                case.assertFalse(first.invalidate_all)
                case.assertFalse(second.invalidate_all)
                case.assertEqual(first.changed_keys, frozenset())
                case.assertEqual(second.changed_keys, frozenset({("plugin", "ai.fixture.cursor")}))
                case.assertEqual(read.call_count, phase_index + 1)
                # Reuse is only raw identity: a contradictory expected event still fails.
                changed = session.preparation_changes.read(
                    cursor=replace(cursor, event_id=str(uuid.uuid4()))
                )
                case.assertTrue(changed.invalidate_all)
                case.assertEqual(read.call_count, phase_index + 1)


def _clock():
    return datetime(2026, 10, 5, 12, 0, 0, tzinfo=UTC)


class ConversationStorageContract:
    def test_shared_permission_and_embedding_reads_withhold_false_cleanup(self):
        from tests.integration.models.provider_options.test_selected_storage import (
            assert_shared_authority_read_cleanup,
        )

        assert_shared_authority_read_cleanup(self, self.provider)

    def test_preparation_cursor_row_reuses_only_current_read_phase(self):
        assert_preparation_cursor_row_owned_reuse(self, self.provider)

    @contextmanager
    def faulted_admission_session(self, statement):
        with self.provider.session() as original:
            yield type(original)(_LostAcknowledgement(original._connection, statement))

    def test_admission_lost_commit_or_rollback_acknowledgement_stays_unknown(self):
        for statement, expected in (
            ("COMMIT", TransactionCommitOutcomeUnknownError),
            ("ROLLBACK", TransactionRollbackOutcomeUnknownError),
        ):
            with self.subTest(statement=statement):
                with (
                    self.faulted_admission_session(statement) as session,
                    self.assertRaises(expected),
                    session.admission_transaction(),
                ):
                    event = session.events.append(
                        event_type="test.acknowledgement", actor_id=None, source="test", payload={}
                    )
                    if statement == "ROLLBACK":
                        raise LookupError("synthetic body failure")
                with self.provider.session(readonly=True) as reader:
                    self.assertEqual(
                        reader.events.get_event(event.id), event if statement == "COMMIT" else None
                    )

    def test_admission_transaction_commits_with_exact_participants(self):
        with self.provider.session() as session, session.admission_transaction() as scope:
            session.require_participants(scope)
            event = session.events.append(
                event_type="test.admitted", actor_id=None, source="test", payload={}
            )
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.events.get_event(event.id), event)

    def test_admission_contention_enters_no_body_and_can_resume(self):
        def blocked():
            with (
                self.assertRaises(TransactionAdmissionBusy),
                self.provider.session(wait_for_locks=False) as waiting,
                waiting.admission_transaction(),
            ):
                self.fail("contended admission entered its caller body")

        with (
            ThreadPoolExecutor(max_workers=1) as workers,
            self.provider.session() as holder,
            holder.transaction(),
        ):
            workers.submit(blocked).result(timeout=5)
        with self.provider.session() as resumed, resumed.admission_transaction() as scope:
            resumed.require_participants(scope)
            self.assertEqual(command_events(resumed.events), ())

    def test_admission_body_failure_preserves_original_and_rolls_back(self):
        failure = LookupError("synthetic body failure")
        with (
            self.assertRaises(LookupError) as caught,
            self.provider.session() as session,
            session.admission_transaction(),
        ):
            session.events.append(
                event_type="test.aborted_admission", actor_id=None, source="test", payload={}
            )
            raise failure
        self.assertIs(caught.exception, failure)
        with self.provider.session(readonly=True) as reader:
            self.assertEqual(command_events(reader.events), ())

    def test_admission_body_cannot_claim_pre_body_deferral(self):
        with (
            self.assertRaises(TransactionError) as caught,
            self.provider.session() as session,
            session.admission_transaction(),
        ):
            session.events.append(
                event_type="test.started_body", actor_id=None, source="test", payload={}
            )
            raise TransactionAdmissionBusy("synthetic nested admission failure")
        self.assertNotIsInstance(caught.exception, TransactionAdmissionBusy)
        with self.provider.session(readonly=True) as reader:
            self.assertEqual(command_events(reader.events), ())

    def create(self, key="test-conversation", provider=None):
        record, duplicate = create_conversation(
            clock=_clock,
            authority_scope="storage-proof",
            idempotency_key=key,
            actor_id="local.node.operator",
            origin="local.http",
            provider=self.provider if provider is None else provider,
        )
        return AgentSessionCreateResult(session=_summary(self.home, record), duplicate=duplicate)

    def test_create_list_and_duplicate_survive_provider_reconstruction(self):
        result = self.create()
        self.assertFalse(result.duplicate)
        duplicate = self.create(provider=self.reopen())
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(result.session.session_id, duplicate.session.session_id)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            listed = reader.conversations.list_sessions(limit=10)
        self.assertEqual([result.session.session_id], [item.conversation_id for item in listed])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(command_events(session.events)), 1)
            event = command_events(session.events)[0]
            self.assertEqual(event.payload["brane_id"], result.session.session_id)

    def test_receipt_failure_rolls_back_graph_event_and_metadata(self):
        selected = self.provider

        class FailingReceiptProvider:
            @contextmanager
            def session(self, *, readonly=False):
                with (
                    selected.session(readonly=readonly) as session,
                    patch.object(
                        session.idempotency, "complete", side_effect=LookupError("injected")
                    ),
                ):
                    yield session

        with self.assertRaises(LookupError):
            self.create(provider=FailingReceiptProvider())
        with self.provider.session(readonly=True) as session:
            self.assertEqual(command_events(session.events), ())
            self.assertEqual(session.conversations.list_sessions(limit=10), ())
        self.assertFalse(self.create().duplicate)

    def test_concurrent_duplicate_commands_publish_one_conversation(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda _: self.create(), range(4)))
        self.assertEqual(len({result.session.session_id for result in results}), 1)
        self.assertEqual(sum(not result.duplicate for result in results), 1)
        with self.provider.session(readonly=True) as session:
            self.assertEqual(len(command_events(session.events)), 1)

    def test_foreign_scope_and_connection_cannot_join_session(self):
        with self.provider.session() as owner, self.provider.session() as other:
            with owner.transactions.transaction() as scope:
                owner.require_participants(scope)
                with self.assertRaises(TransactionScopeError):
                    other.require_participants(scope)
                original = owner.events
                owner.events = other.events
                try:
                    with self.assertRaises(TransactionScopeError):
                        owner.require_participants(scope)
                finally:
                    owner.events = original
            with self.assertRaises(TransactionScopeError):
                owner.require_participants(scope)

    def test_foreign_read_participants_cannot_escape_selected_snapshot(self):
        for name in (
            "events",
            "branes",
            "relations",
            "idempotency",
            "conversations",
            "ownership",
            "managed_identities",
        ):
            with (
                self.subTest(name=name),
                self.provider.session() as first,
                self.provider.session() as second,
            ):
                setattr(first, name, getattr(second, name))
                with self.assertRaises(TransactionScopeError), first.read_snapshot():
                    self.fail("foreign read participant entered snapshot")

    def test_two_principals_keep_private_metadata_and_receipts_separate(self):
        from branespace.app.services.agents.sessions.lifecycle.private_storage import (
            create_private_conversation_in_transaction,
            get_private_conversation_in_transaction,
            list_private_conversations_in_transaction,
        )

        first = self.provision_scope()
        second = self.provision_scope()
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            record, duplicate = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=first,
                clock=_clock,
                authority_scope="same-deployment",
                idempotency_key="same-key",
            )
            self.assertFalse(duplicate)
        with self.reopen().session() as session, session.transactions.transaction() as transaction:
            self.assertIsNone(
                get_private_conversation_in_transaction(
                    session=session,
                    transaction_scope=transaction,
                    principal_scope=second,
                    conversation_id=record.conversation_id,
                )
            )
            self.assertEqual(
                list_private_conversations_in_transaction(
                    session=session,
                    transaction_scope=transaction,
                    principal_scope=second,
                    limit=10,
                ),
                (),
            )
            duplicate_record, duplicate = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=first,
                clock=_clock,
                authority_scope="same-deployment",
                idempotency_key="same-key",
            )
            self.assertTrue(duplicate)
            self.assertEqual(record.conversation_id, duplicate_record.conversation_id)
            other_record, duplicate = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=second,
                clock=_clock,
                authority_scope="same-deployment",
                idempotency_key="same-key",
            )
            self.assertFalse(duplicate)
            self.assertNotEqual(record.conversation_id, other_record.conversation_id)
            owned = list_private_conversations_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=first,
                limit=10,
            )
            self.assertEqual([item.conversation_id for item in owned], [record.conversation_id])

    def provision_scope(self):
        from branespace.kernel.domain.governance.identity import (
            PRINCIPAL_BRANE_TYPE,
            PRIVATE_SPACE_BRANE_TYPE,
            PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            PrincipalScope,
        )
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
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
                actor_id=principal.id,
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                actor_id=principal.id,
                participants=(
                    RelationParticipant("owner", RelationTargetType.BRANE, principal.id, 1),
                    RelationParticipant("space", RelationTargetType.BRANE, space.id, 2),
                ),
            )
            return PrincipalScope(principal.id, space.id)

    def test_managed_identity_exact_bindings_and_live_revocation_share_provider(self):
        from branespace.app.services.governance.identity.managed import run_managed_identity_command
        from branespace.kernel.domain.governance.managed_identity import (
            ExternalIdentityKey,
            ManagedIdentityDenied,
        )
        from branespace.kernel.services.branes.managed_identity import require_active_membership

        def command(key, action="provision", revision=None):
            return run_managed_identity_command(
                provider=self.provider,
                key=key,
                action=action,
                actor_id="local.node.operator",
                command_origin="local.cli",
                expected_revision=revision,
            )

        first = ExternalIdentityKey("workspace", "https://id.example.test", "Alice")
        with self.provider.session() as session, session.transactions.transaction():
            with self.assertRaises(ManagedIdentityDenied):
                require_active_membership(session.managed_identities, first)
            self.assertEqual(command_events(session.events), ())
        initial = command(first)
        self.assertEqual(command(first), initial)
        others = (
            ExternalIdentityKey("workspace", "https://other.example.test", "Alice"),
            ExternalIdentityKey("workspace", "https://id.example.test", "alice"),
            ExternalIdentityKey("Workspace", "https://id.example.test", "Alice"),
        )
        identities = {initial.principal_scope.principal_id}
        for key in others:
            identities.add(command(key).principal_scope.principal_id)
        self.assertEqual(len(identities), 4)
        command(first, "revoke", 1)
        with (
            self.reopen().session() as session,
            session.transactions.transaction(),
            self.assertRaises(ManagedIdentityDenied),
        ):
            require_active_membership(session.managed_identities, first)
        revived = command(first, "activate", 2)
        self.assertEqual(revived.principal_scope, initial.principal_scope)
        self.assertEqual(revived.binding_event_id, initial.binding_event_id)
        self.assertEqual(revived.revision, 3)

    def test_read_snapshot_remains_coherent_while_second_connection_writes(self):
        body_written = threading.Event()
        writer_finished = threading.Event()
        errors = []

        def write():
            try:
                with (
                    self.provider.session() as session,
                    session.transactions.transaction() as scope,
                ):
                    session.require_participants(scope)
                    session.events.append(
                        event_type="test.snapshot", actor_id=None, source="test", payload={}
                    )
                    body_written.set()
                writer_finished.set()
            except BaseException as exc:
                errors.append(exc)
                body_written.set()

        with self.provider.session(readonly=True) as reader:
            with reader.read_snapshot():
                self.assertEqual(command_events(reader.events), ())
                worker = threading.Thread(target=write)
                worker.start()
                self.assertTrue(body_written.wait(3), "writer did not reach its transaction body")
                self.assertEqual(command_events(reader.events), ())
            worker.join(6)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            self.assertTrue(writer_finished.is_set())
            self.assertEqual(len(command_events(reader.events)), 1)

    def test_write_order_is_a_committed_prefix(self):
        first_body = threading.Event()
        release_first = threading.Event()
        second_attempt = threading.Event()
        second_body = threading.Event()
        committed = []
        errors = []

        def write(label):
            try:
                with self.provider.session() as session:
                    if label == "second":
                        second_attempt.set()
                    with session.transactions.transaction() as scope:
                        session.require_participants(scope)
                        event = session.events.append(
                            event_type="test.order",
                            actor_id=None,
                            source="test",
                            payload={"label": label},
                        )
                        if label == "first":
                            first_body.set()
                            if not release_first.wait(3):
                                raise TimeoutError("test barrier timed out")
                        else:
                            second_body.set()
                    committed.append(event)
            except BaseException as exc:
                errors.append(exc)

        first = threading.Thread(target=write, args=("first",))
        second = threading.Thread(target=write, args=("second",))
        first.start()
        self.assertTrue(first_body.wait(3))
        second.start()
        try:
            self.assertTrue(second_attempt.wait(3))
            self.assertFalse(second_body.wait(0.05), "second write bypassed the database gate")
            with self.provider.session(readonly=True) as observer:
                self.assertEqual(command_events(observer.events), ())
        finally:
            release_first.set()
            first.join(6)
            second.join(6)
        self.assertEqual(errors, [])
        self.assertFalse(first.is_alive() or second.is_alive())
        with self.provider.session(readonly=True) as reader:
            events = command_events(reader.events)
        self.assertEqual([item.payload["label"] for item in events], ["first", "second"])
        self.assertLess(events[0].sequence, events[1].sequence)


class _LostAcknowledgement:
    def __init__(self, connection, statement):
        self.connection, self.statement = connection, statement

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, query, *args, **kwargs):
        result = self.connection.execute(query, *args, **kwargs)
        if query == self.statement:
            raise OSError("synthetic acknowledgement loss")
        return result


class SQLiteConversationStorageTests(ConversationStorageContract, unittest.TestCase):
    def test_runtime_hint_checks_the_stored_event_and_complete_runtime_suffix(self):
        from dataclasses import replace

        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
        from branespace.kernel.domain.extensions.plugins import (
            PLUGIN_DISABLED_EVENT_TYPE,
            PLUGIN_EVENT_SOURCE,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision

        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            history = reader.history.current()
        revision = CoreStorageRevision(
            history.identity, 1, "b" * 64, history.identity.bootstrap_digest
        )
        provider = replace(
            self.provider,
            expected_history=history,
            expected_revision=revision,
            connection_owner=SQLiteConnectionOwner(
                self.path,
                expected_history=history,
                expected_revision=revision,
            ),
        )
        self.addCleanup(provider.connection_owner.close)
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            cursor = session.preparation_changes.read().cursor
        with provider.session() as writer, writer.transaction():
            writer.events.append(
                event_type="fixture.observed", source="fixture", actor_id=None, payload={}
            )
        with (
            provider.phase_session(readonly=True) as owner,
            owner.admitted_read(runtime_hint=cursor, profile_hint=cursor) as (session, _),
        ):
            observation = session.transactions._storage_phase.observation
            self.assertEqual(observation.visit_runtime, cursor)
            self.assertEqual(observation.visit_profile, cursor)
            self.assertGreater(observation.cursor.sequence, cursor.sequence)
            current = session.preparation_changes.read(cursor=cursor, runtime_only=True)
            self.assertEqual(
                session.preparation_changes.read(cursor=cursor).cursor, observation.cursor
            )
            self.assertEqual(current.cursor, observation.cursor)
            self.assertFalse(current.invalidate_all)
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            observed = session.transactions._storage_phase.observation
            self.assertEqual((observed.visit_runtime, observed.visit_profile), (cursor, cursor))
        different_event = replace(cursor, event_id=str(uuid.uuid4()))
        with (
            provider.phase_session(readonly=True) as owner,
            owner.admitted_read(runtime_hint=different_event) as (session, _),
        ):
            self.assertIsNone(session.transactions._storage_phase.observation.visit_runtime)
        with self.provider.session() as writer, writer.transaction():
            writer.events.append(
                event_type="kernel.plugin_settings.replaced",
                source="kernel.plugin_settings",
                actor_id=None,
                payload={"plugin_id": "ai.fixture.cursor"},
            )
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            observation = session.transactions._storage_phase.observation
            self.assertEqual(observation.visit_runtime, cursor)
            self.assertIsNone(observation.visit_profile)
            self.assertTrue(session.preparation_changes.read(cursor=cursor).changed_keys)
        with provider.session() as writer, writer.transaction():
            writer.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload={},
            )
        with (
            provider.phase_session(readonly=True) as owner,
            owner.admitted_read(runtime_hint=cursor) as (session, _),
        ):
            self.assertIsNone(session.transactions._storage_phase.observation.visit_runtime)

    def test_repeated_scope_checks_do_not_reread_pristine_admission(self):
        with self.provider.session() as session, session.transaction() as scope:
            statements = []
            session._connection.set_trace_callback(statements.append)
            try:
                for _ in range(20):
                    session.require_active(scope)
                self.assertFalse(
                    any(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in statements)
                )
                # Native schema witnesses are still checked; do not hide them
                # by describing this as zero database statements.
                self.assertLessEqual(len(statements), 20)
            finally:
                session._connection.set_trace_callback(None)

    def test_own_mutation_and_savepoint_rollback_invalidate_admission(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with self.provider.session() as session, session.transaction() as scope:
            db = session._connection
            db.execute("SAVEPOINT changed_identity")
            db.execute(
                "UPDATE branes SET brane_type='fixture.invalid' WHERE id=?",
                (session._expected_identity.store_id,),
            )
            with self.assertRaises(CoreStorageUnavailable):
                session.require_active(scope)
            db.execute("ROLLBACK TO changed_identity")
            db.execute("RELEASE changed_identity")
            statements = []
            db.set_trace_callback(statements.append)
            try:
                session.require_active(scope)
                self.assertTrue(
                    any(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in statements)
                )
            finally:
                db.set_trace_callback(None)

    def test_foreign_and_expired_scopes_cannot_reuse_admission(self):
        with self.provider.session() as session, self.provider.session() as other:
            with session.transaction() as scope:
                session.require_active(scope)
                with self.assertRaises(TransactionScopeError):
                    other.require_active(scope)
            with self.assertRaises(TransactionScopeError):
                session.require_active(scope)

    @contextmanager
    def faulted_admission_session(self, statement):
        with self.provider.session() as session:
            execute = session.transactions._execute_owned_transaction

            def lose_acknowledgement(query):
                result = execute(query)
                if query == statement:
                    raise OSError("synthetic acknowledgement loss")
                return result

            with patch.object(
                session.transactions, "_execute_owned_transaction", lose_acknowledgement
            ):
                yield session

    def test_native_busy_error_after_body_entry_is_not_safe_admission(self):
        import sqlite3

        error = sqlite3.OperationalError("synthetic body contention")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with (
            self.assertRaises(ConversationStorageError),
            self.provider.session() as session,
            session.admission_transaction(),
        ):
            raise error

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.path = database_path(self.home)
        identity = CoreStoreIdentity(*(str(uuid.uuid4()) for _ in range(3)), "a" * 64)
        SQLiteCoreStorageBootstrap(self.path).initialize(identity)
        self.provider = self.reopen()

    def test_native_session_can_join_only_the_supplied_transaction_connection(self):
        from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
            SQLiteConversationSession,
        )

        with self.provider.session() as owner, self.provider.session() as other:
            joined = SQLiteConversationSession(owner._connection, transactions=owner.transactions)
            with self.assertRaises(TypeError):
                SQLiteConversationSession(other._connection, transactions=owner.transactions)
            with owner.transaction() as scope:
                joined.require_participants(scope)
            with self.assertRaises(TransactionScopeError):
                joined.require_participants(scope)

    def reopen(self):
        return SQLiteConversationStorageProvider(self.path)


def _drop_owned_namespace(destination):
    """Remove the fixture's namespace, including after partial initialization."""
    from psycopg import sql

    from branespace.data_layer.postgresql.database.connection import open_connection

    with open_connection(destination, namespace_required=False) as connection:
        connection.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                sql.Identifier(destination.namespace)
            )
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLConversationStorageTests(ConversationStorageContract, unittest.TestCase):
    def test_native_busy_error_after_body_entry_is_not_safe_admission(self):
        from psycopg.errors import LockNotAvailable

        with (
            self.assertRaises(ConversationStorageError),
            self.provider.session() as session,
            session.admission_transaction(),
        ):
            raise LockNotAvailable("synthetic body contention")

    def test_admission_rollback_acknowledgement_loss_is_not_safe_waiting(self):
        def blocked():
            with self.provider.session(wait_for_locks=False) as original:
                session = type(original)(_LostAcknowledgement(original._connection, "ROLLBACK"))
                with (
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    session.admission_transaction(),
                ):
                    self.fail("contended admission entered its caller body")

        with (
            ThreadPoolExecutor(max_workers=1) as workers,
            self.provider.session() as holder,
            holder.transaction(),
        ):
            workers.submit(blocked).result(timeout=5)

    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        self.destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace="rd_conversation_" + uuid.uuid4().hex,
            password=lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.addCleanup(_drop_owned_namespace, self.destination)
        self.store_id = initialize_conversation_proof(self.destination)
        self.provider = self.reopen()

    def reopen(self):
        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )

        return PostgreSQLConversationProofProvider(self.destination, self.store_id)

    def test_missing_wrong_or_foreign_namespace_never_falls_back(self):
        from dataclasses import replace

        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )

        for provider in (
            PostgreSQLConversationProofProvider(self.destination, str(uuid.uuid4())),
            PostgreSQLConversationProofProvider(
                replace(self.destination, namespace="rd_missing_" + uuid.uuid4().hex), self.store_id
            ),
        ):
            with self.assertRaises(ConversationStorageError), provider.session():
                pass
        self.assertEqual(tuple(self.home.iterdir()), ())

    def test_warm_packaged_validation_cannot_hide_changed_database_manifest(self):
        import shutil

        from branespace.data_layer.postgresql.database import migrations
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime import provider_selection

        package = migrations.resources.files("branespace.data_layer.postgresql.migrations")
        directory = shutil.copytree(package, self.home / "migrations")
        script = next(directory.glob("*/0001_*.sql"))
        content = script.read_bytes()
        with open_connection(self.destination, readonly=True) as connection:
            # Explicit audits reload package bytes. Sessions pin the loaded adapter until restart.
            def audit():
                return provider_selection.require_session_admission(
                    connection, expected_store_id=self.store_id
                )

            history = audit()
            with patch.object(migrations.resources, "files", return_value=directory):
                script.write_bytes(content + b"\n-- changed packaged content\n")
                with self.assertRaises(ConversationStorageError):
                    audit()
                script.write_bytes(content)
                self.assertEqual(audit(), history)

    def test_append_only_is_enforced_by_database(self):
        import psycopg

        from branespace.data_layer.postgresql.database.connection import open_connection

        self.create()
        for statement in (
            "UPDATE events SET source = 'changed'",
            "DELETE FROM events",
            "TRUNCATE events",
        ):
            with open_connection(self.destination) as connection, self.assertRaises(psycopg.Error):
                connection.execute(statement)
        with self.provider.session(readonly=True) as session:
            self.assertEqual(len(command_events(session.events)), 1)

    def test_temporary_table_cannot_shadow_selected_namespace(self):
        created = self.create()
        with self.provider.session() as session:
            session._connection.execute("CREATE TEMP TABLE events (unrelated TEXT)")
            session._connection.execute(
                "CREATE TEMP TABLE core_write_serialization (unrelated TEXT)"
            )
            with session.read_snapshot():
                record = session.conversations.get_session(created.session.session_id)
                self.assertEqual(record.conversation_id, created.session.session_id)
                self.assertEqual(len(command_events(session.events)), 1)
            with session.transactions.transaction() as scope:
                session.require_participants(scope)
                session.events.append(
                    event_type="test.temporary_shadow", actor_id=None, source="test", payload={}
                )
            self.assertEqual(scope.outcome, "committed")
        with self.provider.session(readonly=True) as session:
            self.assertEqual(len(command_events(session.events)), 2)

    def test_caught_statement_failure_cannot_be_reported_as_a_commit(self):
        import psycopg

        with self.provider.session() as session:
            with (
                self.assertRaisesRegex(TransactionError, "aborted"),
                session.transactions.transaction() as scope,
            ):
                session.events.append(
                    event_type="test.aborted", actor_id=None, source="test", payload={}
                )
                with suppress(psycopg.Error):
                    session._connection.execute("SELECT 1 / 0")
            session.transactions.require_rolled_back(scope)
        with self.provider.session(readonly=True) as reader:
            self.assertEqual(command_events(reader.events), ())

    def test_disconnected_rollback_is_unknown_at_provider_command_boundary(self):
        selected = self.provider

        class DisconnectedProvider:
            @contextmanager
            def session(self, *, readonly=False):
                with selected.session(readonly=readonly) as session:

                    def interrupt(**_kwargs):
                        session._connection.close()
                        raise ValueError("synthetic_sensitive_body_detail")

                    with patch.object(session.idempotency, "complete", side_effect=interrupt):
                        yield session

        with self.assertRaises(TransactionRollbackOutcomeUnknownError) as caught:
            self.create(provider=DisconnectedProvider())
        self.assertNotIn(
            "synthetic_sensitive_body_detail", "".join(traceback.format_exception(caught.exception))
        )

    def test_membership_projection_rollback_cannot_revive_revoked_user(self):
        from branespace.app.services.governance.identity.managed import run_managed_identity_command
        from branespace.kernel.domain.governance.managed_identity import (
            ExternalIdentityKey,
            ManagedIdentityError,
        )
        from branespace.kernel.services.branes.managed_identity import require_active_membership

        key = ExternalIdentityKey("company", "https://id.example.test", "Alice")
        initial = run_managed_identity_command(
            provider=self.provider,
            key=key,
            action="provision",
            actor_id="local.node.operator",
            command_origin="local.cli",
        )
        run_managed_identity_command(
            provider=self.provider,
            key=key,
            action="revoke",
            actor_id="local.node.operator",
            command_origin="local.cli",
            expected_revision=1,
        )
        with self.provider.session() as session, session.transactions.transaction():
            session._connection.execute(
                "UPDATE managed_memberships SET state = 'active', revision = 1, source_event_id = %s",
                (initial.binding_event_id,),
            )
        with (
            self.provider.session() as session,
            session.transactions.transaction(),
            self.assertRaisesRegex(ManagedIdentityError, "current history"),
        ):
            require_active_membership(session.managed_identities, key)

    def test_lost_commit_acknowledgement_preserves_real_commit_as_unknown(self):
        import psycopg

        from branespace.data_layer.postgresql.agents.composition.session import (
            PostgreSQLConversationSession,
        )
        from branespace.data_layer.postgresql.database.connection import open_connection

        destination = self.destination

        class LostAcknowledgementConnection:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, query, *args, **kwargs):
                result = self.connection.execute(query, *args, **kwargs)
                if query == "COMMIT":
                    raise psycopg.OperationalError("synthetic_sensitive_native_detail")
                return result

        class LostAcknowledgementProvider:
            @contextmanager
            def session(self, *, readonly=False):
                with open_connection(destination) as connection:
                    yield PostgreSQLConversationSession(LostAcknowledgementConnection(connection))

        with self.assertRaises(TransactionCommitOutcomeUnknownError) as caught:
            create_conversation(
                provider=LostAcknowledgementProvider(),
                clock=_clock,
                authority_scope="storage-proof",
                idempotency_key="lost-ack",
                actor_id=None,
                origin="local.http",
            )
        self.assertNotIn(
            "synthetic_sensitive_native_detail",
            "".join(traceback.format_exception(caught.exception)),
        )
        # Inspection confirms the real commit. No automatic replay/reconciliation
        # was attempted, and absence would not have established an abort.
        with self.provider.session(readonly=True) as session:
            self.assertEqual(len(command_events(session.events)), 1)
            self.assertEqual(len(session.conversations.list_sessions(limit=10)), 1)
