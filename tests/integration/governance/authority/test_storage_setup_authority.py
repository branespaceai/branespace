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
            set(value), {"schema", "scheme", "authority_token", "expires_at", "generation_id"}
        )
        self.assertEqual(value["schema"], "branespace.storage_setup.authority.v1")
        self.assertEqual(value["expires_at"], "2026-10-05T00:15:00Z")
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
