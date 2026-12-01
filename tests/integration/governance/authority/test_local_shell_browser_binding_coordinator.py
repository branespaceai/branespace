from __future__ import annotations

import base64
import hmac
import secrets
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from branespace.app.services.governance.local_access.browser_bindings import (
    BrowserAuthorityGeneration,
    BrowserBindingAuthorityCoordinator,
    BrowserBindingAuthorityGate,
    BrowserBindingProtocolError,
    InventoryProof,
    ManagementChallengeRequest,
    PairingChallengeRequest,
    PairingProof,
    RegistrationChallengeRequest,
    RegistrationProof,
    RenewalChallengeRequest,
    RenewalProof,
    RenewalResult,
    RevocationProof,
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
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path, initialize_database
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    BINDING_CREDENTIAL_SCHEMA,
    SQLiteLocalShellBrowserBindingStore,
)

INSTALLATION_ID = "10000000-0000-4000-8000-000000000001"
HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000002"
SUPERVISOR_LIFETIME_ID = "10000000-0000-4000-8000-000000000009"
BINDING_ID = "10000000-0000-4000-8000-000000000003"
REGISTRATION_REQUEST_ID = "10000000-0000-4000-8000-000000000004"
LAUNCH_PRESENTER_ID = "10000000-0000-4000-8000-000000000005"
PAGE_INSTANCE_ID = "10000000-0000-4000-8000-000000000006"
RENEWAL_REQUEST_ID = "10000000-0000-4000-8000-000000000007"
PRESENTER_ID = "10000000-0000-4000-8000-000000000008"
SHELL_ORIGIN = "http://127.0.0.1:49152"
AUTHORITY_SCOPE = "app_home:/private/tmp/brane-home"
AUTHORITY_TOKEN = "current-process-bearer"
HANDOFF_CODE = encode_canonical_base64url(b"h" * 32)


class LocalShellBrowserBindingCoordinatorTests(unittest.TestCase):
    def test_same_store_active_binding_consumes_one_fresh_record(self):
        self._register_binding()
        with patch.object(self.store, "get", wraps=self.store.get) as get:
            first = self.coordinator._active_binding(BINDING_ID)
            self.assertEqual(get.call_count, 1)
            self.assertEqual(self.coordinator._active_binding(BINDING_ID), first)
            self.assertEqual(get.call_count, 2)
            self.assertTrue(self.gate.allows(BINDING_ID))
            self.assertEqual(get.call_count, 3)

    def test_observed_binding_preserves_gate_disable_and_foreign_store_path(self):
        self._register_binding()
        binding = self.store.get(BINDING_ID)
        with patch.object(self.store, "is_active", return_value=False) as active:
            self.assertFalse(self.gate._allows_observed(BINDING_ID, binding, store=object()))
            active.assert_called_once_with(
                BINDING_ID, installation_id=INSTALLATION_ID, shell_origin=SHELL_ORIGIN
            )
        self.assertFalse(self.gate._allows_observed(str(uuid4()), binding, store=self.store))
        self.assertFalse(self.gate._allows_observed(BINDING_ID, object(), store=self.store))
        self.gate.disable()
        with self.assertRaises(BrowserBindingProtocolError) as rejected:
            self.coordinator._active_binding(BINDING_ID)
        self.assertEqual(rejected.exception.code, "binding_revoked")

    def test_observed_binding_preserves_custom_gate_and_store_denials(self):
        self._register_binding()
        for target, method in ((self.gate, "allows"), (self.store, "is_active")):
            with (
                self.subTest(method=method),
                patch.object(target, method, return_value=False) as denial,
                self.assertRaises(BrowserBindingProtocolError) as rejected,
            ):
                self.coordinator._active_binding(BINDING_ID)
            self.assertEqual(rejected.exception.code, "binding_revoked")
            denial.assert_called_once()

        class DenyingStore(type(self.store)):
            def is_active(self, *args, **kwargs):
                return False

        denied_store = DenyingStore(database_path(self.app_home))
        self.coordinator._store = denied_store
        self.gate._store = denied_store
        with self.assertRaises(BrowserBindingProtocolError) as rejected:
            self.coordinator._active_binding(BINDING_ID)
        self.assertEqual(rejected.exception.code, "binding_revoked")

    def test_custom_gate_subclass_remains_ineligible_for_coordinator(self):
        class DenyingGate(BrowserBindingAuthorityGate):
            def allows(self, binding_id):
                return False

        gate = DenyingGate(
            store=self.store, installation_id=INSTALLATION_ID, shell_origin=SHELL_ORIGIN
        )
        with self.assertRaisesRegex(TypeError, "authority gate"):
            BrowserBindingAuthorityCoordinator(
                installation_id=INSTALLATION_ID,
                shell_origin=SHELL_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                authority_token=AUTHORITY_TOKEN,
                host_generation_id=HOST_GENERATION_ID,
                supervisor_lifetime_id=SUPERVISOR_LIFETIME_ID,
                store=self.store,
                presenter_registry=self.registry,
                authority_gate=gate,
            )

    def test_binding_revocation_during_signature_check_prevents_presenter_issuance(self):
        from branespace.kernel.ports.governance.browser_bindings import (
            LocalShellBrowserBindingRevocation,
        )

        self._register_binding()
        request = RenewalChallengeRequest(BINDING_ID, PAGE_INSTANCE_ID, RENEWAL_REQUEST_ID)
        with (
            patch(
                "branespace.app.services.governance.local_access.browser_bindings.coordinator._verify_ecdsa",
                side_effect=lambda *args: self.store.revoke(
                    LocalShellBrowserBindingRevocation(
                        binding_id=BINDING_ID,
                        revocation_request_id=str(uuid4()),
                        reason_code="user_requested",
                    )
                ),
            ),
            patch.object(InMemoryWebShellPresenterRegistry, "issue_binding_session") as issue,
            self.assertRaises(BrowserBindingProtocolError) as rejected,
        ):
            self._renew(request)
        self.assertEqual(rejected.exception.code, "binding_revoked")
        issue.assert_not_called()

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.app_home = ensure_home(Path(self.temporary.name) / ".branespace")
        initialize_database(self.app_home)
        self.store = SQLiteLocalShellBrowserBindingStore(database_path(self.app_home))
        self.monotonic = 100.0
        self.gate = BrowserBindingAuthorityGate(
            store=self.store,
            installation_id=INSTALLATION_ID,
            shell_origin=SHELL_ORIGIN,
        )
        presenter_ids = iter(
            (
                LAUNCH_PRESENTER_ID,
                "10000000-0000-4000-8000-000000000009",
                PRESENTER_ID,
            )
        )
        entropy_counter = iter(range(1, 32))

        def presenter_entropy(count: int) -> bytes:
            return bytes((next(entropy_counter),)) * count

        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            handoff_code=HANDOFF_CODE,
            monotonic_now=lambda: self.monotonic,
            utc_now=lambda: datetime(2026, 9, 5, 12, 0, 0, tzinfo=UTC),
            random_bytes=presenter_entropy,
            new_uuid=lambda: next(presenter_ids),
            binding_authority_validator=self.gate.allows,
        )
        self.launch_presenter = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        coordinator_ids = iter(f"20000000-0000-4000-8000-{index:012d}" for index in range(1, 33))
        self.command_handoffs = InMemoryShellAuthorityHandoffCommand(
            authority_token=AUTHORITY_TOKEN,
            handoff_code="a" * 43,
            now=lambda: self.monotonic,
        )
        issuer_ids = iter(f"30000000-0000-4000-8000-{index:012d}" for index in range(1, 17))
        self.launch_issuer = TrustedShellLaunchIssuer(
            command_handoffs=self.command_handoffs,
            presenter_handoffs=self.registry,
            launch_url_builder=lambda command, presenter: (
                f"{SHELL_ORIGIN}/#branespace_handoff={command}"
                f"&branespace_presenter_handoff={presenter}"
            ),
            monotonic_now=lambda: self.monotonic,
            utc_now=lambda: datetime(2026, 9, 5, 12, 0, 0, tzinfo=UTC),
            new_uuid=lambda: next(issuer_ids),
        )
        self.coordinator = BrowserBindingAuthorityCoordinator(
            installation_id=INSTALLATION_ID,
            shell_origin=SHELL_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
            authority_token=AUTHORITY_TOKEN,
            host_generation_id=HOST_GENERATION_ID,
            supervisor_lifetime_id=SUPERVISOR_LIFETIME_ID,
            store=self.store,
            presenter_registry=self.registry,
            authority_gate=self.gate,
            trusted_launch_issuer=self.launch_issuer,
            monotonic_now=lambda: self.monotonic,
            utc_now=lambda: datetime(2026, 9, 5, 12, 0, 0, 123456, tzinfo=UTC),
            random_bytes=lambda count: bytes(range(count)),
            new_uuid=lambda: next(coordinator_ids),
        )
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.public_spki = encode_canonical_base64url(
            self.private_key.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )

    def tearDown(self) -> None:
        self.coordinator.close()
        self.launch_issuer.close()
        self.registry.close()

    def test_dual_proof_registration_then_bearer_free_renewal_returns_one_generation(self) -> None:
        registration = RegistrationChallengeRequest(
            binding_id=BINDING_ID,
            registration_request_id=REGISTRATION_REQUEST_ID,
            launch_presenter_session_id=self.launch_presenter.presenter_session_id,
            credential_schema=BINDING_CREDENTIAL_SCHEMA,
            public_spki_base64url=self.public_spki,
        )
        challenge = self.coordinator.create_registration_challenge(registration)
        duplicate_challenge = self.coordinator.create_registration_challenge(registration)
        signing_input = decode_canonical_base64url(challenge.signing_input_base64url)
        launch_key = base64.urlsafe_b64decode(self.launch_presenter.presenter_session_key + "=")

        registered = self.coordinator.complete_registration(
            RegistrationProof(
                challenge_id=challenge.challenge_id,
                binding_id=BINDING_ID,
                launch_presenter_session_id=self.launch_presenter.presenter_session_id,
                ecdsa_signature_base64url=_sign(self.private_key, signing_input),
                launch_presenter_mac=(
                    f"hmac-sha256:{hmac.digest(launch_key, signing_input, 'sha256').hex()}"
                ),
            )
        )

        self.assertTrue(challenge.created)
        self.assertFalse(duplicate_challenge.created)
        self.assertEqual(challenge.challenge_id, duplicate_challenge.challenge_id)
        self.assertEqual(registered.binding_id, BINDING_ID)
        self.assertTrue(self.gate.allows(BINDING_ID))
        self.assertFalse(
            self.registry.launch_session_is_active(
                presenter_session_id=self.launch_presenter.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id="local.node.operator",
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
        )
        renewal = self.coordinator.create_renewal_challenge(
            RenewalChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id=PAGE_INSTANCE_ID,
                renewal_request_id=RENEWAL_REQUEST_ID,
            )
        )
        renewed = self.coordinator.complete_renewal(
            RenewalProof(
                challenge_id=renewal.challenge_id,
                binding_id=BINDING_ID,
                ecdsa_signature_base64url=_sign(
                    self.private_key,
                    decode_canonical_base64url(renewal.signing_input_base64url),
                ),
            )
        )

        self.assertEqual(renewed.authority_generation.authority_token, AUTHORITY_TOKEN)
        self.assertEqual(
            renewed.authority_generation.generation_id,
            HOST_GENERATION_ID,
        )
        self.assertEqual(
            renewed.authority_generation.supervisor_lifetime_id,
            SUPERVISOR_LIFETIME_ID,
        )

        self.assertEqual(
            renewed.authority_generation.presenter_session.binding_id,
            BINDING_ID,
        )
        self.assertEqual(
            renewed.authority_generation.presenter_session.page_instance_id,
            PAGE_INSTANCE_ID,
        )
        presenter_binding = self.registry.resolve_session(
            presenter_session_id=(
                renewed.authority_generation.presenter_session.presenter_session_id
            ),
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        assert presenter_binding is not None
        self.assertEqual(presenter_binding.browser_binding_id, BINDING_ID)

    def test_authority_generation_rejects_non_version_four_supervisor_lifetime(self) -> None:
        with self.assertRaisesRegex(ValueError, "identity is invalid"):
            BrowserAuthorityGeneration(
                generation_id=HOST_GENERATION_ID,
                supervisor_lifetime_id="10000000-0000-1000-8000-000000000009",
                authority_token=AUTHORITY_TOKEN,
                presenter_session=self.launch_presenter,
            )

    def test_challenge_is_burned_before_invalid_proof_verification(self) -> None:
        challenge = self.coordinator.create_registration_challenge(
            RegistrationChallengeRequest(
                binding_id=BINDING_ID,
                registration_request_id=REGISTRATION_REQUEST_ID,
                launch_presenter_session_id=self.launch_presenter.presenter_session_id,
                credential_schema=BINDING_CREDENTIAL_SCHEMA,
                public_spki_base64url=self.public_spki,
            )
        )
        invalid = RegistrationProof(
            challenge_id=challenge.challenge_id,
            binding_id=BINDING_ID,
            launch_presenter_session_id=self.launch_presenter.presenter_session_id,
            ecdsa_signature_base64url=encode_canonical_base64url(b"\x01" * 64),
            launch_presenter_mac="hmac-sha256:" + "0" * 64,
        )

        with self.assertRaises(BrowserBindingProtocolError) as first:
            self.coordinator.complete_registration(invalid)
        with self.assertRaises(BrowserBindingProtocolError) as replay:
            self.coordinator.complete_registration(invalid)

        self.assertEqual(first.exception.code, "proof_invalid")
        self.assertEqual(replay.exception.code, "challenge_consumed")
        self.assertIsNone(self.store.get(BINDING_ID))

    def test_failed_renewal_consumes_its_challenge_without_issuing_authority(self) -> None:
        from branespace.app.server.features.governance.local_access.composition import (
            _binding_error,
        )
        from branespace.app.services.governance.local_access.browser_bindings import (
            challenge_messages,
        )

        self._register_binding()
        original = self.store.get(BINDING_ID)
        self.assertIsNotNone(original)
        challenge = self.coordinator.create_renewal_challenge(
            RenewalChallengeRequest(BINDING_ID, PAGE_INSTANCE_ID, RENEWAL_REQUEST_ID)
        )
        proof = RenewalProof(challenge.challenge_id, BINDING_ID, "fixture:verifier-only")
        with (
            patch.object(
                challenge_messages,
                "verify_p256_p1363_signature",
                side_effect=challenge_messages.BrowserBindingProofInvalidError("fixture failure"),
            ) as verify,
            patch.object(InMemoryWebShellPresenterRegistry, "issue_binding_session") as issue,
        ):
            for status, code, message in (
                (401, "proof_invalid", "The browser-binding proof is invalid."),
                (409, "challenge_consumed", "The browser-binding challenge was already consumed."),
            ):
                with self.subTest(code=code):
                    with self.assertRaises(BrowserBindingProtocolError) as rejected:
                        self.coordinator.complete_renewal(proof)
                    public = _binding_error(rejected.exception)
                    self.assertEqual(public.status_code, status)
                    self.assertEqual(
                        public.payload,
                        {
                            "schema": "shell.browser_binding.error.v2",
                            "version": 2,
                            "code": code,
                            "message": message,
                            "retryable": False,
                        },
                    )
            verify.assert_called_once()
            issue.assert_not_called()
        reopened = SQLiteLocalShellBrowserBindingStore(database_path(self.app_home))
        self.assertEqual(reopened.get(BINDING_ID), original)

    def test_fresh_explicit_pairing_resumes_the_exact_pending_key(self) -> None:
        first_request = RegistrationChallengeRequest(
            binding_id=BINDING_ID,
            registration_request_id=REGISTRATION_REQUEST_ID,
            launch_presenter_session_id=self.launch_presenter.presenter_session_id,
            credential_schema=BINDING_CREDENTIAL_SCHEMA,
            public_spki_base64url=self.public_spki,
        )
        first_challenge = self.coordinator.create_registration_challenge(first_request)
        with self.assertRaises(BrowserBindingProtocolError) as failed:
            self.coordinator.complete_registration(
                RegistrationProof(
                    challenge_id=first_challenge.challenge_id,
                    binding_id=BINDING_ID,
                    launch_presenter_session_id=(self.launch_presenter.presenter_session_id),
                    ecdsa_signature_base64url=encode_canonical_base64url(b"\x01" * 64),
                    launch_presenter_mac="hmac-sha256:" + "0" * 64,
                )
            )
        self.assertEqual(failed.exception.code, "proof_invalid")

        replacement_handoff = self.registry.issue_handoff()
        replacement_presenter = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=replacement_handoff),
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        replacement_request = RegistrationChallengeRequest(
            binding_id=BINDING_ID,
            registration_request_id=REGISTRATION_REQUEST_ID,
            launch_presenter_session_id=replacement_presenter.presenter_session_id,
            credential_schema=BINDING_CREDENTIAL_SCHEMA,
            public_spki_base64url=self.public_spki,
        )
        replacement_challenge = self.coordinator.create_registration_challenge(replacement_request)
        replacement_signing_input = decode_canonical_base64url(
            replacement_challenge.signing_input_base64url
        )
        replacement_key = base64.urlsafe_b64decode(
            replacement_presenter.presenter_session_key + "="
        )

        registered = self.coordinator.complete_registration(
            RegistrationProof(
                challenge_id=replacement_challenge.challenge_id,
                binding_id=BINDING_ID,
                launch_presenter_session_id=(replacement_presenter.presenter_session_id),
                ecdsa_signature_base64url=_sign(
                    self.private_key,
                    replacement_signing_input,
                ),
                launch_presenter_mac=(
                    "hmac-sha256:"
                    + hmac.digest(
                        replacement_key,
                        replacement_signing_input,
                        "sha256",
                    ).hex()
                ),
            )
        )

        self.assertNotEqual(
            first_challenge.challenge_id,
            replacement_challenge.challenge_id,
        )
        self.assertEqual(registered.binding_id, BINDING_ID)

    def test_fresh_presenter_cannot_replace_a_live_pending_challenge(self) -> None:
        first_request = RegistrationChallengeRequest(
            binding_id=BINDING_ID,
            registration_request_id=REGISTRATION_REQUEST_ID,
            launch_presenter_session_id=self.launch_presenter.presenter_session_id,
            credential_schema=BINDING_CREDENTIAL_SCHEMA,
            public_spki_base64url=self.public_spki,
        )
        self.coordinator.create_registration_challenge(first_request)
        replacement_handoff = self.registry.issue_handoff()
        replacement_presenter = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=replacement_handoff),
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )

        with self.assertRaises(BrowserBindingProtocolError) as raised:
            self.coordinator.create_registration_challenge(
                RegistrationChallengeRequest(
                    binding_id=BINDING_ID,
                    registration_request_id=REGISTRATION_REQUEST_ID,
                    launch_presenter_session_id=(replacement_presenter.presenter_session_id),
                    credential_schema=BINDING_CREDENTIAL_SCHEMA,
                    public_spki_base64url=self.public_spki,
                )
            )

        self.assertEqual(raised.exception.code, "idempotency_conflict")

    def test_pair_inventory_and_self_revocation_are_binding_proof_gated(self) -> None:
        self._register_binding()

        pairing = self.coordinator.create_pairing_challenge(
            PairingChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id=PAGE_INSTANCE_ID,
                pairing_request_id="10000000-0000-4000-8000-000000000010",
                target_browser="safari",
            )
        )
        pairing_result = self.coordinator.complete_pairing(
            PairingProof(
                challenge_id=pairing.challenge_id,
                binding_id=BINDING_ID,
                ecdsa_signature_base64url=_sign(
                    self.private_key,
                    decode_canonical_base64url(pairing.signing_input_base64url),
                ),
            )
        )
        launch_fields = {
            key: values[0]
            for key, values in parse_qs(
                urlsplit(pairing_result.trusted_launch_url).fragment,
                strict_parsing=True,
            ).items()
        }

        inventory_challenge = self.coordinator.create_management_challenge(
            ManagementChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id=PAGE_INSTANCE_ID,
                management_request_id="10000000-0000-4000-8000-000000000011",
                operation="inventory",
                target_binding_id="",
                reason_code="",
            )
        )
        inventory = self.coordinator.complete_inventory(
            InventoryProof(
                challenge_id=inventory_challenge.challenge_id,
                binding_id=BINDING_ID,
                ecdsa_signature_base64url=_sign(
                    self.private_key,
                    decode_canonical_base64url(inventory_challenge.signing_input_base64url),
                ),
            )
        )
        self.assertEqual(
            [binding.binding_id for binding in inventory.bindings],
            [BINDING_ID],
        )

        revocation_challenge = self.coordinator.create_management_challenge(
            ManagementChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id=PAGE_INSTANCE_ID,
                management_request_id="10000000-0000-4000-8000-000000000012",
                operation="revocation",
                target_binding_id=BINDING_ID,
                reason_code="user_requested",
            )
        )
        revoked = self.coordinator.complete_revocation(
            RevocationProof(
                challenge_id=revocation_challenge.challenge_id,
                binding_id=BINDING_ID,
                ecdsa_signature_base64url=_sign(
                    self.private_key,
                    decode_canonical_base64url(revocation_challenge.signing_input_base64url),
                ),
            )
        )

        self.assertEqual(revoked.binding_id, BINDING_ID)
        self.assertFalse(self.gate.allows(BINDING_ID))
        self.assertEqual(
            self.command_handoffs.redeem(
                handoff_code=launch_fields["branespace_handoff"]
            ).result_state,
            "invalid",
        )
        with self.assertRaises(BrowserBindingProtocolError) as after_revocation:
            self.coordinator.create_renewal_challenge(
                RenewalChallengeRequest(
                    binding_id=BINDING_ID,
                    page_instance_id=PAGE_INSTANCE_ID,
                    renewal_request_id="10000000-0000-4000-8000-000000000013",
                )
            )
        self.assertEqual(after_revocation.exception.code, "binding_revoked")

    def test_pairing_readback_requires_a_fresh_one_use_challenge(self) -> None:
        self._register_binding()
        request = PairingChallengeRequest(
            binding_id=BINDING_ID,
            page_instance_id=PAGE_INSTANCE_ID,
            pairing_request_id="10000000-0000-4000-8000-000000000010",
            target_browser="safari",
        )
        first_challenge = self.coordinator.create_pairing_challenge(request)
        first_proof = PairingProof(
            challenge_id=first_challenge.challenge_id,
            binding_id=BINDING_ID,
            ecdsa_signature_base64url=_sign(
                self.private_key,
                decode_canonical_base64url(first_challenge.signing_input_base64url),
            ),
        )
        first = self.coordinator.complete_pairing(first_proof)

        with self.assertRaises(BrowserBindingProtocolError) as replay:
            self.coordinator.complete_pairing(first_proof)

        second_challenge = self.coordinator.create_pairing_challenge(request)
        second = self.coordinator.complete_pairing(
            PairingProof(
                challenge_id=second_challenge.challenge_id,
                binding_id=BINDING_ID,
                ecdsa_signature_base64url=_sign(
                    self.private_key,
                    decode_canonical_base64url(second_challenge.signing_input_base64url),
                ),
            )
        )

        self.assertEqual(replay.exception.code, "challenge_consumed")
        self.assertNotEqual(first_challenge.challenge_id, second_challenge.challenge_id)
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(second.trusted_launch_url, first.trusted_launch_url)
        launch_fields = {
            key: values[0]
            for key, values in parse_qs(
                urlsplit(first.trusted_launch_url).fragment,
                strict_parsing=True,
            ).items()
        }

        self.coordinator.close()

        self.assertEqual(
            self.command_handoffs.redeem(
                handoff_code=launch_fields["branespace_handoff"]
            ).result_state,
            "invalid",
        )

    def test_renewal_readback_is_fresh_proof_gated_and_superseded_without_secret_replay(
        self,
    ) -> None:
        self._register_binding()
        request = RenewalChallengeRequest(
            binding_id=BINDING_ID,
            page_instance_id=PAGE_INSTANCE_ID,
            renewal_request_id=RENEWAL_REQUEST_ID,
        )
        first = self._renew(request)
        readback = self._renew(request)

        self.assertTrue(first.created)
        self.assertFalse(readback.created)
        self.assertEqual(first.authority_generation.generation_id, HOST_GENERATION_ID)
        self.assertEqual(readback.authority_generation.generation_id, HOST_GENERATION_ID)
        self.assertEqual(
            first.authority_generation.supervisor_lifetime_id,
            SUPERVISOR_LIFETIME_ID,
        )
        self.assertEqual(
            readback.authority_generation.supervisor_lifetime_id,
            SUPERVISOR_LIFETIME_ID,
        )
        self.assertEqual(
            readback.authority_generation.presenter_session.presenter_session_id,
            first.authority_generation.presenter_session.presenter_session_id,
        )

        replacement = self._renew(
            RenewalChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id=PAGE_INSTANCE_ID,
                renewal_request_id="10000000-0000-4000-8000-000000000014",
            )
        )
        self.assertNotEqual(
            replacement.authority_generation.presenter_session.presenter_session_id,
            first.authority_generation.presenter_session.presenter_session_id,
        )
        self.assertEqual(replacement.authority_generation.generation_id, HOST_GENERATION_ID)
        self.assertEqual(
            replacement.authority_generation.supervisor_lifetime_id,
            SUPERVISOR_LIFETIME_ID,
        )
        with self.assertRaises(BrowserBindingProtocolError) as superseded:
            self._renew(request)
        self.assertEqual(superseded.exception.code, "expired")

    def test_expired_pairing_and_renewal_readbacks_never_return_stale_authority(
        self,
    ) -> None:
        self._register_binding()
        renewal_request = RenewalChallengeRequest(
            binding_id=BINDING_ID,
            page_instance_id=PAGE_INSTANCE_ID,
            renewal_request_id=RENEWAL_REQUEST_ID,
        )
        self._renew(renewal_request)
        pairing_request = PairingChallengeRequest(
            binding_id=BINDING_ID,
            page_instance_id=PAGE_INSTANCE_ID,
            pairing_request_id="10000000-0000-4000-8000-000000000010",
            target_browser="safari",
        )
        pairing_challenge = self.coordinator.create_pairing_challenge(pairing_request)
        pairing = self.coordinator.complete_pairing(
            PairingProof(
                challenge_id=pairing_challenge.challenge_id,
                binding_id=BINDING_ID,
                ecdsa_signature_base64url=_sign(
                    self.private_key,
                    decode_canonical_base64url(pairing_challenge.signing_input_base64url),
                ),
            )
        )
        launch_fields = {
            key: values[0]
            for key, values in parse_qs(
                urlsplit(pairing.trusted_launch_url).fragment,
                strict_parsing=True,
            ).items()
        }
        self.monotonic = 401.0

        with self.assertRaises(BrowserBindingProtocolError) as renewal_expired:
            self._renew(renewal_request)
        self.assertEqual(renewal_expired.exception.code, "expired")

        second_pairing_challenge = self.coordinator.create_pairing_challenge(pairing_request)
        with self.assertRaises(BrowserBindingProtocolError) as pairing_expired:
            self.coordinator.complete_pairing(
                PairingProof(
                    challenge_id=second_pairing_challenge.challenge_id,
                    binding_id=BINDING_ID,
                    ecdsa_signature_base64url=_sign(
                        self.private_key,
                        decode_canonical_base64url(
                            second_pairing_challenge.signing_input_base64url
                        ),
                    ),
                )
            )
        self.assertEqual(pairing_expired.exception.code, "expired")
        self.assertEqual(
            self.command_handoffs.redeem(
                handoff_code=launch_fields["branespace_handoff"]
            ).result_state,
            "invalid",
        )

    def test_same_page_renewal_replaces_its_presenter_without_retiring_another_tab(
        self,
    ) -> None:
        self._register_binding()
        self.registry._new_uuid = lambda: str(uuid4())
        other = self._renew(
            RenewalChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id=str(uuid4()),
                renewal_request_id=str(uuid4()),
            )
        ).authority_generation.presenter_session
        previous = None
        for _ in range(20):
            current = self._renew(
                RenewalChallengeRequest(
                    binding_id=BINDING_ID,
                    page_instance_id=PAGE_INSTANCE_ID,
                    renewal_request_id=str(uuid4()),
                )
            ).authority_generation.presenter_session
            if previous is not None:
                self.assertNotIn(previous.presenter_session_id, self.registry._sessions)
            self.assertIn(other.presenter_session_id, self.registry._sessions)
            self.assertEqual(len(self.registry._sessions), 2)
            previous = current

        self.assertIn(other.presenter_session_id, self.registry._sessions)

    def test_repeated_bookmark_opens_do_not_exhaust_browser_authority(self) -> None:
        self._register_binding()
        self.registry._new_uuid = lambda: str(uuid4())
        self.registry._random_bytes = secrets.token_bytes
        self.coordinator._new_uuid = lambda: str(uuid4())
        presenters = []
        for _ in range(64):
            # Ordinary fresh document opens, without close delivery or expiry.
            # Stay inside the existing request-rate budget throughout.
            self.monotonic += 3.0
            renewed = self._renew(
                RenewalChallengeRequest(
                    binding_id=BINDING_ID,
                    page_instance_id=str(uuid4()),
                    renewal_request_id=str(uuid4()),
                )
            )
            presenters.append(renewed.authority_generation.presenter_session)

        self.assertEqual(len(self.registry._sessions), 64)
        for presenter in presenters:
            binding = self.registry.resolve_session(
                presenter_session_id=presenter.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id="local.node.operator",
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
            self.assertIsNotNone(binding)
            self.assertEqual(binding.page_instance_id, presenter.page_instance_id)

    def test_renewal_rate_limit_recovers_without_repairing_or_restarting(self) -> None:
        self._register_binding()
        self.registry._new_uuid = lambda: str(uuid4())
        self.registry._random_bytes = secrets.token_bytes
        self.coordinator._new_uuid = lambda: str(uuid4())
        for _ in range(31):  # Registration used the first challenge in this window.
            self._renew(
                RenewalChallengeRequest(
                    binding_id=BINDING_ID,
                    page_instance_id=str(uuid4()),
                    renewal_request_id=str(uuid4()),
                )
            )
        with self.assertRaises(BrowserBindingProtocolError) as limited:
            self._renew(
                RenewalChallengeRequest(
                    binding_id=BINDING_ID,
                    page_instance_id=str(uuid4()),
                    renewal_request_id=str(uuid4()),
                )
            )
        self.assertEqual(limited.exception.code, "quota_exceeded")
        self.monotonic += 61.0
        renewed = self._renew(
            RenewalChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id=str(uuid4()),
                renewal_request_id=str(uuid4()),
            )
        )
        self.assertEqual(renewed.binding_id, BINDING_ID)
        self.assertEqual(len(self.registry._sessions), 32)

    def test_global_challenge_quota_recovers_after_eager_expiry_cleanup(self) -> None:
        self._register_binding()
        self.coordinator._global_challenge_limit = 2
        first = self.coordinator.create_renewal_challenge(
            RenewalChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id=PAGE_INSTANCE_ID,
                renewal_request_id=RENEWAL_REQUEST_ID,
            )
        )
        self.coordinator.create_renewal_challenge(
            RenewalChallengeRequest(
                binding_id=BINDING_ID,
                page_instance_id="10000000-0000-4000-8000-000000000015",
                renewal_request_id="10000000-0000-4000-8000-000000000016",
            )
        )
        third = RenewalChallengeRequest(
            binding_id=BINDING_ID,
            page_instance_id="10000000-0000-4000-8000-000000000017",
            renewal_request_id="10000000-0000-4000-8000-000000000018",
        )

        with self.assertRaises(BrowserBindingProtocolError) as saturated:
            self.coordinator.create_renewal_challenge(third)
        self.assertEqual(saturated.exception.code, "quota_exceeded")

        self.monotonic += 31.0
        recovered = self.coordinator.create_renewal_challenge(third)

        self.assertTrue(recovered.created)
        self.assertEqual(len(self.coordinator._challenges), 1)
        with self.assertRaises(BrowserBindingProtocolError) as purged:
            self.coordinator.complete_renewal(
                RenewalProof(
                    challenge_id=first.challenge_id,
                    binding_id=BINDING_ID,
                    ecdsa_signature_base64url="A" * 86,
                )
            )
        self.assertEqual(purged.exception.code, "challenge_unknown")

    def test_registration_grant_has_a_bounded_proof_attempt_rate(self) -> None:
        request = RegistrationChallengeRequest(
            binding_id=BINDING_ID,
            registration_request_id=REGISTRATION_REQUEST_ID,
            launch_presenter_session_id=self.launch_presenter.presenter_session_id,
            credential_schema=BINDING_CREDENTIAL_SCHEMA,
            public_spki_base64url=self.public_spki,
        )
        for _attempt in range(4):
            challenge = self.coordinator.create_registration_challenge(request)
            signing_input = decode_canonical_base64url(challenge.signing_input_base64url)
            with self.assertRaises(BrowserBindingProtocolError) as rejected:
                self.coordinator.complete_registration(
                    RegistrationProof(
                        challenge_id=challenge.challenge_id,
                        binding_id=BINDING_ID,
                        launch_presenter_session_id=(self.launch_presenter.presenter_session_id),
                        ecdsa_signature_base64url=_sign(
                            self.private_key,
                            signing_input,
                        ),
                        launch_presenter_mac="hmac-sha256:" + ("0" * 64),
                    )
                )
            self.assertEqual(rejected.exception.code, "proof_invalid")

        with self.assertRaises(BrowserBindingProtocolError) as saturated:
            self.coordinator.create_registration_challenge(request)
        self.assertEqual(saturated.exception.code, "quota_exceeded")

    def _register_binding(self) -> None:
        challenge = self.coordinator.create_registration_challenge(
            RegistrationChallengeRequest(
                binding_id=BINDING_ID,
                registration_request_id=REGISTRATION_REQUEST_ID,
                launch_presenter_session_id=self.launch_presenter.presenter_session_id,
                credential_schema=BINDING_CREDENTIAL_SCHEMA,
                public_spki_base64url=self.public_spki,
            )
        )
        signing_input = decode_canonical_base64url(challenge.signing_input_base64url)
        launch_key = base64.urlsafe_b64decode(self.launch_presenter.presenter_session_key + "=")
        self.coordinator.complete_registration(
            RegistrationProof(
                challenge_id=challenge.challenge_id,
                binding_id=BINDING_ID,
                launch_presenter_session_id=self.launch_presenter.presenter_session_id,
                ecdsa_signature_base64url=_sign(self.private_key, signing_input),
                launch_presenter_mac=(
                    f"hmac-sha256:{hmac.digest(launch_key, signing_input, 'sha256').hex()}"
                ),
            )
        )

    def _renew(self, request: RenewalChallengeRequest) -> RenewalResult:
        challenge = self.coordinator.create_renewal_challenge(request)
        return self.coordinator.complete_renewal(
            RenewalProof(
                challenge_id=challenge.challenge_id,
                binding_id=BINDING_ID,
                ecdsa_signature_base64url=_sign(
                    self.private_key,
                    decode_canonical_base64url(challenge.signing_input_base64url),
                ),
            )
        )


def _sign(private_key: ec.EllipticCurvePrivateKey, signing_input: bytes) -> str:
    signature = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(signature)
    return encode_canonical_base64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


if __name__ == "__main__":
    unittest.main()
