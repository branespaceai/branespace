"""Selected HTTP disconnect and connection deletion retain canonical vault custody."""

import os
import socket
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.server.features.governance.connections.oauth import AppOAuthCallbackEndpoint
from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.authorizations.custody import credentials
from branespace.app.services.governance.authorizations.lifecycle import disconnect
from branespace.app.services.governance.connections.lifecycle import commands
from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
    AuthorizationCeremonyJournal,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.extensions.authorization.lifecycle import ceremony_fixture
from tests.integration.extensions.authorization.lifecycle.test_http_callback import callback_client
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)
from tests.support.http.fakes import FakeAuthorityVerifier


class DisconnectContract(CallbackRecoveryFixture):
    @contextmanager
    def complete_disconnect_commands(self, *, enabled=True):
        from functools import partial

        from branespace.data_layer.common.authorization_journal.ceremony.commands import (
            disconnect as native,
        )

        with (
            patch.object(
                native,
                "reserve_disconnect",
                native._reserve_disconnect_owned
                if enabled
                else partial(native._reserve_disconnect, complete_inventory=False),
            ),
            patch.object(
                native,
                "settle_disconnect",
                native._settle_disconnect_owned
                if enabled
                else partial(native._settle_disconnect, complete_inventory=False),
            ),
        ):
            yield

    @contextmanager
    def ready(self):
        with self.pending_callback() as (query, uri, vault):
            with self.callback_context(query, uri) as (attempt, validated):
                completed = exchange.exchange_authorization_code(attempt, validated)
            with patch.object(credentials, "default_secret_vault_registry", return_value=vault):
                yield completed, vault

    def delete(self, provider=None):
        return commands.delete_connection(
            home=self.home,
            connection_id=self.connection.connection_id,
            command_origin="local.cli",
            storage_provider=self.reopen() if provider is None else provider,
        )

    def disconnect(self, **extra):
        return disconnect.disconnect_oauth_authorization(
            home=self.home,
            connection_id=self.connection.connection_id,
            storage_provider=self.reopen(),
            **extra,
        )

    def connection_record(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.connections.get(self.connection.connection_id)

    def test_http_disconnect_then_connection_deletion_reopens_complete_custody(self):
        with self.ready() as (before, vault):
            provider = self.reopen()
            endpoint = AppOAuthCallbackEndpoint(
                storage_provider=provider,
                app_home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                core_port=8765,
            )
            destination = getattr(provider, "destination", None)
            database_peer = (getattr(destination, "host", None), getattr(destination, "port", None))
            resolve, database_resolutions = socket.getaddrinfo, []

            def database_only(host, port, *args, **kwargs):
                if database_peer[0] is not None and (host, port) == database_peer:
                    database_resolutions.append(True)
                    return resolve(host, port, *args, **kwargs)
                raise AssertionError("local cleanup made a non-storage network request")

            with (
                patch("socket.getaddrinfo", side_effect=database_only),
                callback_client(endpoint, FakeAuthorityVerifier()) as client,
            ):
                path = f"/api/v1/connections/{self.connection.connection_id}/oauth"
                headers = {"Authorization": "Bearer fixture"}
                status = client.get(path, headers=headers)
                self.assertEqual(status.status_code, 200)
                self.assertEqual(status.json()["lifecycle_state"], "ready")
                response = client.post(
                    path + "/actions/disconnect",
                    headers=headers,
                    json={
                        "authorization_id": before.authorization_id,
                        "expected_authorization_revision": before.lifecycle.revision,
                        "expected_lease_generation": before.lease.generation,
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["lifecycle_state"], "disconnected")
                self.assertFalse(response.json()["disconnect_pending"])
                self.assertEqual(response.headers["cache-control"], "no-store")
            if type(destination).__module__.startswith("branespace.data_layer.mysql."):
                self.assertGreater(len(database_resolutions), 0)
            current = self.inspect()
            self.assertIsNone(current.pointer)
            self.assertIsNone(current.binding)
            self.assertIsNone(current.lease.operation_id)
            self.assertTrue(all(c.state.status == "proven_deleted" for c in current.custody))
            self.assertIsNotNone(current.disconnects[-1].proof)
            self.assertEqual(vault.values, {})
            self.assertEqual(self.delete().status, "deleted")
            self.assertEqual(self.connection_record().status.value, "deleted")
            self.assertTrue(self.delete().already_deleted)
            self.assertEqual(self.inspect(), current)

    def test_uncertain_vault_delete_resumes_same_operation_before_connection_deletion(self):
        with self.ready() as (before, vault):
            calls = []
            original = vault.delete_secret

            def uncertain(ref):
                calls.append(ref)
                original(ref)
                raise RuntimeError("synthetic_delete_ack_lost")

            with patch.object(vault, "delete_secret", side_effect=uncertain):
                with self.assertRaises(commands.ConnectionCommandError):
                    self.delete()
                pending = self.inspect()
                self.assertTrue(pending.disconnect_requested)
                self.assertIsNone(pending.pointer)
                self.assertIsNone(pending.disconnects[-1].proof)
                self.assertEqual(self.connection_record().status.value, "active")
                self.assertEqual(self.delete().status, "deleted")
            current = self.inspect()
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual(pending.operations[-1].record, current.operations[-1].record)
            self.assertEqual(len(calls), 1)
            self.assertEqual(vault.values, {})

    def test_pending_browser_custody_closes_locally_before_deletion(self):
        with self.pending_callback() as (query, uri, vault):
            before = self.inspect()
            with patch.object(credentials, "default_secret_vault_registry", return_value=vault):
                self.assertEqual(self.delete().status, "deleted")
            current = self.inspect()
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual(len(self.sockets), 2)
            self.assertFalse(current.callbacks)
            self.assertEqual(current.operations[0].record, before.operations[0].record)
            self.assertEqual(vault.values, {})

    @contextmanager
    def lost_disconnect_acknowledgement(self, method):
        provider = self.reopen()
        lose = [False]
        original = getattr(AuthorizationCeremonyJournal, method)

        def changed(store, **kwargs):
            result = original(store, **kwargs)
            lose[0] = True
            return result

        class Faulted:
            @contextmanager
            def session(inner, **kwargs):
                with provider.session(**kwargs) as session:
                    transaction = session.transaction

                    @contextmanager
                    def commit():
                        with transaction() as scope:
                            yield scope
                        if lose[0]:
                            lose[0] = False
                            raise TransactionCommitOutcomeUnknownError(
                                "synthetic_disconnect_ack_lost"
                            )

                    with patch.object(session, "transaction", commit):
                        yield session

        with patch.object(AuthorizationCeremonyJournal, method, changed):
            yield Faulted()

    def test_disconnect_intent_acknowledgement_loss_retains_credentials_until_explicit_retry(self):
        with self.ready() as (before, vault):
            secrets = dict(vault.values)
            with (
                self.lost_disconnect_acknowledgement("request_disconnect") as provider,
                self.assertRaises(commands.ConnectionCommandOutcomeUnknown),
            ):
                self.delete(provider)
            pending = self.inspect()
            self.assertTrue(pending.disconnect_requested)
            self.assertIsNone(pending.disconnects[-1].retirement)
            self.assertEqual(pending.pointer, before.pointer)
            self.assertEqual(vault.values, secrets)
            self.assertEqual(self.connection_record().status.value, "active")
            self.assertEqual(self.delete().status, "deleted")
            current = self.inspect()
            self.assertEqual(current.disconnects[-1].request, pending.disconnects[-1].request)
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})
            self.assertEqual(len(self.sockets), 3)

    def test_disconnect_settlement_acknowledgement_loss_preserves_proof_before_tombstone(self):
        with self.ready() as (before, vault):
            with patch.object(vault, "delete_secret", wraps=vault.delete_secret) as erased:
                with (
                    self.lost_disconnect_acknowledgement("settle_disconnect") as provider,
                    self.assertRaises(commands.ConnectionCommandOutcomeUnknown),
                ):
                    self.delete(provider)
                settled = self.inspect()
                self.assertEqual(settled.lifecycle.state, "disconnected")
                self.assertIsNotNone(settled.disconnects[-1].proof)
                self.assertEqual(self.connection_record().status.value, "active")
                self.assertEqual(self.delete().status, "deleted")
                self.assertEqual(erased.call_count, 1)
            self.assertEqual(self.inspect(), settled)
            self.assertEqual(vault.values, {})
            self.assertEqual(len(self.sockets), 3)

    def test_stale_operator_revision_never_starts_cleanup(self):
        with self.ready() as (before, vault):
            history = self.inspect()
            ceremony_fixture.assert_current_matches_history(self, history, before)
            secrets = dict(vault.values)
            with self.assertRaises(disconnect.OAuthDisconnectUnavailable):
                self.disconnect(
                    expected_authorization=(
                        before.authorization_id,
                        before.lifecycle.revision + 1,
                        before.lease.generation,
                    )
                )
            self.assertEqual(self.inspect(), history)
            self.assertEqual(vault.values, secrets)
            self.assertEqual(self.connection_record().status.value, "active")

    def test_complete_disconnect_entry_owns_new_graph_without_final_repair(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.owner import (
            CurrentCeremonyProjection,
        )

        acquisitions, confirmations = [], []
        acquire = CurrentCeremonyProjection._disconnect_inventory
        confirm = CurrentCeremonyProjection._confirm_disconnect_inventory

        def acquired(owner, authorization_id):
            value = acquire(owner, authorization_id)
            acquisitions.append(value)
            return value

        def confirmed(owner, authorization_id):
            fact_reads = []
            store_type = type(owner._journal)
            facts = store_type._facts

            def reread(journal, selected):
                self.assertIs(journal, owner._journal)
                fact_reads.append(selected)
                return facts(journal, selected)

            with patch.object(store_type, "_facts", reread):
                value = confirm(owner, authorization_id)
            self.assertEqual(fact_reads, [authorization_id])
            self.assertTrue(owner._journal._transactions.observations._disabled)
            confirmations.append(value)
            return value

        with (
            self.complete_disconnect_commands(),
            patch.object(CurrentCeremonyProjection, "_disconnect_inventory", acquired),
            patch.object(CurrentCeremonyProjection, "_confirm_disconnect_inventory", confirmed),
        ):
            self.test_http_disconnect_then_connection_deletion_reopens_complete_custody()
        self.assertEqual(len(acquisitions), 2)
        self.assertEqual(len(confirmations), 2)
        self.assertEqual(confirmations[-1].lifecycle.state, "disconnected")
        self.assertEqual(
            {item.record["subject_id"] for item in acquisitions[0].custody},
            {item.record["subject_id"] for item in confirmations[-1].custody},
        )

    def test_complete_disconnect_callback_cannot_mutate_private_inventory(self):
        original = AuthorizationCeremonyJournal.reserve_disconnect
        changed = []

        def reserve(journal, **kwargs):
            callback = kwargs["require_owner"]

            def mutate(current, scope):
                callback(current, scope)
                prior = current.custody[0].record["generation"]
                object.__setattr__(
                    current.custody[0],
                    "record",
                    dict(current.custody[0].record) | {"generation": prior + 100},
                )
                changed.append(current.custody[0].record["subject_id"])

            return original(journal, **(kwargs | {"require_owner": mutate}))

        with self.ready() as (before, vault):
            original_inventory = {item.record["subject_id"]: item.record for item in before.custody}
            with (
                self.complete_disconnect_commands(),
                patch.object(AuthorizationCeremonyJournal, "reserve_disconnect", reserve),
            ):
                self.disconnect()
            self.assertEqual(len(changed), 1)
            current = self.inspect()
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual(
                {item.record["subject_id"]: item.record for item in current.custody},
                original_inventory,
            )
            self.assertEqual(vault.values, {})

    def test_complete_disconnect_custom_reader_keeps_original_repair_path(self):
        original = AuthorizationCeremonyJournal.reserve_disconnect
        reads = []

        def reserve(journal, **kwargs):
            read = journal._read

            def custom(authorization_id, *, repair=False):
                reads.append(repair)
                return read(authorization_id, repair=repair)

            with patch.object(journal, "_read", custom):
                return original(journal, **kwargs)

        with self.ready() as (_, vault):
            with (
                self.complete_disconnect_commands(),
                patch.object(AuthorizationCeremonyJournal, "reserve_disconnect", reserve),
            ):
                result = self.disconnect()
            self.assertEqual(reads, [False, True])
            self.assertEqual(result.lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})

    def test_complete_disconnect_foreign_read_scope_rejects_before_callback(self):
        original = AuthorizationCeremonyJournal.reserve_disconnect
        callbacks = []

        def reserve(journal, **kwargs):
            previous = journal._read_scope
            journal._read_scope = object()
            try:
                return original(
                    journal, **(kwargs | {"require_owner": lambda *_: callbacks.append(True)})
                )
            finally:
                journal._read_scope = previous

        with self.ready() as (before, vault):
            secrets = dict(vault.values)
            with (
                self.complete_disconnect_commands(),
                patch.object(AuthorizationCeremonyJournal, "reserve_disconnect", reserve),
            ):
                current = self.disconnect()
            self.assertEqual(callbacks, [])
            self.assertIsNone(current.disconnects[-1].retirement)
            self.assertEqual(current.operations, before.operations)
            self.assertEqual(vault.values, secrets)

    def test_complete_disconnect_rejects_callback_write_rolled_back_to_savepoint(self):
        original = AuthorizationCeremonyJournal.reserve_disconnect
        attempted = []

        def reserve(journal, **kwargs):
            callback = kwargs["require_owner"]

            @contextmanager
            def savepoint():
                if journal._projection._dialect != "sqlite":
                    with journal._transactions.savepoint():
                        yield
                    return
                journal._db.execute("SAVEPOINT callback_write")
                try:
                    yield
                finally:
                    journal._db.execute("ROLLBACK TO SAVEPOINT callback_write")
                    journal._db.execute("RELEASE SAVEPOINT callback_write")

            def mutate(current, scope):
                callback(current, scope)
                try:
                    with savepoint():
                        journal._projection._write(
                            "UPDATE branes SET brane_type=brane_type WHERE id="
                            + journal._projection._bind("auth"),
                            {"auth": current.authorization_id},
                        )
                        attempted.append(True)
                        raise RuntimeError("synthetic_callback_write")
                except RuntimeError:
                    pass

            return original(journal, **(kwargs | {"require_owner": mutate}))

        with self.ready() as (before, vault):
            secrets = dict(vault.values)
            with (
                self.complete_disconnect_commands(),
                patch.object(AuthorizationCeremonyJournal, "reserve_disconnect", reserve),
            ):
                returned = self.disconnect()
            self.assertEqual(attempted, [True])
            current = self.inspect()
            self.assertTrue(current.disconnect_requested)
            self.assertIsNone(current.disconnects[-1].retirement)
            self.assertEqual(returned, current)
            self.assertEqual(current.operations, before.operations)
            self.assertEqual(vault.values, secrets)

    def test_complete_disconnect_caught_partial_graph_failure_rolls_back_command(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
            CurrentCeremonyGraph,
        )

        introduce = CurrentCeremonyGraph.introduce
        failed = []

        def partial(graph, before, after):
            added = after.operations.keys() - before.operations.keys()
            if not added or after.operations[next(iter(added))].state.kind != "disconnect":
                return introduce(graph, before, after)
            store_type = type(graph._journal._graph._branes)
            create = store_type.create_brane

            def create_then_fail(store, **kwargs):
                create(store, **kwargs)
                failed.append(kwargs["brane_id"])
                raise RuntimeError("synthetic_graph_fragment_failure")

            try:
                with patch.object(store_type, "create_brane", create_then_fail):
                    introduce(graph, before, after)
            except RuntimeError:
                pass

        with self.ready() as (before, vault):
            secrets = dict(vault.values)
            with (
                self.complete_disconnect_commands(),
                patch.object(CurrentCeremonyGraph, "introduce", partial),
            ):
                returned = self.disconnect()
            self.assertEqual(len(failed), 1)
            current = self.inspect()
            self.assertIsNone(current.disconnects[-1].retirement)
            self.assertEqual(returned, current)
            self.assertEqual(current.operations, before.operations)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertIsNone(session.branes.get_brane(failed[0]))
            self.assertEqual(vault.values, secrets)

    def test_complete_disconnect_preserves_cross_connection_snapshot_boundary(self):
        self._disconnect_cross_connection_boundary(complete_inventory=True)

    def _disconnect_cross_connection_boundary(self, *, complete_inventory):
        import sqlite3
        from concurrent.futures import ThreadPoolExecutor

        from branespace.data_layer.common.authorization_journal.ceremony.projection.owner import (
            CurrentCeremonyProjection,
        )
        from branespace.kernel.services.connections.oauth._operation_records.events import (
            OPERATION_RESERVED_EVENT,
        )
        from branespace.kernel.services.connections.oauth._operation_records.operations import (
            OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID,
        )

        original = AuthorizationCeremonyJournal.reserve_disconnect
        append = CurrentCeremonyProjection.append
        committed, blocked, attempted, dialects = [], [], [], []

        def rewrite(authorization_id, brane_type, *, during_callback=False):
            with self.reopen().session() as session:
                store = session.authorization_ceremony_store(
                    require_parents_current=lambda *_: None,
                    require_presenter_decision=lambda *_: None,
                    require_coordinator_start=lambda *_: None,
                )
                owner = store._projection
                if owner._dialect == "sqlite" and during_callback:
                    store._db.execute("PRAGMA busy_timeout=0")
                try:
                    count = owner._write(
                        "UPDATE branes SET brane_type="
                        + owner._bind("kind")
                        + " WHERE id="
                        + owner._bind("auth"),
                        {"kind": brane_type, "auth": authorization_id},
                    )
                except sqlite3.OperationalError:
                    self.assertEqual(owner._dialect, "sqlite")
                    self.assertTrue(during_callback)
                    store._db.rollback()
                    blocked.append(True)
                    return
                self.assertEqual(count, 1)
                if owner._dialect == "sqlserver":
                    # Raw fixture DML completes on the adapter's autocommit
                    # transport; ordinary UOWs own explicit SQL transactions.
                    self.assertTrue(store._db.autocommit)
                else:
                    store._db.commit()
                if during_callback:
                    committed.append(True)

        def reserve(journal, **kwargs):
            callback = kwargs["require_owner"]

            def corrupt(current, scope):
                callback(current, scope)
                dialects.append(journal._projection._dialect)
                with ThreadPoolExecutor(max_workers=1) as independent:
                    independent.submit(
                        rewrite, current.authorization_id, "fixture.corrupt", during_callback=True
                    ).result(timeout=10)

            return original(journal, **(kwargs | {"require_owner": corrupt}))

        def appended(owner, kind, payload):
            if (
                kind == OPERATION_RESERVED_EVENT
                and payload["operation_record"]["operation_kind"] == "disconnect"
            ):
                attempted.append(True)
            return append(owner, kind, payload)

        with self.ready() as (before, vault):
            secrets = dict(vault.values)
            rejected = False
            with (
                self.complete_disconnect_commands(enabled=complete_inventory),
                patch.object(AuthorizationCeremonyJournal, "reserve_disconnect", reserve),
                patch.object(CurrentCeremonyProjection, "append", appended),
            ):
                try:
                    self.disconnect()
                except disconnect.OAuthDisconnectUnavailable:
                    rejected = True
            # The original READ COMMITTED path acquires its normalized graph
            # in require_identity after the callback and refuses before append.
            # The private path must exercise its retained final replay instead.
            early_refusal = committed and dialects != ["mysql"] and not complete_inventory
            self.assertEqual(attempted, [] if early_refusal else [True])
            if blocked:
                self.assertEqual(blocked, [True])
                self.assertFalse(committed)
                self.assertFalse(rejected)
                self.assertEqual(self.inspect().lifecycle.state, "disconnected")
            else:
                self.assertEqual(committed, [True])
                self.assertTrue(rejected)
                rewrite(before.authorization_id, OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID)
                current = self.inspect()
                if dialects == ["mysql"]:
                    # The original MySQL writer uses one REPEATABLE READ snapshot,
                    # including its own changes. Both paths see the old graph in
                    # this writer; the next fresh owner must deny before vault use.
                    self.assertIsNotNone(current.disconnects[-1].retirement)
                    self.assertEqual(current.operations[:-1], before.operations)
                    self.assertEqual(current.operations[-1].state.kind, "disconnect")
                    self.assertIsNone(current.disconnects[-1].proof)
                else:
                    self.assertIsNone(current.disconnects[-1].retirement)
                    self.assertEqual(current.operations, before.operations)
                self.assertEqual(vault.values, secrets)

    def test_original_disconnect_cross_connection_snapshot_boundary(self):
        self._disconnect_cross_connection_boundary(complete_inventory=False)


class SQLiteDisconnectTests(DisconnectContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLDisconnectTests(DisconnectContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class SQLiteTypedDisconnectTests(DisconnectContract, TypedSelectionFixture, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.SQLiteConversationStorageTests.reopen
    consumer_class = "typed_capability"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedDisconnectTests(DisconnectContract, TypedSelectionFixture, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.PostgreSQLConversationStorageTests.reopen
    consumer_class = "typed_capability"
