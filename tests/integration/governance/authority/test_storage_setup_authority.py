from __future__ import annotations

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

    def test_concurrent_redemptions_yield_one_bearer(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            replies = list(pool.map(lambda _: self.redeem(), range(16)))
        self.assertEqual(sum(reply is not None for reply in replies), 1)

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
