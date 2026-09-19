from __future__ import annotations

import base64
import copy
import threading
import unittest
from datetime import UTC, datetime

from branespace.app.services.governance.local_access.web_shell_presenter import (
    WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID,
    WEB_SHELL_PRESENTER_PROOF_SCHEMA_ID,
    WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID,
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterSession,
    WebShellPresenterUnavailableError,
    WebShellPresenterValidationError,
    generate_web_shell_presenter_handoff_code,
)

HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
SESSION_ID = "2aaaaaaa-0000-4000-8000-000000000002"
SUCCESSOR_SESSION_ID = "2aaaaaaa-0000-4000-8000-000000000004"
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


def bootstrap_payload() -> dict[str, object]:
    return {
        "schema_id": WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID,
        "schema_version": 1,
        "handoff_code": HANDOFF_CODE,
    }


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
        new_uuid=lambda: SESSION_ID,
    )


class WebShellPresenterDtoTests(unittest.TestCase):
    def test_bootstrap_is_closed_canonical_and_redacted(self) -> None:
        bootstrap = WebShellPresenterBootstrap.from_payload(bootstrap_payload())

        self.assertEqual(bootstrap.to_payload(), bootstrap_payload())
        self.assertNotIn(HANDOFF_CODE, repr(bootstrap))

        invalid_payloads = []
        extra = bootstrap_payload()
        extra["approved"] = True
        invalid_payloads.append(extra)
        missing = bootstrap_payload()
        missing.pop("handoff_code")
        invalid_payloads.append(missing)
        wrong_version = bootstrap_payload()
        wrong_version["schema_version"] = True
        invalid_payloads.append(wrong_version)
        malformed_code = bootstrap_payload()
        malformed_code["handoff_code"] = "A" * 42 + "z"
        invalid_payloads.append(malformed_code)

        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(WebShellPresenterValidationError):
                WebShellPresenterBootstrap.from_payload(payload)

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
    def test_generated_handoff_is_exact_32_byte_canonical_base64url(self) -> None:
        code = generate_web_shell_presenter_handoff_code(random_bytes=lambda count: b"z" * count)

        self.assertEqual(len(code), 43)
        self.assertRegex(code, r"^[A-Za-z0-9_-]{43}$")
        self.assertEqual(len(base64.urlsafe_b64decode(code + "=")), 32)

    def test_exact_context_redeems_once_and_resolves_only_keyless_binding(self) -> None:
        presenter = registry()
        bootstrap = WebShellPresenterBootstrap.from_payload(bootstrap_payload())

        session = presenter.redeem(
            bootstrap=bootstrap,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        binding = presenter.resolve_session(
            presenter_session_id=session.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
            minimum_expires_at="2026-08-02T18:00:00Z",
        )

        self.assertEqual(session.presenter_session_key, SESSION_KEY)
        self.assertEqual(session.issued_at, "2026-08-02T10:00:00Z")
        self.assertEqual(session.expires_at, "2026-08-02T18:00:00Z")
        self.assertIsNotNone(binding)
        assert binding is not None
        self.assertEqual(binding.presenter_session_id, session.presenter_session_id)
        self.assertFalse(hasattr(binding, "presenter_session_key"))
        self.assertFalse(hasattr(presenter, "list_sessions"))
        self.assertFalse(hasattr(presenter, "refresh_session"))
        self.assertFalse(hasattr(presenter, "recover_session"))
        self.assertFalse(hasattr(presenter, "resolve_sole_active_session"))
        with self.assertRaises(WebShellPresenterUnavailableError):
            presenter.redeem(
                bootstrap=bootstrap,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
        with self.assertRaises(WebShellPresenterUnavailableError):
            _ = presenter.handoff_code

    def test_exact_active_session_or_authenticated_successor_requires_runway(self) -> None:
        utc = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        session_ids = iter((SESSION_ID, SUCCESSOR_SESSION_ID))
        presenter = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            handoff_code=HANDOFF_CODE,
            monotonic_now=MonotonicClock(10.0),
            utc_now=utc,
            random_bytes=lambda count: b"k" * count,
            new_uuid=lambda: next(session_ids),
        )
        original = presenter.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )

        exact = presenter.resolve_active_successor(
            presenter_session_id=original.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
            minimum_remaining_seconds=2_100,
        )
        self.assertIsNotNone(exact)
        assert exact is not None
        self.assertEqual(exact.presenter_session_id, SESSION_ID)

        successor = presenter.reissue_from_active_session(
            presenter_session_id=original.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        resolved_successor = presenter.resolve_active_successor(
            presenter_session_id=original.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
            minimum_remaining_seconds=2_100,
        )
        self.assertIsNotNone(resolved_successor)
        assert resolved_successor is not None
        self.assertEqual(resolved_successor.presenter_session_id, successor.presenter_session_id)

        self.assertIsNotNone(
            presenter.resolve_active_successor(
                presenter_session_id=original.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
                minimum_expires_at="2026-08-02T17:59:59Z",
            )
        )
        self.assertIsNone(
            presenter.resolve_active_successor(
                presenter_session_id=original.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
                minimum_expires_at="2026-08-02T18:00:00Z",
            )
        )

        utc.value = datetime(2026, 8, 2, 17, 24, 59, tzinfo=UTC)
        self.assertIsNotNone(
            presenter.resolve_active_successor(
                presenter_session_id=original.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
                minimum_remaining_seconds=2_100,
            )
        )
        utc.value = datetime(2026, 8, 2, 17, 25, 0, tzinfo=UTC)
        self.assertIsNone(
            presenter.resolve_active_successor(
                presenter_session_id=original.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
                minimum_remaining_seconds=2_100,
            )
        )

        with self.assertRaises(WebShellPresenterValidationError):
            presenter.resolve_active_successor(
                presenter_session_id=original.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
                minimum_remaining_seconds=True,
            )
        presenter.close()

    def test_wrong_context_or_code_does_not_consume_valid_handoff(self) -> None:
        presenter = registry()
        wrong_code = base64.urlsafe_b64encode(b"w" * 32).rstrip(b"=").decode("ascii")

        attempts = (
            (
                WebShellPresenterBootstrap(handoff_code=wrong_code),
                SHELL_ORIGIN,
                ACTOR_ID,
                AUTHORITY_SCOPE,
                HOST_GENERATION_ID,
            ),
            (
                WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
                "http://localhost:8766",
                ACTOR_ID,
                AUTHORITY_SCOPE,
                HOST_GENERATION_ID,
            ),
            (
                WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
                SHELL_ORIGIN,
                ACTOR_ID,
                "app_home:/different",
                HOST_GENERATION_ID,
            ),
        )
        for bootstrap, origin, actor, scope, generation in attempts:
            with (
                self.subTest(origin=origin, scope=scope),
                self.assertRaises(WebShellPresenterUnavailableError),
            ):
                presenter.redeem(
                    bootstrap=bootstrap,
                    shell_origin=origin,
                    actor_id=actor,
                    authority_scope=scope,
                    host_generation_id=generation,
                )

        redeemed = presenter.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        self.assertEqual(redeemed.presenter_session_id, SESSION_ID)

    def test_handoff_and_session_expire_at_exact_boundaries(self) -> None:
        monotonic = MonotonicClock(10.0)
        utc = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        expired_handoff = registry(monotonic=monotonic, utc=utc)
        monotonic.value = 310.0
        with self.assertRaises(WebShellPresenterUnavailableError):
            expired_handoff.redeem(
                bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )

        monotonic.value = 10.0
        presenter = registry(monotonic=monotonic, utc=utc)
        session = presenter.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        utc.value = datetime(2026, 8, 2, 18, 0, 0, tzinfo=UTC)
        self.assertIsNone(
            presenter.resolve_session(
                presenter_session_id=session.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
        )

    def test_close_invalidates_generation_and_registry_cannot_be_copied(self) -> None:
        presenter = registry()
        session = presenter.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        presenter.close()
        presenter.close()

        self.assertIsNone(
            presenter.resolve_session(
                presenter_session_id=session.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
        )
        with self.assertRaises(TypeError):
            copy.copy(presenter)
        self.assertNotIn(HANDOFF_CODE, repr(presenter))
        self.assertNotIn(SESSION_KEY, repr(presenter))

    def test_concurrent_redeem_creates_exactly_one_session(self) -> None:
        presenter = registry()
        ready = threading.Barrier(12)
        outcomes: list[str] = []
        outcome_lock = threading.Lock()

        def redeem() -> None:
            ready.wait(timeout=2)
            try:
                presenter.redeem(
                    bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
                    shell_origin=SHELL_ORIGIN,
                    actor_id=ACTOR_ID,
                    authority_scope=AUTHORITY_SCOPE,
                    host_generation_id=HOST_GENERATION_ID,
                )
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
