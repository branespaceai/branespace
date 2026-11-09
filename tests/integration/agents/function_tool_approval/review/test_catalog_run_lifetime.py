"""Real MCP/worker execution keeps its original Run lease, not catalog age."""

from __future__ import annotations

import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteFunctionToolUnavailable,
)
from branespace.kernel.domain.tools.agent.values.primitives import tool_timestamp
from tests.integration.agents.function_tool_approval.review import test_remote_review
from tests.integration.agents.function_tool_approval.worker import test_live_currentness
from tests.integration.agents.function_tool_preparation.profiles.test_remote_preparation import tool
from tests.integration.agents.function_tools.execution import (
    test_static_remote_execution,
)
from tests.support.extensions.mcp_gateway import fault_server, reply

_CATALOG = "branespace.app.services.governance.connections.catalog."


@contextmanager
def catalog_age(source, expired=None):
    """Advance only catalog-owned clocks; Run/operation deadlines remain unchanged."""
    expired = expired or Event()
    clock = SimpleNamespace(
        monotonic_ns=lambda: source._cutoff_ns + 1 if expired.is_set() else time.monotonic_ns(),
        time_ns=lambda: (
            (source._expires_at_epoch_ms + 1) * 1_000_000 if expired.is_set() else time.time_ns()
        ),
    )
    with (
        patch(_CATALOG + "bindings.time", clock),
        patch(_CATALOG + "saved_observations.time", clock),
        patch.object(source._catalog, "discover", side_effect=AssertionError("no discovery")),
    ):
        yield expired


class CatalogRunLifetimeWorkerTests(unittest.TestCase):
    def setUp(self):
        self.live = test_live_currentness.FunctionToolLiveCurrentnessTests()
        self.addCleanup(self.live.doCleanups)
        self.live.setUp()
        self.f = self.live.f
        self.source = next(iter(self.f.h.admission._remote_tools.values()))
        self.original = (
            self.source._readiness_revision,
            self.source._cutoff_ns,
            self.source._expires_at_epoch_ms,
            self.f.h.claim.delegation.scope.expires_at,
        )

    def assert_completed(self, result, seen):
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.text_outputs, ("Completed the requested check.",))
        self.assertEqual(len(self.f.h.requests()), 2)
        self.assertEqual(len(self.f.h.store.list_moves_for_run(self.f.h.run.id)), 3)
        self.assertEqual(
            self.original,
            (
                self.source._readiness_revision,
                self.source._cutoff_ns,
                self.source._expires_at_epoch_ms,
                self.f.h.claim.delegation.scope.expires_at,
            ),
        )
        events = self.f.h.events.list_events_by_type(
            event_types=("kernel.agent_tool.invocation.reserved",)
        )
        self.assertEqual(len(events), 1)
        record = self.f.journal._store.get(events[0].payload["invocation_id"]).reservation.payload
        self.assertLessEqual(
            (
                tool_timestamp(record["deadline"]) - tool_timestamp(record["issued_at"])
            ).total_seconds(),
            60,
        )
        self.assertLessEqual(record["deadline"], self.original[-1])

    def test_actual_admitted_worker_executes_after_five_minute_catalog_expiry(self):
        with catalog_age(self.source) as expired:
            expired.set()
            with self.assertRaises(RemoteFunctionToolUnavailable):
                self.source.require_current()
            result, _, seen = self.f.execute()
        self.assert_completed(result, seen)

    def test_response_crossing_only_catalog_expiry_still_settles_within_operation(self):
        expired = Event()

        def response(body, _):
            expired.set()
            return reply(body, {"content": [{"type": "text", "text": "synthetic result"}]})

        with catalog_age(self.source, expired):
            result, _, seen = self.f.execute(behavior=response)
        self.assert_completed(result, seen)

    def test_human_approval_wait_crossing_catalog_expiry_preserves_exact_approval(self):
        present = self.f.presenter.present
        expired, approvals = Event(), []

        def delayed(**command):
            approved = present(**command)
            approvals.append(approved)
            expired.set()
            return approved

        with (
            catalog_age(self.source, expired),
            patch.object(self.f.presenter, "present", side_effect=delayed),
        ):
            result, _, seen = self.f.execute()
        self.assert_completed(result, seen)
        self.assertEqual(len(approvals), 1)
        consumed = self.f.owner._store.get_by_id(approvals[0].payload["approval_id"])
        self.assertEqual(consumed.payload["state"], "consumed")
        self.assertEqual(consumed.payload["deadline"], approvals[0].payload["deadline"])


class CatalogRunLifetimeAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.f = test_remote_review.RemoteToolOperationReviewTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.source = next(iter(self.f.h.admission._remote_tools.values()))

    def test_new_profile_preparation_still_requires_fresh_catalog(self):
        with catalog_age(self.source) as expired:
            expired.set()
            with self.assertRaises(FunctionToolProfileUnavailable):
                prepare_function_tool_profile(**self.f.base.base.arguments())
        self.f.assert_no_tool_move()

    def test_new_admission_cannot_borrow_an_old_successful_requirements_latch(self):
        previous = self.f.h.admission
        new = FunctionToolRunAdmission(
            binding=previous._binding,
            job_id=previous._job_id,
            run_id=previous._run_id,
            worker_generation=previous._worker_generation,
            leaf_scopes=previous._leaf_scopes,
            read_initial_boundary=previous._read_initial_boundary,
            read_current_boundary=previous._read_current_boundary,
            remote_tools=tuple(previous._remote_tools.values()),
            execution_facts=previous._execution_facts,
            storage=previous._storage,
            expected_history=previous._history,
        )
        self.addCleanup(new.close)
        with catalog_age(self.source) as expired:
            expired.set()
            with (
                self.f.base.journal._transaction() as phase,
                self.assertRaises(FunctionToolAdmissionError),
            ):
                new.derive_requirements(scope=phase.scope, phase=phase)
        self.assertIsNone(new._requirements)
        self.f.assert_no_tool_move()

    def test_frozen_observation_and_readiness_identity_still_match_after_expiry(self):
        review = self.f.owner.prepare(**self.f.command)
        approved = self.f.owner.decide(self.f.proof(review))
        admission = self.f.h.admission
        with catalog_age(self.source) as expired:
            expired.set()
            with self.f.base.journal._transaction() as phase:
                admission.require_current(phase.scope, approved, phase=phase)
            for changes in (
                {"_operation_id": str(uuid4())},
                {"_readiness_revision": self.source._readiness_revision + 1},
            ):
                with self.subTest(changes=changes):
                    admission._remote_tools[self.source.binding.digest] = replace(
                        self.source, **changes
                    )
                    try:
                        with (
                            self.f.base.journal._transaction() as phase,
                            self.assertRaises(FunctionToolAdmissionError),
                        ):
                            admission.require_current(phase.scope, approved, phase=phase)
                    finally:
                        admission._remote_tools[self.source.binding.digest] = self.source

    def test_leaf_revocation_still_blocks_an_expired_catalog_admitted_run(self):
        review = self.f.owner.prepare(**self.f.command)
        approved = self.f.owner.decide(self.f.proof(review))
        self.f.revoke_leaf()
        with catalog_age(self.source) as expired:
            expired.set()
            with (
                self.f.base.journal._transaction() as phase,
                self.assertRaises(FunctionToolAdmissionError),
            ):
                self.f.h.admission.require_current(phase.scope, approved, phase=phase)
        self.f.assert_no_tool_move()

    def test_catalog_age_never_extends_the_original_run_deadline(self):
        review = self.f.owner.prepare(**self.f.command)
        self.f.owner.decide(self.f.proof(review))
        original_deadline = self.f.base.journal._limits.payload["deadline"]
        self.f.h.now = tool_timestamp(original_deadline) + timedelta(seconds=1)
        with catalog_age(self.source) as expired:
            expired.set()
            result = self.f.owner.refresh()
        self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
        self.assertEqual(result.observation.payload["diagnostic_code"], "presenter_unavailable")
        self.assertEqual(self.f.base.journal._limits.payload["deadline"], original_deadline)
        self.f.assert_no_tool_move()

    def test_observed_catalog_change_and_change_back_still_quarantine_admitted_run(self):
        review = self.f.owner.prepare(**self.f.command)
        approved = self.f.owner.decide(self.f.proof(review))
        base = self.f.base.base
        for definitions in ([tool("changed")], [tool("second")]):
            with fault_server(
                base.http, lambda body, _, tools=definitions: reply(body, {"tools": tools})
            ):
                self.assertEqual(base.catalog.discover(**base.command).status, "observed")
            with catalog_age(self.source) as expired:
                expired.set()
                with (
                    self.f.base.journal._transaction() as phase,
                    self.assertRaises(FunctionToolAdmissionError),
                ):
                    self.f.h.admission.require_current(phase.scope, approved, phase=phase)
        self.f.assert_no_tool_move()


class CatalogRunLifetimeCredentialTests(unittest.TestCase):
    def test_static_bearer_response_crossing_catalog_age_retains_admission_and_cleanup(self):
        f = test_static_remote_execution.StaticRemoteToolExecutionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        source = next(iter(f.h.admission._remote_tools.values()))
        expired = Event()
        original_reply = reply

        def age_before_reply(*args, **kwargs):
            expired.set()
            return original_reply(*args, **kwargs)

        with (
            catalog_age(source, expired),
            patch.object(test_static_remote_execution, "reply", side_effect=age_before_reply),
        ):
            f.test_exact_static_profile_dispatches_once_and_admits_result_before_the_next_model_call()
