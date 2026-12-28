from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.governance.local_access.browser_bindings import (
    revoke_browser_bindings_for_origin_rebind,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    BINDING_REGISTERED_EVENT_TYPE,
    BINDING_REVOKED_EVENT_TYPE,
    BindingQuotaExceededError,
    LocalShellBrowserBindingRegistration,
    LocalShellBrowserBindingRevocation,
    SQLiteLocalShellBrowserBindingStore,
)
from tests.integration.substrate.restore.native import fixture as native_fixture
from tests.support.substrate.home import initialized_home, sqlite_schema_home

BINDING_ID = "10000000-0000-4000-8000-000000000001"
BINDING_BRANE_ID = "10000000-0000-4000-8000-000000000002"
INSTALLATION_ID = "10000000-0000-4000-8000-000000000003"
REGISTRATION_REQUEST_ID = "10000000-0000-4000-8000-000000000004"
REGISTRATION_GRANT_ID = "10000000-0000-4000-8000-000000000005"
REVOCATION_REQUEST_ID = "10000000-0000-4000-8000-000000000006"
SHELL_ORIGIN = "http://127.0.0.1:49152"
CREDENTIAL_SCHEMA = "shell.browser_binding_credential.ecdsa_p256.v2"
PUBLIC_SPKI = "A" * 122


class LocalShellBrowserBindingStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app_home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = SQLiteLocalShellBrowserBindingStore(database_path(self.app_home))

    def test_operation_snapshot_joins_pairing_and_rejects_revocation_or_retired_scope(self):
        from unittest.mock import patch

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.governance.local_access.browser_bindings.authority_gate import (
            BrowserBindingAuthorityGate,
        )
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        selected = self.enterContext(select_core_storage(self.app_home))
        provider, store = selected.conversation_storage(), selected.browser_binding_storage()
        store.register(_registration(), active_binding_limit=16)
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (_, history):
            pass
        gate = BrowserBindingAuthorityGate(
            store=store,
            installation_id=INSTALLATION_ID,
            shell_origin=SHELL_ORIGIN,
            expected_history=history,
        )
        counter = StorageVisitCounter()
        with (
            counter.capture(),
            patch.object(store, "get", side_effect=AssertionError("separate visit")),
        ):
            with (
                provider.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
            ):
                self.assertTrue(gate.allows_in_storage(BINDING_ID, session))
            self.assertFalse(gate.allows_in_storage(BINDING_ID, session))
        self.assertEqual(counter.snapshot()["visits"], 1)
        store.revoke(
            LocalShellBrowserBindingRevocation(BINDING_ID, REVOCATION_REQUEST_ID, "key_lost")
        )
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertFalse(gate.allows_in_storage(BINDING_ID, session))


def _registration(**overrides: str) -> LocalShellBrowserBindingRegistration:
    values = {
        "binding_id": BINDING_ID,
        "binding_brane_id": BINDING_BRANE_ID,
        "installation_id": INSTALLATION_ID,
        "shell_origin": SHELL_ORIGIN,
        "credential_schema": CREDENTIAL_SCHEMA,
        "public_spki_base64url": PUBLIC_SPKI,
        "registration_request_id": REGISTRATION_REQUEST_ID,
        "registration_grant_id": REGISTRATION_GRANT_ID,
    }
    values.update(overrides)
    return LocalShellBrowserBindingRegistration(**values)


class NativeBrowserBindingContract:
    """The same authority, replay and uncertainty scenarios on both engines."""

    def registration(self, **overrides):
        from uuid import uuid4

        return _registration(
            **{
                "binding_id": str(uuid4()),
                "binding_brane_id": str(uuid4()),
                "registration_request_id": str(uuid4()),
                "registration_grant_id": str(uuid4()),
                **overrides,
            }
        )

    def test_origin_rebind_revokes_every_page_and_preserves_other_installations(self):
        bindings = [
            self.store.register(self.registration(), active_binding_limit=32).binding
            for _ in range(17)
        ]
        other = self.store.register(
            self.registration(installation_id="20000000-0000-4000-8000-000000000003"),
            active_binding_limit=32,
        ).binding
        self.assertEqual(
            revoke_browser_bindings_for_origin_rebind(
                installation_id=INSTALLATION_ID, storage_provider=self.store
            ),
            17,
        )
        reopened = self.reopen()
        for binding in bindings:
            current = reopened.get(binding.binding_id)
            self.assertFalse(current.active)
            self.assertEqual(current.revocation_reason_code, "origin_rebound")
        self.assertTrue(reopened.get(other.binding_id).active)
        self.assertEqual(
            revoke_browser_bindings_for_origin_rebind(
                installation_id=INSTALLATION_ID, storage_provider=reopened
            ),
            0,
        )

    def test_origin_rebind_stops_after_uncertain_revocation_without_repeating_it(self):
        from unittest.mock import patch

        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        bindings = [
            self.store.register(self.registration(), active_binding_limit=16).binding
            for _ in range(2)
        ]
        revoke = self.store.revoke

        def uncertain(value):
            revoke(value)
            raise TransactionCommitOutcomeUnknownError("acknowledgement unavailable")

        with patch.object(self.store, "revoke", side_effect=uncertain) as call:
            with self.assertRaises(TransactionCommitOutcomeUnknownError):
                revoke_browser_bindings_for_origin_rebind(
                    installation_id=INSTALLATION_ID, storage_provider=self.store
                )
            self.assertEqual(call.call_count, 1)
        self.assertEqual(
            sum(self.reopen().get(binding.binding_id).active for binding in bindings), 1
        )

    def test_restart_preserves_registration_revocation_and_observation(self):
        registration = self.registration()
        first = self.store.register(registration, active_binding_limit=16)
        self.store = self.reopen()
        self.assertEqual(self.store.get(registration.binding_id), first.binding)
        self.assertFalse(self.store.register(registration, active_binding_limit=16).created)
        self.store.record_last_used(binding_id=registration.binding_id)
        self.assertIsNotNone(self.store.get(registration.binding_id).last_used_at)
        revocation = LocalShellBrowserBindingRevocation(
            registration.binding_id, REVOCATION_REQUEST_ID, "user_requested"
        )
        revoked = self.store.revoke(revocation)
        self.store = self.reopen()
        self.assertEqual(self.store.get(registration.binding_id), revoked.binding)
        self.assertFalse(self.store.revoke(revocation).created)
        self.assertFalse(
            self.store.is_active(
                registration.binding_id, installation_id=INSTALLATION_ID, shell_origin=SHELL_ORIGIN
            )
        )
        self.store.record_last_used(binding_id=registration.binding_id)
        self.assertEqual(self.store.get(registration.binding_id), revoked.binding)

    def test_deleted_projection_rejects_authority_and_explicit_rebuild_recovers(self):
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        registration = self.registration()
        self.store.register(registration, active_binding_limit=16)
        self.sql("DELETE FROM local_shell_browser_bindings")
        for read in (
            lambda: self.store.get(registration.binding_id),
            lambda: self.store.get_by_registration_request(registration.registration_request_id),
            lambda: self.store.list_for_installation(INSTALLATION_ID),
            lambda: self.store.register(registration, active_binding_limit=16),
        ):
            with self.assertRaises(BindingStoreError):
                read()
        self.assertEqual(self.store.rebuild_projection(), 1)
        self.assertTrue(self.store.get(registration.binding_id).active)

    def test_concurrent_registrations_enforce_one_transactional_quota(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        barrier = Barrier(2)

        def register(value):
            barrier.wait(timeout=5)
            try:
                return self.reopen().register(value, active_binding_limit=1).created
            except BindingQuotaExceededError:
                return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(register, (self.registration(), self.registration())))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(self.store.list_for_installation(INSTALLATION_ID)), 1)

    def test_lost_commit_ack_remains_unknown_and_explicit_readback_finds_single_commit(self):
        from contextlib import contextmanager
        from importlib import import_module
        from unittest.mock import patch

        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        adapter = import_module(self.adapter_module)
        registration = self.registration()

        class LostAck:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, statement, *args, **kwargs):
                result = self.connection.execute(statement, *args, **kwargs)
                if statement == "COMMIT":
                    raise RuntimeError("injected lost commit acknowledgement")
                return result

        target = "ordinary_connection" if self.engine == "sqlite" else "runtime_connection"
        original = getattr(adapter, target)

        @contextmanager
        def mocked(*args, **kwargs):
            with original(*args, **kwargs) as connection:
                yield LostAck(connection)

        with (
            patch.object(adapter, target, mocked),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.store.register(registration, active_binding_limit=16)
        self.assertTrue(self.reopen().get(registration.binding_id).active)
        self.assertEqual(len(self.store.list_for_installation(INSTALLATION_ID)), 1)
        self.assertEqual(
            len(
                self.sql(
                    "SELECT id FROM events WHERE event_type = %s", (BINDING_REGISTERED_EVENT_TYPE,)
                )
            ),
            1,
        )

    def test_bad_canonical_transition_aborts_rebuild_without_deleting_old_projection(self):
        from branespace.kernel.domain.governance.http_command_authority import BINDING_EVENT_SOURCE
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        registration = self.registration()
        self.store.register(registration, active_binding_limit=16)
        before = self.sql("SELECT * FROM local_shell_browser_bindings")
        self.append_event(
            event_type=BINDING_REVOKED_EVENT_TYPE,
            source=BINDING_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={"schema_version": True, "binding_id": registration.binding_id},
        )
        with self.assertRaises(BindingStoreError):
            self.store.rebuild_projection()
        self.assertEqual(self.sql("SELECT * FROM local_shell_browser_bindings"), before)
        with self.assertRaises(BindingStoreError):
            self.store.get(registration.binding_id)


class SQLiteNativeBrowserBindingTests(NativeBrowserBindingContract, unittest.TestCase):
    engine = "sqlite"
    adapter_module = "branespace.data_layer.sqlite.governance.local_shell_browser_bindings.store"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app_home = sqlite_schema_home(self.root)
        self.store = self.reopen()

    def reopen(self):
        return SQLiteLocalShellBrowserBindingStore(database_path(self.app_home))

    def raw(self, action):
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            return action(connection, "?")

    def sql(self, statement, values=()):
        return self.raw(
            lambda connection, marker: [
                dict(row)
                for row in connection.execute(statement.replace("%s", marker), values).fetchall()
            ]
        )

    def append_event(self, **values):
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        def append(connection, _):
            with SQLiteUnitOfWork(connection).transaction():
                SQLiteEventStore(connection).append(**values)

        self.raw(append)


class PostgreSQLNativeBrowserBindingTests(
    NativeBrowserBindingContract, native_fixture.PostgreSQLRestoreFixture
):
    engine = "postgresql"
    adapter_module = "branespace.data_layer.postgresql.governance.identity.browser_bindings"

    def test_unconfirmed_read_cleanup_withholds_browser_binding(self):
        assert_unconfirmed_binding_read_withheld(self, self.store)

    def test_selected_current_read_keeps_exact_revision_and_canonical_binding(self):
        from dataclasses import replace

        from branespace.kernel.domain.substrate.storage import CoreStorageRevision
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        binding = self.store.register(self.registration(), active_binding_limit=16).binding
        self.store._expected_revision = CoreStorageRevision(
            self.identity, 1, "2" * 64, self.identity.bootstrap_digest
        )
        self.assertEqual(self.store.get(binding.binding_id), binding)
        self.assertEqual(
            self.store.get_by_registration_request(binding.registration_request_id), binding
        )
        self.store._expected_revision = replace(self.store._expected_revision, revision=2)
        with self.assertRaises(BindingStoreError):
            self.store.get(binding.binding_id)

    def setUp(self):
        super().setUp()
        self.store = self.reopen()

    def reopen(self):
        from branespace.data_layer.postgresql.governance.identity.browser_bindings import (
            PostgreSQLLocalShellBrowserBindingStore,
        )

        return PostgreSQLLocalShellBrowserBindingStore(self.runtime, self.identity.store_id)

    def raw(self, action):
        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            return action(connection, "%s")

    def sql(self, statement, values=()):
        def execute(connection, _):
            result = connection.execute(statement, values)
            return result.fetchall() if result.description is not None else []

        return self.raw(execute)

    def append_event(self, **values):
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        def append(connection, _):
            transactions = PostgreSQLUnitOfWork(connection)
            with transactions.transaction():
                PostgreSQLEventStore(connection, transactions).append(**values)

        self.raw(append)

    def test_expected_store_identity_is_required_and_mismatch_denies_access(self):
        from uuid import uuid4

        from branespace.data_layer.postgresql.governance.identity.browser_bindings import (
            PostgreSQLLocalShellBrowserBindingStore,
        )
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        with self.assertRaises(ValueError):
            PostgreSQLLocalShellBrowserBindingStore(self.runtime, None)
        binding = self.store.register(self.registration(), active_binding_limit=16).binding
        wrong = PostgreSQLLocalShellBrowserBindingStore(self.runtime, str(uuid4()))
        with self.assertRaises(BindingStoreError):
            wrong.get(binding.binding_id)
        with self.assertRaises(BindingStoreError):
            wrong.revoke(
                LocalShellBrowserBindingRevocation(
                    binding.binding_id, REVOCATION_REQUEST_ID, "key_lost"
                )
            )
        self.assertTrue(self.store.get(binding.binding_id).active)

    def test_restored_history_never_revives_browser_authority_even_with_exact_pin(self):
        from branespace.data_layer.postgresql.governance.identity.browser_bindings import (
            PostgreSQLLocalShellBrowserBindingStore,
        )
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        binding = self.store.register(self.registration(), active_binding_limit=16).binding
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        transition = self.transition(history, departed)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            lease.transaction() as (_session, scope),
        ):
            current = lease.publish_history(transition, scope=scope)
        for pinned in (history, current):
            store = PostgreSQLLocalShellBrowserBindingStore(
                self.runtime, self.identity.store_id, expected_history=pinned
            )
            with self.assertRaises(BindingStoreError):
                store.get(binding.binding_id)

    def test_initial_only_store_rejects_history_enrollment_until_exact_pin(self):
        from branespace.data_layer.postgresql.governance.identity.browser_bindings import (
            PostgreSQLLocalShellBrowserBindingStore,
        )
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        binding = self.store.register(self.registration(), active_binding_limit=16).binding
        history = self.enroll()
        with self.assertRaises(BindingStoreError):
            self.store.get(binding.binding_id)
        pinned = PostgreSQLLocalShellBrowserBindingStore(
            self.runtime, self.identity.store_id, expected_history=history
        )
        self.assertEqual(pinned.get(binding.binding_id), binding)


def assert_unconfirmed_binding_read_withheld(case, store):
    """Lose only the acknowledgement after successful physical native cleanup."""
    from contextlib import contextmanager
    from importlib import import_module
    from unittest.mock import patch

    from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

    binding = store.register(_registration(), active_binding_limit=16).binding
    adapter = import_module(type(store).__module__)
    if ".sqlserver." in adapter.__name__:
        target, name = type(store._connections), "borrow"
    else:
        target = adapter
        name = (
            "runtime_session"
            if ".mysql." in adapter.__name__
            else "open_connection"
            if ".oracle." in adapter.__name__
            else "runtime_connection"
        )
    original = getattr(target, name)

    @contextmanager
    def lose_release(*args, **kwargs):
        with original(*args, **kwargs) as value:
            yield value
        case.assertTrue(kwargs["cleanup_receipt"].confirmed)
        kwargs["cleanup_receipt"].confirmed = False

    with patch.object(target, name, lose_release), case.assertRaises(BindingStoreError):
        store.get(binding.binding_id)


if __name__ == "__main__":
    unittest.main()
