from __future__ import annotations

import base64
import hmac
import unittest
from datetime import UTC, datetime

from branespace.app.services.governance.local_access.shell_session_reattachment import (
    InMemoryShellSessionReattachmentRegistry,
    ShellSessionReattachmentProof,
    ShellSessionReattachmentUnavailableError,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
PRESENTER_SESSION_ID = "20000000-0000-4000-8000-000000000002"
ROTATED_PRESENTER_SESSION_ID = "20000000-0000-4000-8000-000000000003"
REATTACHMENT_ID = "30000000-0000-4000-8000-000000000003"
ROTATED_REATTACHMENT_ID = "30000000-0000-4000-8000-000000000004"
SHELL_ORIGIN = "http://127.0.0.1:5173"
ACTOR_ID = "local.node.operator"
AUTHORITY_SCOPE = "app_home:/tmp/brane-home"
AUTHORITY_TOKEN = "opaque.command-authority"
HANDOFF_CODE = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode("ascii")
REATTACHMENT_KEY = b"r" * 32
NONCE = base64.urlsafe_b64encode(b"n" * 32).rstrip(b"=").decode("ascii")


class UtcClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


class ShellSessionReattachmentRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = UtcClock(datetime(2026, 8, 22, 10, 0, 0, tzinfo=UTC))
        presenter_ids = iter((PRESENTER_SESSION_ID, ROTATED_PRESENTER_SESSION_ID))
        self.presenter = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            handoff_code=HANDOFF_CODE,
            monotonic_now=lambda: 1.0,
            utc_now=self.clock,
            random_bytes=lambda count: b"k" * count,
            new_uuid=lambda: next(presenter_ids),
        )
        self.session = self.presenter.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        reattachment_ids = iter((REATTACHMENT_ID, ROTATED_REATTACHMENT_ID))
        self.registry = InMemoryShellSessionReattachmentRegistry(
            authority_token=AUTHORITY_TOKEN,
            presenter_registry=self.presenter,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
            utc_now=self.clock,
            random_bytes=lambda count: REATTACHMENT_KEY[:count],
            new_uuid=lambda: next(reattachment_ids),
        )
        self.material = self.registry.register(
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
        )
        self.clock.value = datetime(2026, 8, 22, 10, 1, 0, tzinfo=UTC)

    def tearDown(self) -> None:
        self.registry.close()
        self.presenter.close()

    def test_exact_proof_rotates_all_page_material_without_extending_expiry(self) -> None:
        proof = self._proof()

        result = self.registry.reattach(proof=proof, shell_origin=SHELL_ORIGIN)

        self.assertEqual(result.authority_token, AUTHORITY_TOKEN)
        self.assertEqual(
            result.presenter_session.presenter_session_id,
            ROTATED_PRESENTER_SESSION_ID,
        )
        self.assertEqual(result.presenter_session.issued_at, "2026-08-22T10:00:00Z")
        self.assertEqual(result.presenter_session.expires_at, "2026-08-22T18:00:00Z")
        self.assertEqual(result.reattachment.reattachment_id, ROTATED_REATTACHMENT_ID)
        self.assertEqual(result.reattachment.issued_at, result.presenter_session.issued_at)
        self.assertEqual(result.reattachment.expires_at, result.presenter_session.expires_at)
        self.assertIsNone(
            self.presenter.resolve_session(
                presenter_session_id=PRESENTER_SESSION_ID,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
        )
        self.assertIsNotNone(
            self.presenter.resolve_session(
                presenter_session_id=ROTATED_PRESENTER_SESSION_ID,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
        )
        with self.assertRaises(ShellSessionReattachmentUnavailableError):
            self.registry.reattach(proof=proof, shell_origin=SHELL_ORIGIN)

    def test_bad_mac_and_wrong_origin_do_not_consume_the_exact_record(self) -> None:
        proof = self._proof()
        bad_mac = ShellSessionReattachmentProof.from_payload(
            {**proof.to_payload(), "mac": "hmac-sha256:" + ("0" * 64)}
        )

        with self.assertRaises(ShellSessionReattachmentUnavailableError):
            self.registry.reattach(proof=bad_mac, shell_origin=SHELL_ORIGIN)
        with self.assertRaises(ShellSessionReattachmentUnavailableError):
            self.registry.reattach(proof=proof, shell_origin="http://localhost:5173")

        result = self.registry.reattach(proof=proof, shell_origin=SHELL_ORIGIN)
        self.assertEqual(result.reattachment.reattachment_id, ROTATED_REATTACHMENT_ID)

    def test_generation_close_invalidates_recovery_without_disclosing_material(self) -> None:
        proof = self._proof()
        self.registry.close()

        with self.assertRaises(ShellSessionReattachmentUnavailableError) as context:
            self.registry.reattach(proof=proof, shell_origin=SHELL_ORIGIN)

        error = str(context.exception)
        self.assertNotIn(AUTHORITY_TOKEN, error)
        self.assertNotIn(self.material.reattachment_key, error)
        self.assertNotIn(proof.mac, error)

    def _proof(self) -> ShellSessionReattachmentProof:
        unsigned: dict[str, object] = {
            "schema_id": "shell.session_reattachment_proof.v1",
            "schema_version": 1,
            "reattachment_id": self.material.reattachment_id,
            "shell_origin": SHELL_ORIGIN,
            "nonce": NONCE,
            "issued_at": "2026-08-22T10:01:00Z",
            "expires_at": "2026-08-22T10:01:30Z",
        }
        mac = hmac.digest(
            REATTACHMENT_KEY,
            canonical_json_bytes(unsigned),
            "sha256",
        )
        return ShellSessionReattachmentProof.from_payload(
            {**unsigned, "mac": f"hmac-sha256:{mac.hex()}"}
        )


if __name__ == "__main__":
    unittest.main()
