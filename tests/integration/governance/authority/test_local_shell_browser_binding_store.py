from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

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
        initialize_database(self.app_home)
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
            app_home=self.app_home,
            installation_id=INSTALLATION_ID,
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


if __name__ == "__main__":
    unittest.main()
