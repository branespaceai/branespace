"""Approval revalidation must preserve timeout diagnostics at a clock boundary."""

import unittest
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.tools.authority import operation_approval as module


class OperationApprovalDeadlineTests(unittest.TestCase):
    def scenario(self, *, wall=119, monotonic=119, elapsed=0, drift=False, decision=False):
        clock = [wall, monotonic]
        start = datetime(2026, 10, 4, tzinfo=UTC)

        def timestamp(seconds):
            return (start + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")

        owner = object.__new__(module.FunctionToolOperationApprovals)
        owner._journal = SimpleNamespace(
            _now=lambda: timestamp(clock[0]), _monotonic_time=lambda: clock[1]
        )
        rendering = "unchanged exact review"
        approval = SimpleNamespace(
            payload={
                "deadline": timestamp(120),
                "call_ordinal": 1,
                "trusted_rendering_digest": module._rendering_digest(rendering),
            }
        )
        owner._pending = SimpleNamespace(
            review=SimpleNamespace(approval=approval, rendering=rendering),
            deadline_monotonic=120,
            arguments={},
        )
        owner._presenter = object()
        owner._resolve_presenter = lambda: owner._presenter
        owner._readback = lambda _: None
        owner._closed = Event()
        owner._require_history = lambda _: (object(), None, None, None)
        owner._render = lambda *_: rendering
        owner._terminate = Mock(side_effect=lambda state, code: (state, code))

        def require_current(*_):
            if not decision:
                clock[0] += elapsed
                clock[1] += elapsed
            if drift:
                raise module.FunctionToolAdmissionError("binding_changed")

        owner._admission = SimpleNamespace(
            _transactions=object(),
            require_current=require_current,
            _binding=SimpleNamespace(payload={"host_generation_id": str(uuid4())}),
        )
        if decision:

            def rejected_decision(**_):
                clock[0] += elapsed
                clock[1] += elapsed
                raise module.FunctionToolAdmissionError("tool_operation_review_stale")

            owner._check = lambda: None
            owner._presenter_origin = "local.http"
            owner._presenters = SimpleNamespace(
                apply_verified_tool_operation_proof=rejected_decision
            )
            proof = module.ToolOperationPresenterProof(
                {
                    "schema_id": "agent.run.web_shell_tool_operation_presenter_proof.v1",
                    "schema_version": 1,
                    "target_kind": "tool_operation",
                    "decision": "approve",
                    **{
                        key: str(uuid4())
                        for key in (
                            "presenter_session_id",
                            "approval_id",
                            "challenge_id",
                            "presenter_nonce",
                        )
                    },
                    "canonical_request_digest": "sha256:" + "a" * 64,
                    "trusted_rendering_digest": "sha256:" + "b" * 64,
                    "fingerprint": "b" * 16,
                    "actor_id": "local.node.operator",
                    "authority_scope": "app_home:/tmp/deadline-test",
                    "shell_origin": "http://127.0.0.1:8766",
                    "issued_at": timestamp(0),
                    "expires_at": timestamp(120),
                    "mac": "hmac-sha256:" + "c" * 64,
                }
            )
        with (
            patch.object(module, "runtime_currentness_transaction", return_value=nullcontext()),
            patch.object(module, "require_remembered_consent", return_value=None),
        ):
            result = owner.decide(proof) if decision else owner._refresh()
        return owner, result

    def test_deadline_crossed_during_unchanged_authority_check_is_expiry(self):
        for wall, elapsed in ((121, 0), (119, 1), (119, 2)):
            with self.subTest(wall=wall, elapsed=elapsed):
                owner, result = self.scenario(wall=wall, elapsed=elapsed)
                self.assertEqual(result, ("expired", "approval_expired"))
                owner._terminate.assert_called_once()

    def test_monotonic_expiry_under_wall_clock_rollback_stays_invalidated_expiry(self):
        for elapsed in (0, 2):
            with self.subTest(elapsed=elapsed):
                _, result = self.scenario(wall=50, monotonic=121 - elapsed, elapsed=elapsed)
                self.assertEqual(result, ("invalidated", "approval_expired"))

    def test_real_binding_drift_before_deadline_is_not_hidden_as_expiry(self):
        _, result = self.scenario(wall=50, monotonic=50, drift=True)
        self.assertEqual(result, ("invalidated", "binding_drifted"))

    def test_current_unexpired_approval_is_left_pending(self):
        owner, result = self.scenario()
        self.assertIs(result, owner._pending.review)
        owner._terminate.assert_not_called()

    def test_deadline_crossed_during_decision_is_also_expiry(self):
        for wall, elapsed, state, diagnostic in (
            (119, 2, "expired", "approval_expired"),
            (50, 2, "invalidated", "approval_expired"),
            (50, 0, "invalidated", "binding_drifted"),
        ):
            with self.subTest(wall=wall, elapsed=elapsed):
                owner, result = self.scenario(wall=wall, elapsed=elapsed, decision=True)
                self.assertEqual(result, (state, diagnostic))
                owner._terminate.assert_called_once()
                self.assertFalse(owner._busy)
