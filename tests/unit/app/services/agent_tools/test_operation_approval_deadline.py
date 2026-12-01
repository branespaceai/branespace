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
        observation = SimpleNamespace(scope=object(), session=SimpleNamespace())
        owner._journal = SimpleNamespace(
            _now=lambda: timestamp(clock[0]),
            _monotonic_time=lambda: clock[1],
            _storage=SimpleNamespace(read=lambda name: nullcontext(observation)),
        )
        rendering = "unchanged exact review"
        approval = SimpleNamespace(
            remote=False,
            payload={
                "approval_id": str(uuid4()),
                "deadline": timestamp(120),
                "call_ordinal": 1,
                "trusted_rendering_digest": module._rendering_digest(rendering),
            },
        )
        owner._pending = SimpleNamespace(
            review=SimpleNamespace(approval=approval, rendering=rendering),
            deadline_monotonic=120,
            arguments={},
        )
        owner._presenter = object()
        owner._resolve_presenter = lambda **_: owner._presenter
        owner._readback = lambda _: None

        def read_approval(approval_id, *, phase):
            self.assertEqual(approval_id, approval.payload["approval_id"])
            self.assertIs(phase, observation)
            return approval

        owner._read_approval = read_approval
        owner._closed = Event()
        owner._busy = False
        owner._require_history = lambda _, **kwargs: (object(), None, None, None)
        owner._render = lambda *_, **__: rendering
        owner._terminate = Mock(side_effect=lambda state, code: (state, code))

        def require_current(*_, **kwargs):
            if not decision:
                clock[0] += elapsed
                clock[1] += elapsed
            if drift:
                raise module.FunctionToolAdmissionError("binding_changed")

        owner._admission = SimpleNamespace(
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
            owner._presenter_id = str(uuid4())
            owner._remote = None
            owner._presenters = SimpleNamespace(
                apply_verified_tool_operation_proof=rejected_decision
            )
            proof = module.ToolOperationPresenterProof(
                {
                    "schema_id": "agent.run.web_shell_tool_operation_presenter_proof.v1",
                    "schema_version": 1,
                    "target_kind": "tool_operation",
                    "decision": "approve",
                    "presenter_session_id": owner._presenter_id,
                    "approval_id": approval.payload["approval_id"],
                    **{
                        key: str(uuid4())
                        for key in (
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
        with patch.object(module, "require_remembered_consent", return_value=None):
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


class OperationApprovalPhaseTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.app.services.agents.tools.execution.operations import (
            FunctionToolInvocationJournal,
        )
        from branespace.bootstrap.home.paths import ensure_home

        directory = self.enterContext(tempfile.TemporaryDirectory())
        home = ensure_home(Path(directory) / "home")
        initialize_selected_core(home)
        selected = self.enterContext(select_core_storage(home))
        provider = selected.conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = RunStorage(provider, history)
        self.addCleanup(self.storage.close)
        self.journal = object.__new__(FunctionToolInvocationJournal)
        self.journal._storage, self.journal._history = self.storage, history
        self.owner = object.__new__(module.FunctionToolOperationApprovals)
        self.owner._journal = self.journal

    def test_read_repositories_expire_before_the_next_approval_phase(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        approval_id = str(uuid4())
        with self.owner._snapshot() as first:
            old = first.session.tool_approvals
            self.assertIsNone(old.get_by_id(approval_id))
        self.assertIsNone(self.storage._phase)
        with self.owner._snapshot() as second:
            self.assertIsNone(second.session.tool_approvals.get_by_id(approval_id))
            with self.assertRaises(TransactionScopeError):
                old.get_by_id(approval_id)
        self.assertIsNone(self.owner._read_approval(approval_id))
        self.assertIsNone(self.storage._phase)

    def test_explicit_write_phase_is_joined_and_foreign_owner_is_rejected(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with (
            self.storage.write("approval_phase_fixture") as phase,
            self.owner._snapshot(phase=phase, scope=phase.scope) as observed,
        ):
            self.assertIs(observed, phase)
            self.assertIs(observed.session, phase.session)
        other = RunStorage(self.storage.provider, self.storage.history)
        self.addCleanup(other.close)
        with (
            other.read("foreign_owner_fixture") as phase,
            self.assertRaises(TransactionScopeError),
            self.owner._snapshot(phase=phase),
        ):
            self.fail("Foreign Run storage phase was admitted")
        with (
            self.assertRaises(module.FunctionToolOperationApprovalUnavailable),
            self.owner._snapshot(scope=object()),
        ):
            self.fail("Detached transaction scope acquired a phase")
        self.assertIsNone(self.storage._phase)
