from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.governance.local_access.browser_bindings import (
    revoke_browser_bindings_for_origin_rebind,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    BINDING_REGISTERED_EVENT_TYPE,
    BINDING_REVOKED_EVENT_TYPE,
    BindingConflictError,
    BindingQuotaExceededError,
    LocalShellBrowserBindingRegistration,
    LocalShellBrowserBindingRevocation,
    SQLiteLocalShellBrowserBindingStore,
)
from tests.integration.substrate.restore.native import fixture as native_fixture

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
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.app_home = ensure_home(Path(self.temporary.name) / ".branespace")
        initialize_selected_core(self.app_home)
        self.store = SQLiteLocalShellBrowserBindingStore(database_path(self.app_home))

    def test_registration_is_one_transaction_and_exact_retry_is_idempotent(self) -> None:
        registration = _registration()

        first = self.store.register(registration, active_binding_limit=16)
        duplicate = self.store.register(registration, active_binding_limit=16)

        self.assertTrue(first.created)
        self.assertFalse(duplicate.created)
        self.assertEqual(first.binding, duplicate.binding)
        self.assertEqual(first.binding.lifecycle_state, "active")
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            events = connection.execute(
                "SELECT event_type, actor_id, source, payload_json FROM events "
                "WHERE event_type = ?",
                (BINDING_REGISTERED_EVENT_TYPE,),
            ).fetchall()
            brane = connection.execute(
                "SELECT brane_type, source_event_id FROM branes WHERE id = ?",
                (BINDING_BRANE_ID,),
            ).fetchone()
            rows = connection.execute(
                "SELECT binding_id, last_used_at FROM local_shell_browser_bindings"
            ).fetchall()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["actor_id"], "local.node.operator")
        self.assertEqual(events[0]["source"], "kernel.local_shell_browser_bindings")
        self.assertEqual(brane["brane_type"], "kernel.local_shell_browser_binding.v1")
        self.assertEqual(brane["source_event_id"], first.binding.registered_event_id)
        self.assertEqual(
            [(row["binding_id"], row["last_used_at"]) for row in rows], [(BINDING_ID, None)]
        )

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

    def test_conflicting_idempotency_identity_and_transactional_quota_fail_closed(self) -> None:
        self.store.register(_registration(), active_binding_limit=1)

        with self.assertRaises(BindingConflictError):
            self.store.register(
                _registration(binding_id="20000000-0000-4000-8000-000000000001"),
                active_binding_limit=2,
            )
        with self.assertRaises(BindingQuotaExceededError):
            self.store.register(
                _registration(
                    binding_id="20000000-0000-4000-8000-000000000002",
                    binding_brane_id="20000000-0000-4000-8000-000000000003",
                    registration_request_id="20000000-0000-4000-8000-000000000004",
                    registration_grant_id="20000000-0000-4000-8000-000000000005",
                ),
                active_binding_limit=1,
            )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM local_shell_browser_bindings").fetchone()[
                    0
                ],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM events WHERE event_type = ?",
                    (BINDING_REGISTERED_EVENT_TYPE,),
                ).fetchone()[0],
                1,
            )

    def test_revocation_is_terminal_and_exact_retry_has_no_second_event(self) -> None:
        self.store.register(_registration(), active_binding_limit=16)
        revocation = LocalShellBrowserBindingRevocation(
            binding_id=BINDING_ID,
            revocation_request_id=REVOCATION_REQUEST_ID,
            reason_code="user_requested",
        )

        first = self.store.revoke(revocation)
        duplicate = self.store.revoke(revocation)

        self.assertTrue(first.created)
        self.assertFalse(duplicate.created)
        self.assertEqual(first.binding.lifecycle_state, "revoked")
        self.assertEqual(first.binding, duplicate.binding)
        with self.assertRaises(BindingConflictError):
            self.store.revoke(
                LocalShellBrowserBindingRevocation(
                    binding_id=BINDING_ID,
                    revocation_request_id="30000000-0000-4000-8000-000000000001",
                    reason_code="key_lost",
                )
            )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM events WHERE event_type = ?",
                    (BINDING_REVOKED_EVENT_TYPE,),
                ).fetchone()[0],
                1,
            )

    def test_projection_rebuild_replays_events_and_discards_observational_last_use(self) -> None:
        registered = self.store.register(_registration(), active_binding_limit=16).binding
        self.store.record_last_used(binding_id=BINDING_ID)
        revoked = self.store.revoke(
            LocalShellBrowserBindingRevocation(
                binding_id=BINDING_ID,
                revocation_request_id=REVOCATION_REQUEST_ID,
                reason_code="origin_rebound",
            )
        ).binding
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            connection.execute("DELETE FROM local_shell_browser_bindings")

        rebuilt = self.store.rebuild_projection()

        self.assertEqual(rebuilt, 1)
        binding = self.store.get(BINDING_ID)
        assert binding is not None
        self.assertEqual(binding.lifecycle_state, "revoked")
        self.assertEqual(binding.registered_event_id, registered.registered_event_id)
        self.assertEqual(binding.revoked_event_id, revoked.revoked_event_id)
        self.assertIsNone(binding.last_used_at)

    def test_offline_origin_rebind_revokes_only_this_installation(self) -> None:
        self.store.register(_registration(), active_binding_limit=16)
        self.store.register(
            _registration(
                binding_id="20000000-0000-4000-8000-000000000001",
                binding_brane_id="20000000-0000-4000-8000-000000000002",
                installation_id="20000000-0000-4000-8000-000000000003",
                registration_request_id="20000000-0000-4000-8000-000000000004",
                registration_grant_id="20000000-0000-4000-8000-000000000005",
            ),
            active_binding_limit=16,
        )

        revoked = revoke_browser_bindings_for_origin_rebind(
            installation_id=INSTALLATION_ID,
            storage_provider=self.store,
        )

        self.assertEqual(revoked, 1)
        old_origin = self.store.get(BINDING_ID)
        other_installation = self.store.get("20000000-0000-4000-8000-000000000001")
        assert old_origin is not None
        assert other_installation is not None
        self.assertEqual(old_origin.lifecycle_state, "revoked")
        self.assertEqual(old_origin.revocation_reason_code, "origin_rebound")
        self.assertTrue(other_installation.active)

    def test_bounded_inventory_keeps_active_bindings_ahead_of_revoked_history(self) -> None:
        for index in range(1, 18):
            suffix = f"{index:012d}"
            binding_id = f"30000000-0000-4000-8000-{suffix}"
            self.store.register(
                _registration(
                    binding_id=binding_id,
                    binding_brane_id=f"31000000-0000-4000-8000-{suffix}",
                    registration_request_id=f"32000000-0000-4000-8000-{suffix}",
                    registration_grant_id=f"33000000-0000-4000-8000-{suffix}",
                ),
                active_binding_limit=16,
            )
            if index < 17:
                self.store.revoke(
                    LocalShellBrowserBindingRevocation(
                        binding_id=binding_id,
                        revocation_request_id=(f"34000000-0000-4000-8000-{suffix}"),
                        reason_code="user_requested",
                    )
                )

        inventory = self.store.list_for_installation(INSTALLATION_ID, limit=16)

        self.assertEqual(len(inventory), 16)
        self.assertEqual(inventory[0].binding_id, "30000000-0000-4000-8000-000000000017")
        self.assertTrue(inventory[0].active)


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

    def test_origin_rebind_rejects_corrupt_active_projection_beyond_first_page(self):
        from branespace.app.services.governance.local_access.browser_bindings import (
            BrowserBindingOriginRebindError,
        )

        bindings = [
            self.store.register(self.registration(), active_binding_limit=32).binding
            for _ in range(17)
        ]
        self.sql(
            "DELETE FROM local_shell_browser_bindings WHERE binding_id = %s",
            (bindings[0].binding_id,),
        )
        with self.assertRaises(BrowserBindingOriginRebindError):
            revoke_browser_bindings_for_origin_rebind(
                installation_id=INSTALLATION_ID, storage_provider=self.store
            )
        self.assertEqual(
            self.sql("SELECT id FROM events WHERE event_type = %s", (BINDING_REVOKED_EVENT_TYPE,)),
            [],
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

    def test_canonical_revoke_missing_from_projection_never_authenticates(self):
        from branespace.kernel.domain.governance.http_command_authority import (
            BINDING_EVENT_SOURCE,
            revocation_payload,
        )
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        registration = self.registration()
        binding = self.store.register(registration, active_binding_limit=16).binding
        self.append_event(
            event_type=BINDING_REVOKED_EVENT_TYPE,
            source=BINDING_EVENT_SOURCE,
            actor_id=binding.actor_id,
            payload=revocation_payload(
                LocalShellBrowserBindingRevocation(
                    binding.binding_id, REVOCATION_REQUEST_ID, "key_lost"
                ),
                binding_brane_id=binding.binding_brane_id,
                prior_lifecycle_event_id=binding.latest_lifecycle_event_id,
            ),
        )
        with self.assertRaises(BindingStoreError):
            self.store.is_active(
                binding.binding_id, installation_id=INSTALLATION_ID, shell_origin=SHELL_ORIGIN
            )
        self.assertEqual(self.store.rebuild_projection(), 1)
        self.assertFalse(self.store.get(binding.binding_id).active)

    def test_projection_public_key_substitution_is_rejected(self):
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        binding = self.store.register(self.registration(), active_binding_limit=16).binding

        # Rebuild may delete derived rows, so absence of a delete trigger is intentional.
        # Reinserted authority must nevertheless match its immutable canonical source.
        def corrupt(connection, marker):
            rows = connection.execute("SELECT * FROM local_shell_browser_bindings").fetchall()
            value = dict(rows[0])
            value["public_spki_base64url"] = "B" * 122
            connection.execute("DELETE FROM local_shell_browser_bindings")
            columns = tuple(value)
            connection.execute(
                "INSERT INTO local_shell_browser_bindings ("
                + ",".join(columns)
                + ") VALUES ("
                + ",".join([marker] * len(columns))
                + ")",
                tuple(value.values()),
            )

        self.raw(corrupt)
        with self.assertRaises(BindingStoreError):
            self.store.get(binding.binding_id)
        self.assertEqual(self.store.rebuild_projection(), 1)
        self.assertEqual(self.store.get(binding.binding_id).public_spki_base64url, PUBLIC_SPKI)

    def test_registration_failure_rolls_back_both_canonical_event_and_brane(self):
        from unittest.mock import patch

        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        registration = self.registration()
        before = self.sql("SELECT COUNT(*) AS count FROM events")[0]["count"]
        with (
            patch(
                self.adapter_module + "._insert_registration",
                side_effect=BindingStoreError("injected"),
            ),
            self.assertRaises(BindingStoreError),
        ):
            self.store.register(registration, active_binding_limit=16)
        self.assertEqual(self.sql("SELECT COUNT(*) AS count FROM events")[0]["count"], before)
        self.assertEqual(
            self.sql("SELECT id FROM branes WHERE id = %s", (registration.binding_brane_id,)), []
        )
        self.assertIsNone(self.store.get(registration.binding_id))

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

    def test_registration_identities_conflict_and_active_inventory_precedes_history(self):
        from dataclasses import replace
        from uuid import uuid4

        registration = self.registration()
        self.store.register(registration, active_binding_limit=16)
        with self.assertRaises(BindingConflictError):
            self.store.register(
                replace(registration, binding_id=str(uuid4())), active_binding_limit=16
            )
        self.store.revoke(
            LocalShellBrowserBindingRevocation(
                registration.binding_id, str(uuid4()), "user_requested"
            )
        )
        active = self.registration()
        self.store.register(active, active_binding_limit=1)
        inventory = self.store.list_for_installation(INSTALLATION_ID, limit=1)
        self.assertEqual([item.binding_id for item in inventory], [active.binding_id])
        self.assertEqual(
            len(
                self.sql(
                    "SELECT id FROM events WHERE event_type = %s", (BINDING_REGISTERED_EVENT_TYPE,)
                )
            ),
            2,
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

    def test_native_constraints_preserve_identity_and_terminal_revocation(self):
        import sqlite3

        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        registration = self.registration()
        self.store.register(registration, active_binding_limit=16)
        with self.assertRaises((sqlite3.Error, ConversationStorageError)):
            self.sql(
                "UPDATE local_shell_browser_bindings SET public_spki_base64url = %s", ("B" * 122,)
            )
        self.store.revoke(
            LocalShellBrowserBindingRevocation(
                registration.binding_id, REVOCATION_REQUEST_ID, "user_requested"
            )
        )
        with self.assertRaises((sqlite3.Error, ConversationStorageError)):
            self.sql(
                "UPDATE local_shell_browser_bindings SET last_used_at = %s",
                ("2026-10-06T00:00:00.000Z",),
            )

    def test_ordinary_authority_operations_do_not_replay_unrelated_retired_history(self):
        from unittest.mock import patch
        from uuid import uuid4

        from branespace.kernel.domain.governance.http_command_authority import BINDING_EVENT_SOURCE

        retired = self.registration(installation_id=str(uuid4()))
        self.store.register(retired, active_binding_limit=16)
        self.store.revoke(
            LocalShellBrowserBindingRevocation(retired.binding_id, str(uuid4()), "user_requested")
        )
        # This unrelated corrupt transition remains repair work for its own target.
        self.append_event(
            event_type=BINDING_REVOKED_EVENT_TYPE,
            source=BINDING_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={"binding_id": retired.binding_id, "schema_version": True},
        )
        registration = self.registration()
        with patch(
            self.adapter_module + "._canonical_bindings",
            side_effect=AssertionError("global replay on ordinary path"),
        ):
            binding = self.store.register(registration, active_binding_limit=16).binding
            self.assertEqual(self.store.get(binding.binding_id), binding)
            self.assertEqual(
                self.store.get_by_registration_request(registration.registration_request_id),
                binding,
            )
            self.assertTrue(
                self.store.is_active(
                    binding.binding_id, installation_id=INSTALLATION_ID, shell_origin=SHELL_ORIGIN
                )
            )
            self.assertEqual(self.store.list_for_installation(INSTALLATION_ID), (binding,))
            self.store.record_last_used(binding_id=binding.binding_id)
            self.assertTrue(
                self.store.revoke(
                    LocalShellBrowserBindingRevocation(binding.binding_id, str(uuid4()), "key_lost")
                ).created
            )

    def test_reused_canonical_registration_grant_denies_exact_target(self):
        from branespace.kernel.domain.governance.http_command_authority import (
            BINDING_EVENT_SOURCE,
            registration_payload,
        )
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        registration = self.registration()
        self.store.register(registration, active_binding_limit=16)
        self.append_event(
            event_type=BINDING_REGISTERED_EVENT_TYPE,
            source=BINDING_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=registration_payload(
                self.registration(registration_grant_id=registration.registration_grant_id)
            ),
        )
        with self.assertRaises(BindingStoreError):
            self.store.get(registration.binding_id)
        with self.assertRaises(BindingStoreError):
            self.store.get_by_registration_request(registration.registration_request_id)

    def test_exact_authority_lookup_uses_native_binding_identity_index(self):
        registration = self.registration()
        self.store.register(registration, active_binding_limit=16)

        def explain(connection, marker):
            if self.engine == "sqlite":
                result = connection.execute(
                    "EXPLAIN QUERY PLAN SELECT * FROM events WHERE event_type = ? "
                    "AND json_extract(payload_json, '$.binding_id') = ? ORDER BY sequence LIMIT 2",
                    (BINDING_REGISTERED_EVENT_TYPE, registration.binding_id),
                ).fetchall()
                return str([dict(row) for row in result])
            connection.execute("SET enable_seqscan = off")
            result = connection.execute(
                "EXPLAIN (FORMAT JSON) SELECT * FROM events WHERE event_type = %s "
                "AND (payload_json::jsonb->>'binding_id') COLLATE \"C\" = %s ORDER BY sequence LIMIT 2",
                (BINDING_REGISTERED_EVENT_TYPE, registration.binding_id),
            ).fetchall()
            return str(result)

        self.assertIn(
            "local_node_event_lookup"
            if self.engine == "sqlite"
            else "shell_binding_registered_binding_id_idx",
            self.raw(explain),
        )


class SQLiteNativeBrowserBindingTests(NativeBrowserBindingContract, unittest.TestCase):
    engine = "sqlite"
    adapter_module = "branespace.data_layer.sqlite.governance.local_shell_browser_bindings.store"

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.app_home = ensure_home(Path(self.temporary.name) / ".branespace")
        initialize_database(self.app_home)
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

    def test_selected_identity_is_rechecked_for_each_operation(self):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.kernel.ports.governance.browser_bindings import BindingStoreError

        home = ensure_home(Path(self.temporary.name) / "selected-home")
        initialize_selected_core(home)
        selected = self.enterContext(select_core_storage(home))
        store = selected.browser_binding_storage()
        binding = store.register(self.registration(), active_binding_limit=16).binding
        store._expected_identity = replace(selected.binding.identity, store_id=str(uuid4()))
        with self.assertRaises(BindingStoreError):
            store.get(binding.binding_id)
        with self.assertRaises(BindingStoreError):
            store.revoke(
                LocalShellBrowserBindingRevocation(
                    binding.binding_id, REVOCATION_REQUEST_ID, "key_lost"
                )
            )
        reopened = self.enterContext(select_core_storage(home))
        self.assertTrue(reopened.browser_binding_storage().get(binding.binding_id).active)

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
