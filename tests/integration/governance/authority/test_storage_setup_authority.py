from __future__ import annotations

import base64
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority

ORIGIN = "http://127.0.0.1:39281"
HOST = "127.0.0.1:39281"


class StorageSetupAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.now = 0.0
        self.pid = 10
        self.authority = StorageSetupAuthority(
            Path(self.home.name),
            ORIGIN,
            HOST,
            clock=lambda: self.now,
            utc_now=lambda: datetime(2026, 10, 5, tzinfo=UTC),
            process_id=lambda: self.pid,
        )
        self.grant = self.authority.launch_url().split("=", 1)[1]

    def redeem(self, grant=None):
        return self.authority.redeem(grant or self.grant, [ORIGIN], [HOST])

    def allowed(self, token):
        return self.authority.authorize([f"Bearer {token}"], [ORIGIN], [HOST])

    def test_exact_native_fragment_and_closed_one_use_exchange(self):
        self.assertEqual(self.authority.launch_url().split("#", 1)[0], f"{ORIGIN}/storage-setup")
        self.assertEqual(len(base64.urlsafe_b64decode(self.grant + "=")), 32)
        value = self.redeem()
        self.assertEqual(
            set(value),
            {
                "schema",
                "scheme",
                "authority_token",
                "expires_at",
                "generation_id",
                "renewal_token",
                "renewal_expires_at",
            },
        )
        self.assertEqual(value["schema"], "branespace.storage_setup.authority.v2")
        self.assertEqual(value["expires_at"], "2026-10-05T00:15:00Z")
        self.assertEqual(value["renewal_expires_at"], "2026-10-05T04:00:00Z")
        self.assertNotEqual(value["authority_token"], value["renewal_token"])
        self.assertFalse(self.allowed(value["renewal_token"]))
        self.assertEqual(value["generation_id"], self.authority.generation_id)
        self.assertIsNone(self.redeem())
        self.assertFalse(self.allowed(self.grant))
        self.assertTrue(self.allowed(value["authority_token"]))
        with self.assertRaises(ValueError):
            self.authority.launch_url()

    def test_wrong_origin_host_duplicates_and_noncanonical_code_do_not_consume(self):
        for origins, hosts in (
            ([], [HOST]),
            ([ORIGIN, ORIGIN], [HOST]),
            ([ORIGIN + "/"], [HOST]),
            (["http://localhost:39281"], [HOST]),
            ([ORIGIN], [HOST, HOST]),
            ([ORIGIN], ["localhost:39281"]),
        ):
            self.assertIsNone(self.authority.redeem(self.grant, origins, hosts))
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        noncanonical = self.grant[:-1] + alphabet[alphabet.index(self.grant[-1]) + 1]
        self.assertEqual(
            base64.urlsafe_b64decode(noncanonical + "="),
            base64.urlsafe_b64decode(self.grant + "="),
        )
        self.assertIsNone(self.redeem(noncanonical))
        self.assertIsNotNone(self.redeem())

    def test_concurrent_redemptions_yield_one_bearer(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            replies = list(pool.map(lambda _: self.redeem(), range(16)))
        self.assertEqual(sum(reply is not None for reply in replies), 1)

    def test_exact_expiry_revoke_process_and_home_generation_fences(self):
        self.now = 60
        self.assertIsNone(self.redeem())
        self.now = 0
        value = self.redeem()
        token = value["authority_token"]
        self.now = 899.99
        self.assertTrue(self.allowed(token))
        self.now = 900
        self.assertFalse(self.allowed(token))
        self.now = 1
        self.pid += 1
        self.assertFalse(self.allowed(token))
        self.pid -= 1
        another = StorageSetupAuthority(Path(self.home.name) / "other", ORIGIN, HOST)
        self.assertFalse(another.authorize([f"Bearer {token}"], [ORIGIN], [HOST]))
        self.assertFalse(self.authority.authorize([f"Bearer {token}"] * 2, [ORIGIN], [HOST]))
        self.authority.close()
        self.assertFalse(self.allowed(token))
        self.assertFalse(self.authority.check_transport([ORIGIN], [HOST]))

    def test_native_composition_rejects_nonlocal_or_nonexact_origin(self):
        for origin, host in (
            ("https://example.com", "example.com"),
            (ORIGIN + "/", HOST),
            (ORIGIN, "localhost:39281"),
            ("http://user:password@127.0.0.1:39281", "user:password@127.0.0.1:39281"),
            ("http://127.0.0.1:bad", "127.0.0.1:bad"),
        ):
            with self.assertRaises(ValueError) as caught:
                StorageSetupAuthority(Path(self.home.name), origin, host)
            self.assertIsNone(caught.exception.__context__)
            self.assertNotIn("password", str(caught.exception))

    def renew(self, token):
        return self.authority.renew([f"Bearer {token}"], [ORIGIN], [HOST])

    def test_explicit_renewal_rotates_both_proofs_without_extending_native_lifetime(self):
        self.now = 50
        original = self.redeem()
        self.assertEqual(original["expires_at"], "2026-10-05T00:15:50Z")
        self.now = 950
        self.assertFalse(self.allowed(original["authority_token"]))
        renewed = self.renew(original["renewal_token"])
        self.assertEqual(renewed["generation_id"], original["generation_id"])
        self.assertEqual(renewed["renewal_expires_at"], original["renewal_expires_at"])
        self.assertEqual(renewed["expires_at"], "2026-10-05T00:30:50Z")
        self.assertNotEqual(renewed["authority_token"], original["authority_token"])
        self.assertNotEqual(renewed["renewal_token"], original["renewal_token"])
        self.assertIsNone(self.renew(original["renewal_token"]))
        self.assertTrue(self.allowed(renewed["authority_token"]))
        self.assertFalse(self.allowed(renewed["renewal_token"]))
        self.now = 14_300
        final = self.renew(renewed["renewal_token"])
        self.assertEqual(final["expires_at"], "2026-10-05T04:00:00Z")
        self.assertEqual(final["renewal_expires_at"], original["renewal_expires_at"])
        self.now = 14_400
        self.assertFalse(self.allowed(final["authority_token"]))
        self.assertIsNone(self.renew(final["renewal_token"]))
        self.assertEqual(list(Path(self.home.name).iterdir()), [])

    def test_renewal_requires_separate_exact_origin_proof_and_never_consumes_on_rejection(self):
        value = self.redeem()
        proof = [f"Bearer {value['renewal_token']}"]
        for authorizations, origins, hosts in (
            ([], [ORIGIN], [HOST]),
            ([f"Bearer {self.grant}"], [ORIGIN], [HOST]),
            ([f"Bearer {value['authority_token']}"], [ORIGIN], [HOST]),
            (proof * 2, [ORIGIN], [HOST]),
            (proof, [ORIGIN] * 2, [HOST]),
            (proof, [ORIGIN], [HOST] * 2),
            (proof, ["http://localhost:39281"], [HOST]),
            (proof, [ORIGIN], ["localhost:39281"]),
            (["Bearer " + "B" * 43], [ORIGIN], [HOST]),
        ):
            self.assertFalse(self.authority.authorize_renewal(authorizations, origins, hosts))
            self.assertIsNone(self.authority.renew(authorizations, origins, hosts))
        other = StorageSetupAuthority(Path(self.home.name) / "other", ORIGIN, HOST)
        self.assertIsNone(other.renew(proof, [ORIGIN], [HOST]))
        self.assertIsNotNone(self.renew(value["renewal_token"]))

    def test_concurrent_renewal_consumes_proof_once_and_retires_unexpired_bearer(self):
        value = self.redeem()
        with ThreadPoolExecutor(max_workers=8) as pool:
            replies = list(pool.map(lambda _: self.renew(value["renewal_token"]), range(16)))
        self.assertEqual(sum(reply is not None for reply in replies), 1)
        self.assertFalse(self.allowed(value["authority_token"]))
        self.assertIsNone(self.renew(value["renewal_token"]))

    def test_renewal_stops_with_native_close_or_process_change(self):
        value = self.redeem()
        self.pid += 1
        self.assertIsNone(self.renew(value["renewal_token"]))
        self.pid -= 1
        self.authority.close()
        self.assertIsNone(self.renew(value["renewal_token"]))
        self.assertFalse(self.allowed(value["authority_token"]))
