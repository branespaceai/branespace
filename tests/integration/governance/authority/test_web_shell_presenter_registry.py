from __future__ import annotations

import base64
import hmac
import threading
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterProofTarget,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
BROWSER_BINDING_ID = "10000000-0000-4000-8000-000000000010"
PAGE_INSTANCE_ID = "10000000-0000-4000-8000-000000000011"
SESSION_ID = "2aaaaaaa-0000-4000-8000-000000000002"
TARGET_ID = "30000000-0000-4000-8000-000000000003"
SHELL_ORIGIN = "http://127.0.0.1:8766"
ACTOR_ID = "local.node.operator"
AUTHORITY_SCOPE = "app_home:/tmp/brane-home"
HANDOFF_CODE = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode("ascii")
SESSION_KEY_BYTES = b"k" * 32
PRESENTER_NONCE = base64.urlsafe_b64encode(b"n" * 32).rstrip(b"=").decode("ascii")
COMMITMENT = "hmac-sha256:" + ("a" * 64)
FINGERPRINT = "a" * 16


class UtcClock:
    def __init__(self, value: datetime) -> None:
        self.value = value
        self.calls = 0

    def __call__(self) -> datetime:
        self.calls += 1
        return self.value


def sign_proof(unsigned: dict[str, object]) -> str:
    digest = hmac.digest(SESSION_KEY_BYTES, canonical_json_bytes(unsigned), "sha256")
    return f"hmac-sha256:{digest.hex()}"


def make_proof(target: WebShellPresenterProofTarget, **changes: object) -> WebShellPresenterProof:
    unsigned: dict[str, object] = {
        "schema_id": "agent.run.web_shell_presenter_proof.v1",
        "schema_version": 1,
        "presenter_session_id": target.presenter_session_id,
        "target_kind": target.target_kind,
        "target_id": target.target_id,
        "decision": target.decision,
        "target_commitment": target.target_commitment,
        "fingerprint": target.fingerprint,
        "actor_id": target.actor_id,
        "authority_scope": target.authority_scope,
        "shell_origin": target.shell_origin,
        "presenter_nonce": target.presenter_nonce,
        "issued_at": "2026-08-02T10:00:02Z",
        "expires_at": "2026-08-02T10:05:00Z",
    }
    unsigned.update(changes)
    return WebShellPresenterProof.from_payload({**unsigned, "mac": sign_proof(unsigned)})


def apply_proof(
    registry: InMemoryWebShellPresenterRegistry,
    *,
    proof: WebShellPresenterProof,
    target: WebShellPresenterProofTarget,
    host_generation_id: str = HOST_GENERATION_ID,
    approval_cas: Callable[[], object] = lambda: "approval_cas_applied",
) -> object:
    return registry.apply_verified_proof(
        proof=proof,
        target=target,
        host_generation_id=host_generation_id,
        approval_cas=approval_cas,
    )


def _registry(**options) -> InMemoryWebShellPresenterRegistry:
    return InMemoryWebShellPresenterRegistry(
        host_generation_id=HOST_GENERATION_ID,
        shell_origin=SHELL_ORIGIN,
        actor_id=ACTOR_ID,
        authority_scope=AUTHORITY_SCOPE,
        **options,
    )


class WebShellPresenterRegistryIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        self.registry = _registry(
            handoff_code=HANDOFF_CODE,
            monotonic_now=lambda: 1.0,
            utc_now=self.clock,
            random_bytes=lambda count: SESSION_KEY_BYTES[:count],
            new_uuid=lambda: SESSION_ID,
        )
        self.session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        self.target = WebShellPresenterProofTarget(
            presenter_session_id=self.session.presenter_session_id,
            target_kind="run_plan",
            target_id=TARGET_ID,
            decision="approve",
            target_commitment=COMMITMENT,
            fingerprint=FINGERPRINT,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            shell_origin=SHELL_ORIGIN,
            presenter_nonce=PRESENTER_NONCE,
            issued_at="2026-08-02T10:00:01Z",
            expires_at="2026-08-02T10:10:00Z",
        )
        self.clock.value = datetime(2026, 8, 2, 10, 0, 3, tzinfo=UTC)

    def tearDown(self) -> None:
        self.registry.close()

    def test_binding_reader_wait_does_not_block_a_storage_owners_presenter_lookup(self):
        for method in ("resolve_session", "resolve_active_successor"):
            with self.subTest(method=method):
                self._assert_waiting_lookup(method)

    def _assert_waiting_lookup(self, method):
        entered, release, writer_done = (threading.Event() for _ in range(3))
        results, errors = {}, []

        def validator(_binding_id):
            if threading.current_thread().name == "waiting-binding-reader":
                entered.set()
                if not release.wait(2):
                    raise RuntimeError("test reader timed out")
            return True

        registry = _registry(
            create_initial_handoff=False,
            binding_authority_validator=validator,
        )
        session = registry.issue_binding_session(
            binding_id=BROWSER_BINDING_ID,
            page_instance_id=PAGE_INSTANCE_ID,
        )
        surface = dict(
            presenter_session_id=session.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )

        def resolve(label):
            try:
                results[label] = getattr(registry, method)(**surface)
            except BaseException as error:
                errors.append(error)
            finally:
                if label == "writer":
                    writer_done.set()

        reader = threading.Thread(target=resolve, args=("reader",), name="waiting-binding-reader")
        writer = threading.Thread(target=resolve, args=("writer",))
        try:
            reader.start()
            self.assertTrue(entered.wait(1))
            writer.start()
            # The writer owns the capacity that the other canonical read
            # needs. Its local presenter lookup must finish before that
            # capacity is released, without skipping its own validator.
            self.assertTrue(writer_done.wait(0.5), "registry lock spans a waiting read")
        finally:
            release.set()
            reader.join(2)
            if writer.ident is not None:
                writer.join(2)
            registry.close()
        self.assertFalse(errors)
        self.assertEqual(results["reader"], results["writer"])
        self.assertIsNotNone(results["writer"])

    def test_presenter_changed_during_binding_read_cannot_be_released(self):
        for method in ("resolve_session", "resolve_active_successor"):
            for change in ("close", "retire", "replace", "expire"):
                with self.subTest(method=method, change=change):
                    self._assert_invalidated_lookup(method, change)

    def _assert_invalidated_lookup(self, method, change):
        entered, release = threading.Event(), threading.Event()
        clock = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        results, errors = [], []

        def validator(_binding_id):
            if threading.current_thread().name == "binding-reader":
                entered.set()
                if not release.wait(2):
                    raise RuntimeError("test reader timed out")
            return True

        registry = _registry(
            create_initial_handoff=False,
            binding_authority_validator=validator,
            utc_now=clock,
        )
        session = registry.issue_binding_session(
            binding_id=BROWSER_BINDING_ID,
            page_instance_id=PAGE_INSTANCE_ID,
        )

        def resolve():
            try:
                results.append(
                    getattr(registry, method)(
                        presenter_session_id=session.presenter_session_id,
                        shell_origin=SHELL_ORIGIN,
                        actor_id=ACTOR_ID,
                        authority_scope=AUTHORITY_SCOPE,
                        host_generation_id=HOST_GENERATION_ID,
                    )
                )
            except BaseException as error:
                errors.append(error)

        reader = threading.Thread(target=resolve, name="binding-reader")
        try:
            reader.start()
            self.assertTrue(entered.wait(1))
            if change == "close":
                registry.close()
            elif change == "retire":
                registry.retire_binding(binding_id=BROWSER_BINDING_ID)
            elif change == "replace":
                registry.issue_binding_session(
                    binding_id=BROWSER_BINDING_ID,
                    page_instance_id=PAGE_INSTANCE_ID,
                )
            else:
                clock.value += timedelta(hours=8)
        finally:
            release.set()
            reader.join(2)
            registry.close()
        self.assertFalse(errors)
        self.assertEqual(results, [None])

    def test_close_cannot_invalidate_generation_between_verification_and_approval_cas(
        self,
    ) -> None:
        proof = make_proof(self.target)
        callback_entered = threading.Event()
        allow_cas = threading.Event()
        close_started = threading.Event()
        close_finished = threading.Event()
        ordering: list[str] = []
        errors: list[BaseException] = []

        def approval_cas() -> str:
            callback_entered.set()
            if not allow_cas.wait(timeout=2):
                raise RuntimeError("approval CAS test gate timed out.")
            ordering.append("approval_cas")
            return "approved"

        def apply() -> None:
            try:
                result = apply_proof(
                    self.registry,
                    proof=proof,
                    target=self.target,
                    approval_cas=approval_cas,
                )
                self.assertEqual(result, "approved")
            except BaseException as exc:  # pragma: no cover - asserted below
                errors.append(exc)

        def close() -> None:
            close_started.set()
            self.registry.close()
            ordering.append("close")
            close_finished.set()

        apply_thread = threading.Thread(target=apply)
        close_thread = threading.Thread(target=close)
        apply_thread.start()
        self.assertTrue(callback_entered.wait(timeout=2))
        close_thread.start()
        self.assertTrue(close_started.wait(timeout=2))
        self.assertFalse(close_finished.wait(timeout=0.05))
        allow_cas.set()
        apply_thread.join(timeout=2)
        close_thread.join(timeout=2)

        self.assertFalse(apply_thread.is_alive())
        self.assertFalse(close_thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(ordering, ["approval_cas", "close"])


if __name__ == "__main__":
    unittest.main()
