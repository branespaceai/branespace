from __future__ import annotations

import base64
import hmac
import json
import threading
import unittest
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterProofRejectedError,
    WebShellPresenterProofTarget,
    WebShellPresenterUnavailableError,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
OTHER_GENERATION_ID = "10000000-0000-4000-8000-000000000009"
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


class WebShellPresenterRegistryIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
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

    def test_exact_canonical_hmac_verifies_without_consuming_nonce(self) -> None:
        proof = make_proof(self.target)
        calls_before = self.clock.calls

        first = apply_proof(self.registry, proof=proof, target=self.target)
        second = apply_proof(self.registry, proof=proof, target=self.target)

        self.assertEqual(first, "approval_cas_applied")
        self.assertEqual(second, "approval_cas_applied")
        self.assertEqual(self.clock.calls - calls_before, 2)

    def test_computer_operation_target_uses_the_same_exact_proof_boundary(self) -> None:
        operation_target = replace(
            self.target,
            target_kind="computer_operation",
            target_id="30000000-0000-4000-8000-000000000008",
        )

        self.assertEqual(
            apply_proof(
                self.registry,
                proof=make_proof(operation_target),
                target=operation_target,
            ),
            "approval_cas_applied",
        )

    def test_frozen_webcrypto_compatible_vector_has_exact_bytes_and_mac(self) -> None:
        fixture_path = (
            Path(__file__).resolve().parents[3]
            / "fixtures/governance/web_shell_presenter_proof_v1.json"
        )
        vector = json.loads(fixture_path.read_text(encoding="utf-8"))
        proof = WebShellPresenterProof.from_payload(vector["proof"])
        session_key = base64.urlsafe_b64decode(vector["session_key_base64url"] + "=")

        self.assertEqual(session_key, bytes(range(32)))
        self.assertEqual(session_key.hex(), vector["session_key_hex"])
        self.assertEqual(
            canonical_json_bytes(proof.unsigned_payload()),
            vector["unsigned_canonical_json"].encode("utf-8"),
        )
        self.assertEqual(
            proof.mac,
            "hmac-sha256:b462f5bb9539233346704e51613f85028c9df462b33fe9ec54fc9587b52437cc",
        )

        vector_clock = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        vector_registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            handoff_code=HANDOFF_CODE,
            monotonic_now=lambda: 1.0,
            utc_now=vector_clock,
            random_bytes=lambda count: session_key[:count],
            new_uuid=lambda: SESSION_ID,
        )
        try:
            session = vector_registry.redeem(
                bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
            self.assertEqual(session.presenter_session_key, vector["session_key_base64url"])
            target = WebShellPresenterProofTarget(
                presenter_session_id=proof.presenter_session_id,
                target_kind=proof.target_kind,
                target_id=proof.target_id,
                decision=proof.decision,
                target_commitment=proof.target_commitment,
                fingerprint=proof.fingerprint,
                actor_id=proof.actor_id,
                authority_scope=proof.authority_scope,
                shell_origin=proof.shell_origin,
                presenter_nonce=proof.presenter_nonce,
                issued_at=vector["target_issued_at"],
                expires_at=vector["target_expires_at"],
            )
            vector_clock.value = datetime(2026, 8, 2, 10, 0, 3, tzinfo=UTC)
            self.assertEqual(
                apply_proof(vector_registry, proof=proof, target=target),
                "approval_cas_applied",
            )
        finally:
            vector_registry.close()

    def test_valid_mac_cannot_override_target_session_origin_actor_scope_or_generation(
        self,
    ) -> None:
        mismatches = (
            make_proof(self.target, decision="deny"),
            make_proof(self.target, target_id="30000000-0000-4000-8000-000000000004"),
            make_proof(self.target, shell_origin="http://localhost:8766"),
            make_proof(self.target, authority_scope="app_home:/tmp/other"),
            make_proof(
                self.target,
                presenter_nonce=base64.urlsafe_b64encode(b"x" * 32).rstrip(b"=").decode("ascii"),
            ),
        )
        for proof in mismatches:
            with self.subTest(proof=proof), self.assertRaises(WebShellPresenterProofRejectedError):
                apply_proof(self.registry, proof=proof, target=self.target)

        with self.assertRaises(WebShellPresenterProofRejectedError):
            apply_proof(
                self.registry,
                proof=make_proof(self.target),
                target=self.target,
                host_generation_id=OTHER_GENERATION_ID,
            )

    def test_bad_mac_does_not_damage_session_and_later_exact_proof_verifies(self) -> None:
        exact = make_proof(self.target)
        bad = replace(exact, mac="hmac-sha256:" + ("0" * 64))

        with self.assertRaises(WebShellPresenterProofRejectedError):
            apply_proof(self.registry, proof=bad, target=self.target)
        self.assertEqual(
            apply_proof(self.registry, proof=exact, target=self.target),
            "approval_cas_applied",
        )

    def test_no_skew_timestamp_inequality_and_expiry_boundaries_fail_closed(self) -> None:
        cases = (
            make_proof(self.target, issued_at="2026-08-02T10:00:00Z"),
            make_proof(self.target, issued_at="2026-08-02T10:00:04Z"),
            make_proof(self.target, expires_at="2026-08-02T10:10:01Z"),
        )
        for proof in cases:
            with self.subTest(proof=proof), self.assertRaises(WebShellPresenterProofRejectedError):
                apply_proof(self.registry, proof=proof, target=self.target)

        exact = make_proof(self.target)
        self.clock.value = datetime(2026, 8, 2, 10, 5, 0, tzinfo=UTC)
        with self.assertRaises(WebShellPresenterProofRejectedError):
            apply_proof(self.registry, proof=exact, target=self.target)

    def test_generation_close_loses_session_and_proof_authority(self) -> None:
        proof = make_proof(self.target)
        self.registry.close()

        with self.assertRaises(WebShellPresenterProofRejectedError):
            apply_proof(self.registry, proof=proof, target=self.target)
        self.assertIsNone(
            self.registry.resolve_session(
                presenter_session_id=self.session.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
        )

    def test_launch_registration_hmac_is_dual_proof_input_and_one_commit_only(self) -> None:
        signing_input = b"opaque Core-generated registration frame"
        mac = f"hmac-sha256:{hmac.digest(SESSION_KEY_BYTES, signing_input, 'sha256').hex()}"

        result = self.registry.apply_launch_registration_proof(
            presenter_session_id=self.session.presenter_session_id,
            signing_input=signing_input,
            launch_presenter_mac=mac,
            durable_commit=lambda: "committed",
        )

        self.assertEqual(result, "committed")
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.registry.apply_launch_registration_proof(
                presenter_session_id=self.session.presenter_session_id,
                signing_input=signing_input,
                launch_presenter_mac=mac,
                durable_commit=lambda: "second binding",
            )

    def test_page_issuance_reclaims_expired_credentials_without_rechecking_every_live_binding(
        self,
    ) -> None:
        clock = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        validator = Mock(return_value=True)
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            create_initial_handoff=False,
            utc_now=clock,
            binding_authority_validator=validator,
        )
        self.addCleanup(registry.close)
        for _ in range(64):
            registry.issue_binding_session(
                binding_id=BROWSER_BINDING_ID,
                page_instance_id=str(uuid4()),
            )
        self.assertEqual(validator.call_count, 64)
        expired_records = list(registry._sessions.values())
        clock.value += timedelta(hours=7, minutes=59)
        survivor = registry.issue_binding_session(
            binding_id=BROWSER_BINDING_ID,
            page_instance_id=str(uuid4()),
        )
        clock.value += timedelta(minutes=1)
        newest = registry.issue_binding_session(
            binding_id=BROWSER_BINDING_ID,
            page_instance_id=str(uuid4()),
        )
        self.assertEqual(validator.call_count, 66)
        self.assertEqual(
            set(registry._sessions),
            {survivor.presenter_session_id, newest.presenter_session_id},
        )
        self.assertTrue(all(not record.key for record in expired_records))

        # Expiry sweeping does not replace live, exact binding validation.
        validator.return_value = False
        self.assertIsNone(
            registry.resolve_session(
                presenter_session_id=survivor.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
        )
        validator.return_value = True
        registry.close()
        with self.assertRaises(WebShellPresenterUnavailableError):
            registry.issue_binding_session(
                binding_id=BROWSER_BINDING_ID,
                page_instance_id=str(uuid4()),
            )

    def test_binding_presenter_provenance_is_universally_gated_and_page_scoped(self) -> None:
        active = {BROWSER_BINDING_ID}
        identifiers = iter(
            (
                "20000000-0000-4000-8000-000000000001",
                "20000000-0000-4000-8000-000000000002",
                "20000000-0000-4000-8000-000000000003",
            )
        )
        clock = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            handoff_code=HANDOFF_CODE,
            monotonic_now=lambda: 1.0,
            utc_now=clock,
            random_bytes=lambda count: SESSION_KEY_BYTES[:count],
            new_uuid=lambda: next(identifiers),
            binding_authority_validator=lambda binding_id: binding_id in active,
        )
        try:
            launch = registry.redeem(
                bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
            first = registry.issue_binding_session(
                binding_id=BROWSER_BINDING_ID,
                page_instance_id=PAGE_INSTANCE_ID,
            )
            replacement = registry.issue_binding_session(
                binding_id=BROWSER_BINDING_ID,
                page_instance_id=PAGE_INSTANCE_ID,
            )
            clock.value = datetime(2026, 8, 2, 10, 0, 3, tzinfo=UTC)
            launch_target = replace(
                self.target,
                presenter_session_id=launch.presenter_session_id,
            )
            binding_target = replace(
                self.target,
                presenter_session_id=replacement.presenter_session_id,
            )

            self.assertIsNone(
                registry.resolve_active_successor(
                    presenter_session_id=launch.presenter_session_id,
                    shell_origin=SHELL_ORIGIN,
                    actor_id=ACTOR_ID,
                    authority_scope=AUTHORITY_SCOPE,
                    host_generation_id=HOST_GENERATION_ID,
                )
            )
            self.assertIsNone(
                registry.resolve_session(
                    presenter_session_id=launch.presenter_session_id,
                    shell_origin=SHELL_ORIGIN,
                    actor_id=ACTOR_ID,
                    authority_scope=AUTHORITY_SCOPE,
                    host_generation_id=HOST_GENERATION_ID,
                )
            )
            with self.assertRaises(WebShellPresenterUnavailableError):
                registry.reissue_from_active_session(
                    presenter_session_id=launch.presenter_session_id,
                    shell_origin=SHELL_ORIGIN,
                    actor_id=ACTOR_ID,
                    authority_scope=AUTHORITY_SCOPE,
                    host_generation_id=HOST_GENERATION_ID,
                )
            with self.assertRaises(WebShellPresenterProofRejectedError):
                apply_proof(
                    registry,
                    proof=make_proof(launch_target),
                    target=launch_target,
                )
            self.assertEqual(
                apply_proof(
                    registry,
                    proof=make_proof(binding_target),
                    target=binding_target,
                ),
                "approval_cas_applied",
            )
            self.assertNotEqual(first.presenter_session_id, replacement.presenter_session_id)
            self.assertIsNone(
                registry.resolve_session(
                    presenter_session_id=first.presenter_session_id,
                    shell_origin=SHELL_ORIGIN,
                    actor_id=ACTOR_ID,
                    authority_scope=AUTHORITY_SCOPE,
                    host_generation_id=HOST_GENERATION_ID,
                )
            )
            resolved = registry.resolve_session(
                presenter_session_id=replacement.presenter_session_id,
                shell_origin=SHELL_ORIGIN,
                actor_id=ACTOR_ID,
                authority_scope=AUTHORITY_SCOPE,
                host_generation_id=HOST_GENERATION_ID,
            )
            assert resolved is not None
            self.assertEqual(resolved.browser_binding_id, BROWSER_BINDING_ID)
            self.assertEqual(resolved.page_instance_id, PAGE_INSTANCE_ID)

            active.clear()

            self.assertIsNone(
                registry.resolve_session(
                    presenter_session_id=replacement.presenter_session_id,
                    shell_origin=SHELL_ORIGIN,
                    actor_id=ACTOR_ID,
                    authority_scope=AUTHORITY_SCOPE,
                    host_generation_id=HOST_GENERATION_ID,
                )
            )
        finally:
            registry.close()

    def test_binding_read_outage_cannot_authorize_an_approval_or_extend_expiry(self) -> None:
        clock = UtcClock(datetime(2026, 8, 2, 10, 0, 0, tzinfo=UTC))
        validator = Mock(return_value=True)
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            create_initial_handoff=False,
            utc_now=clock,
            random_bytes=lambda count: SESSION_KEY_BYTES[:count],
            binding_authority_validator=validator,
        )
        self.addCleanup(registry.close)
        session = registry.issue_binding_session(
            binding_id=BROWSER_BINDING_ID, page_instance_id=PAGE_INSTANCE_ID
        )
        target = replace(self.target, presenter_session_id=session.presenter_session_id)
        proof = make_proof(target)
        clock.value += timedelta(seconds=3)
        effect = Mock(return_value="approved")
        validator.side_effect = RuntimeError("binding read unavailable")
        with self.assertRaises(WebShellPresenterProofRejectedError):
            apply_proof(registry, proof=proof, target=target, approval_cas=effect)
        effect.assert_not_called()

        validator.side_effect = None
        self.assertEqual(
            apply_proof(registry, proof=proof, target=target, approval_cas=effect), "approved"
        )
        effect.assert_called_once()
        validator.side_effect = RuntimeError("binding read unavailable")
        clock.value += timedelta(hours=8)
        surface = dict(
            presenter_session_id=session.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        self.assertIsNone(registry.resolve_session(**surface))
        validator.side_effect = None
        self.assertIsNone(registry.resolve_active_successor(**surface))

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

        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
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

        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id=ACTOR_ID,
            authority_scope=AUTHORITY_SCOPE,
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
