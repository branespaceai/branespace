"""Fresh native pairing after personal restoration cannot revive prior browser authority."""

import hmac
import os
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.local_access.browser_bindings import (
    BrowserBindingAuthorityCoordinator,
    BrowserBindingAuthorityGate,
    BrowserBindingProtocolError,
    RegistrationChallengeRequest,
    RegistrationProof,
    RenewalChallengeRequest,
    RenewalProof,
    decode_canonical_base64url,
    encode_canonical_base64url,
)
from branespace.app.services.governance.local_access.shell_authority_handoff import (
    InMemoryShellAuthorityHandoffCommand,
)
from branespace.app.services.governance.local_access.trusted_shell_launch import (
    TrustedShellLaunchIssuer,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    BINDING_CREDENTIAL_SCHEMA,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.browser_bindings import (
    BindingConflictError,
    BindingNotFoundError,
    BindingProjectionError,
    BindingQuotaExceededError,
    BindingStoreError,
)
from tests.integration.governance.authority import (
    test_local_shell_browser_binding_store as bindings,
)
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore


@unittest.skipUnless(os.name == "posix", "personal recovery currently requires POSIX custody")
class PersonalBrowserRecoveryTests(unittest.TestCase):
    setUp = restore.SQLitePersonalRestoreTests.setUp
    create = restore.SQLitePersonalRestoreTests.create
    prepare = restore.SQLitePersonalRestoreTests.prepare
    apply = restore.SQLitePersonalRestoreTests.apply

    def store(self):
        return select_core_storage(self.home).browser_binding_storage()

    def registration(self):
        return bindings._registration(
            binding_id=str(uuid4()),
            binding_brane_id=str(uuid4()),
            registration_request_id=str(uuid4()),
            registration_grant_id=str(uuid4()),
        )

    def restore_before_revocation(self):
        registration = self.registration()
        self.store().register(registration, active_binding_limit=1)
        self.create()
        self.store().revoke(
            bindings.LocalShellBrowserBindingRevocation(
                binding_id=registration.binding_id,
                revocation_request_id=str(uuid4()),
                reason_code="user_requested",
            )
        )
        self.apply(self.prepare())
        return registration

    def test_old_binding_cannot_renew_or_consume_fresh_pairing_quota(self):
        old = self.restore_before_revocation()
        store = self.store()
        self.assertIsNone(store.get(old.binding_id))
        self.assertIsNone(store.get_by_registration_request(old.registration_request_id))
        self.assertFalse(
            store.is_active(
                old.binding_id, installation_id=old.installation_id, shell_origin=old.shell_origin
            )
        )
        self.assertEqual(store.list_for_installation(old.installation_id), ())
        with self.assertRaises(BindingConflictError):
            store.register(old, active_binding_limit=1)
        fresh = self.registration()
        result = store.register(fresh, active_binding_limit=1)
        self.assertTrue(result.created)
        self.assertTrue(
            store.is_active(
                fresh.binding_id,
                installation_id=fresh.installation_id,
                shell_origin=fresh.shell_origin,
            )
        )
        self.assertEqual(
            [item.binding_id for item in store.list_for_installation(fresh.installation_id)],
            [fresh.binding_id],
        )
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT lifecycle_state FROM local_shell_browser_bindings WHERE binding_id = ?",
                    (old.binding_id,),
                ).fetchone()[0],
                "active",
            )

    def test_old_registration_identifiers_cannot_be_reused(self):
        old = self.restore_before_revocation()
        store = self.store()
        for field in (
            "binding_id",
            "binding_brane_id",
            "registration_request_id",
            "registration_grant_id",
        ):
            with self.subTest(field=field), self.assertRaises(BindingConflictError):
                store.register(
                    replace(self.registration(), **{field: getattr(old, field)}),
                    active_binding_limit=1,
                )
        self.assertEqual(store.list_for_installation(old.installation_id), ())

    def test_rebuild_preserves_history_without_reviving_authority(self):
        old = self.restore_before_revocation()
        store = self.store()
        fresh = self.registration()
        store.register(fresh, active_binding_limit=1)
        self.assertFalse(store.register(fresh, active_binding_limit=1).created)
        store.record_last_used(binding_id=old.binding_id)
        with self.assertRaises(BindingNotFoundError):
            store.revoke(
                bindings.LocalShellBrowserBindingRevocation(
                    old.binding_id, str(uuid4()), "user_requested"
                )
            )
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT last_used_at FROM local_shell_browser_bindings WHERE binding_id = ?",
                    (old.binding_id,),
                ).fetchone()[0]
            )
        self.assertEqual(store.rebuild_projection(), 2)
        self.assertIsNone(store.get(old.binding_id))
        self.assertTrue(store.get(fresh.binding_id).active)
        with self.assertRaises(BindingQuotaExceededError):
            store.register(self.registration(), active_binding_limit=1)
        store.revoke(
            bindings.LocalShellBrowserBindingRevocation(
                fresh.binding_id, str(uuid4()), "user_requested"
            )
        )
        self.assertEqual(store.rebuild_projection(), 2)
        self.assertFalse(store.get(fresh.binding_id).active)
        self.assertIsNone(store.get(old.binding_id))
        self.assertEqual(
            [item.binding_id for item in store.list_for_installation(fresh.installation_id)],
            [fresh.binding_id],
        )

    def test_current_projection_cannot_hide_from_quota_by_using_historical_event(self):
        old = self.restore_before_revocation()
        store = self.store()
        fresh = self.registration()
        store.register(fresh, active_binding_limit=1)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            value = dict(
                connection.execute(
                    "SELECT * FROM local_shell_browser_bindings WHERE binding_id = ?",
                    (fresh.binding_id,),
                ).fetchone()
            )
            value["registered_event_id"] = connection.execute(
                "SELECT registered_event_id FROM local_shell_browser_bindings WHERE binding_id = ?",
                (old.binding_id,),
            ).fetchone()[0]
            value["latest_lifecycle_event_id"] = value["registered_event_id"]
            connection.execute(
                "DELETE FROM local_shell_browser_bindings WHERE binding_id IN (?, ?)",
                (old.binding_id, fresh.binding_id),
            )
            connection.execute(
                "INSERT INTO local_shell_browser_bindings ("
                + ",".join(value)
                + ") VALUES ("
                + ",".join("?" for _ in value)
                + ")",
                tuple(value.values()),
            )
            connection.commit()
        for operation in (
            lambda: store.get(fresh.binding_id),
            lambda: store.list_for_installation(fresh.installation_id),
            lambda: store.register(self.registration(), active_binding_limit=1),
        ):
            with self.assertRaises(BindingProjectionError):
                operation()
        self.assertEqual(store.rebuild_projection(), 2)
        self.assertTrue(store.get(fresh.binding_id).active)
        self.assertIsNone(store.get(old.binding_id))

    def test_pre_restore_selection_cannot_adopt_new_history(self):
        initial_store = self.store()
        old = self.registration()
        initial_store.register(old, active_binding_limit=1)
        self.create()
        enrolled_store = self.store()
        self.apply(self.prepare())
        with self.assertRaises(BindingStoreError):
            initial_store.get(old.binding_id)
        with self.assertRaises(CoreStorageUnavailable):
            enrolled_store.get(old.binding_id)
        self.assertIsNone(self.store().get(old.binding_id))

    @contextmanager
    def authority(self):
        store = self.store()
        generation = str(uuid4())
        authority_scope = "test:personal-restore"
        gate = BrowserBindingAuthorityGate(
            store=store,
            installation_id=bindings.INSTALLATION_ID,
            shell_origin=bindings.SHELL_ORIGIN,
        )
        handoff = encode_canonical_base64url(os.urandom(32))
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=bindings.SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=authority_scope,
            handoff_code=handoff,
            binding_authority_validator=gate.allows,
        )
        issuer = TrustedShellLaunchIssuer(
            command_handoffs=InMemoryShellAuthorityHandoffCommand(
                authority_token="synthetic-test-authority", handoff_code="a" * 43
            ),
            presenter_handoffs=registry,
            launch_url_builder=lambda command, presenter: bindings.SHELL_ORIGIN,
        )
        coordinator = BrowserBindingAuthorityCoordinator(
            installation_id=bindings.INSTALLATION_ID,
            shell_origin=bindings.SHELL_ORIGIN,
            authority_scope=authority_scope,
            authority_token="synthetic-test-authority",
            host_generation_id=generation,
            supervisor_lifetime_id=str(uuid4()),
            store=store,
            presenter_registry=registry,
            authority_gate=gate,
            trusted_launch_issuer=issuer,
            active_binding_limit=1,
        )
        try:
            launch = registry.redeem(
                bootstrap=WebShellPresenterBootstrap(handoff_code=handoff),
                shell_origin=bindings.SHELL_ORIGIN,
                actor_id="local.node.operator",
                authority_scope=authority_scope,
                host_generation_id=generation,
            )
            yield SimpleNamespace(
                coordinator=coordinator,
                launch=launch,
                registry=registry,
                gate=gate,
                generation=generation,
            )
        finally:
            coordinator.close()
            issuer.close()
            registry.close()

    def pair(self, authority):
        private_key = ec.generate_private_key(ec.SECP256R1())
        binding_id = str(uuid4())
        challenge = authority.coordinator.create_registration_challenge(
            RegistrationChallengeRequest(
                binding_id=binding_id,
                registration_request_id=str(uuid4()),
                launch_presenter_session_id=authority.launch.presenter_session_id,
                credential_schema=BINDING_CREDENTIAL_SCHEMA,
                public_spki_base64url=encode_canonical_base64url(
                    private_key.public_key().public_bytes(
                        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
                    )
                ),
            )
        )
        signing_input = decode_canonical_base64url(challenge.signing_input_base64url)
        launch_key = decode_canonical_base64url(authority.launch.presenter_session_key)
        result = authority.coordinator.complete_registration(
            RegistrationProof(
                challenge_id=challenge.challenge_id,
                binding_id=binding_id,
                launch_presenter_session_id=authority.launch.presenter_session_id,
                ecdsa_signature_base64url=_sign(private_key, signing_input),
                launch_presenter_mac="hmac-sha256:"
                + hmac.digest(launch_key, signing_input, "sha256").hex(),
            )
        )
        self.assertTrue(result.created)
        self.assertTrue(authority.gate.allows(binding_id))
        return binding_id, private_key

    def renew(self, authority, binding_id, private_key):
        challenge = authority.coordinator.create_renewal_challenge(
            RenewalChallengeRequest(
                binding_id=binding_id,
                page_instance_id=str(uuid4()),
                renewal_request_id=str(uuid4()),
            )
        )
        result = authority.coordinator.complete_renewal(
            RenewalProof(
                challenge_id=challenge.challenge_id,
                binding_id=binding_id,
                ecdsa_signature_base64url=_sign(
                    private_key, decode_canonical_base64url(challenge.signing_input_base64url)
                ),
            )
        )
        self.assertEqual(result.authority_generation.generation_id, authority.generation)
        self.assertEqual(result.authority_generation.presenter_session.binding_id, binding_id)

    def test_real_pairing_and_renewal_after_native_restore_and_normal_restart(self):
        with self.authority() as before:
            old_id, old_key = self.pair(before)
            self.renew(before, old_id, old_key)
        self.create()
        self.store().revoke(
            bindings.LocalShellBrowserBindingRevocation(old_id, str(uuid4()), "user_requested")
        )
        self.apply(self.prepare())
        with self.authority() as recovered:
            self.assertFalse(recovered.gate.allows(old_id))
            with self.assertRaises(BrowserBindingProtocolError) as error:
                self.renew(recovered, old_id, old_key)
            self.assertEqual(error.exception.code, "not_found")
            fresh_id, fresh_key = self.pair(recovered)
            self.renew(recovered, fresh_id, fresh_key)
        with self.authority() as restarted:
            self.assertFalse(restarted.gate.allows(old_id))
            self.renew(restarted, fresh_id, fresh_key)


def _sign(private_key, signing_input):
    r, s = decode_dss_signature(private_key.sign(signing_input, ec.ECDSA(hashes.SHA256())))
    return encode_canonical_base64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
