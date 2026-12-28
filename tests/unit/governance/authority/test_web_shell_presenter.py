from __future__ import annotations

import base64
import threading
import unittest
from collections.abc import Callable
from datetime import UTC, datetime

from branespace.app.services.governance.local_access.web_shell_presenter import (
    WEB_SHELL_PRESENTER_PROOF_SCHEMA_ID,
    WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID,
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterSession,
    WebShellPresenterUnavailableError,
    WebShellPresenterValidationError,
)

HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
SESSION_ID = "2aaaaaaa-0000-4000-8000-000000000002"
TARGET_ID = "30000000-0000-4000-8000-000000000003"
SHELL_ORIGIN = "http://127.0.0.1:8766"
ACTOR_ID = "local.node.operator"
AUTHORITY_SCOPE = "app_home:/tmp/brane-home"
HANDOFF_CODE = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode("ascii")
SESSION_KEY = base64.urlsafe_b64encode(b"k" * 32).rstrip(b"=").decode("ascii")
PRESENTER_NONCE = base64.urlsafe_b64encode(b"n" * 32).rstrip(b"=").decode("ascii")
COMMITMENT = "hmac-sha256:" + ("a" * 64)
FINGERPRINT = "a" * 16


class MonotonicClock:
    def __init__(self, value: float) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class UtcClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


def session_payload() -> dict[str, object]:
    return {
        "schema_id": WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID,
        "schema_version": 1,
        "presenter_session_id": SESSION_ID,
        "presenter_session_key": SESSION_KEY,
        "shell_origin": SHELL_ORIGIN,
        "actor_id": ACTOR_ID,
        "authority_scope": AUTHORITY_SCOPE,
        "issued_at": "2026-08-02T10:00:00Z",
        "expires_at": "2026-08-02T18:00:00Z",
    }


def proof_payload() -> dict[str, object]:
    return {
        "schema_id": WEB_SHELL_PRESENTER_PROOF_SCHEMA_ID,
        "schema_version": 1,
        "presenter_session_id": SESSION_ID,
        "target_kind": "run_plan",
        "target_id": TARGET_ID,
        "decision": "approve",
        "target_commitment": COMMITMENT,
        "fingerprint": FINGERPRINT,
        "actor_id": ACTOR_ID,
        "authority_scope": AUTHORITY_SCOPE,
        "shell_origin": SHELL_ORIGIN,
        "presenter_nonce": PRESENTER_NONCE,
        "issued_at": "2026-08-02T10:00:01Z",
        "expires_at": "2026-08-02T10:05:00Z",
        "mac": "hmac-sha256:" + ("b" * 64),
    }


def registry(
    *,
    monotonic: MonotonicClock | None = None,
    utc: UtcClock | None = None,
    new_uuid: Callable[[], str] = lambda: SESSION_ID,
) -> InMemoryWebShellPresenterRegistry:
    return InMemoryWebShellPresenterRegistry(
        host_generation_id=HOST_GENERATION_ID,
        shell_origin=SHELL_ORIGIN,
        actor_id=ACTOR_ID,
        authority_scope=AUTHORITY_SCOPE,
        handoff_code=HANDOFF_CODE,
        monotonic_now=monotonic or MonotonicClock(10.0),
        utc_now=utc or UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC)),
        random_bytes=lambda count: b"k" * count,
        new_uuid=new_uuid,
    )


def _redeem(
    presenter: InMemoryWebShellPresenterRegistry,
    bootstrap: WebShellPresenterBootstrap | None = None,
) -> WebShellPresenterSession:
    if bootstrap is None:
        bootstrap = WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE)
    return presenter.redeem(
        bootstrap=bootstrap,
        shell_origin=SHELL_ORIGIN,
        actor_id=ACTOR_ID,
        authority_scope=AUTHORITY_SCOPE,
        host_generation_id=HOST_GENERATION_ID,
    )


class WebShellPresenterDtoTests(unittest.TestCase):
    def test_session_is_exact_and_repr_does_not_expose_key_or_scope(self) -> None:
        session = WebShellPresenterSession.from_payload(session_payload())

        self.assertEqual(session.to_payload(), session_payload())
        self.assertNotIn(SESSION_KEY, repr(session))
        self.assertNotIn(AUTHORITY_SCOPE, repr(session))

        for field_name, value in (
            ("presenter_session_id", SESSION_ID.upper()),
            ("presenter_session_key", "x" * 43),
            ("shell_origin", f"{SHELL_ORIGIN}/"),
            ("issued_at", "2026-08-02T10:00:00+00:00"),
            ("expires_at", "2026-08-02T10:00:00Z"),
        ):
            payload = session_payload()
            payload[field_name] = value
            with (
                self.subTest(field_name=field_name),
                self.assertRaises(WebShellPresenterValidationError),
            ):
                WebShellPresenterSession.from_payload(payload)

    def test_proof_is_closed_and_binds_commitment_fingerprint(self) -> None:
        proof = WebShellPresenterProof.from_payload(proof_payload())

        self.assertEqual(proof.to_payload(), proof_payload())
        self.assertEqual(set(proof.unsigned_payload()), set(proof_payload()) - {"mac"})
        self.assertNotIn(PRESENTER_NONCE, repr(proof))
        self.assertNotIn(proof.mac, repr(proof))

        for field_name, value in (
            ("target_kind", "plugin_operation"),
            ("decision", True),
            ("fingerprint", "b" * 16),
            ("mac", "hmac-sha256:" + ("B" * 64)),
            ("presenter_nonce", "n" * 42),
        ):
            payload = proof_payload()
            payload[field_name] = value
            with (
                self.subTest(field_name=field_name),
                self.assertRaises(WebShellPresenterValidationError),
            ):
                WebShellPresenterProof.from_payload(payload)

        extra = proof_payload()
        extra["confirmed"] = True
        with self.assertRaises(WebShellPresenterValidationError):
            WebShellPresenterProof.from_payload(extra)


class WebShellPresenterRegistryTests(unittest.TestCase):
    def test_concurrent_redeem_creates_exactly_one_session(self) -> None:
        presenter = registry()
        ready = threading.Barrier(12)
        outcomes: list[str] = []
        outcome_lock = threading.Lock()

        def redeem() -> None:
            ready.wait(timeout=2)
            try:
                _redeem(presenter)
                outcome = "redeemed"
            except WebShellPresenterUnavailableError:
                outcome = "rejected"
            with outcome_lock:
                outcomes.append(outcome)

        threads = [threading.Thread(target=redeem) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)

        self.assertFalse([thread for thread in threads if thread.is_alive()])
        self.assertEqual(outcomes.count("redeemed"), 1)
        self.assertEqual(outcomes.count("rejected"), 11)


if __name__ == "__main__":
    unittest.main()
